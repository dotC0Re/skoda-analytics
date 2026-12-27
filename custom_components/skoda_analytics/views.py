"""Read functions of the interface (LOG-05): published rows as plain values.

Every function runs as one read job in the writer thread (D-33) and returns
JSON-ready values: times in µs UTC, distances in the unit of the newest
segment, `None` for a missing value, never 0. Periods, allocation and evidence
follow ANA-07 (`periods.py`), so the numbers equal those of the sensors.
Energy comes from `Runtime.energy` and only for the published run (LOG-10,
ANA-08.6). Evidence, row and binding IDs never leave this module (LOG-04).
"""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import blake2b
from typing import TYPE_CHECKING, Any, Final

from . import segments
from .balance import BalanceParams
from .charging import ChargeFlag
from .consumption import ConsumptionParams
from .energy_model import FLAGS
from .entries import Logbooks, last_command, read_entries
from .evaluation import config_hash
from .evidence import mileage_evidence, read_bindings
from .periods import (
    PeriodValue,
    PublishedSegment,
    compute_windows,
    period_bounds,
    split_period,
)

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from .db import Database
    from .energy_model import (
        Coefficient,
        ConsumptionChange,
        ConsumptionModel,
        EnergyResult,
        HubEnergy,
        Quantity,
        Range,
        VehicleEnergy,
    )

GRANULARITIES: Final = ("week", "month", "year")
MOVEMENT: Final = (segments.CANDIDATE_TRIP, segments.COMBINED_SEGMENT)

TRIP_MARKS: Final = {
    "coverage_gap": segments.COVERAGE_GAP,
    "reconstructed": segments.RECONSTRUCTED,
    "contains_stops": segments.CONTAINS_STOPS,
    "charging_conflict": segments.CHARGING_CONFLICT,
}
CHARGE_MARKS: Final = {
    "coverage_gap": ChargeFlag.COVERAGE_GAP,
    "reconstructed": ChargeFlag.RECONSTRUCTED,
    "interrupted": ChargeFlag.INTERRUPTED,
    "mixed_type": ChargeFlag.MIXED_TYPE,
    "charging_conflict": ChargeFlag.CHARGING_CONFLICT,
}

# Begin (allocation) and end of an item, which decide its days (LOG-05).
_TRIP_END: Final = "max(start_hi, coalesce(end_lo, end_hi, start_hi))"
CHARGE_BEGIN: Final = "coalesce(start_hi, start_lo, end_lo, end_hi)"
_CHARGE_END: Final = f"max({CHARGE_BEGIN}, coalesce(end_lo, end_hi, {CHARGE_BEGIN}))"


