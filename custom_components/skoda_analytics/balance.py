"""Energy balance over the published rows (ENE-23 to ENE-33, ANA-08; D-52 to D-54).

Turns the rows of one published run into the chain of `energy.py` and its
solution into the results of `energy_model.py`. `compute` is a pure function of
the rows, the capacities and the time zone; only `async_read_rows` reads the
database, in pages (D-33).

Interpretations of `docs/spec-0.3.md` made here:

* ENE-25.6: ranges filled from the MyŠkoda export have a chain name of their
  own, but the same odometer; they are no change of the odometer chain.
* ENE-25.2: an unknown charging state at the edge of an unobserved part (an
  imported trip) does not speak for a charge; an unknown SoC there does.
* ENE-25.5: a public charge that the own recording covers with several legs
  and without a charge of its own can lie in any of them: 25.3 applies to all.
* ENE-28.2: if the missing step of the session before is unknown, W_lo is 0.
* ENE-23.11 also marks a newest trip that has no parked anchor yet.
"""

from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from .energy import (
    CHARGE,
    EPS,
    INF,
    PARKING,
    TRIP,
    UNEXPLAINED,
    Anchor,
    Band,
    Item,
    Solution,
    solve,
)
from .energy_model import (
    FLAGS,
    REASONS,
    ChargeEnergy,
    EnergyResult,
    HubEnergy,
    PeriodEnergy,
    Quantity,
    Range,
    TripEnergy,
)
from .segments import COMBINED_SEGMENT, CONTAINS_STOPS, HOUR, MINUTE, MYSKODA
from .segments import UNALLOCATED as _UNALLOCATED
from .start_distance import Basis, QualifiedRun, StartDistances, StartParams, rate

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from .db import Database
    from .runtime import Runtime

_KM: Final = {"km": 1.0, "mi": 1.609344}
_SUM_FLAGS: Final = ("provisional", "assumed_uncharged", "start_unsettled")


@dataclass(frozen=True, slots=True)
class BalanceParams:
    """Parameters of section 5 that affect only this computation."""

    soc_settle: float = 2.0  # PAR-52
    soc_full: float = 98.0  # PAR-53
    trip_recovery_max: float = 0.1  # PAR-54, kWh/km
    trip_energy_max: float = 0.6  # PAR-55, kWh/km
    trip_start_max: float = 3.0  # PAR-56, kWh
    standby_max: float = 0.020  # PAR-57, kW
    climate_max: float = 7.0  # PAR-58, kW
    charge_gap_max: int = 30 * MINUTE  # PAR-59
    standby_expected: float = 0.002  # PAR-60, kW
    point_min_drop: float = 2.0  # PAR-61
    trip_min_distance: float = 5.0  # PAR-62, km
    plausible_band: Band = (8.0, 40.0)  # PAR-63, kWh/100 km
    eta_ac: Band = (0.80, 0.98)  # PAR-64
    eta_min_gain: float = 10.0  # PAR-66
    power_tolerance: float = 0.20  # PAR-67
    period_min_distance: float = 20.0  # PAR-68, km
    power_floor_ac: float = 11.0  # PAR-69, kW
    power_floor: float = 200.0  # PAR-69, DC and unknown type
    meter_tolerance: float = 0.1  # PAR-70, kWh
    climate_unseen_max: float = 3.0  # PAR-71, kWh
    soc_unsettled: float = 3.0  # PAR-72
    full_settle: float = 2.0  # PAR-73
    soc_lag: int = 10 * MINUTE  # PAR-40
    boundary_lag: int = 10 * MINUTE  # PAR-36
    parked_rise_max: int = 2  # PAR-41: a larger rise is a hidden charge


# ------------------------------------------------------------------- rows


class SegmentRow(NamedTuple):
    """A published segment; `energy` is its evidence (ANA-08.1)."""

    segment_id: int
    vehicle_id: str
    cls: str
    source: str
    unit: str
    chain: str
    odo_start: float
    odo_end: float
    start_lo: int | None
    start_hi: int
    end_lo: int | None
    end_hi: int | None
    flags: int
    first_increase_at: int
    last_increase_at: int
    energy: dict[str, Any]


class ChargeRow(NamedTuple):
    """A published charging segment."""

    charge_id: int
    vehicle_id: str
    kind: str
    charge_type: str | None
    session_id: int | None
    start_lo: int | None
    start_hi: int | None
    end_lo: int | None
    end_hi: int | None
    soc_end: int | None
    soc_gain: int | None
    stop_count: int | None
    peak: float | None
    energy: dict[str, Any]


class SessionRow(NamedTuple):
    """A published wallbox session."""

    session_id: int
    link: str
    start_lo: int
    start_hi: int
    end_lo: int | None
    end_hi: int | None
    energy: dict[str, Any]


@dataclass(slots=True)
class Rows:
    """All rows of one published run."""

    run_id: int
    algorithm_version: int = 0
    segments: list[SegmentRow] = field(default_factory=list)
    charges: list[ChargeRow] = field(default_factory=list)
    sessions: list[SessionRow] = field(default_factory=list)


