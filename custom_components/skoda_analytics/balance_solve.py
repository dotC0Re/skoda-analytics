"""The solution of the energy balance of one vehicle (ENE-23 to ENE-41).

`solve_vehicle` gives the chain of `balance_chain.py` to the solver `energy.py`
and returns what it found as `Solved`. The steps of `_Solver` change the same
nodes one after another; their order is that of `_Solver.run`, and nothing
outside of this module takes part in it.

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
* ENE-41.1: a session of another vehicle is no candidate for a hidden charge.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from .balance_chain import (
    OPEN_ANCHOR,
    Builder,
    Mark,
    Node,
    Park,
    Run,
    Span,
    in_order,
    place_charges,
    positive,
)
from .balance_rows import BalanceParams, Rows, SessionEnergy, hours_between
from .consumption import Consumption, Drive, Interval, Section, winter_tyres
from .energy import (
    CHARGE,
    EPS,
    INF,
    NO_SOURCE,
    TRIP,
    Band,
    Solution,
    Sources,
    solve,
)
from .energy_model import Range, VehicleEntries
from .segments import CANDIDATE_TRIP, CONTAINS_STOPS, HOUR, MYSKODA

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class Solved:
    """The solved chain of a vehicle; its nodes are not changed any more."""

    capacity: float
    order: tuple[Node, ...]  # trips and charges as they followed each other
    trips: tuple[Node, ...]
    charges: tuple[Node, ...]
    public: tuple[tuple[Node, bool], ...]  # does it count? (ENE-25.5)
    parks: tuple[Park, ...]
    runs: tuple[Run, ...]
    gaps: tuple[tuple[int, int], ...]  # ENE-25.3, for 30.7
    assumed: tuple[tuple[int, int], ...]  # ENE-25.2
    model: Consumption
    conflicts: int
    source_conflicts: int
    lost: Mapping[int, Sources]  # proofs that must not count, by charge_id


class _Solver:
    """The steps of one solution."""

    def __init__(
        self,
        rows: Rows,
        vehicle_id: str,
        capacity: float,
        sessions: Mapping[int, SessionEnergy],
        tz: ZoneInfo,
        p: BalanceParams,
        entries: VehicleEntries,
        left_out: Mapping[int, Sources],
    ) -> None:
        """`left_out` are the lost proofs by charge_id (ENE-40.5)."""
        self._capacity = capacity
        self._point = capacity / 100
        self._p = p
        self._tz = tz
        self._entries = entries
        free = [s for s in rows.sessions if s.link not in ("linked", "other")]
        self._builder = Builder(capacity, sessions, free, p, entries.receipts, left_out)
        self._trips = [
            self._builder.segment(s)
            for s in in_order([s for s in rows.segments if s.vehicle_id == vehicle_id])
        ]
        for n in self._trips:
            n.winter = winter_tyres(entries.tyres, n.start_hi)
        self._all_charges = [
            self._builder.charge(c) for c in rows.charges if c.vehicle_id == vehicle_id
        ]
        self._charges = [
            c for c in self._all_charges if c.row.kind != "imported_public"
        ]
        self._nodes: list[Node] = []
        self._public: list[tuple[Node, bool]] = []
        self._parks: list[Park] = []
        self._runs: list[Run] = []
        self._conflicts = 0
        self._model = Consumption((), self._point, tz, tyres=entries.tyres)

    def run(self) -> Solved:
        self._place()
        self._bound_charges()
        if self._nodes:
            spans = self._builder.spans(self._nodes)
            self._builder.watch_tail(self._nodes[-1])
            self._weigh(spans)
            self._solve(spans)
        self._finish()
        return Solved(
            self._capacity,
            tuple(self._nodes),
            tuple(self._trips),
            tuple(self._charges),
            tuple(self._public),
            tuple(self._parks),
            tuple(self._runs),
            tuple(self._builder.gaps),
            tuple(self._builder.assumed),
            self._model,
            self._conflicts,
            sum(bool(n.left_out) for n in self._all_charges),
            {n.row.charge_id: n.lost for n in self._all_charges if n.lost},
        )

    # -- the chain ------------------------------------------------------------
    def _place(self) -> None:
        """Bring trips and charges into one order."""
        builder, trips, charges = self._builder, self._trips, self._charges
        for c in charges:  # a charge inside a trip needs its anchors at once
            builder.charge_start(c, None)
        self._nodes = place_charges(trips, charges, builder)
        self._public = [
            (c, builder.public(c, [*trips, *charges]))
            for c in self._all_charges if c.row.kind == "imported_public"
        ]  # fmt: skip
        for n in trips:
            builder.watch_trip(n)

    def _bound_charges(self) -> None:
        """End and start of each charge from the trips beside it."""
        builder = self._builder
        for before, n in zip(self._nodes, self._nodes[1:], strict=False):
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

    # -- the solution ---------------------------------------------------------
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

    def _weigh(self, spans: Sequence[Span]) -> None:
        """Learn the consumption and set the weights of the trips by it."""
        sections = self._sections(spans)
        self._model = model = Consumption(
            sections, self._point, self._tz, tyres=self._entries.tyres
        )
        for s in spans:
            for i, node in enumerate(s.nodes):
                if node is not None and node.kind == TRIP:
                    drive = drive_of(node)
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
        return Interval(drop, tuple(drive_of(n) for n in nodes))

    def _solve(self, spans: Sequence[Span]) -> None:
        for chain in self._split(spans):
            solution = _solve(chain)
            self._conflicts += solution.conflicts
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
            use = consumption_of(n, self._point, p)
            if use is not None and not (
                p.plausible_band[0] - EPS <= use <= p.plausible_band[1] + EPS
            ):
                n.flags.add("implausible")
        for n in self._charges:
            lo = soc_range(n)[0]
            row = n.row
            if None in (lo, row.start_lo, row.end_hi, row.peak):
                continue
            hours = (row.end_hi - row.start_lo) / HOUR
            limit = row.peak * (1 + p.power_tolerance) * hours
            if lo * self._point > limit + EPS:
                n.flags.add("power_conflict")


def _solve(chain: Sequence[Span], values: bool = True) -> Solution:
    marks = [chain[0].a, *(s.z for s in chain)]
    return solve(
        [OPEN_ANCHOR if m is None else m.anchor for m in marks],
        [s.items for s in chain],
        [k + 1 for k, s in enumerate(chain) if s.ends_run],
        values,
    )


def drive_of(node: Node) -> Drive:
    """What the model needs of a trip (ENE-33.1, 33.5)."""
    row = node.row
    temperature = row.energy.get("temp")
    # A journey of the export with stops counts as two starts.
    twice = row.source == MYSKODA and row.flags & CONTAINS_STOPS
    return Drive(
        node.km, temperature and temperature[1], 2 if twice else 1, node.winter
    )


def consumption_of(n: Node, point: float, p: BalanceParams) -> float | None:
    """ENE-27.5, kWh/100 km."""
    if (
        n.kind != TRIP
        or n.value is None
        or n.reason is not None
        or n.km < p.trip_min_distance - EPS
    ):
        return None
    return 100 * n.value * point / n.km


def soc_range(n: Node) -> Range:
    """What a charge brought by its own anchors, in points."""
    if n.begin is None or n.end is None:
        return None, None
    a, z = n.begin.anchor, n.end.anchor
    return z.lo - a.hi, z.hi - a.lo


def _minus(value: float | None) -> float | None:
    return None if value is None else -value


def solve_vehicle(
    rows: Rows,
    vehicle_id: str,
    capacity: float,
    sessions: Mapping[int, SessionEnergy],
    tz: ZoneInfo,
    p: BalanceParams,
    entries: VehicleEntries,
) -> Solved:
    """The solution; again without the entries that are lost (ENE-40.4, 40.5).

    Every time it is at least one entry less, so this ends.
    """
    left_out: dict[int, Sources] = {}
    while True:
        solved = _Solver(
            rows, vehicle_id, capacity, sessions, tz, p, entries, left_out
        ).run()
        if not solved.lost:
            return solved
        for charge, lost in solved.lost.items():
            left_out[charge] = left_out.get(charge, NO_SOURCE) | lost
