"""The DeepStateMap integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import DeepStateMapConfigEntry, DeepStateMapCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(
    hass: HomeAssistant, entry: DeepStateMapConfigEntry
) -> bool:
    """Set up DeepStateMap from a config entry."""
    coordinator = DeepStateMapCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if "recorder" in hass.config.components:
        # Imported lazily: the recorder is an optional (after-)dependency.
        from .backfill import async_backfill_statistics

        # Runs in the background (cancelled on unload) so setup is not held
        # up by the ~1,800 requests the full history takes the first time.
        entry.async_create_background_task(
            hass,
            async_backfill_statistics(hass, entry),
            f"{DOMAIN} statistics backfill",
        )
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: DeepStateMapConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: DeepStateMapConfigEntry
) -> None:
    """Delete the cached history when the integration is removed."""
    from .backfill import areas_store

    await areas_store(hass).async_remove()
