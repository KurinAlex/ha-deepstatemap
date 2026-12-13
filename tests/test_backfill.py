"""Tests for backfilling long-term statistics with the history of the map."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    statistics_during_period,
    validate_statistics,
)
from homeassistant.components.recorder.tasks import StatisticsTask
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
)

from custom_components.deepstatemap.api import Area, DeepStateMapConnectionError
from custom_components.deepstatemap.backfill import STORAGE_KEY
from custom_components.deepstatemap.const import DOMAIN
from custom_components.deepstatemap.statuses import KNOWN_STATUSES

from .conftest import areas_payload, history_item

LIBERATED = "sensor.deepstatemap_liberated_area"
LIBERATED_SHARE = "sensor.deepstatemap_liberated_share"
OTHER_COUNTRIES = "sensor.deepstatemap_occupied_in_other_countries_area"
LAST_UPDATE = "sensor.deepstatemap_last_map_update"

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
# Versions 1 and 2 share the first hour; version 2 is the one stored there.
STARTS = [
    datetime(2026, 12, 10, 8, tzinfo=UTC),
    datetime(2026, 12, 11, 20, tzinfo=UTC),
    datetime(2026, 12, 12, 21, tzinfo=UTC),
]


@pytest.fixture
def mock_recorder_before_hass(async_test_recorder: Any) -> None:
    """Prepare the recorder before hass, which an autouse fixture creates early."""


@pytest.fixture(autouse=True)
def frozen_time(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Freeze time after the newest version of the map."""
    freezer.move_to(NOW)
    return freezer


@pytest.fixture(autouse=True)
def no_retry_delay() -> Generator[None]:
    """Retry failed requests right away."""
    with patch("custom_components.deepstatemap.backfill.FETCH_RETRY_DELAY", 0):
        yield


async def _compile_and_wait(hass: HomeAssistant, start: datetime) -> None:
    """Compile the statistics of a 5-minute period, then wait for the backfill.

    The backfill waits for the recorder to have compiled every sensor once.
    """
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    get_instance(hass).queue_task(StatisticsTask(start, True))
    await async_wait_recording_done(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the entry (adding it first if needed) and wait for the backfill."""
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _compile_and_wait(hass, NOW)


async def _reload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _compile_and_wait(hass, NOW + timedelta(minutes=5))


async def _statistics(
    hass: HomeAssistant, *statistic_ids: str
) -> dict[str, list[dict[str, Any]]]:
    return await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2022, 1, 1, tzinfo=UTC),
        None,
        set(statistic_ids),
        "hour",
        None,
        {"state", "sum"},
    )


def _starts(rows: list[dict[str, Any]]) -> list[datetime]:
    return [datetime.fromtimestamp(row["start"], UTC) for row in rows]


def _states(rows: list[dict[str, Any]]) -> list[float]:
    return [row["state"] for row in rows]


def _sums(rows: list[dict[str, Any]]) -> list[float]:
    return [round(row["sum"], 3) for row in rows]


def _requested(mock_areas: AsyncMock) -> list[int]:
    return [call.args[0] for call in mock_areas.call_args_list]


async def test_backfill(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test every status sensor gets one statistics row per past hour."""
    await _setup(hass, mock_config_entry)

    # The newest version by the coordinator, the others by the backfill;
    # version 1 is superseded by version 2 within the same hour.
    assert sorted(_requested(mock_api)) == [2, 3, 4]

    entity_ids = {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
    }
    stats = await _statistics(hass, *entity_ids)
    assert set(stats) == entity_ids - {LAST_UPDATE}
    assert len(stats) == 2 * len(KNOWN_STATUSES)

    liberated = stats[LIBERATED]
    assert _starts(liberated) == STARTS
    assert _states(liberated) == [41100, 41200, 41479.22]
    # The recorder's sum starts at 0 at the state it first saw (the current
    # one), and the history is imported relative to it.
    assert _sums(liberated) == [-379.22, -279.22, 0]
    assert _states(stats[LIBERATED_SHARE]) == [6.808, 6.825, 6.871]
    assert _sums(stats[LIBERATED_SHARE]) == [-0.063, -0.046, 0]
    assert _states(stats[OTHER_COUNTRIES]) == [139991.51] * 3
    assert _sums(stats[OTHER_COUNTRIES]) == [0] * 3

    # The recorder carries on from the imported history.
    hourly_end = NOW + timedelta(minutes=55)
    do_adhoc_statistics(hass, start=hourly_end)
    await async_wait_recording_done(hass)
    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert _starts(liberated) == [*STARTS, NOW]
    assert _sums(liberated) == [-379.22, -279.22, 0, 0]

    # Imported metadata matches what the sensor recorder expects.
    issues = await get_instance(hass).async_add_executor_job(validate_statistics, hass)
    assert not any(issues.values())


async def test_missing_layer_is_zero(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    history: list[dict[str, Any]],
) -> None:
    """Test a status absent from a version of the map is stored as 0."""
    del history[1]  # Version 1 has no "other territories" layers.
    await _setup(hass, mock_config_entry)
    other = (await _statistics(hass, OTHER_COUNTRIES))[OTHER_COUNTRIES]
    assert _states(other) == [0, 139991.51, 139991.51]
    assert _sums(other) == [-139991.51, 0, 0]


async def test_backfill_before_existing_statistics(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test only history older than the recorded statistics is imported.

    The imported sums continue into the sums already recorded.
    """
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{mock_config_entry.entry_id}_liberated_area",
        suggested_object_id="deepstatemap_liberated_area",
        config_entry=mock_config_entry,
    )
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=None,
            source="recorder",
            statistic_id=LIBERATED,
            unit_class="area",
            unit_of_measurement="km²",
        ),
        [{"start": STARTS[2], "state": 41300, "sum": 5}],
    )
    await async_wait_recording_done(hass)

    await _setup(hass, mock_config_entry)

    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert _starts(liberated) == STARTS
    assert _states(liberated) == [41100, 41200, 41300]
    assert _sums(liberated) == [-195, -95, 5]


async def test_backfill_replaces_statistics_without_sum(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test statistics recorded while the sensors were measurements are replaced.

    Version 1.0 recorded the means of the sensors, without a sum, so the
    change between periods could not be shown; the history is imported again
    with sums.
    """
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{mock_config_entry.entry_id}_liberated_area",
        suggested_object_id="deepstatemap_liberated_area",
        config_entry=mock_config_entry,
    )
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.ARITHMETIC,
            has_sum=False,
            name=None,
            source="recorder",
            statistic_id=LIBERATED,
            unit_class="area",
            unit_of_measurement="km²",
        ),
        [
            {"start": start, "mean": value, "min": value, "max": value}
            for start, value in zip(STARTS, [41000, 41100, 41200], strict=True)
        ],
    )
    await async_wait_recording_done(hass)

    await _setup(hass, mock_config_entry)

    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert _starts(liberated) == STARTS
    assert _states(liberated) == [41100, 41200, 41479.22]
    assert _sums(liberated) == [-379.22, -279.22, 0]

    issues = await get_instance(hass).async_add_executor_job(validate_statistics, hass)
    assert not any(issues.values())