class ReadError(Exception):
    """A request that cannot be answered; `code` is an error code of LOG-04."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Context:
    """What every read job needs besides the database."""

    token: bytes  # random per runtime start (D-47)
    tz: ZoneInfo
    now: int
    energy: EnergyResult | None = None  # `Runtime.energy` at the request
    capacities: frozenset[str] = frozenset()  # vehicles that have one (ENE-31)
    vehicles: frozenset[str] = frozenset()  # the configured ones
    books: Logbooks = field(default_factory=Logbooks)  # `Runtime.logbooks`

    def digest(self, *parts: Any) -> str:
        """An opaque, keyed hash: revisions and row keys."""
        text = "\x1f".join(repr(p) for p in parts).encode()
        return blake2b(text, key=self.token, digest_size=12).hexdigest()


@dataclass(frozen=True, slots=True)
class Request:
    """A checked request for one period of one vehicle."""

    vehicle: str
    granularity: str
    day: date
    revision: str | None = None
    cursor: date | None = None

    def bounds(self, tz: ZoneInfo) -> tuple[int, int]:
        """The period [start, end) that contains the requested day."""
        noon = datetime(self.day.year, self.day.month, self.day.day, 12, tzinfo=tz)
        return period_bounds(self.granularity, _us(noon), tz)


def _us(at: datetime) -> int:
    return (at - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def _date(at_us: int, tz: ZoneInfo) -> str:
    at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=at_us)
    return at.astimezone(tz).date().isoformat()


def _dicts(db: Database, sql: str, args: dict[str, Any]) -> list[dict[str, Any]]:
    cursor = db.conn.execute(sql, args)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor]


# ----------------------------------------------------------- published state


def _head(db: Database, ctx: Context) -> tuple[dict[str, Any], dict[str, Any]]:
    """Revision and time of publication, and the published run with its energy."""
    row = db.conn.execute(
        "SELECT run_id, published_at, config_hash, counts FROM eval_run WHERE run_id"
        " = (SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'eval_published_run')"
    ).fetchone()
    run_id, published_at, chash, counts = row or (0, None, None, "{}")
    energy = ctx.energy
    if energy is not None and (energy.run_id != run_id or energy.error is not None):
        energy = None  # ANA-08.6: never energy of another run
    revision = energy.revision if energy else None  # new for a new capacity
    head = {
        "revision": ctx.digest(
            "revision", run_id, ctx.tz.key, revision, last_command(db)
        ),
        "published_at": published_at,
    }
    run = {"config_hash": chash, "counts": json.loads(counts), "energy": energy}
    return head, run


def _vehicle_energy(
    ctx: Context, run: dict[str, Any], vehicle: str
) -> tuple[str, VehicleEnergy | None]:
    """The state of the energy, and the energy only if it is ready (LOG-11.1).

    A removed capacity counts at once, before the next computation.
    """
    if vehicle not in ctx.capacities:
        return CAPACITY_MISSING, None
    energy = run["energy"]
    found = energy.vehicles.get(vehicle) if energy else None
    return (UNAVAILABLE if found is None else READY), found


def vehicle_energy(
    db: Database, ctx: Context, vehicle: str
) -> tuple[str, VehicleEnergy | None]:
    """The state of a vehicle's energy and, if ready, the energy."""
    return _vehicle_energy(ctx, _head(db, ctx)[1], vehicle)


def read_head(db: Database, ctx: Context) -> dict[str, Any]:
    """The database part of `info`."""
    return _head(db, ctx)[0]


def newest_unit(db: Database, vehicle: str) -> str | None:
    """The unit of the newest segment, as the sensors use it (ANA-06)."""
    row = db.conn.execute(
        "SELECT unit FROM segment WHERE vehicle_id = ?"
        " ORDER BY start_hi DESC, segment_id DESC LIMIT 1",
        (vehicle,),
    ).fetchone()
    return row[0] if row else None


# --------------------------------------------------------------------- rows


def read_segments(
    db: Database, ctx: Context, vehicle: str, where: str, **args: Any
) -> list[dict[str, Any]]:
    rows = _dicts(
        db,
        "SELECT segment_id AS id, unit, chain, odo_start, odo_end, class, state,"
        " source, start_lo,"
        " start_hi, start_basis, end_lo, end_hi, end_basis, soc_start, soc_end,"
        f" flags, {_TRIP_END} AS until FROM segment"
        f" WHERE vehicle_id = :vehicle AND {where} ORDER BY start_hi, odo_start",
        {"vehicle": vehicle, **args},
    )
    for r in rows:
        r["key"] = ctx.digest(
            "trip", vehicle, r["unit"], r.pop("chain"), r["odo_start"]
        )
        r["distance"] = round(r.pop("odo_end") - r.pop("odo_start"), 3)
        r["begin"] = r["start_hi"]
        _finish(r, TRIP_MARKS)
    return rows


def read_charge_rows(
    db: Database, ctx: Context, vehicle: str, where: str, **args: Any
) -> list[dict[str, Any]]:
    rows = _dicts(
        db,
        "SELECT charge_id AS id, evidence_key, kind, state, site, charge_type,"
        " start_lo, start_hi,"
        " start_basis, end_lo, end_hi, end_basis, soc_start, soc_end, soc_gain,"
        f" stop_count, peak_power_kw, flags, {CHARGE_BEGIN} AS begin,"
        f" {_CHARGE_END} AS until FROM charging_segment"
        f" WHERE vehicle_id = :vehicle AND {where} ORDER BY begin, evidence_key",
        {"vehicle": vehicle, **args},
    )
    for r in rows:
        r["key"] = ctx.digest("charge", vehicle, r.pop("evidence_key"))
        _finish(r, CHARGE_MARKS)
    return rows


