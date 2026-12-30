"""Consumption of long trips converted to one speed (ENE-42 to ENE-44; D-102 to D-105).

Pure computation: no Home Assistant, no SQLite, no I/O. Energies are kWh,
distances km, times µs UTC, speeds km/h, consumptions kWh/100 km.

Only the difference in drag is added. The speed that counts for it is not the
average of the trip: drag grows with the square of the speed.

Interpretation of `docs/spec-0.6.md` made here:

* ENE-43.4 is ENE-44.2 for a single trip, so both are the same computation.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from math import hypot, sqrt
from typing import Final, NamedTuple

from .units import HOUR, MINUTE

_EPS: Final = 1e-9  # rounding of the arithmetic, for limits that include a value


@dataclass(frozen=True, slots=True)
class DragParams:
    """Parameters of `spec-0.6.md`, section 5."""

    base_speed: float = 110.0  # PAR-117, km/h
    drag_rate: float = 10.0  # PAR-118, kWh/100 km for each (100 km/h)²
    drag_rate_spread: float = 3.0  # PAR-118
    base_min_speed: float = 70.0  # PAR-119, km/h
    base_min_distance: float = 50.0  # PAR-120, km
    step_max: int = 25 * MINUTE // 2  # PAR-121
    part_min: int = 19 * MINUTE // 2  # PAR-122
    read_share: float = 0.5  # PAR-123
    speed_error: tuple[tuple[float, float], tuple[float, float]] = (
        (4.0, 500.0),
        (5.0, 600.0),
    )  # PAR-124: down and up, km/h and km/h · km
    base_range_max: float = 5.0  # PAR-125, kWh/100 km


PARAMS: Final = DragParams()


class Speed(NamedTuple):
    """The speed of a trip that counts for drag, and its limits (ENE-42)."""

    value: float
    lo: float
    hi: float


class Converted(NamedTuple):
    """A consumption at the base speed and how far it can be off (ENE-43.4)."""

    value: float
    down: float
    up: float


def _parts(
    readings: Iterable[Sequence[float]], p: DragParams
) -> list[tuple[float, float]]:
    """Duration and distance of the parts of ENE-42.2 and 42.3."""
    found: list[tuple[float, float]] = []
    series: list[tuple[float, float]] = []  # the parts since the last gap
    time = way = 0.0  # what is joined so far

    def close() -> None:
        nonlocal series, time, way
        if series and time:
            t, d = series[-1]
            series[-1] = t + time, d + way
        found.extend(series)
        series, time, way = [], 0.0, 0.0

    for (a, x), (b, y) in pairwise(readings):
        if b - a > p.step_max:
            close()
            continue
        time, way = time + b - a, way + y - x
        if time >= p.part_min:
            series.append((time, way))
            time = way = 0.0
    close()
    return found


def speed_of(
    readings: Iterable[Sequence[float]],
    km: float,
    km_per: float,
    p: DragParams = PARAMS,
) -> Speed | None:
    """The speed for drag of a trip of `km` from its mileage readings.

    `km_per` is the length of a unit of the readings.
    """
    parts = [(t / HOUR, d * km_per) for t, d in _parts(readings, p)]
    read = sum(d for _, d in parts)
    if not read or read < p.read_share * km - _EPS:
        return None
    v = sqrt(sum(d * (d / t) ** 2 for t, d in parts) / read)
    down, up = (fixed + per_km / km for fixed, per_km in p.speed_error)
    return Speed(v, max(0.0, v - down), v + up)


def convert(
    energy: tuple[float, float, float],
    trips: Sequence[tuple[float, Speed]],
    p: DragParams = PARAMS,
) -> Converted | None:
    """The consumption of trips (km, speed) at the base speed (ENE-43, ENE-44).

    `energy` is the value and the range of their sum. None if nothing above 0
    is left: then the energy cannot be that of these speeds.
    """
    km = sum(d for d, _ in trips)

    def mean(squares: Iterable[float]) -> float:
        """The mean by distance in (100 km/h)²."""
        return sum(d * x for (d, _), x in zip(trips, squares, strict=True)) / km / 1e4

    use, use_lo, use_hi = (100 * x / km for x in energy)
    missing = mean(p.base_speed**2 - v.value**2 for _, v in trips)
    faster = mean(v.hi**2 - v.value**2 for _, v in trips)
    slower = mean(v.value**2 - v.lo**2 for _, v in trips)
    value = use + p.drag_rate * missing
    if value <= 0:
        return None
    rate = p.drag_rate_spread * missing
    return Converted(
        value,
        hypot(use - use_lo, p.drag_rate * faster, rate),
        hypot(use_hi - use, p.drag_rate * slower, rate),
    )
