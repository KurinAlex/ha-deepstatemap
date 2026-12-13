"""Constants for the DeepStateMap integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Final

DOMAIN: Final = "deepstatemap"
LOGGER = logging.getLogger(__package__)

API_BASE_URL: Final = "https://deepstatemap.live/api"
WEBSITE_URL: Final = "https://deepstatemap.live"
ATTRIBUTION: Final = "Data provided by DeepStateMap (deepstatemap.live)"

# The map is updated a few times a day at irregular times. The record list
# is requested with its ETag, so a poll without a new update is a cheap 304.
UPDATE_INTERVAL: Final = timedelta(minutes=15)

# Values of the "type" field of /history/{id}/areas.
AREA_TYPE_OCCUPIED_AFTER: Final = "occupied_after_24_02_2022"
AREA_TYPE_OCCUPIED_BEFORE: Final = "occupied_to_24_02_2022"
AREA_TYPE_LIBERATED: Final = "liberated"
AREA_TYPE_UNSPECIFIED: Final = "unspecified"
# Shared by several layers outside Ukraine, told apart by their colour.
AREA_TYPE_OTHER_TERRITORIES: Final = "other_territories"
