"""Start distance and estimate of a trip (ENE-32, ENE-33; D-57).

Pure computation: no Home Assistant, no SQLite, no I/O. Energies are kWh,
distances km, times µs UTC, temperatures °C.

The energy expected for a trip is a + g · cold + b · distance.
`StartDistances` fits a, g and b per month on earlier intervals with one trip
and turns the part without b · distance into a distance. `rate` gives the
energy per km of distance + start distance from the qualified trips of the runs
around a trip. The caller multiplies both and cuts the result to the range of
the trip (32.1).

Interpretations of `docs/spec-0.3.md` made here:

* ENE-33.3: the variance v takes a0 once and no cold share, as written, also
  for an interval with two starts.
* ENE-33.4: if b is not positive, all three start values apply, not only b0.
* ENE-32.2: of two runs equally far away, the one that began earlier comes
  first.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from heapq import heapify, heappop
from typing import Final
from zoneinfo import ZoneInfo

from .periods import period_bounds

_HOUR: Final = 3_600_000_000  # µs
_DAY: Final = 24 * _HOUR
# ENE-33.3: the scatter of a drop, from the rounding (points) and the use (kWh).
_ROUNDING: Final = 0.4
_SCATTER: Final = 0.05
_EPS: Final = 1e-9  # rounding of the arithmetic, for limits that include a value


@dataclass(frozen=True, slots=True)
class StartParams:
    """Parameters of section 5 with their initial values."""

    soc_full: float = 98.0  # PAR-53, percent; the caller selects the basis by it
    plausible_lo: float = 8.0  # PAR-63, kWh/100 km
    plausible_hi: float = 40.0  # PAR-63
    estimate_distance: float = 100.0  # PAR-74, km
    estimate_window: int = 30 * _DAY  # PAR-75
    start_energy: float = 0.2  # PAR-76, a0 in kWh
    start_energy_spread: float = 0.05  # PAR-76
    rate_prior: float = 0.2  # PAR-77, b0 in kWh/km
    rate_prior_spread: float = 0.05  # PAR-77
    start_distance_max: float = 5.0  # PAR-78, km per start
    start_window: int = 180 * _DAY  # PAR-79
    start_cold: float = 0.02  # PAR-80, g0 in kWh per °C
    start_cold_spread: float = 0.01  # PAR-80
    cold_limit: float = 15.0  # PAR-81, °C
    temperature_max_age: int = 3 * _HOUR  # PAR-82, applied where it is read
    temperature_default: float = 10.0  # PAR-83, °C


@dataclass(frozen=True, slots=True)
class Basis:
    """An interval with one trip on which a, g and b are fitted (ENE-33.2)."""

    end: int  # µs UTC
    distance_km: float
    energy_kwh: float  # the displayed drop
    temperature: float | None  # at the start of the trip, None is unknown
    starts: int = 1  # 2 for an imported journey with stops (33.1)


@dataclass(frozen=True, slots=True)
class QualifiedRun:
    """The qualified trips of one run (ENE-30.2), at least one."""

    starts: tuple[int, ...]  # upper start bounds in µs UTC, ascending
    distance_km: float
    weighted_km: float  # distance + start distance, summed
    energy_kwh: float


def _cold(temperature: float | None, params: StartParams) -> float:
    if temperature is None:
        temperature = params.temperature_default
    return max(0.0, params.cold_limit - temperature)


def _det(u: Sequence[float], v: Sequence[float], w: Sequence[float]) -> float:
    return (
        u[0] * (v[1] * w[2] - v[2] * w[1])
        - u[1] * (v[0] * w[2] - v[2] * w[0])
        + u[2] * (v[0] * w[1] - v[1] * w[0])
    )


def fit(
    basis: Iterable[Basis], point_kwh: float, params: StartParams = StartParams()
) -> tuple[float, float, float]:
    """a, g and b of ENE-33.3, the start values if b is not positive (33.4)."""
    start = (params.start_energy, params.start_cold, params.rate_prior)
    spread = (
        params.start_energy_spread,
        params.start_cold_spread,
        params.rate_prior_spread,
    )
    # Normal equations: the start values first, then one term per interval.
    rows = [[spread[i] ** -2 if i == j else 0.0 for j in range(3)] for i in range(3)]
    right = [value / s**2 for value, s in zip(start, spread, strict=True)]
    for one in basis:
        x = (one.starts, one.starts * _cold(one.temperature, params), one.distance_km)
        expected = params.start_energy + params.rate_prior * one.distance_km
        v = (_ROUNDING * point_kwh) ** 2 + _SCATTER * expected
        for i in range(3):
            right[i] += x[i] * one.energy_kwh / v
            for j in range(3):
                rows[i][j] += x[i] * x[j] / v
    # Cramer's rule; the matrix is symmetric, so its rows are its columns.
    det = _det(*rows)
    a, g, b = (
        _det(*(right if j == i else rows[j] for j in range(3))) / det for i in range(3)
    )
    return (a, g, b) if b > 0 else start


class StartDistances:
    """The start distance of the trips of one vehicle (ENE-33)."""

    def __init__(
        self,
        basis: Iterable[Basis],
        point_kwh: float,
        tz: ZoneInfo,
        params: StartParams = StartParams(),
    ) -> None:
        """`point_kwh` is the energy of one point of the SoC."""
        lo, hi = params.plausible_lo / 100, params.plausible_hi / 100
        # ENE-33.2: out if the drop ± 1 point lies entirely outside the band.
        self._basis = sorted(
            (
                one
                for one in basis
                if one.energy_kwh + point_kwh >= lo * one.distance_km - _EPS
                and one.energy_kwh - point_kwh <= hi * one.distance_km + _EPS
            ),
            key=lambda one: one.end,
        )
        self._ends = [one.end for one in self._basis]
        self._point_kwh = point_kwh
        self._tz = tz
        self._params = params
        self._fits: dict[int, tuple[float, float, float]] = {}

    def km(self, start_hi: int, temperature: float | None, starts: int = 1) -> float:
        """Start distance of a trip with the upper start bound `start_hi`."""
        params = self._params
        month = period_bounds("month", start_hi, self._tz)[0]
        if month not in self._fits:
            first = bisect_left(self._ends, month - params.start_window)
            last = bisect_left(self._ends, month)  # ended before the month
            self._fits[month] = fit(self._basis[first:last], self._point_kwh, params)
        a, g, b = self._fits[month]
        km = starts * (a + g * _cold(temperature, params)) / b
        return min(max(km, 0.0), starts * params.start_distance_max)


def rate(
    at: int,
    own_run: int | None,
    runs: Sequence[QualifiedRun],
    params: StartParams = StartParams(),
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
