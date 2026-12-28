"""Learned consumption of a vehicle (ENE-33, 35, 36, 39; D-57, D-61 to D-66).

Pure computation: no Home Assistant, no SQLite, no I/O. Energies are kWh,
distances km, times µs UTC, temperatures °C.

The energy usual for a trip is starts · (a + g · cold) + b · distance, with the
same a, g and b for every trip. `Consumption` finds them per month from the
sections between two charges, looks for a lasting change, and turns the part
without b · distance into the start distance of a trip. Once tyre markers
exist, b is that of summer tyres and winter tyres need b + d (ENE-39).

Interpretations of `docs/spec-0.3-model.md` made here:

* ENE-35.3: the scatter s comes from the first fit without a limit at 0. If a
  set to 0 makes g negative, both are 0.
* ENE-35.4: the uncertainties are those before a coefficient was set to 0.
* ENE-35.5: whether the sections since a change have enough intervals is
  decided before intervals without a temperature are left out.

and of `docs/spec-0.4.md`:

* ENE-39.5, 39.8: the trips of the basis are those of the intervals that take
  part in the fit. A basis without any trip counts as one with summer tyres.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Final, NamedTuple
from zoneinfo import ZoneInfo

from .energy_model import (
    Coefficient,
    ConsumptionChange,
    ConsumptionModel,
    UsualConsumption,
)
from .periods import period_bounds

_DAY: Final = 24 * 3_600_000_000  # µs
_STEP: Final = 5  # °C between two points of the usual consumption (LOG-17.5)
_EPS: Final = 1e-9  # rounding of the arithmetic, for limits that include a value


@dataclass(frozen=True, slots=True)
class ConsumptionParams:
    """Parameters of `spec-0.3.md` and `spec-0.3-model*.md`, section 5."""

    start_energy: float = 0.15  # PAR-76, a in kWh
    start_energy_spread: float = 0.10  # PAR-76
    rate_prior: float = 0.2  # PAR-77, b in kWh/km
    rate_prior_spread: float = 0.05  # PAR-77
    start_distance_max: float = 5.0  # PAR-78, km per start
    start_cold: float = 0.02  # PAR-80, g in kWh per °C
    start_cold_spread: float = 0.02  # PAR-80
    cold_limit: float = 15.0  # PAR-81, °C
    temperature_default: float = 10.0  # PAR-83, °C
    model_min_intervals: int = 20  # PAR-85
    change_slack: float = 0.5  # PAR-86
    change_limit: float = 10.0  # PAR-87
    model_window: int = 365 * _DAY  # PAR-88
    base_uncertainty_max: float = 0.05  # PAR-89, share of b
    reading_error: float = 0.4  # PAR-93, points of a drop
    trip_scatter: float = 0.15  # PAR-94, share of b · distance
    cold_sections: int = 5  # PAR-95
    curve_distances: tuple[float, ...] = (5.0, 10.0, 30.0)  # PAR-96, km
    tyre_prior_spread: float = 0.02  # PAR-104, of d in kWh/km


class Drive(NamedTuple):
    """What the model needs of a trip."""

    distance_km: float
    temperature: float | None  # at its start, None is unknown
    starts: int = 1  # 2 for an imported journey with stops (33.1)
    winter: bool = False  # on winter tyres (ENE-39.2)


class Interval(NamedTuple):
    """The trips between two neighbouring readings (ENE-35.2)."""

    drop_kwh: float  # without the standby consumption
    drives: tuple[Drive, ...]


@dataclass(frozen=True)
class Section:
    """Neighbouring intervals that a charge or a cut has closed (ENE-35.2)."""

    start: int  # of its first trip
    end: int  # when it was closed
    intervals: tuple[Interval, ...]

    @cached_property
    def drives(self) -> list[Drive]:
        """All trips."""
        return [d for i in self.intervals for d in i.drives]

    @cached_property
    def temperature(self) -> float | None:
        """The mean by distance (ENE-36.3), None if one is unknown."""
        if any(d.temperature is None for d in self.drives):
            return None
        km = sum(d.distance_km for d in self.drives)
        return sum(d.temperature * d.distance_km for d in self.drives) / km  # type: ignore[operator]


type _Matrix = list[list[float]]  # sums of products of a, g, b, d and the drop
_DROP: Final = 4  # its place behind the coefficients


class _Part(NamedTuple):
    """What a section adds to the fit."""

    products: _Matrix
    intervals: int
    km: tuple[float, float]  # on summer and on winter tyres


class _Fit(NamedTuple):
    """The model of a month with what only this module needs."""

    model: ConsumptionModel  # its `base` is that of summer tyres
    winter: Coefficient  # the one of winter tyres (ENE-39.4, 39.5)
    values: tuple[float, float, float, float]  # a, g, b, d
    scatter: float  # s of ENE-35.3
    change: int  # number of the change since which the basis counts, 0 is none
    cold: list[float]  # temperatures of the sections of the basis, ascending
    basis: list[int]  # numbers of its sections
    warm: bool  # whether enough intervals have a temperature (ENE-35.5)
    mostly_winter: bool  # the tyres with the larger distance (ENE-39.8)

    def per_km(self, winter: bool) -> Coefficient:
        """The energy per km on these tyres."""
        return self.winter if winter else self.model.base


@dataclass(frozen=True, slots=True)
class _Found:
    """A change by ENE-36.2."""

    more: bool
    begin: int
    detected: int


def winter_tyres(tyres: Sequence[tuple[int, bool]], at: int) -> bool:
    """Whether the vehicle has winter tyres at `at` (ENE-39.2).

    `tyres` are the markers in time order, true for winter tyres.
    """
    if not tyres:
        return False
    i = bisect_right(tyres, at, key=lambda t: t[0])
    return tyres[i - 1][1] if i else not tyres[0][1]


def _inverse(matrix: _Matrix) -> _Matrix:
    """The inverse of a small positive definite matrix (Gauss-Jordan)."""
    n = len(matrix)
    rows = [[*row, *(float(i == j) for j in range(n))] for i, row in enumerate(matrix)]
    for i in range(n):
        pivot = rows[i][i]
        rows[i] = [x / pivot for x in rows[i]]
        for k in range(n):
            if k != i:
                factor = rows[k][i]
                rows[k] = [
                    x - factor * y for x, y in zip(rows[k], rows[i], strict=True)
                ]
    return [row[n:] for row in rows]


class Consumption:
    """The learned consumption of one vehicle."""

    def __init__(
        self,
        sections: Iterable[Section],
        point_kwh: float,
        tz: ZoneInfo,
        params: ConsumptionParams = ConsumptionParams(),
        tyres: Sequence[tuple[int, bool]] = (),
    ) -> None:
        """`point_kwh` is the energy of one point of the SoC.

        `tyres` are the markers as in `winter_tyres`; the trips know their own.
        """
        self._params = params
        self._tz = tz
        self._tyres = tyres
        self._reading = (params.reading_error * point_kwh) ** 2
        self._sections = sorted(sections, key=lambda s: s.end)
        self._ends = [s.end for s in self._sections]
        self._parts = [self._part(s.intervals) for s in self._sections]
        self._known = [self._with_temperature(s) for s in self._sections]
        self._months: list[tuple[int, int]] = []  # those used, ascending
        self._fits: dict[int, _Fit] = {}
        self._changes: list[_Found] = []
        self.examined = False  # ENE-36: of the last closed section
        self._examine()

    # -- fit (ENE-35.3) -----------------------------------------------------
    def _cold(self, temperature: float | None) -> float:
        p = self._params
        return max(
            0.0,
            p.cold_limit
            - (p.temperature_default if temperature is None else temperature),
        )

    def _variance(self, drives: Iterable[Drive]) -> float:
        share = self._params.trip_scatter * self._params.rate_prior
        return self._reading + sum((share * d.distance_km) ** 2 for d in drives)

    def _part(self, intervals: Sequence[Interval]) -> _Part:
        """The products of the values freed from the shared rounding.

        A reading ends one interval and begins the next one. With L D L' = V,
        which has only one diagonal beside the main one, each row loses its
        share of the row before.
        """
        size = _DROP + 1
        products = [[0.0] * size for _ in range(size)]
        before, divisor = [0.0] * size, 1.0
        km = [0.0, 0.0]
        for k, one in enumerate(intervals):
            row = [
                float(sum(d.starts for d in one.drives)),
                sum(d.starts * self._cold(d.temperature) for d in one.drives),
                sum(d.distance_km for d in one.drives),
                sum(d.distance_km for d in one.drives if d.winter),
                one.drop_kwh,
            ]
            for d in one.drives:
                km[d.winter] += d.distance_km
            shared = -self._reading / 2 if k else 0.0
            factor = shared / divisor
            row = [x - factor * y for x, y in zip(row, before, strict=True)]
            divisor = self._variance(one.drives) - factor * shared
            for i in range(size):
                for j in range(size):
                    products[i][j] += row[i] * row[j] / divisor
            before = row
        return _Part(products, len(intervals), (km[0], km[1]))

    def _with_temperature(self, section: Section) -> list[_Part]:
        """The section without its intervals of unknown temperature (35.5)."""
        pieces: list[list[Interval]] = [[]]
        for one in section.intervals:
            if any(d.temperature is None for d in one.drives):
                pieces.append([])
            else:
                pieces[-1].append(one)
        return [self._part(piece) for piece in pieces if piece]

    def _solve(
        self, sums: _Matrix, variance: float, free: Sequence[int]
    ) -> tuple[list[float], list[float]]:
        """a, g, b and d; the uncertainties of a, g, b and b + d.

        Those not in `free` are 0; then d is 0 ± PAR-104.
        """
        p = self._params
        prior = (
            (p.start_energy, p.start_energy_spread),
            (p.start_cold, p.start_cold_spread),
            (p.rate_prior, p.rate_prior_spread),
            (0.0, p.tyre_prior_spread),
        )
        matrix = [
            [sums[i][j] / variance + (prior[i][1] ** -2 if i == j else 0.0)
             for j in free]
            for i in free
        ]  # fmt: skip
        right = [
            sums[i][_DROP] / variance + prior[i][0] / prior[i][1] ** 2 for i in free
        ]
        inverse = _inverse(matrix)
        values = [0.0] * 4
        errors = [0.0] * 4
        for i, row in zip(free, inverse, strict=True):
            values[i] = sum(x * y for x, y in zip(row, right, strict=True))
        for k, i in enumerate(free):
            errors[i] = math.sqrt(inverse[k][k])
        errors[3] = math.hypot(errors[2], p.tyre_prior_spread)
        if 3 in free:
            errors[3] = math.sqrt(sum(sum(row[-2:]) for row in inverse[-2:]))
        return values, errors

    def _fit(
        self, parts: Sequence[_Part], tyres: bool = False
    ) -> tuple[list[float], list[float], float]:
        """What `_solve` returns, and the scatter s (ENE-35.3).

        d takes part only with `tyres`, for trips on both kinds (ENE-39.4).
        """
        p = self._params
        per_km = (2, 3) if tyres else (2,)
        every = (0, 1, *per_km)
        size = range(_DROP + 1)
        sums = [[sum(q.products[i][j] for q in parts) for j in size] for i in size]
        n = sum(q.intervals for q in parts)
        values, _ = self._solve(sums, 1.0, every)
        scatter = 1.0
        if n > len(every):
            c = [*values, -1.0]
            rest = sum(c[i] * c[j] * sums[i][j] for i in size for j in size)
            scatter = max(1.0, math.sqrt(max(rest, 0.0) / (n - len(every))))
        values, errors = self._solve(sums, scatter**2, every)
        if values[1] < 0:
            values, _ = self._solve(sums, scatter**2, (0, *per_km))
        if values[0] < 0:
            free = (1, *per_km) if values[1] > 0 else per_km
            values, _ = self._solve(sums, scatter**2, free)
            if values[1] < 0:
                values, _ = self._solve(sums, scatter**2, per_km)
        if min(values[2], values[2] + values[3]) <= 0:
            if tyres:
                return self._fit(parts)
            # ENE-35.7: the start values
            values = [p.start_energy, p.start_cold, p.rate_prior, 0.0]
            errors = [p.start_energy_spread, p.start_cold_spread, p.rate_prior_spread]
            errors.append(math.hypot(p.rate_prior_spread, p.tyre_prior_spread))
        return values, errors, scatter

    # -- the model of a month (ENE-35.5, 35.6) ------------------------------
    def _month(self, at: int) -> int:
        """The start of the month of `at`.

        Sensors and read API ask from different threads: a list is never
        changed, only replaced, so that each reads a sorted one.
        """
        months = self._months
        i = bisect_right(months, at, key=lambda m: m[0])
        month = months[i - 1] if i else None
        if month is None or at >= month[1]:
            month = period_bounds("month", at, self._tz)
            self._months = sorted({*months, month})
        return month[0]

    def _basis(self, month: int) -> tuple[list[int], int]:
        """The sections of the model, and the change since which they count."""
        p = self._params
        first = bisect_left(self._ends, month - p.model_window)
        inside = range(first, bisect_left(self._ends, month))
        for number in range(len(self._changes), 0, -1):
            change = self._changes[number - 1]
            if change.detected >= month:
                continue
            since = [i for i in inside if self._sections[i].start >= change.begin]
            if sum(self._parts[i].intervals for i in since) >= p.model_min_intervals:
                return since, number
        return list(inside), 0

    def _of(self, month: int) -> _Fit:
        """The model of the month that begins at `month`."""
        if month in self._fits:
            return self._fits[month]
        p = self._params
        basis, change = self._basis(month)
        parts = [q for i in basis for q in self._known[i]]
        warm = sum(q.intervals for q in parts) >= p.model_min_intervals
        if not warm:
            parts = [self._parts[i] for i in basis]
        km = [sum(q.km[k] for q in parts) for k in (0, 1)]
        values, errors, scatter = self._fit(parts, all(km))
        n = sum(q.intervals for q in parts)
        enough = n >= p.model_min_intervals

        def start(value: float, error: float, spread: float) -> Coefficient:
            limit = spread / math.sqrt(2) + _EPS
            return Coefficient(value, error, enough and error <= limit)

        def per_km(value: float, error: float) -> Coefficient:
            limit = p.base_uncertainty_max * value + _EPS
            return Coefficient(value, error, enough and error <= limit)

        a, g, b, d = values
        summer, winter = errors[2:]
        if km[1] and not km[0]:  # ENE-39.5: b is that of winter tyres
            summer, winter = winter, summer
        cold = start(g, errors[1], p.start_cold_spread)
        fit = _Fit(
            ConsumptionModel(
                month,
                n,
                per_km(b, summer),
                start(a, errors[0], p.start_energy_spread),
                cold if warm else Coefficient(g, errors[1], False),
            ),
            per_km(b + d, winter),
            (a, g, b, d),
            scatter,
            change,
            sorted(
                t for i in basis if (t := self._sections[i].temperature) is not None
            ),
            basis,
            warm,
            km[1] > km[0],
        )
        self._fits[month] = fit
        return fit

    # -- change (ENE-36) ----------------------------------------------------
    def _examinable(self, section: Section, fit: _Fit) -> bool:
        """ENE-36.3 and 36.4."""
        p, t = self._params, section.temperature
        if fit.change != len(self._changes) or t is None:
            return False
        if fit.model.intervals < p.model_min_intervals:
            return False
        return (
            t >= p.cold_limit or bisect_right(fit.cold, t + 1 + _EPS) >= p.cold_sections
        )

    def _examine(self) -> None:
        """Look for changes in the order of the sections."""
        p = self._params
        sums = [0.0, 0.0]  # more, less
        begins = [0, 0]
        for section in self._sections:
            fit = self._of(self._month(section.end))
            self.examined = self._examinable(section, fit)
            if not self.examined:
                continue
            drop = sum(i.drop_kwh for i in section.intervals)
            usual = sum(self._energy(fit, d) for d in section.drives)
            z = (drop - usual) / math.sqrt(self._variance(section.drives))
            z /= fit.scatter
            for k, one in enumerate((z, -z)):
                if sums[k] == 0:
                    begins[k] = section.start
                sums[k] = max(0.0, sums[k] + one - p.change_slack)
                if sums[k] > p.change_limit:
                    self._changes.append(_Found(k == 0, begins[k], section.end))
                    sums = [0.0, 0.0]
                    break

    def changes(self, now: int) -> tuple[ConsumptionChange, ...]:
        """All changes, oldest first; the size as known at `now` (36.5, 39.8)."""
        result = []
        for number, one in enumerate(self._changes, 1):
            size = error = None
            before = self._of(self._month(one.begin))
            if before.model.intervals >= self._params.model_min_intervals:
                for month in self._months_between(one.detected, now):
                    fit = self._of(month)
                    if fit.change != number:
                        continue
                    new = fit.per_km(fit.mostly_winter)
                    old = before.per_km(fit.mostly_winter)
                    ratio = new.value / old.value
                    size = ratio - 1
                    error = ratio * math.hypot(
                        new.uncertainty / new.value,
                        old.uncertainty / old.value,
                    )
                    break
            result.append(
                ConsumptionChange(one.more, one.begin, one.detected, size, error)
            )
        return tuple(result)

    # -- results ------------------------------------------------------------
    def _months_between(self, first: int, last: int) -> list[int]:
        """The starts of the months from that of `first` to that of `last`."""
        months = [self._month(first)]
        while (end := period_bounds("month", months[-1], self._tz)[1]) <= last:
            months.append(end)
        return months

    def _energy(self, fit: _Fit, drive: Drive) -> float:
        a, g, b, d = fit.values
        start = drive.starts * (a + g * self._cold(drive.temperature))
        return start + (b + d if drive.winter else b) * drive.distance_km

    def _shown(self, month: int, at: int) -> ConsumptionModel:
        """The model of a month for the tyres at `at` (ENE-39.7)."""
        fit = self._of(month)
        return replace(fit.model, base=fit.per_km(winter_tyres(self._tyres, at)))

    def model(self, at: int) -> ConsumptionModel:
        """The model of the month of `at`, for the tyres at that time."""
        return self._shown(self._month(at), at)

    def temperature_missing(self, at: int) -> bool:
        """Whether only the temperatures keep the cold unknown (LOG-17.3)."""
        fit = self._of(self._month(at))
        return fit.model.intervals >= self._params.model_min_intervals and not fit.warm

    def usual(self, at: int) -> tuple[UsualConsumption, ...]:
        """The usual consumption at the temperatures driven (LOG-17.4 to 17.6)."""
        p = self._params
        fit = self._of(self._month(at))
        winter = winter_tyres(self._tyres, at)
        m = self.model(at)
        if not (m.base.learned and m.start.learned and m.cold.learned):
            return ()
        driven: list[float] = []
        for i in fit.basis:
            for one in self._sections[i].intervals:
                known = [d.temperature for d in one.drives if d.temperature is not None]
                if len(known) == len(one.drives):
                    driven += known
        first = math.ceil(min(driven) / _STEP)
        last = math.floor(max(driven) / _STEP)
        if last <= first or first * _STEP >= p.cold_limit:
            return ()
        temperatures = [float(n * _STEP) for n in range(first, last + 1)]
        return tuple(
            UsualConsumption(
                km,
                tuple(
                    (t, 100 * self._energy(fit, Drive(km, t, 1, winter)) / km)
                    for t in temperatures
                ),
            )
            for km in p.curve_distances
        )

    def history(self, now: int) -> tuple[ConsumptionModel, ...]:
        """One model per month since the first section, oldest first.

        Each is that of the tyres at the end of the month, or now (ENE-39.7).
        """
        if not self._sections or self._ends[0] > now:
            return ()
        months = self._months_between(self._ends[0], now)
        return tuple(
            self._shown(month, end - 1)
            for month, end in zip(months, [*months[1:], now + 1], strict=True)
        )

    def expected(self, at: int, drive: Drive) -> float | None:
        """The energy usual for a trip that starts at `at` (ENE-37.1, 39.6)."""
        fit = self._of(self._month(at))
        return self._energy(fit, drive) if fit.per_km(drive.winter).learned else None

    def start_km(self, at: int, drive: Drive) -> float:
        """The start distance of a trip that starts at `at` (ENE-33.1)."""
        a, g, b, _ = self._of(self._month(at)).values
        km = drive.starts * (a + g * self._cold(drive.temperature)) / b
        return min(max(km, 0.0), drive.starts * self._params.start_distance_max)

    def tyre_share(self, at: int, drive: Drive) -> float:
        """Its energy per km, as a share of the one behind `start_km` (39.6)."""
        _, _, b, d = self._of(self._month(at)).values
        return (b + d) / b if drive.winter else 1.0
