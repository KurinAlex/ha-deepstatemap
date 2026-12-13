"""DataUpdateCoordinator for the DeepStateMap integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    Area,
    DeepStateMapApiClient,
    DeepStateMapError,
    DeepStateMapNotFoundError,
    DeepStateMapResponseError,
    HistoryRecord,
)
from .const import DOMAIN, LOGGER, UPDATE_INTERVAL

type DeepStateMapConfigEntry = ConfigEntry[DeepStateMapCoordinator]

# How many of the newest map versions to try when the newest ones have no
# area data (yet).
MAX_RECORDS_TO_TRY = 5


@dataclass(frozen=True, slots=True)
class DeepStateMapData:
    """The newest version of the map that has area data."""

    record: HistoryRecord
    areas: tuple[Area, ...]


class DeepStateMapCoordinator(DataUpdateCoordinator[DeepStateMapData]):
    """Poll the list of map versions and the areas of the newest one."""

    config_entry: DeepStateMapConfigEntry

    def __init__(
        self, hass: HomeAssistant, config_entry: DeepStateMapConfigEntry
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            # Entities only need a state write when the map changes.
            always_update=False,
        )
        self.client = DeepStateMapApiClient(async_get_clientsession(hass))
        # Every published version of the map, oldest first (for the backfill).
        self.records: list[HistoryRecord] = []

    async def _async_update_data(self) -> DeepStateMapData:
        """Fetch the newest version of the map and its areas."""
        try:
            records = await self.client.async_get_history()
            data = await self._async_get_newest(records)
        except DeepStateMapError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        self.records = records
        if self.data is not None and data.record.id != self.data.record.id:
            LOGGER.debug("New map version %s", data.record.id)
        return data

    async def _async_get_newest(self, records: list[HistoryRecord]) -> DeepStateMapData:
        """Return the newest record with area data, with its areas."""
        for record in reversed(records[-MAX_RECORDS_TO_TRY:]):
            if self.data is not None and record.id == self.data.record.id:
                # Areas of a published version do not change.
                return DeepStateMapData(record, self.data.areas)
            try:
                areas = await self.client.async_get_areas(record.id)
            except DeepStateMapNotFoundError:
                areas = []
            if areas:
                return DeepStateMapData(record, tuple(areas))
            LOGGER.debug("Map version %s has no area data, skipping it", record.id)
        raise DeepStateMapResponseError("No recent map version has area data")
