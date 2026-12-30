"""What the energy balance reads: published rows, parameters, wallbox sessions.

`async_read_rows` reads the rows of one published run in pages (D-33); all
else is pure. ENE-28.2: if the missing step of the session before is unknown,
W_lo is 0.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from .energy import (
    EPS,
    Band,
)
from .energy_model import (
    HubEnergy,
    Quantity,
    Range,
)
from .segments import (
    HOUR,
    MINUTE,
)

if TYPE_CHECKING:
    from .db import Database
    from .runtime import Runtime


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
    state: str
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
    key: str
    energy: dict[str, Any]
    after: str | None = None  # key of the session of the charge before (TRP-12)


@dataclass(slots=True)
class Rows:
    """All rows of one published run."""

    run_id: int
    algorithm_version: int
    segments: list[SegmentRow] = field(default_factory=list)
    charges: list[ChargeRow] = field(default_factory=list)
    sessions: list[SessionRow] = field(default_factory=list)


TABLES: Final = (
    (
        "segments",
        SegmentRow,
        "segment",
        "segment_id",
        "segment_id, vehicle_id, class, source, unit, chain, odo_start, odo_end,"
        " start_lo, start_hi, end_lo, end_hi, flags, first_increase_at,"
        " last_increase_at, state, evidence",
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
        "session_id, link, start_lo, start_hi, end_lo, end_hi, evidence_key, evidence",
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
    for name, row_type, table, key, columns in TABLES:
        sql = f"SELECT {columns} FROM {table} WHERE {key} > ? ORDER BY {key} LIMIT ?"  # noqa: S608
        target: list = getattr(rows, name)
        while True:
            after = target[-1][0] if target else 0
            page = await runtime.async_query(
                lambda db, s=sql, a=after: db.conn.execute(s, (a, limit)).fetchall()
            )
            for *values, evidence in page:
                found = json.loads(evidence)
                row = row_type(*values, found.get("energy") or {})
                if "after" in found:
                    row = row._replace(after=found["after"])
                target.append(row)
            if len(page) < limit:
                break
    return rows


# ---------------------------------------------------------------- wallbox


@dataclass(frozen=True, slots=True)
class SessionEnergy:
    """Wallbox energy W of a session in kWh; None without one (ENE-28)."""

    energy: Range | None
    conflict: bool = False


def session_energy(row: SessionRow, p: BalanceParams) -> SessionEnergy:
    """W_lo and W_hi, extended to the total counter (ENE-28.2 to 28.4)."""
    e = row.energy
    first, high, peak = e.get("first"), e.get("high"), e.get("peak")
    start, end = e.get("counter") or (None, None)
    meter = None if start is None or end is None or end < start else end - start
    if high is None:
        return SessionEnergy(None if meter is None else (meter, meter))
    if e.get("reset"):
        base = step = 0.0
    elif first is None:
        return SessionEnergy(None)
    else:
        base, step = first[1], e.get("missing")
    gained = high[1] - base
    lo = 0.0 if step is None else max(0.0, gained - step)
    hi = None
    if peak is not None and row.end_hi is not None:
        hi = max(lo, gained + peak * hours_between(high[0], row.end_hi))
    conflict = False
    if meter is not None:
        if meter < lo - p.meter_tolerance - EPS:
            lo, conflict = meter, True
        elif hi is not None and meter > hi + p.meter_tolerance + EPS:
            hi, conflict = meter, True
    return SessionEnergy((lo, hi), conflict)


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


def on_cable(rows: Rows) -> dict[int, int]:
    """Session of a parked car without a charge: the charge before (ENE-28.5).

    Not if a person has linked it, or taken the wallbox from that charge.
    """
    charge = {c.session_id: c.charge_id for c in rows.charges if c.session_id}
    of = {s.key: charge.get(s.session_id) for s in rows.sessions}
    return {
        s.session_id: found
        for s in rows.sessions
        if s.link == "none" and (found := of.get(s.after or "")) is not None
    }


def hub_energy(
    sessions: Sequence[SessionRow], energy: Mapping[int, SessionEnergy]
) -> HubEnergy:
    """Energy without a vehicle and outside of sessions (ENE-28.5, 28.6)."""
    free = [energy[s.session_id].energy for s in sessions if s.link != "linked"]
    known = [w for w in free if w is not None]
    lo, hi = add_ranges(known) or (None if free else 0.0,) * 2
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


def add_ranges(ranges: Iterable[Range]) -> Range | None:
    """The sum of ranges; a missing bound makes that bound of the sum missing."""
    pairs = list(ranges)
    if not pairs:
        return None
    lows, highs = zip(*pairs, strict=True)
    return _total(lows), _total(highs)


def _total(values: Sequence[float | None]) -> float | None:
    return None if None in values else sum(values)  # type: ignore[arg-type]


def hours_between(lo: float, hi: float) -> float:
    return max(0, hi - lo) / HOUR
