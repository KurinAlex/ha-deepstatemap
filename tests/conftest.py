"""Fixtures for DeepStateMap tests."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.deepstatemap.api import (
    Area,
    DeepStateMapNotFoundError,
    HistoryRecord,
)
from custom_components.deepstatemap.const import DOMAIN

CLIENT = "custom_components.deepstatemap.api.DeepStateMapApiClient"


def areas_payload(
    *,
    occupied: float = 73102.81905823483,
    liberated: float = 41479.21964646002,
    other_territories: bool = True,
) -> list[dict[str, Any]]:
    """Return an /areas response like the real one (December 2026)."""
    payload: list[dict[str, Any]] = [
        {
            "hash": "#bcaaa4",
            "area": 1646.3641829321502,
            "percent": "0.273",
            "type": "unspecified",
        },
        {
            "hash": "#a52714",
            "area": occupied,
            "percent": f"{occupied / 6037.0:.3f}",
            "type": "occupied_after_24_02_2022",
        },
        {
            "hash": "#880e4f",
            "area": 43969.55036425711,
            "percent": "7.283",
            "type": "occupied_to_24_02_2022",
        },
        {
            "hash": "#0f9d58",
            "area": liberated,
            "percent": f"{liberated / 6037.0:.3f}",
            "type": "liberated",
        },
    ]
    if other_territories:
        payload += [
            {
                "hash": "#ff5252",
                "area": 139991.51379848275,
                "percent": "23.189",
                "type": "other_territories",
            },
            {
                "hash": "#bdbdbd",
                "area": 15.073496432571453,
                "percent": "0.002",
                "type": "other_territories",
            },
            {
                "hash": "#01579b",
                "area": 11.34783013037644,
                "percent": "0.002",
                "type": "other_territories",
            },
        ]
    return payload


def history_item(record_id: int, created_at: str, text: str = "") -> dict[str, Any]:
    """Return an item of /history/public."""
    return {
        "id": record_id,
        "description": f'Ворог просунувся у <a href="https://x">{text}</a>.',
        "descriptionEn": f'The enemy has advanced in <a href="https://x">{text}</a>.',
        "updatedAt": created_at,
        "datetime": "",
        "status": True,
        "createdAt": created_at,
    }


# Four versions of the map, oldest first. The first two share an hour.
HISTORY: list[dict[str, Any]] = [
    history_item(1, "2026-12-10T08:15:00.000Z", "A"),
    history_item(2, "2026-12-10T08:40:00.000Z", "B"),
    history_item(3, "2026-12-11T20:05:00.000Z", "C"),
    history_item(4, "2026-12-12T21:37:32.000Z", "Kostiantynivka"),
]
AREAS: dict[int, list[dict[str, Any]]] = {
    1: areas_payload(occupied=73000, liberated=41000, other_territories=False),
    2: areas_payload(occupied=73050, liberated=41100),
    3: areas_payload(occupied=73100, liberated=41200),
    4: areas_payload(),
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading custom integrations in all tests."""


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a config entry."""
    return MockConfigEntry(domain=DOMAIN, title="DeepStateMap", data={})


@pytest.fixture
def history() -> list[dict[str, Any]]:
    """Return the served history (tests may change it before setup)."""
    return list(HISTORY)


@pytest.fixture
def areas() -> dict[int, list[dict[str, Any]]]:
    """Return the served areas by record ID (tests may change them)."""
    return dict(AREAS)


@pytest.fixture
def mock_history(history: list[dict[str, Any]]) -> Generator[Any]:
    """Patch the history endpoint to serve ``history``."""

    async def _history() -> list[HistoryRecord]:
        return [HistoryRecord.from_api(item) for item in history]

    with patch(f"{CLIENT}.async_get_history", side_effect=_history) as mock:
        yield mock


@pytest.fixture
def mock_areas(areas: dict[int, list[dict[str, Any]]]) -> Generator[Any]:
    """Patch the areas endpoint to serve ``areas``."""

    async def _areas(record_id: int) -> list[Area]:
        if record_id not in areas:
            raise DeepStateMapNotFoundError(f"No record {record_id}")
        return [Area.from_api(item) for item in areas[record_id]]

    with patch(f"{CLIENT}.async_get_areas", side_effect=_areas) as mock:
        yield mock


@pytest.fixture
def mock_api(mock_history: Any, mock_areas: Any) -> Any:
    """Patch both endpoints; return the areas mock."""
    return mock_areas