async def test_backfill_runs_once(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Test a reload after a completed backfill requests nothing more."""
    await _setup(hass, mock_config_entry)
    assert set(hass_storage[STORAGE_KEY]["data"]) == {"2", "3", "4"}
    mock_api.reset_mock()

    await _reload(hass, mock_config_entry)
    assert _requested(mock_api) == [4]  # The coordinator's first refresh.

    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert _states(liberated) == [41100, 41200, 41479.22]


async def test_backfill_enabled_later(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test a disabled sensor is skipped, and backfilled from the cache later."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{mock_config_entry.entry_id}_liberated_area",
        suggested_object_id="deepstatemap_liberated_area",
        config_entry=mock_config_entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    await _setup(hass, mock_config_entry)
    assert await _statistics(hass, LIBERATED) == {}
    assert len(await _statistics(hass, LIBERATED_SHARE)) == 1

    entity_registry.async_update_entity(LIBERATED, disabled_by=None)
    mock_api.reset_mock()
    await _reload(hass, mock_config_entry)
    assert _requested(mock_api) == [4]

    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert _states(liberated) == [41100, 41200, 41479.22]


async def test_backfill_resumes(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a failed backfill leaves setup working and resumes next time."""
    serve_areas = mock_api.side_effect

    async def _flaky(record_id: int) -> list[Area]:
        if record_id == 3:
            raise DeepStateMapConnectionError("boom")
        return await serve_areas(record_id)

    mock_api.side_effect = _flaky
    await _setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert "Could not backfill historical statistics" in caplog.text
    assert _requested(mock_api).count(3) == 3  # All attempts.
    assert await _statistics(hass, LIBERATED) == {}

    mock_api.side_effect = serve_areas
    mock_api.reset_mock()
    await _reload(hass, mock_config_entry)
    # Only what is still missing is requested.
    assert _requested(mock_api) == [4, 3]
    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert _states(liberated) == [41100, 41200, 41479.22]


async def test_backfill_converts_units(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test history is imported in the unit the user chose for the sensor."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{mock_config_entry.entry_id}_liberated_area",
        suggested_object_id="deepstatemap_liberated_area",
        config_entry=mock_config_entry,
    )
    entity_registry.async_update_entity_options(
        LIBERATED, "sensor", {"unit_of_measurement": "mi²"}
    )
    await _setup(hass, mock_config_entry)
    assert hass.states.get(LIBERATED).attributes["unit_of_measurement"] == "mi²"

    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert [round(row["state"], 1) for row in liberated] == [15868.8, 15907.4, 16015.2]
    assert [round(row["sum"], 1) for row in liberated] == [-146.4, -107.8, 0]


async def test_new_version_in_current_hour(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    history: list[dict[str, Any]],
    areas: dict[int, list[dict[str, Any]]],
) -> None:
    """Test the current hour is left to the recorder."""
    history.append(history_item(5, "2026-12-13T12:00:00.000Z"))
    areas[5] = areas_payload(liberated=50000)
    await _setup(hass, mock_config_entry)
    liberated = (await _statistics(hass, LIBERATED))[LIBERATED]
    assert _starts(liberated) == STARTS
    assert _sums(liberated) == [-8900, -8800, -8520.78]
    assert hass.states.get(LIBERATED).state == "50000.0"


async def test_no_backfill_without_recorder(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test nothing more is fetched when the recorder is not set up."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _requested(mock_api) == [4]


async def test_remove_entry_deletes_cache(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Test the cached history is deleted with the integration."""
    await _setup(hass, mock_config_entry)
    assert STORAGE_KEY in hass_storage

    assert await hass.config_entries.async_remove(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert STORAGE_KEY not in hass_storage
