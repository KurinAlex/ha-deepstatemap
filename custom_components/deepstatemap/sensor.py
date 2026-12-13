"""Sensor platform for the DeepStateMap integration."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfArea
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, DOMAIN, WEBSITE_URL
from .coordinator import DeepStateMapConfigEntry, DeepStateMapCoordinator
from .statuses import KNOWN_STATUSES, Metric, TerritoryStatus, unknown_statuses

# Coordinator-based platform: no per-entity polling, no update limits needed.
PARALLEL_UPDATES = 0

NATIVE_UNITS: dict[Metric, str] = {
    Metric.AREA: UnitOfArea.SQUARE_KILOMETERS,
    Metric.PERCENT: PERCENTAGE,
}

LAST_UPDATE_DESCRIPTION = SensorEntityDescription(
    key="last_update",
    translation_key="last_update",
    device_class=SensorDeviceClass.TIMESTAMP,
)


def status_unique_id(entry_id: str, status: TerritoryStatus, metric: Metric) -> str:
    """Return the unique ID of the sensor of one metric of one status."""
    return f"{entry_id}_{status.key}_{metric}"


def status_description(
    status: TerritoryStatus, metric: Metric
) -> SensorEntityDescription:
    """Describe the sensor of one metric of one status."""
    key = f"{status.key}_{metric}"
    # Statuses not known in advance have no translation.
    translation_key = None if status.name else key
    if metric is Metric.AREA:
        return SensorEntityDescription(
            key=key,
            translation_key=translation_key,
            device_class=SensorDeviceClass.AREA,
            native_unit_of_measurement=NATIVE_UNITS[metric],
            # A total (which can go up and down) gives the sensor long-term
            # statistics with a sum, so statistics cards can show how much it
            # changed per period. The history backfill fills them in for
            # every version of the map.
            state_class=SensorStateClass.TOTAL,
            suggested_display_precision=0,
        )
    return SensorEntityDescription(
        key=key,
        translation_key=translation_key,
        native_unit_of_measurement=NATIVE_UNITS[metric],
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
    )


def all_statuses(coordinator: DeepStateMapCoordinator) -> list[TerritoryStatus]:
    """Return the known statuses and any unknown layer of the current map."""
    return [*KNOWN_STATUSES, *unknown_statuses(coordinator.data.areas)]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DeepStateMapConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up DeepStateMap sensors from a config entry."""
    coordinator = entry.runtime_data
    added: set[str] = set()

    @callback
    def _add_new_statuses() -> None:
        """Add sensors for statuses that are not there yet."""
        entities: list[SensorEntity] = []
        for status in all_statuses(coordinator):
            if status.key in added:
                continue
            added.add(status.key)
            entities.extend(
                DeepStateMapStatusSensor(coordinator, status, metric)
                for metric in Metric
            )
        if entities:
            async_add_entities(entities)

    async_add_entities([DeepStateMapLastUpdateSensor(coordinator)])
    _add_new_statuses()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_statuses))


class DeepStateMapEntity(CoordinatorEntity[DeepStateMapCoordinator]):
    """Base class of the DeepStateMap sensors."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True

    def __init__(self, coordinator: DeepStateMapCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.config_entry.entry_id)},
            name="DeepStateMap",
            manufacturer="DeepState",
            model="Map of the war in Ukraine",
            configuration_url=WEBSITE_URL,
            entry_type=DeviceEntryType.SERVICE,
        )


class DeepStateMapStatusSensor(DeepStateMapEntity, SensorEntity):
    """The area, or the share of Ukraine's territory, of one status."""

    def __init__(
        self,
        coordinator: DeepStateMapCoordinator,
        status: TerritoryStatus,
        metric: Metric,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.status = status
        self.metric = metric
        self.entity_description = status_description(status, metric)
        self._attr_unique_id = status_unique_id(
            coordinator.config_entry.entry_id, status, metric
        )
        if status.name:
            suffix = "area" if metric is Metric.AREA else "share"
            self._attr_name = f"{status.name} {suffix}"

    @property
    def native_value(self) -> float:
        """Return the total of the status' layers on the current map."""
        return self.status.value(self.coordinator.data.areas, self.metric)


class DeepStateMapLastUpdateSensor(DeepStateMapEntity, SensorEntity):
    """When the current version of the map was published, and what changed."""

    entity_description = LAST_UPDATE_DESCRIPTION

    def __init__(self, coordinator: DeepStateMapCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_{LAST_UPDATE_DESCRIPTION.key}"
        )

    @property
    def native_value(self) -> datetime:
        """Return when the current version of the map was published."""
        return self.coordinator.data.record.created_at

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the version's ID and its description of the changes."""
        record = self.coordinator.data.record
        return {
            "record_id": record.id,
            "description": record.description,
            "description_en": record.description_en,
        }
