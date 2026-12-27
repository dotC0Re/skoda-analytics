"""Estimate of a trip without a value of its own (ENE-32).

Pure computation: no Home Assistant, no SQLite, no I/O. `rate` gives the energy
per km of distance + start distance from the qualified trips of the runs around
a trip. The caller multiplies both and cuts the result to the range of the trip
(32.1). The start distance comes from `consumption.py`.

Interpretation of `docs/spec-0.3.md` made here:

* ENE-32.2: of two runs equally far away, the one that began earlier comes
  first.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from heapq import heapify, heappop
from typing import Final

_DAY: Final = 24 * 3_600_000_000  # µs
_EPS: Final = 1e-9  # rounding of the arithmetic, for limits that include a value


@dataclass(frozen=True, slots=True)
class EstimateParams:
    """Parameters of section 5 with their initial values."""

    estimate_distance: float = 100.0  # PAR-74, km
    estimate_window: int = 30 * _DAY  # PAR-75


@dataclass(frozen=True, slots=True)
class QualifiedRun:
    """The qualified trips of one run (ENE-30.2), at least one."""

    starts: tuple[int, ...]  # upper start bounds in µs UTC, ascending
    distance_km: float
    weighted_km: float  # distance + start distance, summed
    energy_kwh: float


def rate(
    at: int,
    own_run: int | None,
    runs: Sequence[QualifiedRun],
    params: EstimateParams = EstimateParams(),
) -> float | None:
    """c of ENE-32.2 in kWh per weighted km for a trip at `at`, or None.

    `own_run` is the index in `runs` of the run of the trip, which is left out.
    The runs may come in any order.
    """
    window = params.estimate_window
    near: list[tuple[int, int, int]] = []  # gap, begin, index
    for index, run in enumerate(runs):
        starts = run.starts
        if index == own_run or starts[0] - at > window or at - starts[-1] > window:
            continue
        i = bisect_left(starts, at)
        gap = min(abs(start - at) for start in starts[max(i - 1, 0) : i + 1])
        if gap <= window:  # a long run can surround the window without a trip in it
            near.append((gap, starts[0], index))
    heapify(near)  # only as many runs are ordered as are needed
    distance = weighted = energy = 0.0
    while near:
        run = runs[heappop(near)[2]]
        distance += run.distance_km
        weighted += run.weighted_km
        energy += run.energy_kwh
        if distance >= params.estimate_distance - _EPS:
            return energy / weighted
    return None
