"""Diagnostics support for the DeepStateMap integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import DeepStateMapConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DeepStateMapConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry (no secrets are involved)."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "last_update_success": coordinator.last_update_success,
        "update_interval": str(coordinator.update_interval),
        "records": len(coordinator.records),
        "data": None
        if data is None
        else {
            "record": {
                **asdict(data.record),
                "created_at": data.record.created_at.isoformat(),
            },
            "areas": [area.as_dict() for area in data.areas],
        },
    }
