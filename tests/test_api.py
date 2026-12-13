"""Tests for the API client."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.deepstatemap.api import (
    Area,
    DeepStateMapApiClient,
    DeepStateMapConnectionError,
    DeepStateMapNotFoundError,
    DeepStateMapResponseError,
)
from custom_components.deepstatemap.const import API_BASE_URL

from .conftest import AREAS, HISTORY

HISTORY_URL = f"{API_BASE_URL}/history/public"
AREAS_URL = f"{API_BASE_URL}/history/4/areas"


def _client(hass: HomeAssistant) -> DeepStateMapApiClient:
    return DeepStateMapApiClient(async_get_clientsession(hass))


async def test_get_history(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test parsing the history, oldest first, without unpublished records."""
    unpublished = {**HISTORY[0], "id": 5, "status": False}
    aioclient_mock.get(HISTORY_URL, json=[HISTORY[3], unpublished, *HISTORY[:3]])
    records = await _client(hass).async_get_history()
    assert [record.id for record in records] == [1, 2, 3, 4]
    latest = records[-1]
    assert latest.created_at == datetime(2026, 12, 12, 21, 37, 32, tzinfo=UTC)
    # HTML links are reduced to their text.
    assert latest.description == "Ворог просунувся у Kostiantynivka."
    assert latest.description_en == "The enemy has advanced in Kostiantynivka."


async def test_history_etag(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the history is requested with its ETag and reused on 304."""
    client = _client(hass)
    aioclient_mock.get(HISTORY_URL, json=HISTORY, headers={"ETag": 'W/"abc"'})
    first = await client.async_get_history()
    assert aioclient_mock.mock_calls[0][3].get("If-None-Match") is None

    aioclient_mock.clear_requests()
    aioclient_mock.get(HISTORY_URL, status=304, headers={"ETag": 'W/"abc"'})
    assert await client.async_get_history() == first
    assert aioclient_mock.mock_calls[0][3]["If-None-Match"] == 'W/"abc"'


async def test_get_areas(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test parsing the areas of a version of the map."""
    aioclient_mock.get(AREAS_URL, json=AREAS[4])
    areas = await _client(hass).async_get_areas(4)
    assert len(areas) == 7
    assert areas[3] == Area(
        type="liberated", hash="#0f9d58", area=41479.21964646002, percent=6.871
    )


async def test_areas_not_found(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a missing record is reported as such."""
    aioclient_mock.get(AREAS_URL, status=404, json={"message": "No such record"})
    with pytest.raises(DeepStateMapNotFoundError):
        await _client(hass).async_get_areas(4)


@pytest.mark.parametrize(
    "kwargs", [{"status": 500}, {"exc": TimeoutError}], ids=["http", "timeout"]
)
async def test_connection_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, kwargs: dict[str, Any]
) -> None:
    """Test HTTP errors and timeouts are mapped to connection errors."""
    aioclient_mock.get(HISTORY_URL, **kwargs)
    with pytest.raises(DeepStateMapConnectionError):
        await _client(hass).async_get_history()


@pytest.mark.parametrize(
    ("url", "payload"),
    [
        (HISTORY_URL, {"message": "oops"}),
        (HISTORY_URL, [{"id": 1}]),
        (HISTORY_URL, [{**HISTORY[0], "createdAt": "yesterday"}]),
        (AREAS_URL, {"message": "oops"}),
        (AREAS_URL, [{"type": "liberated", "hash": "#0f9d58", "area": "x"}]),
    ],
)
async def test_unexpected_payload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, url: str, payload: Any
) -> None:
    """Test unexpected payloads are reported as response errors."""
    aioclient_mock.get(url, json=payload)
    client = _client(hass)
    with pytest.raises(DeepStateMapResponseError):
        if url == HISTORY_URL:
            await client.async_get_history()
        else:
            await client.async_get_areas(4)
