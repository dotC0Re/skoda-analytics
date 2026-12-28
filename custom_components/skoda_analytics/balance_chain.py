"""The chain of the energy balance: published rows to trips, charges, parkings.

Pure. Every row becomes a node with its limits and anchors, every two nodes a
span; `balance.py` solves them. The interpretations stand there.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from .balance_rows import (
    BalanceParams,
    ChargeRow,
    SegmentRow,
    SessionEnergy,
    SessionRow,
    hours_between,
)
from .charging import POLL_CLUSTER_US
from .energy import (
    CHARGE,
    EPS,
    INF,
    NO_SOURCE,
    PARKING,
    RECEIPT,
    TRIP,
    UNEXPLAINED,
    WALLBOX,
    Anchor,
    Band,
    Item,
    Sources,
    narrow,
)
from .energy_model import (
    Range,
)
from .segments import (
    COMBINED_SEGMENT,
    HOUR,
    MINUTE,
    MYSKODA,
)
from .segments import UNALLOCATED as _UNALLOCATED
from .units import km_per

if TYPE_CHECKING:
    pass

# ------------------------------------------------------------------ chain


@dataclass(frozen=True, slots=True)
class Mark:
    """An anchor with its time (ENE-23)."""

    at: int
    anchor: Anchor


OPEN_ANCHOR: Final = Anchor(0.0, 100.0, 50.0)


@dataclass(slots=True, eq=False)
class Node:
    """A trip, an unexplained distance or a charge in the order of time."""

    kind: str
    row: Any
    start_lo: int | None
    start_hi: int
    end_lo: int | None
    end_hi: int | None
    km: float
    begin: Mark | None = None
    end: Mark | None = None
    limits: Band = (-INF, INF)  # points taken from the battery
    wallbox: Band | None = None
    receipt: Band | None = None  # ENE-40.2
    entered: bool = False  # by a receipt, or a link of a hidden charge (40.5)
    left_out: Sources = NO_SOURCE  # by a contradiction (29.4, 40.4)
    used: Sources = NO_SOURCE  # in `range`, beside the SoC
    contradicted: bool = False  # and nothing solves it (29.2)
    # Charges inside a trip
    extra: list[tuple[Item, Node]] = field(default_factory=list)
    reported: float = 0.0  # points that known charges inside can have added
    possible: bool = False  # ENE-25.3 inside the trip
    assumed: bool = False
    no_value: str | None = None  # reason why a charge has no point value
    flags: set[str] = field(default_factory=set)
    start_km: float = 0.0
    winter: bool = False  # tyres (ENE-39.2)
    tyre_share: float = 1.0  # its energy per km (ENE-39.6)
    park: Mapping[str, Any] | None = None  # evidence of the parking after it
    # Results in points
    reason: str | None = None
    range: Range = (None, None)
    value: float | None = None  # ENE-27.3, shown or not
    run: int | None = None

    @property
    def weight(self) -> float:
        """The share in the distribution (ENE-27.2, 39.6), in km."""
        return self.km * self.tyre_share + self.start_km

    @property
    def given(self) -> Sources:
        """What a wallbox or a receipt says."""
        both = {WALLBOX: self.wallbox, RECEIPT: self.receipt}
        return frozenset(k for k, v in both.items() if v is not None)

    @property
    def sources(self) -> Sources:
        """The same without what is left out."""
        return self.given - self.left_out

    @property
    def proven(self) -> bool:
        """A hidden charge with a proof (ENE-40.5)."""
        return self.entered and self.row.kind == "hidden" and bool(self.sources)

    @property
    def lost(self) -> Sources:
        """What must not count at all: a refuted receipt (ENE-40.4) and the last
        proof of a hidden charge (40.5). All other values are as without it.
        """
        if not self.entered:
            return NO_SOURCE
        gone = self.given if self.contradicted else self.given & self.left_out
        if self.row.kind == "hidden" and gone == self.given:
            return gone
        return gone & {RECEIPT}

    def leave_out(self, sources: Sources) -> None:
        """A contradiction has taken these sources (ENE-29.4, 40.4)."""
        if sources:
            self.left_out |= sources
            self.flags.add("source_conflict")

    def settle(self, limits: Band, left_out: Sources, receipt: bool = True) -> None:
        """The energy of a charge without a place of its own in the chain.

        A receipt counts only once the interval of its trip has a solution.
        """
        self.leave_out(left_out)
        self.used = self.sources if receipt else self.sources - {RECEIPT}
        self.range = (None, None) if limits == (-INF, 0.0) else positive(limits)


@dataclass(slots=True)
class Park:
    """The parking between two trips or charges (ENE-34)."""

    start: int
    end: int
    watch: Mapping[str, Any] | None
    open: bool = False  # its begin is unknown, so it has no upper limit (23.10)
    range: Band | None = None  # points; None in a conflict
    value: float | None = None
    run: int | None = None  # if it has a value
    flags: set[str] = field(default_factory=set)


@dataclass(slots=True)
class Span:
    """The items between two neighbouring anchors; a mark may be missing."""

    a: Mark | None
    z: Mark | None = None
    items: list[Item] = field(default_factory=list)
    nodes: list[Node | None] = field(default_factory=list)
    parks: dict[int, Park] = field(default_factory=dict)  # by index in `items`
    inside: dict[int, Node] = field(default_factory=dict)  # charges in a trip
    possible: bool = False
    assumed: bool = False
    ends_run: bool = False  # the odometer chain changes at `z` (25.6)

    def unbounded(self, left_out: Mapping[int, Sources]) -> bool:
        """A charge without an upper limit: only lower bounds (25.3).

        `left_out` are the sources by index in `items`; a receipt has a limit.
        """
        return any(
            item.kind == CHARGE and item.lo == -INF
            and (item.wallbox is None or item.wallbox[0] == -INF)
            and (item.receipt is None or RECEIPT in left_out.get(i, NO_SOURCE))
            for i, item in enumerate(self.items)
        )  # fmt: skip


@dataclass(slots=True)
class Run:
    """The items between two fixed ends (ENE-25.6), for the sums of 30.3."""

    drop: float
    nodes: list[Node | None]
    parks: list[Park]
    limits: list[Band]
    spans: list[int]  # span of each item, counted from the start of the run
    reach: list[tuple[Band, Band]]
    rests: dict[int, Park]  # the parkings by index in `nodes`


def _band(lo: float, hi: float, shown: float) -> Anchor:
    lo, hi = max(lo, 0.0), min(hi, 100.0)
    return Anchor(lo, hi, min(max(shown, lo), hi))


class Builder:
    """Builds the chain of one vehicle from its rows."""

    def __init__(
        self,
        capacity: float,
        sessions: Mapping[int, SessionEnergy],
        free: Sequence[SessionRow],
        p: BalanceParams,
        receipts: Mapping[int, float] = MappingProxyType({}),
        left_out: Mapping[int, Sources] = MappingProxyType({}),
    ) -> None:
        self.point = capacity / 100  # kWh of one point (D-53)
        self.sessions = sessions
        self.free = free
        self.p = p
        self.receipts = receipts
        self.left_out = left_out
        self.gaps: list[tuple[int, int]] = []  # ENE-25.3, for 30.7
        self.assumed: list[tuple[int, int]] = []  # ENE-25.2

    # -- watches (ENE-24.3, ENE-25) ----------------------------------------
    def _climate(self, watch: Mapping[str, Any] | None) -> float:
        """The climate allowance in kWh."""
        if watch is None:
            return self.p.climate_unseen_max
        on = sum(b - a for a, b in watch.get("climate", ()))
        unseen = self.p.climate_unseen_max if watch.get("blind") else 0.0
        return self.p.climate_max * on / HOUR + unseen

    def standing(
        self, lo: int | None, hi: int | None, watch: Mapping[str, Any] | None
    ) -> float:
        """The upper limit of a parking in points (ENE-24.2)."""
        if lo is None or hi is None:
            return INF
        standby = self.p.standby_max * hours_between(lo, hi)
        return (standby + self._climate(watch)) / self.point

    def share(self, park: Park, lo: int, hi: int) -> float:
        """The part of a parking in [lo, hi], by the energy possible (34.2)."""
        seen = park.watch or {}
        blind = _within(seen.get("blind", ()), park.start, park.end)

        def possible(a: int, b: int) -> float:
            unseen = _within(seen.get("blind", ()), a, b) / blind if blind else 0.0
            return (
                self.p.standby_max * hours_between(a, b)
                + self.p.climate_max * _within(seen.get("climate", ()), a, b) / HOUR
                + self.p.climate_unseen_max * unseen
            )

        return possible(lo, hi) / possible(park.start, park.end)

    def _gaps(
        self, watch: Mapping[str, Any] | None, reported: float = 0.0
    ) -> tuple[bool, bool]:
        """Whether a charge is possible, or only assumed absent (25.2, 25.3).

        `reported` is the rise that a public charge explains (25.5), or a
        hidden one with a proof (40.5).
        """
        possible = assumed = False
        for lo, hi, before, after, soc_before, soc_after in (watch or {}).get(
            "gaps", ()
        ):
            if (
                before is not True
                and after is not True
                and soc_before is not None
                and soc_after is not None
                and soc_after <= soc_before + reported
            ):
                assumed = True
                self.assumed.append((lo, hi))
            else:
                possible = True
                self.gaps.append((lo, hi))
        return possible, assumed

    def watch_trip(self, node: Node) -> None:
        """Possible charges inside a trip, once its public charges are known."""
        possible, node.assumed = self._gaps(node.row.energy.get("trip"), node.reported)
        node.possible |= possible

    def watch_tail(self, node: Node) -> None:
        """Possible charges after the newest trip or charge, for ENE-30.7."""
        self._gaps(node.park)

    # -- nodes --------------------------------------------------------------
    def segment(self, row: SegmentRow) -> Node:
        """A trip or an unexplained distance with its anchors (23.1 to 23.3)."""
        p, e = self.p, row.energy
        km = (row.odo_end - row.odo_start) * km_per(row.unit)
        kind = UNEXPLAINED if row.cls == _UNALLOCATED else TRIP
        hi = (p.trip_energy_max * km + p.trip_start_max) / self.point
        if row.cls == COMBINED_SEGMENT:
            hi += self.standing(row.start_lo, row.end_hi, e.get("trip"))
        node = Node(kind, row, row.start_lo, row.start_hi, row.end_lo, row.end_hi, km)
        node.park = row.energy.get("park")
        node.limits = (0.0, hi)  # a trip never charges the battery
        departure = e.get("departure") or {}
        if (soc := departure.get("soc")) is not None:
            at, q = soc
            how, report = departure.get("kind"), departure.get("report")
            lo, up = q - 0.5, q + 0.5
            if how == "range" and report is not None:
                lo, up = min(q, report[1]) - 0.5, report[1] + 0.5
            elif how == "none":
                lo -= p.soc_settle
            node.begin = Mark(at, _band(lo, up, q))
        if (parked := e.get("parked")) is not None:
            at, q = parked
            node.end = Mark(at, _band(q - 0.5 - p.soc_settle, q + 0.5, q))
        return node

    def charge(self, row: ChargeRow) -> Node:
        """A charge; the start anchor of a reported one follows later."""
        p = self.p
        node = Node(
            CHARGE, row, row.start_lo, row.start_hi, row.end_lo, row.end_hi, 0.0
        )
        node.park = row.energy.get("park")
        left_out = self.left_out.get(row.charge_id, NO_SOURCE)
        node.leave_out(left_out)
        if RECEIPT not in left_out:
            node.receipt = self.receipt(row)
        node.entered = node.receipt is not None
        if row.kind == "imported_public":  # 25.5
            gain, stops = row.soc_gain, row.stop_count or 1
            node.limits = (
                (-INF, 0.0) if gain is None
                else (-float(gain + stops), -max(0.0, gain - stops))
            )  # fmt: skip
            return node
        session = self.sessions.get(row.session_id or 0)
        if session is not None:
            if session.conflict:
                node.flags.add("meter_conflict")
            if session.energy is not None and WALLBOX not in left_out:
                (lo, hi), (eta_lo, eta_hi) = session.energy, p.eta_ac
                node.wallbox = (
                    -INF if hi is None else -eta_hi * hi / self.point,
                    -eta_lo * lo / self.point,
                )
        if row.kind == "hidden":  # 25.4
            node.entered |= node.wallbox is not None
            node.limits = (-INF, 1.0 - row.soc_gain)
            if not node.proven:
                node.possible, node.no_value = True, "charging_possible"
            if session is None and any(
                s.start_hi <= row.end_hi
                and (s.end_hi is None or s.end_hi >= row.start_lo)
                for s in self.free
            ):
                node.flags.add("wallbox_candidate")
            return node
        self.charge_end(node)
        return node

    def receipt(self, row: ChargeRow) -> Band | None:
        """What the energy delivered by a station takes "from" the battery (40.2)."""
        kwh, p = self.receipts.get(row.charge_id), self.p
        if kwh is None:
            return None
        ac, dc = p.eta_ac, p.eta_dc
        unknown = ac[0], dc[1]
        eta_lo, eta_hi = {"ac": ac, "dc": dc}.get(row.charge_type or "", unknown)
        return (
            -eta_hi * (kwh + p.meter_tolerance) / self.point,
            -eta_lo * max(0.0, kwh - p.meter_tolerance) / self.point,
        )

    def _power(self, row: ChargeRow) -> float:
        floor = self.p.power_floor_ac if row.charge_type == "ac" else self.p.power_floor
        return floor if row.peak is None else max(floor, row.peak)

    def charge_end(self, node: Node, leaves: float = INF) -> None:
        """ENE-23.6 and 23.9; `leaves` is the first mileage increase after it.

        If the first observation not charging has that increase already,
        nothing reported the SoC at the end.
        """
        row, e, p, q = node.row, node.row.energy, self.p, node.row.soc_end
        if row.kind != "reported" or q is None:
            return
        lo, hi = q - 0.5, q + 0.5
        last, first_not = e.get("end") or (row.end_lo, row.end_hi)
        gap = first_not is None or last is None or first_not - last > p.charge_gap_max
        if gap or (first_not > last and leaves <= first_not + POLL_CLUSTER_US):
            node.no_value = "end_open"
            seen = e.get("last")
            if seen is None or row.end_hi is None:
                hi = INF  # cut to 100
            else:
                hi += self._power(row) * hours_between(seen[0], row.end_hi) / self.point
        limit = e.get("limit")
        if q >= p.soc_full:
            lo -= p.full_settle
            node.flags.add("near_full")
        elif limit is not None and q >= limit:
            node.flags.add("near_full")
        node.end = Mark(row.end_lo, _band(lo, hi, q))

    def charge_start(self, node: Node, trip: Node | None, inside: bool = False) -> None:
        """ENE-23.4 to 23.6; `trip` is the last one before the charge."""
        p, row, e = self.p, node.row, node.row.energy
        q0, q1, q2 = e.get("q0"), e.get("q1"), e.get("q2")
        if row.kind != "reported":
            return
        settled = -INF  # when the display has settled after the trip
        if trip is not None:
            settled = (node.start_hi if inside else trip.end_hi) + p.soc_lag
            if inside or min(row.end_hi or INF, q1[0] if q1 else INF) < settled:
                node.flags.add("start_unsettled")
                trip.flags.add("start_unsettled")
        if node.end is not None and (row.end_hi or INF) < settled:
            a = node.end.anchor  # not settled at the end either (23.6)
            early = a.lo - p.soc_settle - p.soc_unsettled
            node.end = Mark(node.end.at, _band(early, a.hi, a.shown))
        if q0 is None or q1 is None:
            return
        power = self._power(row)

        def reachable(q: Sequence[float]) -> float:
            """The lowest energy at the start that allows this SoC."""
            if row.start_lo is None:
                return 0.0
            return q[1] - 0.5 - power * hours_between(row.start_lo, q[0]) / self.point

        shown = min(q0[1], q1[1])
        lo, hi = reachable(q1), shown + 0.5
        if inside or q1[0] < settled:
            lo -= p.soc_settle + p.soc_unsettled
            if q2 is not None:
                lo, hi = max(lo, reachable(q2)), min(hi, q2[1] + 0.5)
                if row.charge_type == "ac" and row.peak and row.start_lo is not None:
                    middle = (row.start_lo + node.start_hi) / 2
                    shown = q2[1] - row.peak * hours_between(middle, q2[0]) / self.point
        node.begin = Mark(node.start_hi, _band(lo, hi, shown))

    def leaves(self, n: Node, following: Node) -> int:
        """The end of the parking after `n` (ENE-24.2).

        The evidence reaches to the first increase if climate control ran on
        after the departure report.
        """
        end = following.start_hi
        climate = (n.park or {}).get("climate", ())
        if following.kind != CHARGE and any(
            b > end - POLL_CLUSTER_US for _, b in climate
        ):
            end = max(end, following.row.first_increase_at)
        return end

    def public(self, node: Node, nodes: Sequence[Node]) -> bool:
        """ENE-25.5; whether the charge counts beside those of the recording."""
        row = node.row
        lo, hi = row.start_lo, row.end_hi
        own = [
            n for n in nodes
            if n.kind == CHARGE and n.start_hi < hi - MINUTE and n.end_lo > lo
        ]  # fmt: skip
        trips = [
            n for n in nodes if n.kind != CHARGE
            and n.row.first_increase_at < hi and n.row.last_increase_at > lo
        ]  # fmt: skip
        gain, stops = row.soc_gain, row.stop_count or 1
        if own:
            known = sum(n.row.soc_gain or 0 for n in own)
            if gain is None or known >= gain - stops:
                return False
        else:
            item = Item(CHARGE, *node.limits, receipt=node.receipt)
            known = node.limits if gain is not None else node.receipt
            if len(trips) != 1 or known is None:
                node.settle(*narrow(item))
            else:
                node.settle(node.limits, NO_SOURCE, receipt=False)
                trips[0].extra.append((item, node))
                trips[0].reported -= known[0]
                return True
        for n in trips:
            n.possible = True
            self.gaps.append((lo, hi))
        return not own

    # -- spans --------------------------------------------------------------
    def parking(self, n: Node, following: Node) -> tuple[Item, bool, bool]:
        """The parking between two nodes, with 25.2 and 25.3 for it."""
        p = self.p
        watch = n.park
        found = following.row.soc_gain if following.proven else 0.0  # 40.5
        possible, assumed = self._gaps(watch, found)
        rise = 0.0
        if n.end is not None and following.begin is not None:
            rise = max(0.0, following.begin.anchor.shown - n.end.anchor.shown)
            if rise > p.parked_rise_max:
                rise = 0.0  # a hidden charge
        end = self.leaves(n, following)
        hi = self.standing(n.end_lo, end, watch)
        hours = hours_between(n.end_lo or n.start_hi, end)
        weight = max(hours * p.standby_expected / 0.2, 0.001)
        return (
            Item(PARKING, -rise, max(hi, 0.0), weight),
            possible,
            assumed,
        )

    def spans(self, nodes: Sequence[Node]) -> list[Span]:
        """The items between the anchors that exist (ENE-23, "if it fails")."""
        result: list[Span] = []
        span = Span(nodes[0].begin)

        def close(mark: Mark) -> None:
            nonlocal span
            span.z = mark
            result.append(span)
            span = Span(mark)

        def possible() -> None:
            span.items.append(Item(CHARGE, -INF, 0.0))
            span.nodes.append(None)
            span.possible = True

        chain = None
        for i, n in enumerate(nodes):
            limits = n.limits
            if n.kind == CHARGE and n.row.kind == "reported" and None in (
                n.begin, n.end
            ):  # fmt: skip
                limits = (-INF, 0.0)  # 28.1: nothing known without the wallbox
            span.items.append(Item(n.kind, *limits, n.weight, n.wallbox, n.receipt))
            span.nodes.append(n)
            for item, inside in n.extra:
                span.inside[len(span.items)] = inside
                span.items.append(item)
                span.nodes.append(None)
            if n.possible:
                if n.kind == CHARGE:
                    span.possible = True
                else:
                    possible()
            span.assumed |= n.assumed
            if n.kind != CHARGE and n.row.source != MYSKODA:
                chain = n.row.chain
            if n.end is not None:
                close(n.end)
            if i + 1 == len(nodes):
                break
            following = nodes[i + 1]
            item, charged, assumed = self.parking(n, following)
            start = n.end_lo or n.start_hi
            if n.kind == CHARGE and n.row.kind == "hidden":
                start = n.end_hi or start  # the one before reaches to here
            end = max(start, self.leaves(n, following))
            span.parks[len(span.items)] = Park(start, end, n.park, n.end_lo is None)
            if following.kind == CHARGE:
                span.parks[len(span.items)].flags |= following.flags & {
                    "start_unsettled"
                }
            span.items.append(item)
            span.nodes.append(None)
            span.assumed |= assumed
            if charged:
                possible()
            if following.begin is not None:
                close(following.begin)
                result[-1].ends_run = (
                    following.kind != CHARGE
                    and following.row.source != MYSKODA
                    and chain is not None
                    and following.row.chain != chain
                )
        if span.items:
            result.append(span)
        return result


def in_order(segments: Iterable[SegmentRow]) -> list[SegmentRow]:
    """Segments in the order driven.

    By the odometer inside a chain; ranges of the export follow the odometer
    of the own chain that was running, as their times are those of the whole
    trip.
    """
    own = sorted((s for s in segments if s.source != MYSKODA),
                 key=lambda s: (s.first_increase_at, s.odo_start))  # fmt: skip
    epochs, names = [], []
    for s in own:
        if not names or names[-1] != s.chain:
            names.append(s.chain)
        epochs.append(len(names))
    times = [s.first_increase_at for s in own]

    def key(s: SegmentRow, epoch: int) -> tuple:
        return epoch, s.odo_start * km_per(s.unit), s.first_increase_at

    keyed = [(key(s, epoch), s) for s, epoch in zip(own, epochs, strict=True)]
    for s in segments:
        if s.source == MYSKODA:
            i = bisect_right(times, s.last_increase_at)
            keyed.append((key(s, epochs[i - 1] if i else 1), s))
    return [s for _, s in sorted(keyed, key=lambda x: x[0])]


def place_charges(
    trips: Sequence[Node], charges: Sequence[Node], builder: Builder
) -> list[Node]:
    """Trips and charges in one order.

    A charge reported up to `lag` before the last mileage increase follows
    the trip (TRP-11). One inside a trip, from the poll of the first increase
    on, has no place of its own: it becomes part of the interval of the trip,
    limited by its own SoC. Neither gets a point value (ENE-26.5).
    """
    lag = builder.p.boundary_lag
    result: list[Node] = []
    i = 0
    for c in sorted(charges, key=lambda c: c.start_hi):
        while i < len(trips) and c.start_hi > trips[i].row.last_increase_at - lag:
            result.append(trips[i])
            i += 1
        # In the vehicle's own time: the wallbox reports between two polls.
        seen = (c.row.energy.get("start") or (None, c.start_hi))[1]
        if i < len(trips) and seen >= trips[i].row.first_increase_at - POLL_CLUSTER_US:
            trip = trips[i]
            # When it arrived and left is unknown, so both are unsettled.
            builder.charge_end(c, -INF)
            builder.charge_start(c, trip, inside=True)
            limits = c.limits if c.row.kind == "hidden" else (-INF, 0.0)
            if c.begin is not None and c.end is not None:
                a, z = c.begin.anchor, c.end.anchor
                limits = (a.lo - z.hi, a.hi - z.lo)
                if c.wallbox is not None and not c.entered:
                    both = max(limits[0], c.wallbox[0]), min(limits[1], c.wallbox[1])
                    if both[0] <= both[1] + EPS:
                        limits = both
                    else:  # 29.4: the range of the SoC counts
                        c.leave_out(frozenset({WALLBOX}))
                        c.wallbox = None
            item = Item(CHARGE, *limits, 0.0, c.wallbox, c.receipt)
            trip.extra.append((item, c))
            trip.possible |= c.possible
            if c.proven:
                trip.reported += c.row.soc_gain
            trip.park = _joined(trip, c)
            if c.no_value in (None, "end_open"):
                c.no_value = "charge_bridged"
            c.flags.add("charge_bridged")
            if limits[1] == 0.0 and c.wallbox is not None:
                limits = c.wallbox
            if c.entered:  # until the solution, as without the receipt
                c.settle(*narrow(replace(item, receipt=None)), receipt=False)
            else:
                c.settle(limits, NO_SOURCE)
            continue
        result.append(c)
    return result + list(trips[i:])


def _joined(trip: Node, charge: Node) -> Mapping[str, Any] | None:
    """The evidence of the parking after a trip with a charge inside it.

    It is stored with the last item that began, which can be the charge.
    """
    own, more = trip.park, charge.park
    if own is None or more is None:
        return None
    start = trip.end_lo or trip.start_hi
    return {
        key: [*own.get(key, ()),
              *([max(x[0], start), *x[1:]] for x in more.get(key, ()) if x[1] > start)]
        for key in ("climate", "blind", "gaps")
    }  # fmt: skip


def _within(parts: Iterable[Sequence[float]], lo: float, hi: float) -> float:
    """The time of the parts inside [lo, hi]."""
    return sum(max(0.0, min(b, hi) - max(a, lo)) for a, b in parts)


def clipped(
    watch: Mapping[str, Any] | None, lo: float, hi: float
) -> Mapping[str, Any] | None:
    """The part of the evidence of climate control inside [lo, hi]."""
    if watch is None:
        return None
    return {
        key: [
            [max(a, lo), min(b, hi)] for a, b in watch.get(key, ()) if a < hi and b > lo
        ]
        for key in ("climate", "blind")
    }


def positive(limits: Band) -> Range:
    """Limits of a withdrawal as the range of what a charge brings."""
    lo, hi = limits
    return (None if hi == INF else -hi, None if lo == -INF else -lo)
