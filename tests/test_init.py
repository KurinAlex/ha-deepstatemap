"""Tests for setup, polling and sensors."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ATTRIBUTION,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.deepstatemap.api import DeepStateMapConnectionError
from custom_components.deepstatemap.const import ATTRIBUTION, UPDATE_INTERVAL
from custom_components.deepstatemap.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.deepstatemap.statuses import KNOWN_STATUSES

from .conftest import areas_payload, history_item

# Every known status has an area and a share sensor, plus the last update.
SENSOR_COUNT = 2 * len(KNOWN_STATUSES) + 1


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(UPDATE_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, name: str) -> str:
    return hass.states.get(f"sensor.deepstatemap_{name}").state


async def test_setup_and_unload(
    hass: HomeAssistant, mock_api: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    """Test the entry is set up and unloaded."""
    await _setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_retry(
    hass: HomeAssistant, mock_history: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    """Test setup is retried when the API is unavailable."""
    mock_history.side_effect = DeepStateMapConnectionError
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_sensors(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test all sensors are created with the values of the newest map."""
    await _setup(hass, mock_config_entry)

    entries = er.async_entries_for_config_entry(
        entity_registry, mock_config_entry.entry_id
    )
    assert len(entries) == SENSOR_COUNT
    # Only the newest version's areas are requested.
    mock_api.assert_called_once_with(4)

    expected = {
        "occupied_after_24_02_2022_area": "73102.82",
        "occupied_after_24_02_2022_share": "12.109",
        "occupied_before_24_02_2022_area": "43969.55",
        "occupied_before_24_02_2022_share": "7.283",
        "total_occupied_area": "117072.37",
        "total_occupied_share": "19.392",
        "liberated_area": "41479.22",
        "liberated_share": "6.871",
        "unknown_status_area": "1646.36",
        "unknown_status_share": "0.273",
        "occupied_in_other_countries_area": "139991.51",
        "occupied_in_other_countries_share": "23.189",
        "ukrainian_held_in_russia_area": "11.35",
        "ukrainian_held_in_russia_share": "0.002",
        "unknown_status_in_russia_area": "15.07",
        "unknown_status_in_russia_share": "0.002",
    }
    assert {name: _state(hass, name) for name in expected} == expected

    state = hass.states.get("sensor.deepstatemap_liberated_area")
    assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == "km²"
    assert state.attributes["device_class"] == "area"
    assert state.attributes["state_class"] == "measurement"
    assert state.attributes[ATTR_ATTRIBUTION] == ATTRIBUTION
    state = hass.states.get("sensor.deepstatemap_liberated_share")
    assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == "%"

    state = hass.states.get("sensor.deepstatemap_last_map_update")
    assert state.state == "2026-12-12T21:37:32+00:00"
    assert state.attributes["record_id"] == 4
    assert state.attributes["description"] == "Ворог просунувся у Kostiantynivka."
    assert (
        state.attributes["description_en"]
        == "The enemy has advanced in Kostiantynivka."
    )


async def test_newest_version_without_areas(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    areas: dict[int, list[dict[str, Any]]],
) -> None:
    """Test the newest version with area data is used."""
    del areas[4]  # 404
    areas[3] = []
    await _setup(hass, mock_config_entry)
    assert [call.args[0] for call in mock_api.call_args_list] == [4, 3, 2]
    assert _state(hass, "liberated_area") == "41100.0"
    assert (
        hass.states.get("sensor.deepstatemap_last_map_update").attributes["record_id"]
        == 2
    )


async def test_polling(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_history: AsyncMock,
    mock_config_entry: MockConfigEntry,
    history: list[dict[str, Any]],
    areas: dict[int, list[dict[str, Any]]],
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test new versions are picked up, and errors recover."""
    await _setup(hass, mock_config_entry)
    assert mock_api.call_count == 1

    # No new version: the areas are not requested again.
    await _poll(hass, freezer)
    assert mock_history.call_count == 2
    assert mock_api.call_count == 1

    # API failure -> entities unavailable.
    serve_history = mock_history.side_effect
    mock_history.side_effect = DeepStateMapConnectionError
    await _poll(hass, freezer)
    assert _state(hass, "liberated_area") == STATE_UNAVAILABLE

    # A new version is published.
    mock_history.side_effect = serve_history
    history.append(history_item(5, "2026-12-13T09:00:00.000Z", "D"))
    areas[5] = areas_payload(liberated=41500)
    await _poll(hass, freezer)
    mock_api.assert_called_with(5)
    assert _state(hass, "liberated_area") == "41500.0"
    assert _state(hass, "last_map_update") == "2026-12-13T09:00:00+00:00"


async def test_new_layer(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_config_entry: MockConfigEntry,
    areas: dict[int, list[dict[str, Any]]],
    history: list[dict[str, Any]],
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test layers that are not known in advance get sensors when they appear."""
    await _setup(hass, mock_config_entry)

    history.append(history_item(5, "2026-12-13T09:00:00.000Z"))
    areas[5] = [
        *areas_payload(),
        {
            "hash": "#123456",
            "area": 10.5,
            "percent": "0.002",
            "type": "other_territories",
        },
        {
            "hash": "#654321",
            "area": 20.25,
            "percent": "0.003",
            "type": "occupied_belarus",
        },
    ]
    await _poll(hass, freezer)

    entries = er.async_entries_for_config_entry(
        entity_registry, mock_config_entry.entry_id
    )
    assert len(entries) == SENSOR_COUNT + 4
    assert _state(hass, "other_territories_123456_area") == "10.5"
    assert _state(hass, "other_territories_123456_share") == "0.002"
    assert _state(hass, "occupied_belarus_area") == "20.25"
    # The known statuses are unaffected.
    assert _state(hass, "occupied_in_other_countries_area") == "139991.51"

    # The layer disappears again: its sensors stay, at 0.
    history.append(history_item(6, "2026-12-13T10:00:00.000Z"))
    areas[6] = areas_payload()
    await _poll(hass, freezer)
    assert _state(hass, "occupied_belarus_area") == "0.0"


async def test_diagnostics(
    hass: HomeAssistant, mock_api: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    """Test diagnostics output."""
    await _setup(hass, mock_config_entry)
    diag = await async_get_config_entry_diagnostics(hass, mock_config_entry)
    assert diag["last_update_success"] is True
    assert diag["records"] == 4
    assert diag["data"]["record"]["id"] == 4
    assert diag["data"]["record"]["created_at"] == "2026-12-12T21:37:32+00:00"
    assert len(diag["data"]["areas"]) == 7