_TABLES: Final = (
    (
        "segments",
        SegmentRow,
        "segment",
        "segment_id",
        "segment_id, vehicle_id, class, source, unit, chain, odo_start, odo_end,"
        " start_lo, start_hi, end_lo, end_hi, flags, first_increase_at,"
        " last_increase_at, evidence",
    ),
    (
        "charges",
        ChargeRow,
        "charging_segment",
        "charge_id",
        "charge_id, vehicle_id, kind, charge_type, session_id, start_lo, start_hi,"
        " end_lo, end_hi, soc_end, soc_gain, stop_count, peak_power_kw, evidence",
    ),
    (
        "sessions",
        SessionRow,
        "wallbox_session",
        "session_id",
        "session_id, link, start_lo, start_hi, end_lo, end_hi, evidence",
    ),
)


def _published(db: Database) -> int:
    (run,) = db.conn.execute(
        "SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'eval_published_run'"
    ).fetchone()
    return run


async def async_read_rows(runtime: Runtime, algorithm_version: int) -> Rows | None:
    """The rows of the published run, or None if it changed meanwhile."""
    run_id = await runtime.async_query(_published)
    rows = Rows(run_id, algorithm_version)
    limit = runtime.params.eval_page_rows
    for name, row_type, table, key, columns in _TABLES:
        sql = f"SELECT {columns} FROM {table} WHERE {key} > ? ORDER BY {key} LIMIT ?"  # noqa: S608
        target: list = getattr(rows, name)
        while True:
            after = target[-1][0] if target else 0
            page = await runtime.async_query(
                lambda db, s=sql, a=after: db.conn.execute(s, (a, limit)).fetchall()
            )
            target += [row_type(*r[:-1], json.loads(r[-1]).get("energy")
                                or {}) for r in page]  # fmt: skip
            if len(page) < limit:
                break
    return rows if await runtime.async_query(_published) == run_id else None


# ---------------------------------------------------------------- wallbox


@dataclass(frozen=True, slots=True)
class _Session:
    """Wallbox energy W of a session in kWh; None without one (ENE-28)."""

    energy: Range | None
    conflict: bool = False


def session_energy(row: SessionRow, p: BalanceParams) -> _Session:
    """W_lo and W_hi, extended to the total counter (ENE-28.2 to 28.4)."""
    e = row.energy
    first, high, peak = e.get("first"), e.get("high"), e.get("peak")
    start, end = e.get("counter") or (None, None)
    meter = None if start is None or end is None or end < start else end - start
    if high is None:
        return _Session(None if meter is None else (meter, meter))
    if e.get("reset"):
        base = step = 0.0
    elif first is None:
        return _Session(None)
    else:
        base, step = first[1], e.get("missing")
    gained = high[1] - base
    lo = 0.0 if step is None else max(0.0, gained - step)
    hi = None
    if peak is not None and row.end_hi is not None:
        hi = max(lo, gained + peak * max(0, row.end_hi - high[0]) / HOUR)
    conflict = False
    if meter is not None:
        if meter < lo - p.meter_tolerance - EPS:
            lo, conflict = meter, True
        elif hi is not None and meter > hi + p.meter_tolerance + EPS:
            hi, conflict = meter, True
    return _Session((lo, hi), conflict)


def _hub(sessions: Sequence[SessionRow], energy: Mapping[int, _Session]) -> HubEnergy:
    """Energy without a vehicle and outside of sessions (ENE-28.5, 28.6)."""
    free = [energy[s.session_id].energy for s in sessions if s.link != "linked"]
    known = [w for w in free if w is not None]
    lo, hi = _add(known) or (0.0, 0.0)
    outside = None
    ordered = sorted(sessions, key=lambda s: s.start_hi)
    for a, b in zip(ordered, ordered[1:], strict=False):
        end = (a.energy.get("counter") or (None, None))[1]
        start = (b.energy.get("counter") or (None, None))[0]
        if end is not None and start is not None:
            outside = (outside or 0.0) + max(0.0, start - end)
    return HubEnergy(Quantity(lo, lo, hi), outside)


def _add(ranges: Iterable[Range]) -> Range | None:
    """The sum of ranges; a missing bound makes that bound of the sum missing."""
    lo: float | None = 0.0
    hi: float | None = 0.0
    n = 0
    for n, (a, b) in enumerate(ranges, 1):  # noqa: B007 - counts
        lo = None if lo is None or a is None else lo + a
        hi = None if hi is None or b is None else hi + b
    return (lo, hi) if n else None


# ------------------------------------------------------------------ chain


@dataclass(frozen=True, slots=True)
class _Mark:
    """An anchor with its kind (ENE-23)."""

    kind: str  # departure, app, parked, charge_start, charge_end
    at: int | None
    anchor: Anchor


_OPEN: Final = Anchor(0.0, 100.0, 50.0)


