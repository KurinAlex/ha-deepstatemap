"""Minimal async client for the DeepStateMap API."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiohttp

from .const import API_BASE_URL

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=60)

_TAG_RE = re.compile(r"<[^>]+>")


class DeepStateMapError(Exception):
    """Base error for the DeepStateMap API."""


class DeepStateMapConnectionError(DeepStateMapError):
    """Error communicating with the API."""


class DeepStateMapResponseError(DeepStateMapError):
    """The API returned an unexpected response."""


class DeepStateMapNotFoundError(DeepStateMapResponseError):
    """The requested record does not exist (or has no area data)."""


def _plain_text(value: Any) -> str | None:
    """Return the text of an HTML snippet (update descriptions contain links)."""
    if not isinstance(value, str):
        return None
    text = html.unescape(_TAG_RE.sub("", value)).strip()
    return text or None


@dataclass(frozen=True, slots=True)
class HistoryRecord:
    """One published version of the map, as listed by /history/public."""

    id: int
    created_at: datetime
    description: str | None
    description_en: str | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> HistoryRecord:
        """Build an instance from one item of /history/public."""
        try:
            return cls(
                id=int(data["id"]),
                created_at=datetime.fromisoformat(data["createdAt"]),
                description=_plain_text(data.get("description")),
                description_en=_plain_text(data.get("descriptionEn")),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise DeepStateMapResponseError(
                f"Unexpected history record: {err}"
            ) from err


@dataclass(frozen=True, slots=True)
class Area:
    """The total area of one map layer, as returned by /history/{id}/areas."""

    type: str
    hash: str
    area: float
    """Square kilometres."""
    percent: float
    """Percent of the territory of Ukraine (also for layers outside Ukraine)."""

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Area:
        """Build an instance from one item of /history/{id}/areas."""
        try:
            return cls(
                type=str(data["type"]),
                hash=str(data["hash"]).lower(),
                area=float(data["area"]),
                percent=float(data["percent"]),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise DeepStateMapResponseError(f"Unexpected area: {err}") from err

    def as_dict(self) -> dict[str, Any]:
        """Return the API representation (used for the local cache)."""
        return {
            "type": self.type,
            "hash": self.hash,
            "area": self.area,
            "percent": self.percent,
        }


class DeepStateMapApiClient:
    """Client for the DeepStateMap API."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialize the client with a shared aiohttp session."""
        self._session = session
        self._history_etag: str | None = None
        self._history: list[HistoryRecord] | None = None

    async def _get(
        self, path: str, headers: dict[str, str] | None = None
    ) -> tuple[Any, str | None]:
        """Request a JSON document; return it (None on 304) and its ETag."""
        url = f"{API_BASE_URL}{path}"
        try:
            async with self._session.get(
                url,
                timeout=REQUEST_TIMEOUT,
                headers={"Accept": "application/json", **(headers or {})},
            ) as response:
                if response.status == 304:
                    return None, response.headers.get("ETag")
                if response.status == 404:
                    raise DeepStateMapNotFoundError(f"Not found: {url}")
                response.raise_for_status()
                return await response.json(), response.headers.get("ETag")
        except TimeoutError as err:
            raise DeepStateMapConnectionError(
                f"Timeout while requesting {url}"
            ) from err
        except aiohttp.ContentTypeError as err:
            raise DeepStateMapResponseError(f"Non-JSON response from {url}") from err
        except aiohttp.ClientError as err:
            raise DeepStateMapConnectionError(f"Error requesting {url}: {err}") from err

    async def async_get_history(self) -> list[HistoryRecord]:
        """Fetch every published version of the map, oldest first.

        The list is large (~1.4 MB), so it is requested with the ETag of the
        previous response and served from memory when it has not changed.
        """
        headers = {}
        if self._history is not None and self._history_etag:
            headers["If-None-Match"] = self._history_etag
        payload, etag = await self._get("/history/public", headers)
        if payload is None:
            if self._history is None:
                raise DeepStateMapResponseError("Unexpected 304 response")
            return self._history

        if not isinstance(payload, list):
            raise DeepStateMapResponseError("Unexpected payload: no record list")
        records = sorted(
            (
                HistoryRecord.from_api(item)
                for item in payload
                if isinstance(item, dict) and item.get("status", True)
            ),
            key=lambda record: (record.created_at, record.id),
        )
        self._history, self._history_etag = records, etag
        return records

    async def async_get_areas(self, record_id: int) -> list[Area]:
        """Fetch the area of every map layer of one version of the map."""
        payload, _ = await self._get(f"/history/{record_id}/areas")
        if not isinstance(payload, list):
            raise DeepStateMapResponseError("Unexpected payload: no area list")
        return [Area.from_api(item) for item in payload]
