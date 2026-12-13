"""Config flow for the DeepStateMap integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    DeepStateMapApiClient,
    DeepStateMapConnectionError,
    DeepStateMapError,
)
from .const import DOMAIN, LOGGER

DEFAULT_TITLE = "DeepStateMap"


class DeepStateMapConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for DeepStateMap."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step: confirm and verify the API is reachable."""
        errors: dict[str, str] = {}

        if user_input is not None:
            client = DeepStateMapApiClient(async_get_clientsession(self.hass))
            try:
                await client.async_get_history()
            except DeepStateMapConnectionError:
                errors["base"] = "cannot_connect"
            except DeepStateMapError:
                errors["base"] = "invalid_response"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(title=DEFAULT_TITLE, data={})

        return self.async_show_form(step_id="user", errors=errors)