@dataclass(slots=True, eq=False)
class _Node:
    """A trip, an unexplained distance or a charge in the order of time."""

    kind: str
    row: Any
    start_lo: int | None
    start_hi: int
    end_lo: int | None
    end_hi: int | None
    km: float = 0.0
    begin: _Mark | None = None
    end: _Mark | None = None
    limits: Band = (-INF, INF)  # points taken from the battery
    wallbox: Band | None = None
    extra: list[Item] = field(default_factory=list)  # charges inside a trip
    possible: bool = False  # ENE-25.3 inside the trip
    possible_after: bool = False  # ENE-25.3 in the parking after it
    assumed: bool = False
    no_value: str | None = None  # reason why a charge has no point value
    flags: set[str] = field(default_factory=set)
    start_km: float = 0.0
    # Results in points
    reason: str | None = None
    range: Range = (None, None)
    value: float | None = None  # ENE-27.3, shown or not
    run: int | None = None

    @property
    def weight(self) -> float:
        """The share in the distribution (ENE-27.2), in km."""
        return max(self.km + self.start_km, 0.001)


@dataclass(slots=True)
class _Span:
    """The items between two neighbouring anchors; a mark may be missing."""

    a: _Mark | None
    z: _Mark | None = None
    items: list[Item] = field(default_factory=list)
    nodes: list[_Node | None] = field(default_factory=list)
    possible: bool = False
    assumed: bool = False
    ends_run: bool = False  # the odometer chain changes at `z` (25.6)

    @property
    def unbounded(self) -> bool:
        """A charge without an upper limit: only lower bounds (25.3)."""
        return any(i.kind == CHARGE and i.lo == -INF and i.wallbox is None
                   for i in self.items)  # fmt: skip


@dataclass(slots=True)
class _Run:
    """The items between two fixed ends (ENE-25.6), for the sums of 30.3."""

    drop: float
    nodes: list[_Node | None]
    limits: list[Band]
    spans: list[int]  # span of each item, counted from the start of the run
    reach: list[tuple[Band, Band]]
    first: int = 0  # earliest and latest upper start bound of its trips
    last: int = 0


def _band(lo: float, hi: float, shown: float) -> Anchor:
    lo, hi = max(lo, 0.0), min(hi, 100.0)
    return Anchor(lo, hi, min(max(shown, lo), hi))


