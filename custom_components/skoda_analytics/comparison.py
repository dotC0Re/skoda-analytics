"""Figures of a period and their comparison with earlier years (STA-07 to 11, 13).

Pure functions of the rows of one published run, its energy and the logbook.
No Home Assistant, no database: `statistics.py` reads the rows and turns the
results into plain values.

Every figure has a value or a reason why it has none, and a range where one
exists. A figure is compared only if both sides can be compared; the first
reason of STA-09.2 that applies is named.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from itertools import accumulate
from typing import TYPE_CHECKING, Final, NamedTuple

from .drag import PARAMS as DRAG
from .energy_model import Doubts, Part, PeriodEnergy, Quantity
from .segments import CANDIDATE_TRIP, COMBINED_SEGMENT, MYSKODA, UNALLOCATED
from .spans import FUTURE, RUNNING, Span, compared_end
from .units import km_per

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from .energy_model import VehicleEnergy

BOUNDARY_SHARE: Final = 0.05  # PAR-108
RATIO_COVERAGE: Final = 0.80  # PAR-109
SUM_COVERAGE: Final = 0.95  # PAR-110
MEAN_YEARS: Final = 5  # PAR-111
YEARS_BACK: Final = 10  # PAR-112
LENGTH_LIMITS: Final = (10.0, 50.0)  # PAR-113, km
EPS: Final = 1e-9

DISTANCES: Final = ("distance", "unexplained_distance", "trips", "combined")
ENERGIES: Final = (
    "used", "total_consumption", "driving", "driving_consumption",
    "converted_consumption", "standby",
    "estimated", "charged", "wallbox",
)  # fmt: skip
FIGURES: Final = (*DISTANCES, *ENERGIES)
COMPARED: Final = tuple(  # STA-09.4
    f for f in FIGURES if f not in ("unexplained_distance", "estimated")
)
FILTERED: Final = (  # STA-11.2, 13.3
    "distance", "trips", "driving", "driving_consumption", "converted_consumption",
)  # fmt: skip
_RATIOS: Final = ("total_consumption", "driving_consumption", "converted_consumption")
_COVERAGE: Final = dict.fromkeys(_RATIOS, RATIO_COVERAGE) | dict.fromkeys(
    ("used", "driving", "standby"), SUM_COVERAGE
)

OPEN: Final = "open"  # the filter for rows that are `open` or `mixed`
LENGTHS: Final = ("short", "middle", "long")  # below, between and from the limits
COMBINED: Final = "combined"


# ------------------------------------------------------------------- input


class Trip(NamedTuple):
    """A published segment (F-28)."""

    segment_id: int
    cls: str
    source: str
    distance: float  # in the unit of the newest one
    lo: int | None  # its start interval
    begin: int
    end_lo: int | None


class Entry(NamedTuple):
    """A row of the logbook, named by its segment (STA-06.5)."""

    segment_id: int
    distance: float
    driver: str | None  # OPEN for `open` and `mixed`; None for unexplained distance
    whole: bool  # it is the whole segment, so the energy is its own (STA-11.4)


class Charge(NamedTuple):
    charge_id: int
    site: str
    begin: int


@dataclass(frozen=True, slots=True)
class Selection:
    """One filter (STA-11.1): a driver or OPEN, or one of LENGTHS."""

    kind: str = ""  # "driver", "length"
    value: str = ""


@dataclass
class Source:
    """Everything that the figures of one vehicle are made of."""

    unit: str | None = None
    trips: list[Trip] = field(default_factory=list)  # in the order of `begin`
    entries: list[Entry] = field(default_factory=list)
    charges: list[Charge] = field(default_factory=list)  # in the order of `begin`
    other_unit: list[int] = field(default_factory=list)  # begins of such segments
    evidence: list[int] = field(default_factory=list)  # times of odometer values
    first: int | None = None  # the first and the newest odometer value
    newest: int | None = None
    energy: VehicleEnergy | None = None
    energy_state: str = "ready"  # why there is no energy

    def __post_init__(self) -> None:
        lows, before = [], None
        for t in self.trips:  # STA-07.6: unknown means since the one before
            lows.append(before if t.lo is None else t.lo)
            before = t.end_lo
        self._lows: list[float] = [float("-inf") if x is None else x for x in lows]
        self._begins = [t.begin for t in self.trips]
        # The earliest possible start of this and all later trips.
        self._later = list(accumulate(reversed(self._lows), min))[::-1]
        self._charge_begins = [c.begin for c in self.charges]
        self._entries: dict[int, list[Entry]] = {}
        for e in self.entries:
            self._entries.setdefault(e.segment_id, []).append(e)

    def within(self, start: int, end: int) -> range:
        """The indexes of the trips of a period."""
        return range(bisect_left(self._begins, start), bisect_left(self._begins, end))

    def early(self, i: int, start: int) -> bool:
        """Whether a trip may have started before `start`."""
        return self._lows[i] < start

    def late(self, end: int) -> list[int]:
        """Later trips that may have started before the end of a period."""
        found = []
        i = bisect_left(self._begins, end)
        while i < len(self.trips) and self._later[i] < end:
            if self._lows[i] < end:
                found.append(i)
            i += 1
        return found

    def of(self, trip: Trip) -> list[Entry]:
        """The rows of the logbook of a segment."""
        return self._entries.get(trip.segment_id, [])

    def charged(self, start: int, end: int) -> list[Charge]:
        return self.charges[
            bisect_left(self._charge_begins, start) : bisect_left(
                self._charge_begins, end
            )
        ]

    def seen(self, start: int, end: int) -> bool:
        """Whether an odometer value or a segment lies in a period (ANA-07)."""
        i = bisect_left(self.evidence, start)
        return bool(self.within(start, end)) or (
            i < len(self.evidence) and self.evidence[i] < end
        )


# ----------------------------------------------------------------- figures


@dataclass(frozen=True, slots=True)
class Figure:
    """One figure of a period (STA-07.1)."""

    value: float | None = None
    lo: float | None = None
    hi: float | None = None
    reason: str | None = None  # why there is no value (STA-07.4)
    share: float | None = None  # of the distance or time with such energy (07.5)
    without: int | None = None  # charges without it
    assumed: bool = False  # only if nothing was charged in between (F-41)
    energy: Quantity = Quantity()  # of a consumption, and its distance
    km: float = 0.0


@dataclass(slots=True)
class Period:
    """The figures of [start, end), computed when they are asked for."""

    source: Source
    start: int
    end: int
    select: Selection = Selection()
    _figures: dict[str, Figure] = field(default_factory=dict)
    _cache: dict[str, object] = field(default_factory=dict)

    def __getitem__(self, name: str) -> Figure:
        if name not in self._figures:
            self._figures[name] = self._figure(name)
        return self._figures[name]

    # -- the trips ----------------------------------------------------------
    def _mine(self, i: int, select: Selection) -> tuple[float, int, bool]:
        """Distance and number of what is chosen of a segment, and if all of it."""
        trip = self.source.trips[i]
        if not select.kind:
            return trip.distance, int(trip.cls == CANDIDATE_TRIP), True
        if select.kind == "driver":
            rows = [e for e in self.source.of(trip) if e.driver == select.value]
            return sum(e.distance for e in rows), len(rows), any(e.whole for e in rows)
        if trip.cls == CANDIDATE_TRIP:
            chosen = select.value == length(trip.distance, self.source.unit)
        else:
            chosen = trip.cls == COMBINED_SEGMENT and select.value == COMBINED
        return (trip.distance, 1, True) if chosen else (0.0, 0, False)

    def _counted(self, select: Selection) -> tuple[float, int, set[int]]:
        """Distance, number and the segments whose energy counts."""
        distance, number, whole = 0.0, 0, set()
        for i in self.source.within(self.start, self.end):
            km, n, all_of_it = self._mine(i, select)
            distance += km
            number += n
            if n and all_of_it:
                whole.add(self.source.trips[i].segment_id)
        return distance, number, whole

    def total(self) -> float:
        """The distance without a filter."""
        found = self._cache.get("total")
        if found is None:
            found = self._cache["total"] = sum(
                self.source.trips[i].distance
                for i in self.source.within(self.start, self.end)
            )
        return found  # type: ignore[return-value]

    @property
    def seen(self) -> bool:
        return self.source.seen(self.start, self.end)

    def _distance(self) -> Figure:
        """STA-07.6: with the trips whose start interval crosses a boundary."""
        if not self.seen:
            return Figure(reason="no_evidence")
        source = self.source
        inside = source.within(self.start, self.end)
        value = sum(self._mine(i, self.select)[0] for i in inside)
        early = sum(
            self._mine(i, self.select)[0] for i in inside if source.early(i, self.start)
        )
        late = sum(self._mine(i, self.select)[0] for i in source.late(self.end))
        return Figure(value, value - early, value + late)

    def rest(self, select: Selection) -> float:
        """The distance that this kind of filter cannot assign (STA-11.3)."""
        rest = 0.0
        for i in self.source.within(self.start, self.end):
            trip = self.source.trips[i]
            if select.kind == "length":
                rest += trip.distance if trip.cls != CANDIDATE_TRIP else 0.0
                continue
            unknown = (None,) if select.value == OPEN else (None, OPEN)
            rest += sum(e.distance for e in self.source.of(trip) if e.driver in unknown)
        return rest

    def imported(self) -> float | None:
        """The share of the distance from the app export (STA-07.5)."""
        km = sum(
            self.source.trips[i].distance
            for i in self.source.within(self.start, self.end)
            if self.source.trips[i].source == MYSKODA
        )
        return km / self.total() if self.total() else None

    # -- energy -------------------------------------------------------------
    def _once[T](self, name: str, compute: Callable[[], T]) -> T:
        if name not in self._cache:
            self._cache[name] = compute()
        return self._cache[name]  # type: ignore[return-value]

    @property
    def sums(self) -> PeriodEnergy:
        energy = self.source.energy
        assert energy is not None
        return self._once(
            "sums", lambda: energy.period(self.start, self.end, self.seen)
        )

    @property
    def used(self) -> Part:
        energy = self.source.energy
        assert energy is not None
        return self._once("used", lambda: energy.used(self.start, self.end))

    @property
    def doubts(self) -> Doubts:
        energy = self.source.energy
        if energy is None:
            return Doubts()
        return self._once("doubts", lambda: energy.doubts(self.start, self.end))

    @property
    def mixed(self) -> bool:
        """Whether it has a segment in another unit than the newest one."""
        i = bisect_left(self.source.other_unit, self.start)
        return i < len(self.source.other_unit) and self.source.other_unit[i] < self.end

    def assumed(self) -> float | None:
        """The share for which no charging in between is assumed (F-41)."""
        km = self.total() * km_per(self.source.unit)
        if not km or self.mixed or self.source.energy is None:
            return None
        return self.doubts.assumed_km / km

    def unsure(self, name: str) -> bool:
        """Whether something that no range contains may be missing (STA-10.8)."""
        if name == "converted_consumption":
            return True  # its range does not hold always (STA-13.2)
        if name in ("charged", "wallbox"):
            return self.doubts.possible or self.doubts.assumed
        if name in ("used", "total_consumption"):
            parked = self.sums.standby_coverage
            return self.doubts.possible or (
                parked is not None and parked < SUM_COVERAGE - EPS
            )
        return False

    def _figure(self, name: str) -> Figure:
        if self.select.kind and name not in FILTERED:
            return Figure(reason="filtered")
        if name == "distance":
            return self._distance()
        if name in DISTANCES:
            return self._number(name)
        if self.source.energy is None:
            return Figure(reason=self.source.energy_state)
        found = self._energy(name)
        if found.value is None and found.reason is None:
            reason = "no_energy" if self.seen else "no_evidence"
            found = replace(found, reason=reason)
        return found

    def _number(self, name: str) -> Figure:
        if not self.seen:
            return Figure(reason="no_evidence")
        if name == "trips":
            return Figure(self._counted(self.select)[1])
        trips = [self.source.trips[i] for i in self.source.within(self.start, self.end)]
        if name == "combined":
            return Figure(sum(t.cls == COMBINED_SEGMENT for t in trips))
        return Figure(sum(t.distance for t in trips if t.cls == UNALLOCATED))

    def _energy(self, name: str) -> Figure:
        if name in ("used", "total_consumption"):
            return _of_part(self.used, name in _RATIOS)
        if name in ("driving", "driving_consumption"):
            return _of_part(self._driving(), name in _RATIOS)
        if name == "converted_consumption":
            return _of_part(self.converted(self.select), True)
        sums = self.sums
        if name == "estimated":
            return Figure(sums.estimated)
        if name == "standby":
            q = sums.standby
            hidden = q.value is None and q.lo is not None
            return Figure(
                q.value, q.lo, q.hi,
                "below_resolution" if hidden else None,
                sums.standby_coverage,
                assumed="assumed_uncharged" in sums.standby_flags,
            )  # fmt: skip
        charges = self.source.charged(self.start, self.end)
        if name == "charged":
            q = sums.charging
            missed = q.value is None and not charges and self.doubts.possible
            return Figure(
                q.value, q.lo, q.hi,
                "charging_possible" if missed else None,
                without=sums.charges_without_energy,
                assumed="assumed_uncharged" in sums.charging_flags,
            )  # fmt: skip
        return self._wallbox([c for c in charges if c.site == "wallbox"])

    def _wallbox(self, charges: list[Charge]) -> Figure:
        """The value is the lower bound: what the wallbox has counted (07.1)."""
        lo, hi = self.sums.wallbox or (None, None)
        if lo is None and not charges:
            return Figure(reason="no_charge")
        energy = self.source.energy
        assert energy is not None
        without = 0
        for c in charges:
            found = energy.charges.get(c.charge_id)
            without += found is None or found.wallbox is None
        return Figure(lo, lo, hi, without=without)

    def _driving(self) -> Part:
        """ENE-30 for the period, or of the chosen trips alone (STA-11.5)."""
        if not self.select.kind:
            sums = self.sums
            km = self.total() * km_per(self.source.unit)
            return Part(
                sums.driving, sums.consumption,
                (sums.coverage or 0.0) * km, km, sums.reason, sums.flags,
            )  # fmt: skip
        return self.chosen(self.select)[2]

    def chosen(self, select: Selection) -> tuple[float, int, Part]:
        """Distance, number and driving energy of a driver or a length."""
        distance, number, whole = self._counted(select)
        km = distance * km_per(self.source.unit)
        if self.source.energy is None:
            return distance, number, Part(known=km, reason=self.source.energy_state)
        part = self.source.energy.selected(self.start, self.end, whole, self.seen)
        if not whole and number:  # only parts of trips (STA-11.4)
            part = Part()
        return distance, number, replace(part, known=km)

    def converted(self, select: Selection) -> Part:
        """The long trips of a selection at the base speed (ENE-44, STA-13)."""
        per_km = km_per(self.source.unit)
        known, whole = 0.0, set()
        for i in self.source.within(self.start, self.end):
            trip = self.source.trips[i]
            if (
                trip.cls != CANDIDATE_TRIP
                or trip.distance * per_km < DRAG.base_min_distance - EPS
            ):
                continue
            distance, _, all_of_it = self._mine(i, select)
            known += distance * per_km
            if all_of_it:
                whole.add(trip.segment_id)
        if self.source.energy is None:
            return Part(known=known, reason=self.source.energy_state)
        part = self.source.energy.converted(self.start, self.end, whole)
        if part.consumption.value is not None:
            reason = None
        elif known:
            reason = "not_convertible"
        elif self.seen:
            reason = "no_long_trip"
        else:
            reason = "no_evidence"
        return replace(part, known=known, reason=reason)


def _of_part(part: Part, ratio: bool) -> Figure:
    q = part.consumption if ratio else part.energy
    reason = part.reason
    if ratio and q.value is None and part.energy.value is not None:
        reason = "too_short"
    return Figure(
        q.value, q.lo, q.hi,
        reason if q.value is None else None,
        part.km / part.known if part.known else None,
        assumed="assumed_uncharged" in part.flags,
        energy=part.energy,
        km=part.km,
    )  # fmt: skip


def length(distance: float, unit: str | None) -> str:
    """The class of a trip by its distance (STA-11.1)."""
    km = distance * km_per(unit)
    return LENGTHS[sum(km >= limit - EPS for limit in LENGTH_LIMITS)]


@dataclass(frozen=True, slots=True)
class Group:
    """A driver, a length or the rest of a period (STA-11.6)."""

    value: str
    distance: float
    trips: int
    driving: Figure
    consumption: Figure
    converted: Figure  # STA-13.4


def groups(period: Period, kind: str) -> tuple[list[Group], float]:
    """The groups of a period, and the distance that belongs to none."""
    if kind == "length":
        values: Iterable[str] = (*LENGTHS, COMBINED)
    else:
        source = period.source
        rows = (
            e.driver
            for i in source.within(period.start, period.end)
            for e in source.of(source.trips[i])
            if e.driver is not None
        )
        values = sorted({*rows, OPEN})
    found = []
    for value in values:
        distance, number, part = period.chosen(Selection(kind, value))
        figures = [_of_part(part, ratio) for ratio in (False, True)]
        driving, use = (
            replace(f, reason="no_energy") if f.value is None and not f.reason else f
            for f in figures
        )
        converted = _of_part(period.converted(Selection(kind, value)), True)
        found.append(Group(value, distance, number, driving, use, converted))
    source = period.source
    rest = sum(
        source.trips[i].distance
        for i in source.within(period.start, period.end)
        if source.trips[i].cls == UNALLOCATED
    )
    if kind == "driver":  # without what a trip by hand has explained (LOG-26.3)
        rest = period.rest(Selection("driver", OPEN))
    return found, rest


# ------------------------------------------------------------- comparability


def obstacle(period: Period, name: str) -> str | None:
    """The first reason why a figure cannot be compared (STA-09.2)."""
    source, figure = period.source, period[name]
    if source.first is None or source.first > period.start:
        return "before_records"
    if source.newest is None or source.newest < period.end - 1:
        return "after_records"  # only an earlier period: STA-09.1 cuts the other
    if period.mixed:
        return "other_unit"
    distance = period["distance"]
    if distance.value is not None:
        assert distance.lo is not None and distance.hi is not None
        off = max(distance.value - distance.lo, distance.hi - distance.value)
        if off > BOUNDARY_SHARE * distance.value + EPS:
            return "boundary"
    if period.select.kind:
        rest = period.rest(period.select)
        if rest > BOUNDARY_SHARE * period.total() + EPS:
            return "unassigned"
    if figure.value is None or not period.seen:  # STA-09.1
        return "no_value"
    least = _COVERAGE.get(name)
    if least and figure.share is not None and figure.share < least - EPS:
        return "coverage"
    if name in ("charged", "wallbox") and (figure.without or figure.hi is None):
        return "coverage"
    return None


def other_source(a: Period, b: Period, name: str) -> bool:
    """Whether the app and the own recording would be compared (STA-09.3)."""
    if name not in ("trips", "combined") and a.select.kind != "length":
        return False
    shares = [x for x in (a.imported(), b.imported()) if x is not None]
    return len(shares) == 2 and not (
        all(x <= BOUNDARY_SHARE + EPS for x in shares)
        or all(x >= 1 - BOUNDARY_SHARE - EPS for x in shares)
    )


# --------------------------------------------------------------- comparison


@dataclass(frozen=True, slots=True)
class Plan:
    """The periods that belong together (STA-09.1, STA-10.1, 10.2)."""

    span: Span
    state: str
    own: tuple[int, int]
    current: tuple[int, int] | None  # the part that is compared
    earlier: tuple[tuple[int, tuple[int, int] | None], ...]  # by year, latest first

    def windows(self) -> list[tuple[int, int]]:
        found = [self.own, self.current, *(w for _, w in self.earlier)]
        return [w for w in found if w is not None]


def plan(span: Span, newest: int | None, now: int, tz: ZoneInfo) -> Plan:
    """Which part of a period is compared with which part of earlier years."""
    own = span.bounds(tz)
    state = span.state(now, tz)
    until = None if state == FUTURE else compared_end(own, newest)
    earlier = []
    for years in range(1, YEARS_BACK + 1) if span.kind != "all" else ():
        other = span.earlier(years)
        window = None
        if other is not None:
            start, end = other.bounds(tz)
            if until is not None and until < own[1]:
                end = span.cut(years, until - 1, tz)
            window = (start, end) if start < end else None
        earlier.append((span.year - years, window))
    return Plan(
        span, state, own, None if until is None else (own[0], until), tuple(earlier)
    )


@dataclass(frozen=True, slots=True)
class Year:
    """A figure of the counterpart in an earlier year."""

    year: int
    figure: Figure
    reason: str | None  # why it is not compared


@dataclass(frozen=True, slots=True)
class Mean:
    figure: Figure
    years: tuple[int, ...]  # those it is made of, latest first


@dataclass(frozen=True, slots=True)
class Difference:
    """STA-10.7, 10.8."""

    value: float
    relative: float | None
    lo: float | None
    hi: float | None
    certain: bool


@dataclass(frozen=True, slots=True)
class Comparison:
    """One figure of a period and of the same part of earlier years."""

    current: Figure
    reason: str | None  # why the current side cannot be compared
    years: tuple[Year, ...]
    mean: Mean | None
    to_previous: Difference | None
    to_mean: Difference | None

    @property
    def previous(self) -> Year | None:
        """Only the year immediately before (STA-10.3)."""
        return self.years[0] if self.years else None


class Compared:
    """The comparison of one plan, for any figures."""

    def __init__(self, source: Source, of: Plan, select: Selection) -> None:
        self.plan = of
        self.select = select

        def period(window: tuple[int, int] | None) -> Period | None:
            return window and Period(source, *window, select)

        # STA-06.6: nothing for the future and for a period just begun.
        none = of.state == FUTURE or (of.state == RUNNING and of.current is None)
        self.own = None if none else Period(source, *of.own, select)
        same = of.current == of.own
        self.current = self.own if same else period(of.current)
        self.earlier = [(year, period(w)) for year, w in of.earlier]

    def __getitem__(self, name: str) -> Comparison:
        mine = self.current
        current = mine[name] if mine else Figure(reason="no_value")
        reason = obstacle(mine, name) if mine else "no_value"
        years, usable = [], []
        for year, period in self.earlier:
            if period is None:
                years.append(Year(year, Figure(), "no_counterpart"))
                continue
            why = obstacle(period, name)
            other = mine or (usable[0][1] if usable else None)
            if why is None and other and other_source(other, period, name):
                why = "other_source"
            years.append(Year(year, period[name], why))
            if why is None and len(usable) < MEAN_YEARS:
                usable.append((year, period))
        mean = _mean(name, usable)

        def difference(other: Figure, periods: Sequence[Period]) -> Difference | None:
            if mine is None or reason is not None:
                return None
            unsure = current.assumed or other.assumed
            unsure |= any(p.unsure(name) for p in (mine, *periods))
            return _difference(current, other, unsure)

        before = years[0] if years and years[0].reason is None else None
        first = self.earlier[0][1] if self.earlier else None
        return Comparison(
            current,
            reason,
            tuple(years),
            mean,
            difference(before.figure, [first]) if before and first else None,
            difference(mean.figure, [p for _, p in usable]) if mean else None,
        )


def _mean(name: str, usable: Sequence[tuple[int, Period]]) -> Mean | None:
    """STA-10.4 to 10.6."""
    if not usable:
        return None
    figures = [p[name] for _, p in usable]
    if name in _RATIOS:
        km = sum(f.km for f in figures)
        sums = _sums([f.energy for f in figures])
        values = [None if x is None else 100 * x / km for x in sums]
    else:
        values = [
            None if x is None else x / len(figures)
            for x in _sums([Quantity(f.value, f.lo, f.hi) for f in figures])
        ]
    assumed = any(f.assumed for f in figures)
    return Mean(Figure(*values, assumed=assumed), tuple(year for year, _ in usable))


def _sums(quantities: Sequence[Quantity]) -> list[float | None]:
    columns = zip(*((q.value, q.lo, q.hi) for q in quantities), strict=True)
    return [None if None in c else sum(c) for c in columns]  # type: ignore[arg-type]


def _difference(current: Figure, earlier: Figure, unsure: bool) -> Difference:
    assert current.value is not None and earlier.value is not None
    value = current.value - earlier.value
    lo = hi = None
    if None not in (current.lo, current.hi, earlier.lo, earlier.hi):
        lo = current.lo - earlier.hi  # type: ignore[operator]
        hi = current.hi - earlier.lo  # type: ignore[operator]
    return Difference(
        value,
        value / earlier.value if earlier.value > 0 else None,
        lo,
        hi,
        lo is not None and hi is not None and (lo > EPS or hi < -EPS) and not unsure,
    )
