"""Territorial statuses: the map layers reported by /history/{id}/areas."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from .api import Area
from .const import (
    AREA_TYPE_LIBERATED,
    AREA_TYPE_OCCUPIED_AFTER,
    AREA_TYPE_OCCUPIED_BEFORE,
    AREA_TYPE_OTHER_TERRITORIES,
    AREA_TYPE_UNSPECIFIED,
)


class Metric(StrEnum):
    """The two values reported for every layer."""

    AREA = "area"
    """Square kilometres."""
    PERCENT = "percent"
    """Percent of the territory of Ukraine."""


@dataclass(frozen=True, slots=True)
class TerritoryStatus:
    """A territorial status, made of one or more map layers."""

    key: str
    area_types: frozenset[str]
    # None matches any colour; layers of the "other_territories" type are
    # only told apart by their colour.
    hashes: frozenset[str] | None = None
    # Untranslated name, for layers that are not known in advance.
    name: str | None = None

    def matches(self, area: Area) -> bool:
        """Return whether a layer belongs to this status."""
        return area.type in self.area_types and (
            self.hashes is None or area.hash in self.hashes
        )

    def value(self, areas: Iterable[Area], metric: Metric) -> float:
        """Return the total of a metric over this status' layers (0 if none)."""
        total = sum(
            (getattr(area, metric) for area in areas if self.matches(area)), 0.0
        )
        return round(total, 2 if metric is Metric.AREA else 3)


def _status(
    key: str, *area_types: str, hashes: Iterable[str] | None = None
) -> TerritoryStatus:
    return TerritoryStatus(
        key=key,
        area_types=frozenset(area_types),
        hashes=None if hashes is None else frozenset(hashes),
    )


KNOWN_STATUSES: tuple[TerritoryStatus, ...] = (
    _status("occupied", AREA_TYPE_OCCUPIED_AFTER),
    # Crimea and the parts of Donetsk and Luhansk oblasts occupied in 2014.
    _status("occupied_before_invasion", AREA_TYPE_OCCUPIED_BEFORE),
    _status("occupied_total", AREA_TYPE_OCCUPIED_AFTER, AREA_TYPE_OCCUPIED_BEFORE),
    _status("liberated", AREA_TYPE_LIBERATED),
    # The "grey zone".
    _status("unknown", AREA_TYPE_UNSPECIFIED),
    # Transnistria, Abkhazia, South Ossetia, ...
    _status(
        "occupied_other_countries", AREA_TYPE_OTHER_TERRITORIES, hashes=["#ff5252"]
    ),
    # Kursk and Belgorod oblasts.
    _status("ukrainian_held_russia", AREA_TYPE_OTHER_TERRITORIES, hashes=["#01579b"]),
    _status("unknown_russia", AREA_TYPE_OTHER_TERRITORIES, hashes=["#bdbdbd"]),
)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def unknown_statuses(areas: Iterable[Area]) -> list[TerritoryStatus]:
    """Return a status for every layer none of the known statuses covers.

    DeepStateMap may add layers; they get entities with a generic name. Their
    keys are prefixed so they never clash with the known statuses.
    """
    found: dict[str, TerritoryStatus] = {}
    for area in areas:
        if any(status.matches(area) for status in KNOWN_STATUSES):
            continue
        if area.type == AREA_TYPE_OTHER_TERRITORIES:
            key = "layer_" + _slug(f"{area.type}_{area.hash}")
            status = TerritoryStatus(
                key=key,
                area_types=frozenset({area.type}),
                hashes=frozenset({area.hash}),
                name=f"Other territories {area.hash}",
            )
        else:
            key = "layer_" + _slug(area.type)
            status = TerritoryStatus(
                key=key,
                area_types=frozenset({area.type}),
                name=area.type.replace("_", " ").capitalize(),
            )
        found.setdefault(key, status)
    return list(found.values())