class _Builder:
    """Builds the chain of one vehicle from its rows."""

    def __init__(
        self,
        capacity: float,
        sessions: Mapping[int, _Session],
        free: Sequence[SessionRow],
        p: BalanceParams,
    ) -> None:
        self.point = capacity / 100  # kWh of one point (D-53)
        self.sessions = sessions
        self.free = free
        self.p = p
        self.gaps: list[tuple[int, int]] = []  # ENE-25.3, for 30.7

    # -- watches (ENE-24.3, ENE-25) ----------------------------------------
    def _climate(self, watch: Mapping[str, Any] | None) -> float:
        """The climate allowance in kWh."""
        if watch is None:
            return self.p.climate_unseen_max
        on = sum(b - a for a, b in watch.get("climate", ()))
        unseen = self.p.climate_unseen_max if watch.get("blind") else 0.0
        return self.p.climate_max * on / HOUR + unseen

    def _standing(
        self, lo: int | None, hi: int | None, watch: Mapping[str, Any] | None
    ) -> float:
        """The upper limit of a parking in points (ENE-24.2)."""
        if lo is None or hi is None:
            return INF
        standby = self.p.standby_max * max(0, hi - lo) / HOUR
        return (standby + self._climate(watch)) / self.point

    def _gaps(self, watch: Mapping[str, Any] | None) -> tuple[bool, bool]:
        """Whether a charge is possible, or only assumed absent (25.2, 25.3)."""
        possible = assumed = False
        for lo, hi, before, after, soc_before, soc_after in (watch or {}).get(
            "gaps", ()
        ):
            if (
                before is not True
                and after is not True
                and soc_before is not None
                and soc_after is not None
                and soc_after <= soc_before
            ):
                assumed = True
            else:
                possible = True
                self.gaps.append((lo, hi))
        return possible, assumed

    def watch_tail(self, node: _Node) -> None:
        """Possible charges after the newest trip or charge, for ENE-30.7."""
        self._gaps(node.row.energy.get("park"))

    # -- nodes --------------------------------------------------------------
    def segment(self, row: SegmentRow) -> _Node:
        """A trip or an unexplained distance with its anchors (23.1 to 23.3)."""
        p, e = self.p, row.energy
        km = (row.odo_end - row.odo_start) * _KM.get(row.unit, 1.0)
        kind = UNEXPLAINED if row.cls == _UNALLOCATED else TRIP
        hi = (p.trip_energy_max * km + p.trip_start_max) / self.point
        if row.cls == COMBINED_SEGMENT:
            hi += self._standing(row.start_lo, row.end_hi, e.get("trip"))
        node = _Node(kind, row, row.start_lo, row.start_hi, row.end_lo, row.end_hi, km)
        node.limits = (-p.trip_recovery_max * km / self.point, hi)
        node.possible, node.assumed = self._gaps(e.get("trip"))
        departure = e.get("departure") or {}
        if (soc := departure.get("soc")) is not None:
            at, q = soc
            how, report = departure.get("kind"), departure.get("report")
            lo, up = q - 0.5, q + 0.5
            if how == "range" and report is not None:
                lo, up = min(q, report[1]) - 0.5, report[1] + 0.5
            elif how == "none":
                lo -= p.soc_settle
            kind = "app" if how == "app" else "departure"
            node.begin = _Mark(kind, at, _band(lo, up, q))
        if (parked := e.get("parked")) is not None:
            at, q = parked
            node.end = _Mark("parked", at, _band(q - 0.5 - p.soc_settle, q + 0.5, q))
        return node

    def charge(self, row: ChargeRow) -> _Node:
        """A reported or hidden charge; the start anchor follows later."""
        p, e = self.p, row.energy
        start_hi = next(
            t for t in (row.start_hi, row.start_lo, row.end_lo, row.end_hi, 0)
            if t is not None
        )  # fmt: skip
        node = _Node(CHARGE, row, row.start_lo, start_hi, row.end_lo, row.end_hi)
        if row.kind == "hidden":  # 25.4
            node.limits = (-INF, 1.0 - (row.soc_gain or 1))
            node.possible, node.no_value = True, "charging_possible"
            if any(
                s.start_hi <= (row.end_hi or start_hi)
                and (s.end_hi is None or s.end_hi >= (row.start_lo or start_hi))
                for s in self.free
            ):
                node.flags.add("wallbox_candidate")
            return node
        session = self.sessions.get(row.session_id or 0)
        if session is not None:
            if session.conflict:
                node.flags.add("meter_conflict")
            if session.energy is not None:
                (lo, hi), (eta_lo, eta_hi) = session.energy, p.eta_ac
                node.wallbox = (
                    -INF if hi is None else -eta_hi * hi / self.point,
                    -eta_lo * (lo or 0.0) / self.point,
                )
        if row.soc_end is not None:
            self._charge_end(node, row, e)
        return node

    def _power(self, row: ChargeRow) -> float:
        floor = self.p.power_floor_ac if row.charge_type == "ac" else self.p.power_floor
        return max(floor, row.peak or 0.0)

    def _charge_end(self, node: _Node, row: ChargeRow, e: Mapping[str, Any]) -> None:
        """ENE-23.6 and 23.9."""
        p, q = self.p, row.soc_end
        lo, hi = q - 0.5, q + 0.5
        last, first_not = e.get("end") or (row.end_lo, row.end_hi)
        if first_not is None or last is None or first_not - last > p.charge_gap_max:
            node.no_value = "end_open"
            seen = e.get("last")
            if seen is None or row.end_hi is None:
                hi = 100.0
            else:
                hours = max(0, row.end_hi - seen[0]) / HOUR
                hi += self._power(row) * hours / self.point
        limit = e.get("limit")
        if q >= p.soc_full:
            lo -= p.full_settle
            node.flags.add("near_full")
        elif limit is not None and q >= limit:
            node.flags.add("near_full")
        node.end = _Mark("charge_end", row.end_hi, _band(lo, hi, q))

    def charge_start(self, node: _Node, before: _Node | None) -> None:
        """ENE-23.4 and 23.5; `before` is the item before the charge."""
        p, row, e = self.p, node.row, node.row.energy
        q0, q1, q2 = e.get("q0"), e.get("q1"), e.get("q2")
        if row.kind != "reported" or q0 is None or q1 is None:
            return
        power = self._power(row)

        def reachable(q: Sequence[float]) -> float:
            """The lowest energy at the start that allows this SoC."""
            if row.start_lo is None:
                return 0.0
            return q[1] - 0.5 - power * max(0, q[0] - row.start_lo) / HOUR / self.point

        shown = min(q0[1], q1[1])
        lo, hi = reachable(q1), shown + 0.5
        if (
            before is not None
            and before.kind != CHARGE
            and before.end_hi is not None
            and q1[0] < before.end_hi + p.soc_lag
        ):
            node.flags.add("start_unsettled")
            before.flags.add("start_unsettled")
            lo -= p.soc_settle + p.soc_unsettled
            if q2 is not None:
                lo, hi = max(lo, reachable(q2)), min(hi, q2[1] + 0.5)
                if row.charge_type == "ac" and row.peak and row.start_lo is not None:
                    middle = (row.start_lo + node.start_hi) / 2
                    hours = max(0.0, q2[0] - middle) / HOUR
                    shown = q2[1] - row.peak * hours / self.point
        node.begin = _Mark("charge_start", node.start_hi, _band(lo, hi, shown))

    def public(self, row: ChargeRow, nodes: Sequence[_Node]) -> bool:
        """ENE-25.5; whether the charge counts beside those of the recording."""
        lo, hi = row.start_lo or 0, row.end_hi or 0
        inside = [n for n in nodes if n.start_hi < hi - MINUTE
                  and (n.end_lo or n.start_hi) > lo] if hi else []  # fmt: skip
        own = [n for n in inside if n.kind == CHARGE]
        trips = [
            n for n in nodes if n.kind != CHARGE
            and n.row.first_increase_at < hi and n.row.last_increase_at > lo
        ]  # fmt: skip
        gain, stops = row.soc_gain, row.stop_count or 1
        if own:
            known = sum(n.row.soc_gain or 0 for n in own)
            if gain is None or known >= gain - stops:
                return False
        elif len(trips) == 1 and gain is not None:
            trips[0].extra.append(
                Item(CHARGE, -float(gain + stops), -max(0.0, gain - stops))
            )
            return True
        for n in trips:
            n.possible = True
            n.possible_after |= n is not trips[-1]
            self.gaps.append((lo, hi))
        return not own

    # -- spans --------------------------------------------------------------
    def parking(self, n: _Node, following: _Node) -> tuple[Item, bool, bool]:
        """The parking between two nodes, with 25.2 and 25.3 for it."""
        p = self.p
        watch = n.row.energy.get("park")
        possible, assumed = self._gaps(watch)
        rise = 0.0
        if n.end is not None and following.begin is not None:
            rise = following.begin.anchor.shown - n.end.anchor.shown
            rise = rise if 0 < rise <= p.parked_rise_max else 0.0
        hi = self._standing(n.end_lo, following.start_hi, watch)
        hours = max(0, following.start_hi - (n.end_lo or n.start_hi)) / HOUR
        weight = max(hours * p.standby_expected / 0.2, 0.001)
        return (
            Item(PARKING, -rise, max(hi, 0.0), weight),
            possible or n.possible_after,
            assumed,
        )

    def spans(self, nodes: Sequence[_Node]) -> list[_Span]:
        """The items between the anchors that exist (ENE-23, "if it fails")."""
        result: list[_Span] = []
        span = _Span(nodes[0].begin)

        def close(mark: _Mark) -> None:
            nonlocal span
            span.z = mark
            result.append(span)
            span = _Span(mark)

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
            span.items.append(Item(n.kind, *limits, n.weight, n.wallbox))
            span.nodes.append(n)
            for item in n.extra:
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


