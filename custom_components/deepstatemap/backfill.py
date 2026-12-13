"""Backfill the sensors' long-term statistics with the whole history of the map.

The recorder only keeps what it has seen since the entities were created. On
setup, every earlier version of the map (since April 2022) is imported into
each status sensor's own long-term statistics (statistic ID = entity ID): one
hourly row at the hour a version was published (the newest version of that
hour wins), so statistics cards reach back to the start.

The sensors are totals: their statistics hold the state and a sum of every
change since the recorder first saw the sensor (sum = state - base, where the
base is the state the recorder started at). The imported sums use the same
base, taken from the recorder's own earliest statistics of the sensor, so the
change from the imported history to what the recorder compiles is right. A new
sensor has no statistics until the recorder's next 5-minute compile, so the
backfill waits for it.

The area data of each version is a separate request (~1,800 of them), so the
responses are kept in a local store: an interrupted backfill resumes where it
stopped, and a sensor enabled later is backfilled without new requests.

The import is idempotent: rows are only written for hours before the earliest
statistics the recorder already has for an entity, and an entity whose
statistics already start at the first version of the map is skipped, so a
restart after a completed backfill costs one database query. Statistics
without a sum, recorded while the sensors were measurements (version 1.0), are
cleared and imported again with sums.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.components.recorder import DOMAIN as RECORDER_DOMAIN
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    STATISTIC_UNIT_TO_UNIT_CONVERTER,
    StatisticsRow,
    async_import_statistics,
    get_metadata,
    statistics_during_period,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_RECORDER_5MIN_STATISTICS_GENERATED,
    Platform,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import AreaConverter

from .api import Area, DeepStateMapError, DeepStateMapNotFoundError, HistoryRecord
from .const import DOMAIN, LOGGER
from .coordinator import DeepStateMapConfigEntry, DeepStateMapCoordinator
from .sensor import NATIVE_UNITS, all_statuses, status_unique_id
from .statuses import Metric, TerritoryStatus

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.areas"
# How long fetched areas may wait in memory before they are written to disk.
STORAGE_SAVE_DELAY = 30

# Parallel requests for the area data of past versions of the map (served
# from DeepStateMap's CDN cache, so the ~1,800 requests take a minute or two).
FETCH_CONCURRENCY = 4
FETCH_ATTEMPTS = 3
FETCH_RETRY_DELAY = 5

type AreasCache = dict[str, list[dict[str, Any]]]


def areas_store(hass: HomeAssistant) -> Store[AreasCache]:
    """Return the store that caches the area data of past versions."""
    return Store(hass, STORAGE_VERSION, STORAGE_KEY, private=True)


def record_start(record: HistoryRecord) -> datetime:
    """Return the hour (UTC) a version of the map is stored at."""
    return dt_util.as_utc(record.created_at).replace(minute=0, second=0, microsecond=0)


def _targets(
    hass: HomeAssistant, entry: DeepStateMapConfigEntry
) -> dict[str, tuple[TerritoryStatus, Metric]]:
    """Map the statistic ID of every enabled status sensor to what it shows."""
    registry = er.async_get(hass)
    targets: dict[str, tuple[TerritoryStatus, Metric]] = {}
    for status in all_statuses(entry.runtime_data):
        for metric in Metric:
            entity_id = registry.async_get_entity_id(
                Platform.SENSOR,
                DOMAIN,
                status_unique_id(entry.entry_id, status, metric),
            )
            if entity_id is None:
                continue
            registry_entry = registry.async_get(entity_id)
            if registry_entry is None or registry_entry.disabled:
                continue
            targets[entity_id] = (status, metric)
    return targets


def _earliest_rows(
    hass: HomeAssistant, start: datetime, statistic_ids: set[str]
) -> dict[str, StatisticsRow]:
    """Return the earliest long- or short-term statistics row per statistic ID."""
    earliest: dict[str, StatisticsRow] = {}
    for period in ("hour", "5minute"):
        found = statistics_during_period(
            hass, start, None, statistic_ids, period, None, {"state", "sum"}
        )
        for statistic_id, rows in found.items():
            if rows and (
                statistic_id not in earliest
                or rows[0]["start"] < earliest[statistic_id]["start"]
            ):
                earliest[statistic_id] = rows[0]
    return earliest


async def _async_wait_for_statistics(
    hass: HomeAssistant,
    recorder: Recorder,
    compiled: asyncio.Event,
    start: datetime,
    statistic_ids: set[str],
) -> dict[str, StatisticsRow]:
    """Return the earliest statistics row of every sensor, once all have one.

    Waits for the recorder's 5-minute compiles until it has compiled the
    statistics of every sensor at least once.
    """
    while True:
        compiled.clear()  # A compile during the query is not missed.
        earliest = await recorder.async_add_executor_job(
            _earliest_rows, hass, start, statistic_ids
        )
        if statistic_ids <= earliest.keys():
            return earliest
        LOGGER.debug(
            "Waiting for the recorder to compile the statistics of %s",
            ", ".join(sorted(statistic_ids - earliest.keys())),
        )
        await compiled.wait()


async def _async_fetch_areas(
    coordinator: DeepStateMapCoordinator,
    records: list[HistoryRecord],
    cache: AreasCache,
    store: Store[AreasCache],
) -> None:
    """Fetch the areas of the given versions into the cache.

    Raises DeepStateMapError when a request keeps failing; what was fetched
    until then stays in the cache.
    """
    pending = iter(records)  # Shared by the workers.

    async def _fetch(record: HistoryRecord) -> None:
        for attempt in range(FETCH_ATTEMPTS):
            try:
                areas = await coordinator.client.async_get_areas(record.id)
            except DeepStateMapNotFoundError:
                areas = []  # Permanent: this version has no area data.
            except DeepStateMapError:
                if attempt == FETCH_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(FETCH_RETRY_DELAY)
                continue
            cache[str(record.id)] = [area.as_dict() for area in areas]
            store.async_delay_save(lambda: cache, STORAGE_SAVE_DELAY)
            return

    async def _worker() -> None:
        for record in pending:
            await _fetch(record)

    workers = [asyncio.create_task(_worker()) for _ in range(FETCH_CONCURRENCY)]
    try:
        await asyncio.gather(*workers)
    finally:
        for worker in workers:
            worker.cancel()


def _statistics_unit(
    hass: HomeAssistant,
    statistic_id: str,
    metric: Metric,
    metadata: dict[str, tuple[int, StatisticMetaData]],
) -> str:
    """Return the unit the statistics of a sensor are kept in.

    The area unit can be changed in the entity settings; statistics already
    recorded keep their unit, otherwise the state's unit is what the recorder
    will use.
    """
    if (existing := metadata.get(statistic_id)) and (
        unit := existing[1]["unit_of_measurement"]
    ):
        return unit
    if (state := hass.states.get(statistic_id)) and (
        unit := state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    ):
        return unit
    return NATIVE_UNITS[metric]


def _unit_class(metric: Metric, unit: str) -> str | None:
    """Return the unit class the sensor recorder would assign."""
    if metric is Metric.AREA and unit in AreaConverter.VALID_UNITS:
        return AreaConverter.UNIT_CLASS
    if converter := STATISTIC_UNIT_TO_UNIT_CONVERTER.get(unit):
        return converter.UNIT_CLASS
    return None


def _build_statistics(
    status: TerritoryStatus,
    metric: Metric,
    unit: str,
    hourly: list[tuple[datetime, list[Area]]],
    cutoff: datetime,
    base: float,
) -> list[StatisticData]:
    """Build the statistics rows to import for one sensor.

    The sum is the change of the state since it was at the base.
    """
    convert = None
    if metric is Metric.AREA and unit != NATIVE_UNITS[metric]:
        convert = AreaConverter.converter_factory(NATIVE_UNITS[metric], unit)

    rows: list[StatisticData] = []
    for start, areas in hourly:
        if start >= cutoff:
            break
        value = status.value(areas, metric)
        if convert is not None:
            value = convert(value)
        rows.append(StatisticData(start=start, state=value, sum=value - base))
    return rows


async def async_backfill_statistics(
    hass: HomeAssistant, entry: DeepStateMapConfigEntry
) -> None:
    """Import every past version of the map into the sensors' statistics."""
    coordinator = entry.runtime_data
    targets = _targets(hass, entry)
    if not targets:
        return

    recorder = get_instance(hass)
    if not await recorder.async_db_ready:
        return

    compiled = asyncio.Event()

    @callback
    def _compiled(_: Event) -> None:
        compiled.set()

    unsubscribe = hass.bus.async_listen(
        EVENT_RECORDER_5MIN_STATISTICS_GENERATED, _compiled
    )
    try:
        await _async_backfill(hass, coordinator, recorder, targets, compiled)
    finally:
        unsubscribe()


