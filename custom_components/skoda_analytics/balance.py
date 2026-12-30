"""Energy balance over the published rows (ENE-23 to ENE-44, ANA-08; D-52 to D-54).

`compute` is a pure function of the rows of one published run, the capacities,
the time zone and what a person has entered. The way of the data:
`balance_rows.py` reads the rows, `balance_chain.py` makes the chain of them,
`balance_solve.py` solves it, and this module answers from the solution, which
nothing changes any more: the values of each trip and charge, the sums of a
period and what is learned, as described in `energy_model.py`.

Interpretations of the specification stand where they are applied; here:

* ENE-38.1: the gain is that of the displayed SoC between the own anchors.
* ENE-40.7: a receipt that takes part has narrowed the value, like a wallbox.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Container, Iterable, Mapping, Sequence
from itertools import accumulate
from typing import TYPE_CHECKING, Final

from . import drag
from .balance_chain import Node, Park, Run, clipped, share, standing
from .balance_rows import (
    BalanceParams,
    Rows,
    SessionEnergy,
    add_ranges,
    hours_between,
    hub_energy,
    linked,
    on_cable,
    session_energy,
)
from .balance_solve import Solved, consumption_of, drive_of, soc_range, solve_vehicle
from .energy import EPS, INF, RECEIPT, TRIP, UNEXPLAINED, WALLBOX, Band
from .energy_model import (
    FLAGS,
    REASONS,
    AtBaseSpeed,
    ChargeEnergy,
    ChargingEfficiency,
    Doubts,
    EnergyEntries,
    EnergyResult,
    Learned,
    Part,
    PeriodEnergy,
    Quantity,
    Range,
    TripEnergy,
    VehicleEntries,
)
from .estimate import QualifiedRun, rate
from .segments import CANDIDATE_TRIP, MYSKODA
from .segments import OPEN as RUNNING
from .units import km_per

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo


DEFAULT_PARAMS: Final = BalanceParams()
NO_ENTRIES: Final = EnergyEntries()
_NOTHING: Final = VehicleEntries()
_SUM_FLAGS: Final = ("provisional", "assumed_uncharged", "start_unsettled")


# ---------------------------------------------------------------- vehicle


class Vehicle:
    """The balance of one vehicle (`energy_model.VehicleEnergy`)."""

    def __init__(
        self,
        solved: Solved,
        sessions: Mapping[int, SessionEnergy],
        p: BalanceParams,
        entries: VehicleEntries = _NOTHING,
        cable: Mapping[int, int] = {},
    ) -> None:
        self.solved = solved
        self._cable = cable
        self._p = p
        self._entries = entries
        self._sessions = sessions
        self.capacity = solved.capacity
        self._point = solved.capacity / 100
        self.conflicts = solved.conflicts
        self._estimates = self._estimate()
        self._trip_times = _Times((n.start_hi, n.start_hi) for n in solved.trips)
        self._park_times = _Times((p.start, p.end) for p in solved.parks)
        self._charge_times = _Times((n.start_hi, n.start_hi) for n in solved.charges)
        self._speeds = {
            n.row.segment_id: v
            for n in solved.trips
            if (v := self._convertible(n)) is not None
        }
        self.trips = {n.row.segment_id: self._trip(n) for n in solved.trips}
        self.charges = {n.row.charge_id: self._charge(n) for n in solved.charges} | {
            c.row.charge_id: self._public_charge(c, counts)
            for c, counts in solved.public
        }
        self.source_conflicts = solved.source_conflicts
        qualified = [n for n in solved.trips if n.kind == TRIP and n.value is not None]
        km = sum(n.km for n in qualified)
        assumed = sum(n.km for n in qualified if "assumed_uncharged" in n.flags)
        self.assumed_share = assumed / km if km else None

    # -- estimates (ENE-32) -------------------------------------------------
    def _estimate(self) -> dict[int, float]:
        """An estimate in kWh for every trip that the runs allow one for."""
        runs: list[QualifiedRun] = []
        number: dict[int | None, int] = {}
        for i, run in enumerate(self.solved.runs):
            trips = [n for n in run.nodes if n is not None and n.kind == TRIP]
            if not trips:
                continue
            number[i] = len(runs)
            runs.append(
                QualifiedRun(
                    tuple(sorted(n.start_hi for n in trips)),
                    sum(n.km for n in trips),
                    sum(n.weight for n in trips),
                    sum(n.value for n in trips) * self._point,
                )
            )
        result = {}
        for n in self.solved.trips:
            if n.kind != TRIP:
                continue
            c = rate(n.start_hi, number.get(n.run), runs)
            if c is None:
                continue
            value = c * n.weight
            lo, hi = (self._kwh(x) for x in n.range)
            value = value if lo is None else max(value, lo)
            result[n.row.segment_id] = value if hi is None else min(value, hi)
        return result

    # -- results ------------------------------------------------------------
    def _kwh(self, points: float | None) -> float | None:
        return None if points is None else points * self._point

    def _trip(self, n: Node) -> TripEnergy:
        shown = n.value is not None and n.reason is None
        estimate = None if shown else self._estimates.get(n.row.segment_id)
        method = None
        if shown:
            movers = sum(m is not None for m in self.solved.runs[n.run].nodes)
            method = "window" if movers == 1 else "allocated"
        elif estimate is not None:
            method = "estimate"
        return TripEnergy(
            self._kwh(n.value) if shown else None,
            self._kwh(n.range[0]),
            self._kwh(n.range[1]),
            estimate,
            consumption_of(n, self._point, self._p),
            method,
            n.reason,
            _flags(n.flags),
            self.solved.model.expected(n.start_hi, drive_of(n))
            if n.row.cls == CANDIDATE_TRIP
            else None,
            self._at_base_speed(n),
        )

    # -- at one speed (ENE-42 to ENE-44) --------------------------------------
    def _convertible(self, n: Node) -> drag.Speed | None:
        """The speed of a trip that can be converted (ENE-43.1)."""
        row, p = n.row, drag.PARAMS
        if (
            row.cls != CANDIDATE_TRIP
            or row.source == MYSKODA
            or row.state == RUNNING
            or n.km < p.base_min_distance - EPS
            or consumption_of(n, self._point, self._p) is None
            or None in n.range
        ):
            return None
        v = drag.speed_of(row.energy.get("readings") or (), n.km, km_per(row.unit))
        return None if v is None or v.value < p.base_min_speed - EPS else v

    def _at_base_speed(self, n: Node) -> AtBaseSpeed | None:
        """ENE-43.2 to 43.5."""
        speed = self._speeds.get(n.row.segment_id)
        if speed is None:
            return None
        energy = tuple(x * self._point for x in (n.value, *n.range))  # type: ignore[operator]
        found = drag.convert(energy, [(n.km, speed)])  # type: ignore[arg-type]
        if found is None or max(found.down, found.up) > (
            drag.PARAMS.base_range_max + EPS
        ):
            return None
        value, down, up = found
        return AtBaseSpeed(value, max(0.0, value - down), value + up, speed.value)

    def converted(self, start: float, end: float, segments: Container[int]) -> Part:
        """Chosen trips at the base speed (ENE-44.1, 44.2)."""
        trips = [
            n
            for n in self._moved(start, end)
            if n.row.segment_id in segments and n.row.segment_id in self._speeds
        ]
        if not trips:
            return Part()
        value = self._point * sum(n.value for n in trips)  # type: ignore[misc]
        ways = [(n.km, self._speeds[n.row.segment_id]) for n in trips]
        found = drag.convert((value, *self._outer(trips)), ways)  # type: ignore[arg-type]
        if found is None:
            return Part()
        km = sum(n.km for n in trips)
        use = found.value, max(0.0, found.value - found.down), found.value + found.up
        flags = {f for n in trips for f in n.flags if f in _SUM_FLAGS}
        return Part(
            Quantity(*(x * km / 100 for x in use)),
            Quantity(*use),
            km,
            flags=_flags(flags),
        )

    def _charge(self, n: Node) -> ChargeEnergy:
        session = self._sessions.get(n.row.session_id or 0)
        wallbox = None if session is None else session.energy
        by_soc = n.row.kind == "hidden" or None not in (n.begin, n.end)
        return ChargeEnergy(
            self._kwh(n.value),
            self._kwh(n.range[0]),
            self._kwh(n.range[1]),
            _source(n, by_soc),
            wallbox,
            self._efficiency(n, wallbox),
            n.reason or (n.no_value if n.value is None else None),
            _flags(n.flags),
            self._receipt(n),
            add_ranges(
                self._sessions[s].energy or (None, None)
                for s, charge in self._cable.items()
                if charge == n.row.charge_id
            ),
        )

    def _receipt(self, n: Node, counts: bool = True) -> str | None:
        """What has become of the receipt of a charge (ENE-40.4, 40.6)."""
        if n.row.charge_id not in self._entries.receipts:
            return None
        if not counts:
            return "not_counted"
        return "used" if RECEIPT in n.used else "conflict"

    def _efficiency(self, n: Node, wallbox: Range | None) -> Range | None:
        """ENE-28.7, from the SoC range alone, but never above 1."""
        lo, hi = soc_range(n)
        gain = n.row.soc_gain
        if wallbox is None or None in (lo, hi, gain) or gain < self._p.eta_min_gain:
            return None
        w_lo, w_hi = wallbox
        low = self._point * lo / w_hi if w_hi else None
        if low is not None and low > 1:
            return None  # a contradiction, which `source_conflict` names
        return low, min(self._point * hi / w_lo, 1.0) if w_lo else None

    def _public_charge(self, n: Node, counts: bool) -> ChargeEnergy:
        """ENE-25.5: a stop inside an app trip has the reported gain, or a receipt."""
        lo, hi = n.range
        return ChargeEnergy(
            None,
            self._kwh(lo),
            self._kwh(hi),
            _source(n, n.row.soc_gain is not None),
            reason="no_anchor",
            flags=_flags(n.flags),
            receipt=self._receipt(n, counts),
        )

    # -- learned (ENE-35 to ENE-38) -----------------------------------------
    def learned(self, now: int) -> Learned:
        """Consumption model, changes and charging efficiency at `now`."""
        model = self.solved.model
        return Learned(
            model.model(now),
            model.history(now),
            model.changes(now),
            model.examined,
            self._charging_efficiency(now),
            model.usual(now),
            model.temperature_missing(now),
        )

    def _charging_efficiency(self, now: int) -> ChargingEfficiency:
        """ENE-38, from the SoC alone and from the wallbox alone."""
        p = self._p
        out = {"meter_conflict", "start_unsettled", "charge_bridged"}
        count = 0
        gain = gain_lo = gain_hi = wall_lo = wall_hi = 0.0
        for n in self.solved.charges:
            session = self._sessions.get(n.row.session_id or 0)
            lo, hi = (session and session.energy) or (None, None)
            if (
                n.begin is None
                or n.end is None
                or lo is None
                or hi is None
                or n.end.at < now - p.efficiency_window
                or n.no_value == "end_open"
                or out & n.flags
            ):
                continue
            shown = n.end.anchor.shown - n.begin.anchor.shown
            if shown < p.efficiency_min_gain - EPS:
                continue
            soc_lo, soc_hi = soc_range(n)
            count += 1
            gain += shown
            gain_lo += soc_lo  # type: ignore[operator]
            gain_hi += soc_hi  # type: ignore[operator]
            wall_lo += lo
            wall_hi += hi
        middle = (wall_lo + wall_hi) / 2
        if count < p.efficiency_min_charges or not middle:
            return ChargingEfficiency(count)
        # Never above 1: then the capacity is wrong, not the wallbox (38.4).
        low = min(gain_lo * self._point / wall_hi, 1.0)
        high = min(gain_hi * self._point / wall_lo, 1.0) if wall_lo else None
        eta_lo, eta_hi = p.eta_ac
        return ChargingEfficiency(
            count,
            Quantity(min(gain * self._point / middle, 1.0), low, high),
            100 * middle / gain,
            low > eta_hi + EPS or (high is not None and high < eta_lo - EPS),
        )

    # -- sums (ENE-30) ------------------------------------------------------
    def total(self) -> PeriodEnergy:
        """The sums of all time."""
        return self.period(-INF, INF, True)

    def period(self, start: float, end: float, has_evidence: bool) -> PeriodEnergy:
        """The sums of [start, end) in µs UTC."""
        mine = self._moved(start, end)
        trips = [n for n in mine if n.kind == TRIP]
        qualified = [n for n in trips if n.value is not None]
        km = sum(n.km for n in qualified)
        known = sum(n.km for n in mine)
        value = lo = hi = reason = None
        estimated = [
            self._estimates.get(n.row.segment_id) for n in trips if n.value is None
        ]
        if qualified:
            lo, hi = self._outer(qualified)
            if self._falls(n.run for n in qualified):
                value = self._point * sum(n.value for n in qualified)
            else:
                reason = "below_resolution"
                estimated = [self._estimates.get(n.row.segment_id) for n in trips]
        elif not mine and has_evidence:
            value = lo = hi = 0.0
        elif trips:
            reason = _first_reason(trips)
        use = Quantity()
        if value is not None and km >= self._p.period_min_distance - EPS:
            use = Quantity(*(None if x is None else 100 * x / km
                             for x in (value, lo, hi)))  # fmt: skip
        rest = [n for n in mine if n.kind == UNEXPLAINED]
        values = [n.value for n in rest if n.value is not None]
        unexplained = self._point * sum(values) if values else None
        if not rest and (mine or has_evidence):
            unexplained = 0.0
        found = [e for e in estimated if e is not None]
        charging, wallbox, left_out, charge_flags = self._charging(
            start, end, has_evidence
        )
        return PeriodEnergy(
            Quantity(value, lo, hi),
            charging,
            use,
            sum(found) if found else None,
            unexplained,
            wallbox,
            km / known if known else None,
            left_out,
            reason,
            _flags({f for n in qualified for f in n.flags if f in _SUM_FLAGS}),
            charge_flags,
            *self._standby(start, end),
        )

    def _standby(
        self, start: float, end: float
    ) -> tuple[Quantity, float | None, tuple[str, ...]]:
        """ENE-34: the energy of the parkings, their time with a value, flags."""
        value = lo = hi = hours = known = 0.0
        flags: set[str] = set()
        runs: set[int | None] = set()
        for park in self._resting(start, end):
            a, b = max(park.start, start), min(park.end, end)
            hours += hours_between(a, b)
            if park.value is None or park.range is None:
                continue
            runs.add(park.run)
            known += hours_between(a, b)
            flags |= park.flags
            # A display that rises over a parking is no gain.
            part = [max(x, 0.0) for x in self._rest(park, start, end)]
            value, lo, hi = value + part[0], lo + part[1], hi + part[2]
        total = Quantity()
        if runs:
            shown = self._falls(runs)
            total = Quantity(
                self._kwh(value) if shown else None, self._kwh(lo), self._kwh(hi)
            )
        return total, known / hours if hours else None, _flags(flags)

    def _charging(
        self, start: float, end: float, has_evidence: bool
    ) -> tuple[Quantity, Range | None, int, tuple[str, ...]]:
        """ENE-30.4 and 30.7, and the assigned wallbox energy."""
        charges = [
            self.solved.charges[i] for i in self._charge_times.within(start, end)
        ]
        public = sum(
            counts and start <= c.start_hi < end for c, counts in self.solved.public
        )
        valued = [n for n in charges if n.value is not None]
        flags = _flags({f for n in valued for f in n.flags if f in _SUM_FLAGS})
        found = (self._sessions.get(n.row.session_id or 0) for n in charges)
        sessions = [w for w in found if w is not None]
        wallbox = add_ranges(w.energy for w in sessions if w.energy)
        if wallbox is not None and any(w.energy is None for w in sessions):
            wallbox = wallbox[0], None  # 28.5: at least this much
        total = Quantity()
        if valued:
            lo, hi = add_ranges(n.range for n in valued)  # type: ignore[misc]
            value = sum(n.value for n in valued)
            total = Quantity(self._kwh(value), self._kwh(lo), self._kwh(hi))
        elif not charges and not public:
            order = self.solved.order
            watched = has_evidence or (bool(order) and order[0].start_hi <= start)
            if watched and not any(a < end and b > start for a, b in self.solved.gaps):
                total = Quantity(0.0, 0.0, 0.0)
        return total, wallbox, len(charges) + public - len(valued), flags

    # -- parts of a period ---------------------------------------------------
    def _moved(self, start: float, end: float) -> list[Node]:
        """The trips and unexplained segments of a period (F-28)."""
        return [self.solved.trips[i] for i in self._trip_times.within(start, end)]

    def _resting(self, start: float, end: float) -> list[Park]:
        """The parkings that touch a period (ENE-34.2)."""
        return [self.solved.parks[i] for i in self._park_times.within(start, end)]

    def _falls(self, runs: Iterable[int | None]) -> bool:
        """Whether the display falls enough over these runs (ENE-30.8)."""
        drop = sum(self.solved.runs[r].drop for r in set(runs) if r is not None)
        return drop >= self._p.point_min_drop - EPS

    def _rest(self, park: Park, start: float, end: float) -> tuple[float, float, float]:
        """Value and range in points of a parking in [start, end) (34.2, 34.3)."""
        assert park.value is not None and park.range is not None
        a, b = max(park.start, start), min(park.end, end)
        lo, hi = park.range
        if (a, b) == (park.start, park.end):
            return park.value, lo, hi
        # A part of it; all or nothing can lie in the other parts.
        limit = standing(self._p, self._point, a, b, clipped(park.watch, a, b))
        return (
            park.value * share(self._p, park, a, b),
            min(lo, 0.0),
            min(max(hi, 0.0), INF if park.open else limit),
        )

    def _outer(self, trips: Sequence[Node]) -> Range:
        """ENE-30.3 in kWh: each unbroken series of them from its outer anchors."""
        mine = {id(n) for n in trips}
        lo = hi = 0.0
        for r in sorted({n.run for n in trips if n.run is not None}):
            run = self.solved.runs[r]
            a, b = _all_series(
                run,
                [
                    None if n is None or n.kind != TRIP else id(n) in mine
                    for n in run.nodes
                ],
            )
            lo, hi = lo + a, hi + b
        return lo * self._point, hi * self._point

    def _chosen(
        self, value: float, lo: float, hi: float, km: float, runs: Iterable[int | None]
    ) -> tuple[Quantity, Quantity, str | None]:
        """Energy in kWh and consumption, or why they are not shown."""
        if not self._falls(runs):
            return Quantity(None, lo, hi), Quantity(), "below_resolution"
        if km < self._p.period_min_distance - EPS:
            return Quantity(value, lo, hi), Quantity(), None
        return (
            Quantity(value, lo, hi),
            Quantity(*(100 * x / km for x in (value, lo, hi))),
            None,
        )

    def used(self, start: float, end: float) -> Part:
        """All energy taken from the battery in [start, end) (STA-08)."""
        mine = self._moved(start, end)
        nodes = [n for n in mine if n.value is not None]
        parks = [p for p in self._resting(start, end) if p.value is not None]
        km = sum(n.km for n in nodes)
        flags = {f for x in (*nodes, *parks) for f in x.flags if f in _SUM_FLAGS}
        energy = use = Quantity()
        reason = _first_reason(mine)
        if nodes or parks:
            whole = {id(x) for x in nodes}
            value = sum(n.value for n in nodes)  # type: ignore[misc]
            lo = hi = 0.0
            for park in parks:
                part = self._rest(park, start, end)
                value += part[0]
                if start <= park.start and park.end <= end:
                    whole.add(id(park))
                else:
                    lo, hi = lo + part[1], hi + part[2]
            runs = {x.run for x in (*nodes, *parks) if x.run is not None}
            for r in sorted(runs):
                run = self.solved.runs[r]
                items = [run.rests.get(i, n) for i, n in enumerate(run.nodes)]
                a, b = _all_series(
                    run, [None if x is None else id(x) in whole for x in items]
                )
                lo, hi = lo + a, hi + b
            energy, use, reason = self._chosen(
                *(x * self._point for x in (value, lo, hi)), km, runs
            )
        return Part(energy, use, km, sum(n.km for n in mine), reason, _flags(flags))

    def selected(
        self, start: float, end: float, segments: Container[int], has_evidence: bool
    ) -> Part:
        """The driving energy of chosen trips by `segment_id` (STA-11.5)."""
        mine = [n for n in self._moved(start, end) if n.row.segment_id in segments]
        trips = [n for n in mine if n.kind == TRIP and n.value is not None]
        km = sum(n.km for n in trips)
        energy = use = Quantity()
        reason = _first_reason(n for n in mine if n.kind == TRIP)
        if trips:
            value = self._point * sum(n.value for n in trips)  # type: ignore[misc]
            energy, use, reason = self._chosen(
                value, *self._outer(trips), km, {n.run for n in trips}
            )
        elif not mine and has_evidence:
            energy = Quantity(0.0, 0.0, 0.0)
        flags = {f for n in trips for f in n.flags if f in _SUM_FLAGS}
        return Part(energy, use, km, sum(n.km for n in mine), reason, _flags(flags))

    def doubts(self, start: float, end: float) -> Doubts:
        """What rests on an assumption about charging (STA-07.5)."""
        mine = self._moved(start, end)
        assumed = sum(n.km for n in mine if "assumed_uncharged" in n.flags)
        # A hidden charge without a gap leaves only the reason (ENE-25.4).
        mine += [self.solved.charges[i] for i in self._charge_times.within(start, end)]
        possible = any("charging_possible" in (n.reason, n.no_value) for n in mine)

        def touches(gaps: Iterable[tuple[int, int]]) -> bool:
            return any(a < end and b > start for a, b in gaps)

        return Doubts(
            assumed,
            possible or touches(self.solved.gaps),
            touches(self.solved.assumed),
        )


class _Times:
    """Which items lie in a period or touch it, without going through all."""

    def __init__(self, times: Iterable[tuple[int, int]]) -> None:
        ordered = sorted((a, b, i) for i, (a, b) in enumerate(times))
        self._items = ordered
        self._starts = [a for a, _, _ in ordered]
        # The latest end so far: before the first that is late enough all have ended.
        self._ends = list(accumulate((b for _, b, _ in ordered), max))

    def within(self, start: float, end: float) -> list[int]:
        """The indexes of the items in [start, end), in their first order."""
        first = bisect_left(self._ends, start)
        last = bisect_left(self._starts, end)
        return sorted(
            i for a, b, i in self._items[first:last] if b > start or a >= start
        )


def _first_reason(nodes: Iterable[Node]) -> str | None:
    reasons = {n.reason for n in nodes}
    return next((r for r in REASONS if r in reasons), None)


def _all_series(run: Run, chosen: Sequence[bool | None]) -> Band:
    """The sum over the unbroken series of the chosen items of a run (ENE-30.3).

    An item that is not chosen ends a series, one with None does not.
    """
    lo = hi = 0.0
    series: list[int] = []
    for i, mine in enumerate((*chosen, False)):
        if mine:
            series.append(i)
        elif mine is False and series:
            a, b = _series(run, series)
            lo, hi, series = lo + a, hi + b, []
    return lo, hi


def _series(run: Run, series: Sequence[int]) -> Band:
    first, last = run.spans[series[0]], run.spans[series[-1]]
    counted = set(series)
    others = [
        limits
        for i, limits in enumerate(run.limits)
        if first <= run.spans[i] <= last and i not in counted
    ]
    left, right = run.reach[first][0], run.reach[last + 1][1]
    lo = left[0] - right[1] - sum(h for _, h in others)
    hi = left[1] - right[0] - sum(x for x, _ in others)
    ranges = [run.rests.get(i, run.nodes[i]).range for i in series]
    return max(lo, sum(r[0] for r in ranges)), min(hi, sum(r[1] for r in ranges))


def _source(node: Node, by_soc: bool) -> str | None:
    """Where the range of a charge comes from (ENE-28.1, 40.7)."""
    if node.range == (None, None):
        return None
    beside = [s for s in (WALLBOX, RECEIPT) if s in node.used]
    return "+".join(["soc", *beside] if by_soc else beside)


def _flags(flags: Iterable[str]) -> tuple[str, ...]:
    found = set(flags)
    return tuple(f for f in FLAGS if f in found)


# ----------------------------------------------------------------- result


def _vehicle(
    rows: Rows,
    vehicle_id: str,
    capacity: float,
    sessions: Mapping[int, SessionEnergy],
    tz: ZoneInfo,
    p: BalanceParams,
    entries: EnergyEntries,
) -> Vehicle:
    mine = entries.vehicles.get(vehicle_id, _NOTHING)
    solved = solve_vehicle(rows, vehicle_id, capacity, sessions, tz, p, mine)
    return Vehicle(solved, sessions, p, mine, on_cable(rows))


def compute(
    rows: Rows,
    capacities: Mapping[str, float],
    tz: ZoneInfo,
    revision: int = 0,
    wallbox: bool = True,
    p: BalanceParams = DEFAULT_PARAMS,
    entries: EnergyEntries = NO_ENTRIES,
) -> EnergyResult:
    """The energy of one published run (ANA-08.5) with what a person has entered.

    Entries for IDs that are not among the rows are ignored.
    """
    rows = linked(rows, entries.links)
    sessions = {s.session_id: session_energy(s, p) for s in rows.sessions}
    cable = on_cable(rows)
    return EnergyResult(
        rows.run_id,
        revision,
        {
            vehicle_id: _vehicle(rows, vehicle_id, capacity, sessions, tz, p, entries)
            for vehicle_id, capacity in sorted(capacities.items())
        },
        hub_energy([s for s in rows.sessions if s.session_id not in cable], sessions)
        if wallbox
        else None,
        rows.algorithm_version,
    )
