"""Energy balance over the published rows (ENE-23 to ENE-41, ANA-08; D-52 to D-54).

Turns the rows of one published run into the chain of `energy.py` and its
solution into the results of `energy_model.py`. `compute` is a pure function of
the rows, the capacities, the time zone and what a person has entered; only
`async_read_rows` reads the database, in pages (D-33).

Interpretations of `docs/spec-0.3.md` made here:

* ENE-25.6: ranges filled from the MyŠkoda export have a chain name of their
  own, but the same odometer; they are no change of the odometer chain.
* ENE-25.2: an unknown charging state at the edge of an unobserved part (an
  imported trip) does not speak for a charge; an unknown SoC there does.
* ENE-25.5: a public charge that the own recording covers with several legs
  and without a charge of its own can lie in any of them: 25.3 applies to all.
* ENE-28.2: if the missing step of the session before is unknown, W_lo is 0.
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

import json
from bisect import bisect_left, bisect_right
from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import accumulate
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from .charging import POLL_CLUSTER_US
from .consumption import Consumption, Drive, Interval, Section, winter_tyres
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
    Solution,
    Sources,
    narrow,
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
    HubEnergy,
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
    COMBINED_SEGMENT,
    CONTAINS_STOPS,
    HOUR,
    MINUTE,
    MYSKODA,
)
from .segments import UNALLOCATED as _UNALLOCATED

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from .db import Database
    from .runtime import Runtime

_KM: Final = {"km": 1.0, "mi": 1.609344}
NO_ENTRIES: Final = EnergyEntries()
_NOTHING: Final = VehicleEntries()
_SUM_FLAGS: Final = ("provisional", "assumed_uncharged", "start_unsettled")


@dataclass(frozen=True, slots=True)
class BalanceParams:
    """Parameters of section 5 that affect only this computation."""

    soc_settle: float = 2.0  # PAR-52
    soc_full: float = 98.0  # PAR-53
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
    efficiency_window: int = 365 * 24 * HOUR  # PAR-90
    efficiency_min_gain: float = 30.0  # PAR-91
    efficiency_min_charges: int = 5  # PAR-92
    eta_dc: Band = (0.90, 1.00)  # PAR-106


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
    algorithm_version: int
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


async def async_read_rows(runtime: Runtime, algorithm_version: int) -> Rows:
    """The rows of the published run; only the caller publishes runs."""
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
    return rows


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
        hi = max(lo, gained + peak * _hours(high[0], row.end_hi))
    conflict = False
    if meter is not None:
        if meter < lo - p.meter_tolerance - EPS:
            lo, conflict = meter, True
        elif hi is not None and meter > hi + p.meter_tolerance + EPS:
            hi, conflict = meter, True
    return _Session((lo, hi), conflict)


def linked(rows: Rows, links: Mapping[int, int | None]) -> Rows:
    """The rows with the sessions linked by hand (ENE-41.1).

    A session that has lost its charge has none, one of another vehicle gets
    the link "other". Unknown sessions and charges and imported charges are
    ignored.
    """
    known = {s.session_id for s in rows.sessions}
    chargeable = {c.charge_id for c in rows.charges if c.kind != "imported_public"}
    links = {
        s: c for s, c in links.items() if s in known and (c is None or c in chargeable)
    }
    if not links:
        return rows
    session_of = {c: s for s, c in links.items() if c is not None}
    charges = [
        c._replace(
            session_id=session_of.get(
                c.charge_id, None if c.session_id in links else c.session_id
            )
        )
        for c in rows.charges
    ]
    lost = {c.session_id for c in rows.charges} - {c.session_id for c in charges}

    def link(s: SessionRow) -> str:
        if s.session_id in links:
            return "other" if links[s.session_id] is None else "linked"
        return "none" if s.session_id in lost else s.link

    return replace(
        rows,
        charges=charges,
        sessions=[s._replace(link=link(s)) for s in rows.sessions],
    )


def _hub(sessions: Sequence[SessionRow], energy: Mapping[int, _Session]) -> HubEnergy:
    """Energy without a vehicle and outside of sessions (ENE-28.5, 28.6)."""
    free = [energy[s.session_id].energy for s in sessions if s.link != "linked"]
    known = [w for w in free if w is not None]
    lo, hi = _add(known) or (None if free else 0.0,) * 2
    if len(known) < len(free):
        hi = None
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
    pairs = list(ranges)
    if not pairs:
        return None
    lows, highs = zip(*pairs, strict=True)
    return _total(lows), _total(highs)


def _total(values: Sequence[float | None]) -> float | None:
    return None if None in values else sum(values)  # type: ignore[arg-type]


def _hours(lo: float, hi: float) -> float:
    return max(0, hi - lo) / HOUR


# ------------------------------------------------------------------ chain


@dataclass(frozen=True, slots=True)
class _Mark:
    """An anchor with its time (ENE-23)."""

    at: int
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
    km: float
    begin: _Mark | None = None
    end: _Mark | None = None
    limits: Band = (-INF, INF)  # points taken from the battery
    wallbox: Band | None = None
    receipt: Band | None = None  # ENE-40.2
    entered: bool = False  # by a receipt, or a link of a hidden charge (40.5)
    left_out: Sources = NO_SOURCE  # by a contradiction (29.4, 40.4)
    used: Sources = NO_SOURCE  # in `range`, beside the SoC
    contradicted: bool = False  # and nothing solves it (29.2)
    # Charges inside a trip
    extra: list[tuple[Item, _Node]] = field(default_factory=list)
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
        self.range = (None, None) if limits == (-INF, 0.0) else _positive(limits)


@dataclass(slots=True)
class _Park:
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
class _Span:
    """The items between two neighbouring anchors; a mark may be missing."""

    a: _Mark | None
    z: _Mark | None = None
    items: list[Item] = field(default_factory=list)
    nodes: list[_Node | None] = field(default_factory=list)
    parks: dict[int, _Park] = field(default_factory=dict)  # by index in `items`
    inside: dict[int, _Node] = field(default_factory=dict)  # charges in a trip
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
class _Run:
    """The items between two fixed ends (ENE-25.6), for the sums of 30.3."""

    drop: float
    nodes: list[_Node | None]
    parks: list[_Park]
    limits: list[Band]
    spans: list[int]  # span of each item, counted from the start of the run
    reach: list[tuple[Band, Band]]
    rests: dict[int, _Park]  # the parkings by index in `nodes`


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
        standby = self.p.standby_max * _hours(lo, hi)
        return (standby + self._climate(watch)) / self.point

    def share(self, park: _Park, lo: int, hi: int) -> float:
        """The part of a parking in [lo, hi], by the energy possible (34.2)."""
        seen = park.watch or {}
        blind = _within(seen.get("blind", ()), park.start, park.end)

        def possible(a: int, b: int) -> float:
            unseen = _within(seen.get("blind", ()), a, b) / blind if blind else 0.0
            return (
                self.p.standby_max * _hours(a, b)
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

    def watch_trip(self, node: _Node) -> None:
        """Possible charges inside a trip, once its public charges are known."""
        possible, node.assumed = self._gaps(node.row.energy.get("trip"), node.reported)
        node.possible |= possible

    def watch_tail(self, node: _Node) -> None:
        """Possible charges after the newest trip or charge, for ENE-30.7."""
        self._gaps(node.park)

    # -- nodes --------------------------------------------------------------
    def segment(self, row: SegmentRow) -> _Node:
        """A trip or an unexplained distance with its anchors (23.1 to 23.3)."""
        p, e = self.p, row.energy
        km = (row.odo_end - row.odo_start) * _KM.get(row.unit, 1.0)
        kind = UNEXPLAINED if row.cls == _UNALLOCATED else TRIP
        hi = (p.trip_energy_max * km + p.trip_start_max) / self.point
        if row.cls == COMBINED_SEGMENT:
            hi += self.standing(row.start_lo, row.end_hi, e.get("trip"))
        node = _Node(kind, row, row.start_lo, row.start_hi, row.end_lo, row.end_hi, km)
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
            node.begin = _Mark(at, _band(lo, up, q))
        if (parked := e.get("parked")) is not None:
            at, q = parked
            node.end = _Mark(at, _band(q - 0.5 - p.soc_settle, q + 0.5, q))
        return node

    def charge(self, row: ChargeRow) -> _Node:
        """A charge; the start anchor of a reported one follows later."""
        p = self.p
        node = _Node(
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

    def charge_end(self, node: _Node, leaves: float = INF) -> None:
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
                hi += self._power(row) * _hours(seen[0], row.end_hi) / self.point
        limit = e.get("limit")
        if q >= p.soc_full:
            lo -= p.full_settle
            node.flags.add("near_full")
        elif limit is not None and q >= limit:
            node.flags.add("near_full")
        node.end = _Mark(row.end_lo, _band(lo, hi, q))

    def charge_start(
        self, node: _Node, trip: _Node | None, inside: bool = False
    ) -> None:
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
            node.end = _Mark(node.end.at, _band(early, a.hi, a.shown))
        if q0 is None or q1 is None:
            return
        power = self._power(row)

        def reachable(q: Sequence[float]) -> float:
            """The lowest energy at the start that allows this SoC."""
            if row.start_lo is None:
                return 0.0
            return q[1] - 0.5 - power * _hours(row.start_lo, q[0]) / self.point

        shown = min(q0[1], q1[1])
        lo, hi = reachable(q1), shown + 0.5
        if inside or q1[0] < settled:
            lo -= p.soc_settle + p.soc_unsettled
            if q2 is not None:
                lo, hi = max(lo, reachable(q2)), min(hi, q2[1] + 0.5)
                if row.charge_type == "ac" and row.peak and row.start_lo is not None:
                    middle = (row.start_lo + node.start_hi) / 2
                    shown = q2[1] - row.peak * _hours(middle, q2[0]) / self.point
        node.begin = _Mark(node.start_hi, _band(lo, hi, shown))

    def leaves(self, n: _Node, following: _Node) -> int:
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

    def public(self, node: _Node, nodes: Sequence[_Node]) -> bool:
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
    def parking(self, n: _Node, following: _Node) -> tuple[Item, bool, bool]:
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
        hours = _hours(n.end_lo or n.start_hi, end)
        weight = max(hours * p.standby_expected / 0.2, 0.001)
        return (
            Item(PARKING, -rise, max(hi, 0.0), weight),
            possible,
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
            span.parks[len(span.items)] = _Park(start, end, n.park, n.end_lo is None)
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


def _place(
    trips: Sequence[_Node], charges: Sequence[_Node], builder: _Builder
) -> list[_Node]:
    """Trips and charges in one order.

    A charge reported up to `lag` before the last mileage increase follows
    the trip (TRP-11). One inside a trip, from the poll of the first increase
    on, has no place of its own: it becomes part of the interval of the trip,
    limited by its own SoC. Neither gets a point value (ENE-26.5).
    """
    lag = builder.p.boundary_lag
    result: list[_Node] = []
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


def _joined(trip: _Node, charge: _Node) -> Mapping[str, Any] | None:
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


def _clipped(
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
        entries: VehicleEntries = _NOTHING,
        left_out: Mapping[int, Sources] = MappingProxyType({}),
    ) -> None:
        """`left_out` are the lost proofs by charge_id (ENE-40.5)."""
        self.capacity = capacity
        self._p = p
        self._entries = entries
        self._point = capacity / 100
        self._sessions = sessions
        self._parks: list[_Park] = []
        free = [s for s in rows.sessions if s.link not in ("linked", "other")]
        self._builder = builder = _Builder(
            capacity, sessions, free, p, entries.receipts, left_out
        )
        trips = [
            builder.segment(s)
            for s in _order([s for s in rows.segments if s.vehicle_id == vehicle_id])
        ]
        for n in trips:
            n.winter = winter_tyres(entries.tyres, n.start_hi)
        mine = [builder.charge(c) for c in rows.charges if c.vehicle_id == vehicle_id]
        charges = [c for c in mine if c.row.kind != "imported_public"]
        for c in charges:  # a charge inside a trip needs its anchors at once
            builder.charge_start(c, None)
        self._nodes = _place(trips, charges, builder)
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
        self._runs: list[_Run] = []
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

    def _sections(self, spans: Sequence[_Span]) -> list[Section]:
        """The intervals between two readings, up to each charge (ENE-35.2).

        A parked SoC lies inside an interval. It is a reading only if the next
        span holds a charge without a start of its own or the odometer changes.
        """
        owner = {id(m): n for n in self._nodes for m in (n.begin, n.end) if m}
        sections: list[Section] = []
        intervals: list[Interval] = []
        start = spans[0].a  # the reading before the spans in `parts`
        parts: list[_Span] = []
        first = 0  # begin of the section

        def at(mark: _Mark) -> int:
            node = owner[id(mark)]
            return node.start_hi if mark is node.begin else mark.at

        def close(when: int) -> None:
            nonlocal intervals
            if intervals:
                sections.append(Section(first, when, tuple(intervals)))
            intervals = []

        def take(end: _Mark, when: int) -> None:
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
        start: _Mark,
        end: _Mark,
        spans: Sequence[_Span],
        owner: Mapping[int, _Node],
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
        hours = sum(_hours(park.start, park.end) for park in parks)
        points = start.anchor.shown - end.anchor.shown
        drop = points * self._point - p.standby_expected * hours
        lo, hi = (x * sum(n.km for n in nodes) / 100 for x in p.plausible_band)
        if drop + self._point < lo - EPS or drop - self._point > hi + EPS:
            return None
        return Interval(drop, tuple(_drive(n) for n in nodes))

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
                for park in self._runs[last.run].parks:
                    park.flags.add("provisional")
            for n in tail:
                n.flags.add("provisional")

    def _span(self, k: int, span: _Span, solution: Solution) -> None:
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
        node: _Node, limits: Band, span: _Span, alone: bool, unbounded: bool
    ) -> None:
        """The range of L (ENE-28.1); without a source it stays unknown."""
        if any(n is not None and n.kind != CHARGE for n in span.nodes):
            node.flags.add("charge_bridged")
        if alone:
            node.range = _positive(limits)
        elif node.row.kind == "hidden" or node.used:
            lo, hi = _positive(limits)
            node.range = (lo, None if unbounded else hi)
        if node.no_value is None and not alone:
            node.no_value = "no_anchor"

    def _run(self, chain: list[_Span], solution: Solution, a: int, z: int) -> None:
        marks = [chain[0].a, *(s.z for s in chain)]
        drop = marks[a].anchor.shown - marks[z].anchor.shown  # type: ignore[union-attr]
        assumed = any(s.assumed for s in chain[a:z])
        run = _Run(drop, [], [], [], [], [], {})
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
    def _soc_range(n: _Node) -> Range:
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

    def _charge(self, n: _Node) -> ChargeEnergy:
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

    def _receipt(self, n: _Node, counts: bool = True) -> str | None:
        """What has become of the receipt of a charge (ENE-40.4, 40.6)."""
        if n.row.charge_id not in self._entries.receipts:
            return None
        if not counts:
            return "not_counted"
        return "used" if RECEIPT in n.used else "conflict"

    def _efficiency(self, n: _Node, wallbox: Range | None) -> Range | None:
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

    def _public_charge(self, n: _Node, counts: bool) -> ChargeEnergy:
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
            hours += _hours(a, b)
            if park.value is None or park.range is None:
                continue
            runs.add(park.run)
            known += _hours(a, b)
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
        wallbox = _add(w.energy for w in sessions if w.energy)
        if wallbox is not None and any(w.energy is None for w in sessions):
            wallbox = wallbox[0], None  # 28.5: at least this much
        total = Quantity()
        if valued:
            lo, hi = _add(n.range for n in valued)  # type: ignore[misc]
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
    def _moved(self, start: float, end: float) -> list[_Node]:
        """The trips and unexplained segments of a period (F-28)."""
        return [self._trips[i] for i in self._trip_times.within(start, end)]

    def _resting(self, start: float, end: float) -> list[_Park]:
        """The parkings that touch a period (ENE-34.2)."""
        return [self._parks[i] for i in self._park_times.within(start, end)]

    def _falls(self, runs: Iterable[int | None]) -> bool:
        """Whether the display falls enough over these runs (ENE-30.8)."""
        drop = sum(self._runs[r].drop for r in set(runs) if r is not None)
        return drop >= self._p.point_min_drop - EPS

    def _rest(
        self, park: _Park, start: float, end: float
    ) -> tuple[float, float, float]:
        """Value and range in points of a parking in [start, end) (34.2, 34.3)."""
        assert park.value is not None and park.range is not None
        a, b = max(park.start, start), min(park.end, end)
        lo, hi = park.range
        if (a, b) == (park.start, park.end):
            return park.value, lo, hi
        # A part of it; all or nothing can lie in the other parts.
        limit = self._builder.standing(a, b, _clipped(park.watch, a, b))
        return (
            park.value * self._builder.share(park, a, b),
            min(lo, 0.0),
            min(max(hi, 0.0), INF if park.open else limit),
        )

    def _outer(self, trips: Sequence[_Node]) -> Range:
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


def _first_reason(nodes: Iterable[_Node]) -> str | None:
    reasons = {n.reason for n in nodes}
    return next((r for r in REASONS if r in reasons), None)


def _all_series(run: _Run, chosen: Sequence[bool | None]) -> Band:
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
    ranges = [run.rests.get(i, run.nodes[i]).range for i in series]
    return max(lo, sum(r[0] for r in ranges)), min(hi, sum(r[1] for r in ranges))


def _solve(chain: Sequence[_Span], values: bool = True) -> Solution:
    marks = [chain[0].a, *(s.z for s in chain)]
    return solve(
        [_OPEN if m is None else m.anchor for m in marks],
        [s.items for s in chain],
        [k + 1 for k, s in enumerate(chain) if s.ends_run],
        values,
    )


def _drive(node: _Node) -> Drive:
    """What the model needs of a trip (ENE-33.1, 33.5)."""
    row = node.row
    temperature = row.energy.get("temp")
    # A journey of the export with stops counts as two starts.
    twice = row.source == MYSKODA and row.flags & CONTAINS_STOPS
    return Drive(
        node.km, temperature and temperature[1], 2 if twice else 1, node.winter
    )


def _source(node: _Node, by_soc: bool) -> str | None:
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
    sessions: Mapping[int, _Session],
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
    p: BalanceParams = BalanceParams(),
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
        _hub(rows.sessions, sessions) if wallbox else None,
        rows.algorithm_version,
    )