def _finish(row: dict[str, Any], marks: dict[str, int]) -> None:
    flags = row.pop("flags")
    row["marks"] = [name for name, bit in marks.items() if flags & bit]
    for side in ("start", "end"):
        row[side] = {k: row.pop(f"{side}_{k}") for k in ("lo", "hi", "basis")}


def public(row: dict[str, Any]) -> dict[str, Any]:
    """A row without the helper fields for its days."""
    helpers = ("begin", "until", "unit", "id")
    return {k: v for k, v in row.items() if k not in helpers}


def _strip(row: dict[str, Any]) -> dict[str, Any]:
    """The part of a row that the day strip draws."""
    kept = {k: row[k] for k in ("key", "state", "start", "end")}
    if "class" in row:
        return {"type": "trip", "class": row["class"], **kept}
    return {"type": "charge", **kept}


# ------------------------------------------------------------------ periods


def _values(
    db: Database,
    vehicle: str,
    trips: list[dict[str, Any]],
    windows: list[tuple[int, int]],
    now: int,
) -> list[PeriodValue]:
    """The quantities of ANA-07 for any windows; evidence only where needed."""
    begins = sorted(t["begin"] for t in trips)
    empty = [
        (start, end)
        for start, end in windows
        if start <= now and bisect_left(begins, start) == bisect_left(begins, end)
    ]
    _ever, evidence = mileage_evidence(db, vehicle, empty) if empty else (False, [])
    published = [
        PublishedSegment(
            t["class"], t["source"], t["distance"], t["start"]["lo"], t["begin"]
        )
        for t in trips
    ]
    return compute_windows(published, evidence, windows)