async def _async_backfill(
    hass: HomeAssistant,
    coordinator: DeepStateMapCoordinator,
    recorder: Recorder,
    targets: dict[str, tuple[TerritoryStatus, Metric]],
    compiled: asyncio.Event,
) -> None:
    """Import the history into the statistics of the sensors that lack it."""
    # The recorder compiles the current hour itself from the entity's state.
    current_hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    by_hour: dict[datetime, HistoryRecord] = {}
    for record in coordinator.records:  # Oldest first: the newest of an hour wins.
        if (start := record_start(record)) < current_hour:
            by_hour[start] = record
    if not by_hour:
        return

    # An entity with statistics at the first version of the map has been
    # backfilled before.
    first_start = min(by_hour)
    existing = await recorder.async_add_executor_job(
        statistics_during_period,
        hass,
        first_start,
        first_start + timedelta(hours=1),
        set(targets),
        "hour",
        None,
        {"sum"},
    )
    # Statistics without a sum were recorded while the sensors were
    # measurements (version 1.0): the change between periods cannot be told
    # from them, so they are replaced by the history with sums.
    without_sum = sorted(
        statistic_id
        for statistic_id, rows in existing.items()
        if statistic_id in targets and rows and rows[0].get("sum") is None
    )
    if without_sum:
        LOGGER.info(
            "Replacing the statistics of %s, recorded without a sum by an older "
            "version, with the history of the map",
            ", ".join(without_sum),
        )
        recorder.async_clear_statistics(without_sum)
        await recorder.async_block_till_done()

    pending = {
        statistic_id: target
        for statistic_id, target in targets.items()
        if not existing.get(statistic_id) or statistic_id in without_sum
    }
    if not pending:
        LOGGER.debug("Historical statistics are already backfilled")
        return

    records = list(by_hour.values())

    store = areas_store(hass)
    cache: AreasCache = await store.async_load() or {}
    if coordinator.data is not None:  # Already fetched by the coordinator.
        cache.setdefault(
            str(coordinator.data.record.id),
            [area.as_dict() for area in coordinator.data.areas],
        )
    if missing := [record for record in records if str(record.id) not in cache]:
        LOGGER.info(
            "Fetching the areas of %d past versions of the map for the history",
            len(missing),
        )
        try:
            await _async_fetch_areas(coordinator, missing, cache, store)
        except DeepStateMapError as err:
            await store.async_save(cache)
            LOGGER.warning(
                "Could not backfill historical statistics, will resume at the "
                "next start: %s",
                err,
            )
            return
        # If cancelled (unload or shutdown), the delayed save keeps the
        # progress; otherwise save now.
        await store.async_save(cache)

    # Fetching takes long enough the first time for the recorder to have
    # compiled the new sensors by now, most of the time.
    earliest = await _async_wait_for_statistics(
        hass, recorder, compiled, first_start, set(pending)
    )

    hourly: list[tuple[datetime, list[Area]]] = []
    for record in records:
        if areas := cache.get(str(record.id)):
            hourly.append(
                (record_start(record), [Area.from_api(area) for area in areas])
            )

    metadata = await recorder.async_add_executor_job(
        partial(get_metadata, hass, statistic_ids=set(pending))
    )
    imported = 0
    for statistic_id, (status, metric) in pending.items():
        anchor = earliest[statistic_id]
        if (state := anchor.get("state")) is None or (
            total := anchor.get("sum")
        ) is None:
            LOGGER.warning(
                "Not backfilling %s: its statistics have no sum (recorded with an "
                "older version?); delete them to have the history imported",
                statistic_id,
            )
            continue
        cutoff = min(current_hour, dt_util.utc_from_timestamp(anchor["start"]))
        unit = _statistics_unit(hass, statistic_id, metric, metadata)
        rows = _build_statistics(
            status, metric, unit, hourly, cutoff, base=state - total
        )
        if not rows:
            continue
        async_import_statistics(
            hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=None,
                source=RECORDER_DOMAIN,
                statistic_id=statistic_id,
                unit_class=_unit_class(metric, unit),
                unit_of_measurement=unit,
            ),
            rows,
        )
        imported += 1

    LOGGER.info(
        "Backfilled statistics for %d entities with %d versions of the map",
        imported,
        len(hourly),
    )