def _order(segments: Iterable[SegmentRow]) -> list[SegmentRow]:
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
        return epoch, s.odo_start * _KM.get(s.unit, 1.0), s.first_increase_at

    keyed = [(key(s, epoch), s) for s, epoch in zip(own, epochs, strict=True)]
    for s in segments:
        if s.source == MYSKODA:
            i = bisect_right(times, s.last_increase_at)
            keyed.append((key(s, epochs[i - 1] if i else 1), s))
    return [s for _, s in sorted(keyed, key=lambda x: x[0])]


def _place(trips: Sequence[_Node], charges: Sequence[_Node], lag: int) -> list[_Node]:
    """Trips and charges in one order.

    A charge reported up to `lag` before the last mileage increase follows
    the trip (TRP-11). One inside a trip has no place of its own: it becomes
    part of the interval of the trip, limited by its own SoC.
    """
    result: list[_Node] = []
    i = 0
    for c in sorted(charges, key=lambda c: c.start_hi):
        while i < len(trips) and c.start_hi > trips[i].row.last_increase_at - lag:
            result.append(trips[i])
            i += 1
        if i < len(trips) and c.start_hi > trips[i].row.first_increase_at:
            trip = trips[i]
            limits = c.limits if c.row.kind == "hidden" else (-INF, 0.0)
            if c.begin is not None and c.end is not None:
                a, z = c.begin.anchor, c.end.anchor
                limits = (a.lo - z.hi, a.hi - z.lo)
            trip.extra.append(Item(CHARGE, *limits, 0.0, c.wallbox))
            trip.possible |= c.possible
            c.no_value = c.no_value or "charge_bridged"
            c.flags.add("charge_bridged")
            if limits[1] == 0.0 and c.wallbox is not None:
                limits = c.wallbox
            if limits != (-INF, 0.0):
                c.range = _positive(limits)
            continue
        result.append(c)
    return result + list(trips[i:])


def _positive(limits: Band) -> Range:
    """Limits of a withdrawal as the range of what a charge brings."""
    lo, hi = limits
    return (None if hi == INF else -hi, None if lo == -INF else -lo)


# ---------------------------------------------------------------- vehicle


