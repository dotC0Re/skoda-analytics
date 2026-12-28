"""Energy balance over the published rows (ENE-23 to ENE-41, ANA-08; D-52 to D-54).

Turns the rows of one published run into the chain of `energy.py` and its
solution into the results of `energy_model.py`. `compute` is a pure function of
the rows, the capacities, the time zone and what a person has entered.
`balance_rows.py` reads the rows, `balance_chain.py` makes the chain of them.

Interpretations of `docs/spec-0.3.md` made here:

* ENE-25.6: ranges filled from the MyŠkoda export have a chain name of their
  own, but the same odometer; they are no change of the odometer chain.
* ENE-25.2: an unknown charging state at the edge of an unobserved part (an
  imported trip) does not speak for a charge; an unknown SoC there does.
* ENE-25.5: a public charge that the own recording covers with several legs
  and without a charge of its own can lie in any of them: 25.3 applies to all.
* ENE-23.11 also marks a newest trip that has no parked anchor yet.

and of `docs/spec-0.3-model.md`:

* ENE-35.2: an interval that is left out, or lost at a cut without a reading,
  closes the section before it like a charge. A section ends at the first
  reading that shows this, so later trips change the model of a past month only
  through a conflict, which can also take in the interval before it.
* ENE-35.2: the parked SoC before a possible charge is no reading either; the
  trips since the last one are left out.
* ENE-35.2: a charging end that is itself open (ENE-23.6) is no reading.
* ENE-38.1: the gain is that of the displayed SoC between the own anchors.

and of `docs/spec-0.4.md`:

* ENE-39.6: an `unallocated` segment is no trip; its weight stays its distance.
* ENE-40.4: a receipt that is left out, also in a conflict that nothing solves
  (29.2), has no effect: everything is computed again without it.
* ENE-40.5: the SoC gain stays a lower limit of a hidden charge. A gap in the
  observation whose rise is that of the charge makes nothing possible either,
  like that of a public charge (25.5). If all proofs contradict, the charge is
  possible as before, and everything else is computed again without them.
* ENE-40.5: a receipt also stands for the missing gain of an imported charge
  inside a single trip.
* ENE-40.7: a receipt that takes part has narrowed the value, like a wallbox.
* ENE-41.1: a session of another vehicle is no candidate for a hidden charge.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import replace
from itertools import accumulate
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from .balance_chain import (
    OPEN_ANCHOR,
    Builder,
    Mark,
    Node,
    Park,
    Run,
    Span,
    clipped,
    in_order,
    place_charges,
    positive,
)
from .balance_rows import (
    BalanceParams,
    Rows,
    SessionEnergy,
    add_ranges,
    hours_between,
    hub_energy,
    linked,
    session_energy,
)
from .consumption import Consumption, Drive, Interval, Section, winter_tyres
from .energy import (
    CHARGE,
    EPS,
    INF,
    NO_SOURCE,
    RECEIPT,
    TRIP,
    UNEXPLAINED,
    WALLBOX,
    Band,
    Solution,
    Sources,
    solve,
)
from .energy_model import (
    FLAGS,
    REASONS,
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
from .segments import (
    CANDIDATE_TRIP,
    CONTAINS_STOPS,
    HOUR,
    MYSKODA,
)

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
        rows: Rows,
        vehicle_id: str,
        capacity: float,
        sessions: Mapping[int, SessionEnergy],
        tz: ZoneInfo,
        p: BalanceParams,
        entries: VehicleEntries = _NOTHING,
        left_out: Mapping[int, Sources] = MappingProxyType({}),
    ) -> None:
        """`left_out` are the lost proofs by charge_id (ENE-40.5)."""
        self.capacity = capacity
        self._p = p
        self._entries = entries
        self._point = capacity / 100
        self._sessions = sessions
        self._parks: list[Park] = []
        free = [s for s in rows.sessions if s.link not in ("linked", "other")]
        self._builder = builder = Builder(
            capacity, sessions, free, p, entries.receipts, left_out
        )
        trips = [
            builder.segment(s)
            for s in in_order([s for s in rows.segments if s.vehicle_id == vehicle_id])
        ]
        for n in trips:
            n.winter = winter_tyres(entries.tyres, n.start_hi)
        mine = [builder.charge(c) for c in rows.charges if c.vehicle_id == vehicle_id]
        charges = [c for c in mine if c.row.kind != "imported_public"]
        for c in charges:  # a charge inside a trip needs its anchors at once
            builder.charge_start(c, None)
        self._nodes = place_charges(trips, charges, builder)
        self._trips = trips
        self._charges = charges
        self._public = [
            (c, builder.public(c, [*trips, *charges]))
            for c in mine if c.row.kind == "imported_public"
        ]  # fmt: skip
        for n in trips:
            builder.watch_trip(n)
        pairs = list(zip(self._nodes, self._nodes[1:], strict=False))
        for before, n in pairs:
            if before.kind == CHARGE and n.kind != CHARGE:
                builder.charge_end(before, n.row.first_increase_at)
                if "near_full" in before.flags:
                    n.flags.add("near_full")
        trip = None
        for n in self._nodes:
            if n.kind != CHARGE:
                trip = n
                continue
            builder.charge_start(n, trip)
        self._runs: list[Run] = []
        self.conflicts = 0
        self._consumption_model = Consumption((), self._point, tz, tyres=entries.tyres)
        if self._nodes:
            spans = builder.spans(self._nodes)
            builder.watch_tail(self._nodes[-1])
            self._weigh(spans, tz)
            self._solve(spans)
        self._gaps = builder.gaps
        self._finish()
        self._estimates = self._estimate()
        self._trip_times = _Times((n.start_hi, n.start_hi) for n in trips)
        self._park_times = _Times((p.start, p.end) for p in self._parks)
        self._charge_times = _Times((n.start_hi, n.start_hi) for n in charges)
        self.trips = {n.row.segment_id: self._trip(n) for n in trips}
        self.charges = {n.row.charge_id: self._charge(n) for n in charges} | {
            c.row.charge_id: self._public_charge(c, counts)
            for c, counts in self._public
        }
        self.lost = {n.row.charge_id: n.lost for n in mine if n.lost}
        self.source_conflicts = sum(bool(n.left_out) for n in mine)
        qualified = [n for n in trips if n.kind == TRIP and n.value is not None]
        km = sum(n.km for n in qualified)
        assumed = sum(n.km for n in qualified if "assumed_uncharged" in n.flags)
        self.assumed_share = assumed / km if km else None

    # -- solution -----------------------------------------------------------
    @staticmethod
    def _split(spans: Sequence[Span]) -> list[list[Span]]:
        """Chains: cut after a possible charge and at a missing outer anchor."""
        chains: list[list[Span]] = [[]]
        for s in spans:
            if s.a is None or s.z is None:
                chains += [[s], []]
                continue
            chains[-1].append(s)
            if s.possible:
                chains.append([])
        return [c for c in chains if c]

    def _weigh(self, spans: Sequence[Span], tz: ZoneInfo) -> None:
        """Learn the consumption and set the weights of the trips by it."""
        sections = self._sections(spans)
        self._consumption_model = model = Consumption(
            sections, self._point, tz, tyres=self._entries.tyres
        )
        for s in spans:
            for i, node in enumerate(s.nodes):
                if node is not None and node.kind == TRIP:
                    drive = _drive(node)
                    node.start_km = model.start_km(node.start_hi, drive)
                    node.tyre_share = model.tyre_share(node.start_hi, drive)
                    s.items[i] = replace(s.items[i], weight=node.weight)

    def _sections(self, spans: Sequence[Span]) -> list[Section]:
        """The intervals between two readings, up to each charge (ENE-35.2).

        A parked SoC lies inside an interval. It is a reading only if the next
        span holds a charge without a start of its own or the odometer changes.
        """
        owner = {id(m): n for n in self._nodes for m in (n.begin, n.end) if m}
        sections: list[Section] = []
        intervals: list[Interval] = []
        start = spans[0].a  # the reading before the spans in `parts`
        parts: list[Span] = []
        first = 0  # begin of the section

        def at(mark: Mark) -> int:
            node = owner[id(mark)]
            return node.start_hi if mark is node.begin else mark.at

        def close(when: int) -> None:
            nonlocal intervals
            if intervals:
                sections.append(Section(first, when, tuple(intervals)))
            intervals = []

        def take(end: Mark, when: int) -> None:
            """End the interval of the trips in `parts` with a reading."""
            nonlocal parts, first
            if start is not None and any(n for s in parts for n in s.nodes):
                one = self._interval(start, end, parts, owner)
                if one is None:
                    close(when)
                else:
                    if not intervals:
                        first = at(start)
                    intervals.append(one)
            parts = []

        for chain in self._split(spans):
            conflict = _solve(chain, values=False).conflict  # needs no weights
            for k, s in enumerate(chain):
                end = s.z
                when = (
                    at(end) if end is not None
                    else max(n.start_hi for n in s.nodes if n is not None)
                )  # fmt: skip
                charge = any(i.kind == CHARGE for i in s.items)
                if k in conflict or s.possible or charge or s.ends_run:
                    if parts and s.a and k not in conflict and not s.possible:
                        take(s.a, when)
                    parts = []
                    close(when)
                    start = end
                    if end is not None and end is owner[id(end)].end:
                        start = end if owner[id(end)].kind == CHARGE else None
                    continue
                parts.append(s)
                if end is None:
                    continue  # the newest trip: its section stays open
                node = owner[id(end)]
                if end is node.begin:  # a departure or a charging start
                    take(end, when)
                    if node.kind == CHARGE:
                        close(when)
                    start = end
        return sections

    def _interval(
        self,
        start: Mark,
        end: Mark,
        spans: Sequence[Span],
        owner: Mapping[int, Node],
    ) -> Interval | None:
        """The interval between two readings, None if it is left out (35.2)."""
        p = self._p
        nodes = [n for s in spans for n in s.nodes if n is not None]
        parks = [park for s in spans for park in s.parks.values()]
        for mark in (start, end):
            node = owner[id(mark)]
            if mark.anchor.shown >= p.soc_full:
                return None
            if node.kind == CHARGE and (
                "start_unsettled" in node.flags
                if mark is node.begin
                else node.no_value == "end_open"
            ):
                return None
        if any(n.row.cls != CANDIDATE_TRIP for n in nodes):
            return None
        if any((park.watch or {}).get("climate") for park in parks):
            return None
        hours = sum(hours_between(park.start, park.end) for park in parks)
        points = start.anchor.shown - end.anchor.shown
        drop = points * self._point - p.standby_expected * hours
        lo, hi = (x * sum(n.km for n in nodes) / 100 for x in p.plausible_band)
        if drop + self._point < lo - EPS or drop - self._point > hi + EPS:
            return None
        return Interval(drop, tuple(_drive(n) for n in nodes))

    def _solve(self, spans: Sequence[Span]) -> None:
        for chain in self._split(spans):
            solution = _solve(chain)
            self.conflicts += solution.conflicts
            for k, span in enumerate(chain):
                self._span(k, span, solution)
            if chain[0].a is None or chain[-1].z is None:
                continue  # an open anchor fixes nothing
            for a, z in solution.runs:
                self._run(chain, solution, a, z)
        last = self._nodes[-1]
        if last.kind != CHARGE:  # 23.11
            tail = {last}
            if last.run is not None:
                tail |= {n for n in self._runs[last.run].nodes if n is not None}
                for park in self._runs[last.run].parks:
                    park.flags.add("provisional")
            for n in tail:
                n.flags.add("provisional")

    def _span(self, k: int, span: Span, solution: Solution) -> None:
        charged = any(i.kind == CHARGE for i in span.items)
        left_out = {
            i: solution.left_out[k, i]
            for i in range(len(span.items))
            if (k, i) in solution.left_out
        }
        unbounded = span.unbounded(left_out)
        for i, park in span.parks.items():
            park.range = solution.ranges[k][i]
            self._parks.append(park)
        for i, node in span.inside.items():
            node.contradicted = solution.ranges[k][i] is None
            if node.entered and not node.contradicted:
                node.settle(solution.limits[k][i], left_out.get(i, NO_SOURCE))
        for i, node in enumerate(span.nodes):
            if node is None:
                continue
            limits = solution.ranges[k][i]
            if limits is None:
                node.reason, node.contradicted = "conflict", True
                continue
            node.leave_out(left_out.get(i, NO_SOURCE))
            node.used = node.sources
            if span.assumed and node.kind != CHARGE:
                node.flags.add("assumed_uncharged")
            lo, hi = limits
            alone = len(span.items) == 1 and None not in (span.a, span.z)
            if node.kind == CHARGE:
                self._charge_range(node, limits, span, alone, unbounded)
                if alone and node.no_value is None:
                    node.value = _minus(solution.values[k][i])
                continue
            node.range = (lo, None if unbounded or hi == INF else hi)
            if span.possible:
                node.reason = "charging_possible"
            elif charged:
                node.reason = "charge_bridged"
                node.flags.add("charge_bridged")
            elif span.a is None or span.z is None:
                node.reason = "no_anchor"

    @staticmethod
    def _charge_range(
        node: Node, limits: Band, span: Span, alone: bool, unbounded: bool
    ) -> None:
        """The range of L (ENE-28.1); without a source it stays unknown."""
        if any(n is not None and n.kind != CHARGE for n in span.nodes):
            node.flags.add("charge_bridged")
        if alone:
            node.range = positive(limits)
        elif node.row.kind == "hidden" or node.used:
            lo, hi = positive(limits)
            node.range = (lo, None if unbounded else hi)
        if node.no_value is None and not alone:
            node.no_value = "no_anchor"

    def _run(self, chain: list[Span], solution: Solution, a: int, z: int) -> None:
        marks = [chain[0].a, *(s.z for s in chain)]
        drop = marks[a].anchor.shown - marks[z].anchor.shown  # type: ignore[union-attr]
        assumed = any(s.assumed for s in chain[a:z])
        run = Run(drop, [], [], [], [], [], {})
        for k in range(a, z):
            for i, (item, node) in enumerate(
                zip(chain[k].items, chain[k].nodes, strict=True)
            ):
                if (park := chain[k].parks.get(i)) is not None:
                    park.value, park.run = solution.values[k][i], len(self._runs)
                    if assumed:
                        park.flags.add("assumed_uncharged")
                    run.parks.append(park)
                    run.rests[len(run.nodes)] = park
                run.nodes.append(node)
                run.limits.append((item.lo, item.hi))
                run.spans.append(k - a)
                if node is None:
                    continue
                node.value = solution.values[k][i]
                node.run = len(self._runs)
                node.reason = None
                if assumed:
                    node.flags.add("assumed_uncharged")
                if drop < self._p.point_min_drop - EPS:
                    node.reason = "below_resolution"
        run.reach = [r for r in solution.reach[a : z + 1] if r is not None]
        self._runs.append(run)

    def _finish(self) -> None:
        """Flags that need the values: 27.6 and 28.9."""
        p = self._p
        for n in self._trips:
            use = self._consumption(n)
            if use is not None and not (
                p.plausible_band[0] - EPS <= use <= p.plausible_band[1] + EPS
            ):
                n.flags.add("implausible")
        for n in self._charges:
            lo = self._soc_range(n)[0]
            row = n.row
            if None in (lo, row.start_lo, row.end_hi, row.peak):
                continue
            hours = (row.end_hi - row.start_lo) / HOUR
            limit = row.peak * (1 + p.power_tolerance) * hours
            if lo * self._point > limit + EPS:
                n.flags.add("power_conflict")

    @staticmethod
    def _soc_range(n: Node) -> Range:
        """What a charge brought by its own anchors, in points."""
        if n.begin is None or n.end is None:
            return None, None
        a, z = n.begin.anchor, n.end.anchor
        return z.lo - a.hi, z.hi - a.lo

    # -- estimates (ENE-32) -------------------------------------------------
    def _estimate(self) -> dict[int, float]:
        """An estimate in kWh for every trip that the runs allow one for."""
        runs: list[QualifiedRun] = []
        number: dict[int | None, int] = {}
        for i, run in enumerate(self._runs):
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
        for n in self._trips:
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

    def _consumption(self, n: Node) -> float | None:
        """ENE-27.5, kWh/100 km."""
        if (
            n.kind != TRIP
            or n.value is None
            or n.reason is not None
            or n.km < self._p.trip_min_distance - EPS
        ):
            return None
        return 100 * n.value * self._point / n.km

    def _trip(self, n: Node) -> TripEnergy:
        shown = n.value is not None and n.reason is None
        estimate = None if shown else self._estimates.get(n.row.segment_id)
        method = None
        if shown:
            movers = sum(m is not None for m in self._runs[n.run].nodes)
            method = "window" if movers == 1 else "allocated"
        elif estimate is not None:
            method = "estimate"
        return TripEnergy(
            self._kwh(n.value) if shown else None,
            self._kwh(n.range[0]),
            self._kwh(n.range[1]),
            estimate,
            self._consumption(n),
            method,
            n.reason,
            _flags(n.flags),
            self._consumption_model.expected(n.start_hi, _drive(n))
            if n.row.cls == CANDIDATE_TRIP
            else None,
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
        lo, hi = self._soc_range(n)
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
        model = self._consumption_model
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
        for n in self._charges:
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
            soc_lo, soc_hi = self._soc_range(n)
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
            part = self._rest(park, start, end)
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
        charges = [self._charges[i] for i in self._charge_times.within(start, end)]
        public = sum(counts and start <= c.start_hi < end for c, counts in self._public)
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
            watched = has_evidence or (
                bool(self._nodes) and self._nodes[0].start_hi <= start
            )
            if watched and not any(a < end and b > start for a, b in self._gaps):
                total = Quantity(0.0, 0.0, 0.0)
        return total, wallbox, len(charges) + public - len(valued), flags

    # -- parts of a period ---------------------------------------------------
    def _moved(self, start: float, end: float) -> list[Node]:
        """The trips and unexplained segments of a period (F-28)."""
        return [self._trips[i] for i in self._trip_times.within(start, end)]

    def _resting(self, start: float, end: float) -> list[Park]:
        """The parkings that touch a period (ENE-34.2)."""
        return [self._parks[i] for i in self._park_times.within(start, end)]

    def _falls(self, runs: Iterable[int | None]) -> bool:
        """Whether the display falls enough over these runs (ENE-30.8)."""
        drop = sum(self._runs[r].drop for r in set(runs) if r is not None)
        return drop >= self._p.point_min_drop - EPS

    def _rest(self, park: Park, start: float, end: float) -> tuple[float, float, float]:
        """Value and range in points of a parking in [start, end) (34.2, 34.3)."""
        assert park.value is not None and park.range is not None
        a, b = max(park.start, start), min(park.end, end)
        lo, hi = park.range
        if (a, b) == (park.start, park.end):
            return park.value, lo, hi
        # A part of it; all or nothing can lie in the other parts.
        limit = self._builder.standing(a, b, clipped(park.watch, a, b))
        return (
            park.value * self._builder.share(park, a, b),
            min(lo, 0.0),
            min(max(hi, 0.0), INF if park.open else limit),
        )

    def _outer(self, trips: Sequence[Node]) -> Range:
        """ENE-30.3 in kWh: each unbroken series of them from its outer anchors."""
        mine = {id(n) for n in trips}
        lo = hi = 0.0
        for r in sorted({n.run for n in trips if n.run is not None}):
            run = self._runs[r]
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
                run = self._runs[r]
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
        mine += [self._charges[i] for i in self._charge_times.within(start, end)]
        possible = any("charging_possible" in (n.reason, n.no_value) for n in mine)

        def touches(gaps: Iterable[tuple[int, int]]) -> bool:
            return any(a < end and b > start for a, b in gaps)

        return Doubts(
            assumed, possible or touches(self._gaps), touches(self._builder.assumed)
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


def _solve(chain: Sequence[Span], values: bool = True) -> Solution:
    marks = [chain[0].a, *(s.z for s in chain)]
    return solve(
        [OPEN_ANCHOR if m is None else m.anchor for m in marks],
        [s.items for s in chain],
        [k + 1 for k, s in enumerate(chain) if s.ends_run],
        values,
    )


def _drive(node: Node) -> Drive:
    """What the model needs of a trip (ENE-33.1, 33.5)."""
    row = node.row
    temperature = row.energy.get("temp")
    # A journey of the export with stops counts as two starts.
    twice = row.source == MYSKODA and row.flags & CONTAINS_STOPS
    return Drive(
        node.km, temperature and temperature[1], 2 if twice else 1, node.winter
    )


def _source(node: Node, by_soc: bool) -> str | None:
    """Where the range of a charge comes from (ENE-28.1, 40.7)."""
    if node.range == (None, None):
        return None
    beside = [s for s in (WALLBOX, RECEIPT) if s in node.used]
    return "+".join(["soc", *beside] if by_soc else beside)


def _minus(value: float | None) -> float | None:
    return None if value is None else -value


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
    entries: VehicleEntries,
) -> Vehicle:
    """The balance; again without the entries that are lost (ENE-40.4, 40.5).

    Every time it is at least one entry less, so this ends.
    """
    vehicle = Vehicle(rows, vehicle_id, capacity, sessions, tz, p, entries)
    left_out: dict[int, Sources] = {}
    while vehicle.lost:
        for charge, lost in vehicle.lost.items():
            left_out[charge] = left_out.get(charge, NO_SOURCE) | lost
        vehicle = Vehicle(
            rows, vehicle_id, capacity, sessions, tz, p, entries, left_out
        )
    return vehicle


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
    return EnergyResult(
        rows.run_id,
        revision,
        {
            vehicle_id: _vehicle(
                rows,
                vehicle_id,
                capacity,
                sessions,
                tz,
                p,
                entries.vehicles.get(vehicle_id, _NOTHING),
            )  # fmt: skip
            for vehicle_id, capacity in sorted(capacities.items())
        },
        hub_energy(rows.sessions, sessions) if wallbox else None,
        rows.algorithm_version,
    )