def _quantities(value: PeriodValue) -> dict[str, Any]:
    return {
        "known_distance": _round(value.known_distance),
        "unexplained_distance": _round(value.unexplained_distance),
        "detected_sections": value.detected_sections,
        "uncertain_distance": _round(value.uncertain_distance),
        "uncertain_sections": value.uncertain_sections,
        "imported_distance": _round(value.imported_distance),
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


# -------------------------------------------------------------------- energy

READY: Final = "ready"
CAPACITY_MISSING: Final = "capacity_missing"
UNAVAILABLE: Final = "unavailable"  # failed, or not computed yet
ENERGY_STATES: Final = (READY, CAPACITY_MISSING, UNAVAILABLE)


def _quantity(q: Quantity) -> dict[str, float | None]:
    return {"value": _round(q.value), "lo": _round(q.lo), "hi": _round(q.hi)}


def _range(r: Range | None) -> dict[str, float | None]:
    lo, hi = r or (None, None)
    return {"lo": _round(lo), "hi": _round(hi)}


def _sums(
    vehicle: VehicleEnergy | None, window: tuple[int, int], value: PeriodValue
) -> dict[str, Any] | None:
    """The `energy` of one period of `overview` (LOG-10.1)."""
    if vehicle is None:
        return None
    e = vehicle.period(*window, value.known_distance is not None)
    flags = {*e.flags, *e.charging_flags, *e.standby_flags}
    return {
        "driving": _quantity(e.driving),
        "charging": _quantity(e.charging),
        "consumption": _quantity(e.consumption),
        "standby": _quantity(e.standby),
        "standby_coverage": _round(e.standby_coverage),
        "estimated": _round(e.estimated),
        "unexplained": _round(e.unexplained),
        "wallbox": _range(e.wallbox),
        "coverage": _round(e.coverage),
        "charges_without_energy": e.charges_without_energy,
        "reason": e.reason,
        "flags": [f for f in FLAGS if f in flags],
    }


def trip_energy(
    vehicle: VehicleEnergy | None, segment_id: int
) -> dict[str, Any] | None:
    e = vehicle.trips.get(segment_id) if vehicle else None
    if e is None:
        return None
    return {
        "value": _round(e.value),
        "lo": _round(e.lo),
        "hi": _round(e.hi),
        "estimate": _round(e.estimate),
        "consumption": _round(e.consumption),
        "method": e.method,
        "reason": e.reason,
        "flags": list(e.flags),
        "expected": _round(e.expected),
    }


def charge_energy(
    vehicle: VehicleEnergy | None, charge_id: int
) -> dict[str, Any] | None:
    e = vehicle.charges.get(charge_id) if vehicle else None
    if e is None:
        return None
    # `charges` does not know receipts, `charge_entries` adds them (D-78).
    known = [s for s in (e.source or "").split("+") if s not in ("", "receipt")]
    return {
        "value": _round(e.value),
        "lo": _round(e.lo),
        "hi": _round(e.hi),
        "source": "+".join(known) or None,
        "wallbox": _range(e.wallbox),
        "efficiency": _range(e.efficiency),
        "reason": e.reason,
        "flags": list(e.flags),
    }


def quality_energy(
    vehicle: VehicleEnergy | None = None, hub: HubEnergy | None = None
) -> dict[str, Any]:
    """The database part of `energy` in `quality`.

    `hub` is the energy of the installation and needs no capacity (LOG-11.3).
    """
    return {
        "unassigned": _range((hub.unassigned.lo, hub.unassigned.hi)) if hub else None,
        "outside": _round(hub.outside) if hub else None,
        "conflicts": vehicle.conflicts if vehicle else None,
        "source_conflicts": vehicle.source_conflicts if vehicle else None,
        "assumed_share": _round(vehicle.assumed_share) if vehicle else None,
    }


# ------------------------------------------------------------------ overview


def read_period(
    db: Database, ctx: Context, req: Request, unit: str | None
) -> dict[str, Any]:
    """The period itself, its neighbours with data and rows in another unit."""
    start, end = req.bounds(ctx.tz)
    first, last = db.conn.execute(
        "SELECT min(at), max(at) FROM ("
        "SELECT min(start_hi) AS at FROM segment WHERE vehicle_id = :v UNION ALL"
        " SELECT max(start_hi) FROM segment WHERE vehicle_id = :v UNION ALL"
        f" SELECT min({CHARGE_BEGIN}) FROM charging_segment WHERE vehicle_id = :v"
        " UNION ALL"
        f" SELECT max({CHARGE_BEGIN}) FROM charging_segment WHERE vehicle_id = :v)",
        {"v": req.vehicle},
    ).fetchone()
    (other,) = db.conn.execute(
        "SELECT count(*) FROM segment WHERE vehicle_id = ? AND start_hi >= ?"
        " AND start_hi < ? AND unit IS NOT ?",
        (req.vehicle, start, end, unit),
    ).fetchone()
    return {
        "granularity": req.granularity,
        "start": start,
        "end": end,
        "earlier": _date(start - 1, ctx.tz)
        if first is not None and first < start
        else None,
        "later": _date(end, ctx.tz) if end <= max(ctx.now, last or 0) else None,
        "unit": unit,
        "other_unit": other,
    }


def read_overview(db: Database, ctx: Context, req: Request) -> dict[str, Any]:
    """`overview`: quantities, bars, charges and the last trip of a period."""
    head, run = _head(db, ctx)
    state, energy = _vehicle_energy(ctx, run, req.vehicle)
    unit = newest_unit(db, req.vehicle)
    period = read_period(db, ctx, req, unit)
    start, end = period["start"], period["end"]
    previous = period_bounds(req.granularity, start - 1, ctx.tz)
    bars = split_period(
        "month" if req.granularity == "year" else "day", start, end, ctx.tz
    )
    trips = read_segments(
        db,
        ctx,
        req.vehicle,
        "unit = :unit AND start_hi >= :a AND start_hi < :b",
        unit=unit,
        a=previous[0],
        b=end,
    )
    now, before, *parts = _values(
        db, req.vehicle, trips, [(start, end), previous, *bars], ctx.now
    )
    charges, wallbox = db.conn.execute(
        "SELECT count(*), coalesce(sum(site = 'wallbox'), 0) FROM charging_segment"
        f" WHERE vehicle_id = ? AND {CHARGE_BEGIN} >= ? AND {CHARGE_BEGIN} < ?",
        (req.vehicle, start, end),
    ).fetchone()
    last = read_segments(
        db,
        ctx,
        req.vehicle,
        "segment_id = (SELECT segment_id FROM segment WHERE vehicle_id = :vehicle"
        " AND unit = :unit AND class IN (:c1, :c2) AND state != 'open'"
        " ORDER BY coalesce(end_hi, 0) DESC, segment_id LIMIT 1)",
        unit=unit,
        c1=MOVEMENT[0],
        c2=MOVEMENT[1],
    )
    for row in last:
        row["energy"] = trip_energy(energy, row["id"])
    return {
        **head,
        "period": period,
        "energy_state": state,
        "current": {**_quantities(now), "energy": _sums(energy, (start, end), now)},
        "previous": {
            **_quantities(before),
            "energy": _sums(energy, previous, before),
        },
        "bars": [
            {"date": _date(w[0], ctx.tz), "distance": _round(v.known_distance)}
            for w, v in zip(bars, parts, strict=True)
        ],
        "charges": charges,
        "charges_wallbox": wallbox,
        "last_trip": public(last[0]) if last else None,
        "change": _recent_change(energy, ctx.now),
    }


class Days:
    """The items of one period by the days they belong to (LOG-05)."""

    def __init__(self, windows: list[tuple[int, int]]) -> None:
        self.windows = windows
        self.starts = [w[0] for w in windows]
        self.rows: dict[int, list[dict[str, Any]]] = defaultdict(list)
        self.items: dict[int, list[dict[str, Any]]] = defaultdict(list)

    def day(self, at: int) -> int:
        """The day of a time inside the period."""
        return bisect_right(self.starts, at) - 1

    def add(self, row: dict[str, Any], as_row: bool) -> None:
        """Add an item to its days, and as a row to the day it begins on."""
        begin, until = row["begin"], row["until"]
        first = bisect_right(self.starts, begin) - 1
        # The end is exclusive: midnight itself does not reach the next day.
        last = bisect_right(self.starts, max(begin, until - 1)) - 1
        for day in range(max(first, 0), last + 1):
            self.items[day].append(row)
        if as_row and first >= 0 and begin < self.windows[-1][1]:
            self.rows[first].append(row)


def page(
    ctx: Context, req: Request, head: dict[str, Any], days: Days, limit: int
) -> tuple[list[tuple[int, str]], str | None]:
    """The listed days of one page, newest first, and the next cursor."""
    if req.cursor is not None and req.revision != head["revision"]:
        raise ReadError("revision_changed")
    listed = [
        (i, _date(days.windows[i][0], ctx.tz)) for i in sorted(days.items, reverse=True)
    ]
    if req.cursor is not None:
        listed = [d for d in listed if d[1] < req.cursor.isoformat()]
    page = listed[:limit]
    return page, page[-1][1] if len(listed) > limit else None


def read_trips(db: Database, ctx: Context, req: Request, limit: int) -> dict[str, Any]:
    """`trips`: whole days with their distance, rows and strip."""
    head, run = _head(db, ctx)
    unit = newest_unit(db, req.vehicle)
    period = read_period(db, ctx, req, unit)
    start, end = period["start"], period["end"]
    trips = read_segments(
        db,
        ctx,
        req.vehicle,
        f"unit = :unit AND start_hi < :b AND {_TRIP_END} >= :a",
        unit=unit,
        a=start,
        b=end,
    )
    charges = read_charge_rows(
        db,
        ctx,
        req.vehicle,
        f"{CHARGE_BEGIN} < :b AND {_CHARGE_END} >= :a",
        a=start,
        b=end,
    )
    state, energy = _vehicle_energy(ctx, run, req.vehicle)
    days = Days(split_period("day", start, end, ctx.tz))
    for row in trips:
        row["energy"] = trip_energy(energy, row["id"])
        days.add(row, True)
    for row in charges:
        days.add(row, False)
    listed, cursor = page(ctx, req, head, days, limit)
    values = _values(
        db, req.vehicle, trips, [days.windows[i] for i, _ in listed], ctx.now
    )
    return {
        **head,
        "period": period,
        "energy_state": state,
        "days": [
            {
                "date": day,
                "start": days.windows[i][0],
                "end": days.windows[i][1],
                "distance": _round(value.known_distance),
                "rows": [public(r) for r in reversed(days.rows[i])],
                "strip": [_strip(r) for r in days.items[i]],
            }
            for (i, day), value in zip(listed, values, strict=True)
        ],
        "cursor": cursor,
    }


def read_charges(
    db: Database, ctx: Context, req: Request, limit: int
) -> dict[str, Any]:
    """`charges`: whole days with the charges that begin on them."""
    head, run = _head(db, ctx)
    state, energy = _vehicle_energy(ctx, run, req.vehicle)
    period = read_period(db, ctx, req, newest_unit(db, req.vehicle))
    start, end = period["start"], period["end"]
    days = Days(split_period("day", start, end, ctx.tz))
    for row in read_charge_rows(
        db,
        ctx,
        req.vehicle,
        f"{CHARGE_BEGIN} >= :a AND {CHARGE_BEGIN} < :b",
        a=start,
        b=end,
    ):
        row["energy"] = charge_energy(energy, row["id"])
        days.add({**row, "until": row["begin"]}, True)
    listed, cursor = page(ctx, req, head, days, limit)
    return {
        **head,
        "period": period,
        "energy_state": state,
        "days": [
            {"date": day, "rows": [public(r) for r in reversed(days.rows[i])]}
            for i, day in listed
        ],
        "cursor": cursor,
    }


# ---------------------------------------------------- learned consumption


_MODEL: Final = ConsumptionParams()
_BALANCE: Final = BalanceParams()
CHANGE_SHOWN: Final = 60 * 24 * 3_600_000_000  # PAR-97, µs


def _coefficient(c: Coefficient, factor: int = 1) -> dict[str, Any]:
    return {
        "value": _round(factor * c.value),
        "lo": _round(factor * max(0.0, c.value - 2 * c.uncertainty)),
        "hi": _round(factor * (c.value + 2 * c.uncertainty)),
        "uncertainty": _round(factor * c.uncertainty),
        "state": "learned" if c.learned else "uncertain",
    }


def _model(m: ConsumptionModel) -> dict[str, Any]:
    return {
        "month": m.month,
        "intervals": m.intervals,
        "base": _coefficient(m.base, 100),  # kWh/100 km
        "start": _coefficient(m.start),
        "cold": _coefficient(m.cold),
    }


def _change(c: ConsumptionChange) -> dict[str, Any]:
    lo = hi = None
    if c.size is not None and c.uncertainty is not None:
        lo, hi = c.size - 2 * c.uncertainty, c.size + 2 * c.uncertainty
    return {
        "direction": "more" if c.more else "less",
        "begin": c.begin,
        "detected": c.detected,
        "size": _round(c.size),  # 0.1 is 10 % more
        "size_lo": _round(lo),
        "size_hi": _round(hi),
        "uncertainty": _round(c.uncertainty),
    }


def _recent_change(energy: VehicleEnergy | None, now: int) -> dict[str, Any] | None:
    """The newest change while it is news (LOG-17.7)."""
    changes = energy.learned(now).changes if energy else ()
    if not changes or changes[-1].detected < now - CHANGE_SHOWN:
        return None
    return _change(changes[-1])


_LEARNED: Final = (
    "current",
    "history",
    "changes",
    "examined",
    "charging",
    "capacity",
    "cold_limit",
    "intervals_needed",
    "temperature_missing",
    "curve",
)


def learned_answer(energy: VehicleEnergy, wallbox: bool, now: int) -> dict[str, Any]:
    """What `model` says about a vehicle with energy (LOG-16, LOG-17)."""
    learned = energy.learned(now)
    charging = learned.charging
    values = (
        _model(learned.current),
        [_model(m) for m in learned.history],
        [_change(c) for c in learned.changes],
        learned.examined,
        {
            "charges": charging.charges,
            "charges_needed": _BALANCE.efficiency_min_charges,
            "efficiency": _quantity(charging.efficiency),
            "wallbox_full": _round(charging.wallbox_full),
            "capacity_doubtful": charging.capacity_doubtful,
        }
        if wallbox
        else None,
        energy.capacity,
        _MODEL.cold_limit,
        _MODEL.model_min_intervals,
        learned.temperature_missing,
        [
            {
                "distance": u.distance,
                "points": [
                    {"temperature": t, "consumption": _round(use)}
                    for t, use in u.points
                ],
            }
            for u in learned.usual
        ]
        or None,
    )
    return dict(zip(_LEARNED, values, strict=True))


def read_model(db: Database, ctx: Context, vehicle: str) -> dict[str, Any]:
    """`model`: consumption, its changes and the charging efficiency (LOG-16)."""
    head, run = _head(db, ctx)
    state, energy = _vehicle_energy(ctx, run, vehicle)
    answer: dict[str, Any] = {**head, "energy_state": state}
    if energy is None:
        return answer | dict.fromkeys(_LEARNED)
    return answer | learned_answer(energy, run["energy"].hub is not None, ctx.now)


# ------------------------------------------------------------- data quality

RATES: Final = ("recall", "precision", "start_inside", "end_inside")


def read_quality(db: Database, ctx: Context, vehicle: str) -> dict[str, Any]:
    """The database part of `quality`; the API lifts `energy` out of it."""
    head, run = _head(db, ctx)
    state, energy = _vehicle_energy(ctx, run, vehicle)
    findings = _dicts(
        db,
        "SELECT kind, state, vehicle_id IS NULL AS installation, count(*) AS count,"
        " max(coalesce(at_hi, at_lo)) AS newest FROM finding"
        " WHERE vehicle_id = :vehicle OR vehicle_id IS NULL"
        " GROUP BY 3, 1, 2 ORDER BY 3, 1, 2",
        {"vehicle": vehicle},
    )
    for f in findings:
        f["installation"] = bool(f["installation"])
    links = read_entries(db, ctx.books, ctx.vehicles).links
    taken = set(links.values())
    charges: dict[int, int] = dict(
        db.conn.execute(
            "SELECT session_id, charge_id FROM charging_segment"
            " WHERE session_id IS NOT NULL"
        ).fetchall()
    )
    # By hand before automatic, for the session and for the charge (ENE-41.3).
    sessions = sum(
        links[s] is None if s in links else s not in charges or charges[s] in taken
        for (s,) in db.conn.execute("SELECT session_id FROM wallbox_session")
    )
    (imported,) = db.conn.execute(
        "SELECT max(finished_at) FROM import_run WHERE kind = 'myskoda_trips'"
        " AND vehicle_id = ? AND status IN ('done', 'partial')",
        (vehicle,),
    ).fetchone()
    return {
        **head,
        "findings": findings,
        "unassigned_sessions": sessions,
        "rates": _rates(read_bindings(db), run, vehicle),
        "last_import": imported,
        "energy": quality_energy(energy, run["energy"] and run["energy"].hub)
        | {"energy_state": state},
    }


def _rates(bindings: Any, run: dict[str, Any], vehicle: str) -> dict[str, Any] | None:
    """TRP-14 rates; the run numbers the vehicles by their sorted IDs (D-43)."""
    vehicles = sorted({b.vehicle_id for b in bindings if b.vehicle_id})
    if vehicle not in vehicles or run["config_hash"] != config_hash(bindings):
        return None
    prefix = f"vehicle_{vehicles.index(vehicle) + 1}.validation."
    rates = {name: run["counts"].get(prefix + name) for name in RATES}
    return rates if any(v is not None for v in rates.values()) else None