class Vehicle:
    """The balance of one vehicle (`energy_model.VehicleEnergy`)."""

    def __init__(
        self,
        rows: Rows,
        vehicle_id: str,
        capacity: float,
        sessions: Mapping[int, _Session],
        tz: ZoneInfo,
        p: BalanceParams,
    ) -> None:
        self.capacity = capacity
        self._p = p
        self._point = capacity / 100
        self._sessions = sessions
        free = [s for s in rows.sessions if s.link != "linked"]
        builder = _Builder(capacity, sessions, free, p)
        trips = [
            builder.segment(s)
            for s in _order([s for s in rows.segments if s.vehicle_id == vehicle_id])
        ]
        mine = [c for c in rows.charges if c.vehicle_id == vehicle_id]
        charges = [builder.charge(c) for c in mine if c.kind != "imported_public"]
        for c in charges:  # a charge inside a trip needs its anchors at once
            builder.charge_start(c, None)
        self._nodes = _place(trips, charges, p.boundary_lag)
        self._trips = trips
        self._charges = charges
        self._public = [
            (c, builder.public(c, [*trips, *charges]))
            for c in mine if c.kind == "imported_public"
        ]  # fmt: skip
        for before, n in zip(self._nodes, self._nodes[1:], strict=False):
            if n.kind == CHARGE:
                builder.charge_start(n, before)
            elif before.kind == CHARGE and "near_full" in before.flags:
                n.flags.add("near_full")
        self._runs: list[_Run] = []
        self.conflicts = 0
        if self._nodes:
            spans = builder.spans(self._nodes)
            builder.watch_tail(self._nodes[-1])
            self._weigh(spans, tz)
            self._solve(spans)
        self._gaps = builder.gaps
        self._finish()
        params = StartParams()
        self._estimates = self._estimate(params)
        self.trips = {n.row.segment_id: self._trip(n) for n in trips}
        self.charges = {n.row.charge_id: self._charge(n) for n in charges} | {
            c.charge_id: self._public_charge(c, counts) for c, counts in self._public
        }
        self.source_conflicts = sum("source_conflict" in n.flags for n in charges)
        qualified = [n for n in trips if n.kind == TRIP and n.value is not None]
        km = sum(n.km for n in qualified)
        assumed = sum(n.km for n in qualified if "assumed_uncharged" in n.flags)
        self.assumed_share = assumed / km if km else None

    # -- solution -----------------------------------------------------------
    @staticmethod
    def _split(spans: Sequence[_Span]) -> list[list[_Span]]:
        """Chains: cut after a possible charge and at a missing outer anchor."""
        chains: list[list[_Span]] = [[]]
        for s in spans:
            if s.a is None or s.z is None:
                chains += [[s], []]
                continue
            chains[-1].append(s)
            if s.possible:
                chains.append([])
        return [c for c in chains if c]

    def _weigh(self, spans: Sequence[_Span], tz: ZoneInfo) -> None:
        """Set the start distances (ENE-33) and the weights of the trips."""
        basis = []
        for chain in self._split(spans):
            single = [
                (k, s)
                for k, s in enumerate(chain)
                if len(s.items) == 1
                and s.items[0].kind == TRIP
                and s.a is not None
                and s.z is not None
                and s.a.kind in ("departure", "app")
                and s.z.kind == "parked"
                and s.a.anchor.shown < self._p.soc_full
                and s.nodes[0].row.cls != COMBINED_SEGMENT  # type: ignore[union-attr]
            ]
            if not single:
                continue
            # Conflicts do not depend on the weights.
            conflict = _solve(chain, values=False).conflict
            for k, s in single:
                node = s.nodes[0]
                if k in conflict or node is None:
                    continue
                drop = s.a.anchor.shown - s.z.anchor.shown  # type: ignore[union-attr]
                basis.append(
                    Basis(
                        s.z.at or node.end_hi or node.start_hi,  # type: ignore[union-attr]
                        node.km,
                        drop * self._point,
                        _temperature(node),
                        _starts(node),
                    )
                )
        distances = StartDistances(basis, self._point, tz)
        for s in spans:
            for i, node in enumerate(s.nodes):
                if node is not None and node.kind == TRIP:
                    node.start_km = distances.km(
                        node.start_hi, _temperature(node), _starts(node)
                    )
                    s.items[i] = replace(s.items[i], weight=node.weight)

    def _solve(self, spans: Sequence[_Span]) -> None:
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
            for n in tail:
                n.flags.add("provisional")

    def _span(self, k: int, span: _Span, solution: Solution) -> None:
        charged = any(i.kind == CHARGE for i in span.items)
        for i, node in enumerate(span.nodes):
            if node is None:
                continue
            if k in solution.conflict:
                node.reason = "conflict"
                continue
            if (k, i) in solution.source_conflict:
                node.flags.add("source_conflict")
            if span.assumed and node.kind != CHARGE:
                node.flags.add("assumed_uncharged")
            lo, hi = solution.ranges[k][i] or (0.0, 0.0)
            alone = len(span.items) == 1 and None not in (span.a, span.z)
            if node.kind == CHARGE:
                self._charge_range(node, (lo, hi), span, alone)
                if alone and node.no_value is None:
                    node.value = _minus(solution.values[k][i])
                continue
            node.range = (lo, None if span.unbounded or hi == INF else hi)
            if span.possible:
                node.reason = "charging_possible"
            elif charged:
                node.reason = "charge_bridged"
                node.flags.add("charge_bridged")
            elif span.a is None or span.z is None:
                node.reason = "no_anchor"

    @staticmethod
    def _charge_range(node: _Node, limits: Band, span: _Span, alone: bool) -> None:
        if not alone and any(n is not None and n.kind != CHARGE for n in span.nodes):
            node.flags.add("charge_bridged")
        known = node.wallbox is not None or alone or node.row.kind == "hidden"
        if known and "source_conflict" in node.flags and not alone:
            known = False
        if known:
            node.range = _positive(limits)
            if node.row.kind == "hidden" or (
                not alone and node.wallbox is not None and node.wallbox[0] == -INF
            ):
                node.range = (node.range[0], None)
        if node.no_value is None and not alone:
            node.no_value = "no_anchor"

    def _run(self, chain: list[_Span], solution: Solution, a: int, z: int) -> None:
        marks = [chain[0].a, *(s.z for s in chain)]
        drop = marks[a].anchor.shown - marks[z].anchor.shown  # type: ignore[union-attr]
        run = _Run(drop, [], [], [], [])
        assumed = any(s.assumed for s in chain[a:z])
        for k in range(a, z):
            for i, (item, node) in enumerate(
                zip(chain[k].items, chain[k].nodes, strict=True)
            ):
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
        starts = [n.start_hi for n in run.nodes if n is not None]
        run.first, run.last = min(starts, default=0), max(starts, default=-1)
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
    def _soc_range(n: _Node) -> Range:
        """What a charge brought by its own anchors, in points."""
        if n.begin is None or n.end is None:
            return None, None
        a, z = n.begin.anchor, n.end.anchor
        return z.lo - a.hi, z.hi - a.lo

    # -- estimates (ENE-32) -------------------------------------------------
    def _estimate(self, params: StartParams) -> dict[int, float]:
        """An estimate in kWh for every trip that the runs allow one for."""
        runs: list[QualifiedRun] = []
        number: dict[int, int] = {}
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
                    sum(n.value or 0.0 for n in trips) * self._point,
                )
            )
        result = {}
        for n in self._trips:
            if n.kind != TRIP:
                continue
            own = None if n.run is None else number.get(n.run)
            c = rate(n.start_hi, own, runs, params)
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

    def _consumption(self, n: _Node) -> float | None:
        """ENE-27.5, kWh/100 km."""
        if (
            n.kind != TRIP
            or n.value is None
            or n.reason is not None
            or n.km < self._p.trip_min_distance - EPS
        ):
            return None
        return 100 * n.value * self._point / n.km

    def _trip(self, n: _Node) -> TripEnergy:
        shown = n.value is not None and n.reason is None
        estimate = None if shown else self._estimates.get(n.row.segment_id)
        method = None
        if shown:
            movers = sum(m is not None for m in self._runs[n.run or 0].nodes)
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
        )

    def _charge(self, n: _Node) -> ChargeEnergy:
        session = self._sessions.get(n.row.session_id or 0)
        wallbox = None if session is None else session.energy
        anchored = n.begin is not None and n.end is not None
        source = None
        if n.reason != "conflict" and n.range != (None, None):
            if anchored:
                narrowed = wallbox is not None and "source_conflict" not in n.flags
                source = "soc+wallbox" if narrowed else "soc"
            else:
                source = "soc" if n.row.kind == "hidden" else "wallbox"
        return ChargeEnergy(
            self._kwh(n.value),
            self._kwh(n.range[0]),
            self._kwh(n.range[1]),
            source,
            wallbox,
            self._efficiency(n, wallbox),
            n.reason or (n.no_value if n.value is None else None),
            _flags(n.flags),
        )

    def _efficiency(self, n: _Node, wallbox: Range | None) -> Range | None:
        """ENE-28.7, from the SoC range alone."""
        lo, hi = self._soc_range(n)
        gain = n.row.soc_gain
        if wallbox is None or None in (lo, hi, gain) or gain < self._p.eta_min_gain:
            return None
        w_lo, w_hi = wallbox
        return (
            self._point * lo / w_hi if w_hi else None,
            self._point * hi / w_lo if w_lo else None,
        )

    def _public_charge(self, row: ChargeRow, counts: bool) -> ChargeEnergy:
        """ENE-25.5: a stop inside an app trip has only the reported gain."""
        if not counts or row.soc_gain is None:
            return ChargeEnergy(reason="no_anchor")
        stops = row.stop_count or 1
        return ChargeEnergy(
            None,
            self._kwh(max(0.0, row.soc_gain - stops)),
            self._kwh(row.soc_gain + stops),
            "soc",
            reason="no_anchor",
        )

    # -- sums (ENE-30) ------------------------------------------------------
    def total(self) -> PeriodEnergy:
        """The sums of all time."""
        return self.period(-(2**62), 2**62, True)

    def period(self, start: int, end: int, has_evidence: bool) -> PeriodEnergy:
        """The sums of [start, end) in µs UTC."""
        mine = [n for n in self._trips if start <= n.start_hi < end]
        trips = [n for n in mine if n.kind == TRIP]
        qualified = [n for n in trips if n.value is not None]
        km = sum(n.km for n in qualified)
        known = sum(n.km for n in mine)
        value = lo = hi = reason = None
        estimated = [
            self._estimates.get(n.row.segment_id) for n in trips if n.value is None
        ]
        if qualified:
            lo, hi = self._sum_range(start, end)
            drop = sum(self._runs[r].drop for r in {n.run for n in qualified})
            if drop >= self._p.point_min_drop - EPS:
                value = self._point * sum(n.value for n in qualified)
            else:
                reason = "below_resolution"
                estimated = [self._estimates.get(n.row.segment_id) for n in trips]
        elif not mine and has_evidence:
            value = lo = hi = 0.0
        elif trips:
            reasons = {n.reason for n in trips}
            reason = next((r for r in REASONS if r in reasons), None)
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
        )

    def _charging(
        self, start: int, end: int, has_evidence: bool
    ) -> tuple[Quantity, Range | None, int, tuple[str, ...]]:
        """ENE-30.4 and 30.7, and the assigned wallbox energy."""
        charges = [n for n in self._charges if start <= n.start_hi < end]
        public = sum(
            counts and start <= (c.start_hi or c.start_lo or 0) < end
            for c, counts in self._public
        )
        valued = [n for n in charges if n.value is not None]
        flags = _flags({f for n in valued for f in n.flags if f in _SUM_FLAGS})
        wallbox = _add(
            w.energy
            for n in charges
            if (w := self._sessions.get(n.row.session_id or 0)) and w.energy
        )
        total = Quantity()
        if valued:
            lo, hi = _add(n.range for n in valued) or (None, None)
            value = sum(n.value for n in valued)
            total = Quantity(self._kwh(value), self._kwh(lo), self._kwh(hi))
        elif not charges and not public:
            watched = has_evidence or (
                bool(self._nodes) and self._nodes[0].start_hi <= start
            )
            if watched and not any(a < end and b > start for a, b in self._gaps):
                total = Quantity(0.0, 0.0, 0.0)
        return total, wallbox, len(charges) + public - len(valued), flags

    def _sum_range(self, start: int, end: int) -> Range:
        """ENE-30.3: each unbroken series of trips from its outer anchors."""
        lo = hi = 0.0
        for run in self._runs:
            if run.last < start or run.first >= end:
                continue
            series: list[int] = []
            for i, n in enumerate(run.nodes):
                if n is None or n.kind != TRIP:
                    continue
                if start <= n.start_hi < end:
                    series.append(i)
                elif series:
                    a, b = _series(run, series)
                    lo, hi, series = lo + a, hi + b, []
            if series:
                a, b = _series(run, series)
                lo, hi = lo + a, hi + b
        return lo * self._point, hi * self._point


def _series(run: _Run, series: Sequence[int]) -> Band:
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
    ranges = [run.nodes[i].range for i in series]  # type: ignore[union-attr]
    return max(lo, sum(r[0] for r in ranges)), min(hi, sum(r[1] for r in ranges))


def _solve(chain: Sequence[_Span], values: bool = True) -> Solution:
    marks = [chain[0].a, *(s.z for s in chain)]
    return solve(
        [_OPEN if m is None else m.anchor for m in marks],
        [s.items for s in chain],
        [k + 1 for k, s in enumerate(chain) if s.ends_run],
        values,
    )


def _temperature(node: _Node) -> float | None:
    point = node.row.energy.get("temp")
    return None if point is None else point[1]


def _starts(node: _Node) -> int:
    """ENE-33.1: a journey of the export with stops counts as two starts."""
    row = node.row
    return 2 if row.source == MYSKODA and row.flags & CONTAINS_STOPS else 1


def _minus(value: float | None) -> float | None:
    return None if value is None else -value


def _flags(flags: Iterable[str]) -> tuple[str, ...]:
    found = set(flags)
    return tuple(f for f in FLAGS if f in found)


# ----------------------------------------------------------------- result


def compute(
    rows: Rows,
    capacities: Mapping[str, float],
    tz: ZoneInfo,
    revision: int = 0,
    wallbox: bool = True,
    p: BalanceParams = BalanceParams(),
) -> EnergyResult:
    """The energy of one published run (ANA-08.5)."""
    sessions = {s.session_id: session_energy(s, p) for s in rows.sessions}
    return EnergyResult(
        rows.run_id,
        revision,
        {
            vehicle_id: Vehicle(rows, vehicle_id, capacity, sessions, tz, p)
            for vehicle_id, capacity in sorted(capacities.items())
        },
        _hub(rows.sessions, sessions) if wallbox else None,
        rows.algorithm_version,
    )
