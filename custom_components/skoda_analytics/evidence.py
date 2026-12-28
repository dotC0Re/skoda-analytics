"""Evidence of the evaluation, read through the writer (TRP-07, ANA-05, D-33).

Every read is a short job of at most `eval_page_rows` rows in the writer
thread; no read transaction spans two jobs. A run first reads its input state
and then only rows inside it, so recording may continue meanwhile.

A bounded run (ANA-05, D-39) reads a window: the rows captured since the
window start, found by a binary search on the primary key (capture times
rise with `seq`), plus per binding the last state before it and the last
state with a value, so that continuity and changes at the window start are
the same as in a run over all evidence.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Literal, NamedTuple

from . import segments
from .validation import Trip

if TYPE_CHECKING:
    from .db import Database
    from .runtime import Runtime

# TRP-07: roles read by the evaluation; a role without a binding is missing.
VEHICLE_ROLES = (
    "sensor.mileage",
    "sensor.battery_percentage",
    "sensor.remaining_electric_range",
    "sensor.charging_state",
    "binary_sensor.charging_cable",
    "sensor.charging_power",
    "sensor.charge_type",
)
INSTALLATION_ROLES = (
    "wallbox_power",
    "wallbox_status",
    "wallbox_session_energy",
    "wallbox_online",
)
# ANA-08.1: read for the evidence of the energy balance only. A run reads them,
# but their reports trigger none: they change no trip, charge or session.
ENERGY_VEHICLE_ROLES = ("climate.air_conditioning", "number.charge_limit")
ENERGY_INSTALLATION_ROLES = ("wallbox_energy_total", "outdoor_temperature")
READ_ROLES = (
    *VEHICLE_ROLES,
    *INSTALLATION_ROLES,
    *ENERGY_VEHICLE_ROLES,
    *ENERGY_INSTALLATION_ROLES,
)
_NO_VALUE = frozenset({"unavailable", "unknown", ""})


@dataclass(frozen=True, slots=True)
class InputState:
    """What a run reads and what its publication checks (ANA-05)."""

    generation: int
    published_run: int  # 0: nothing published yet
    invalid_from: str  # "": nothing invalid, "all", or µs UTC as text
    invalid_count: int
    upper_seq: int  # highest observation included, 0 if none
    upper_import: int  # highest finished import run included, 0 if none
    # Capture time of the newest observation: own evidence later than it comes
    # from a clock that was ahead. None: no limit.
    clock: int | None = None
    until: int | None = None  # a part of a rebuild reads no later imported state


@dataclass(frozen=True, slots=True)
class RoleBinding:
    """One binding of a read role, in order of `valid_from` per role."""

    binding_id: int
    scope: Literal["vehicle", "installation"]
    vehicle_id: str | None
    role: str
    unit: str | None
    valid_from: int
    valid_to: int | None


@dataclass(frozen=True, slots=True)
class Evidence:
    """One timed state of a role, own or imported (TRP-07).

    `value` is the number of a numeric state (from `value_num`, never from the
    raw text), `state` the text of a non-numeric one; both are None for
    `unavailable`, `unknown`, removed or absent entities. `session_no` is the
    recording session of own evidence and None for imported evidence.
    """

    binding_id: int
    at: int  # µs UTC: evidence time
    value: float | None
    state: str | None
    source: Literal["own", "ha_history"]
    key: str  # 's:<seq>' or 'i:<import_id>' (D-38)
    session_no: int | None

    @property
    def has_value(self) -> bool:
        """Whether the role had a usable state at this time."""
        return self.value is not None or self.state is not None


def read_input_state(db: Database) -> InputState | None:
    """Read the meta keys and the upper bounds of the inputs (one short job).

    None for a data set without evaluation (an older schema in tests).
    """
    meta = dict(
        db.conn.execute(
            "SELECT key, value FROM meta WHERE key IN"
            " ('generation','eval_published_run','eval_invalid_from',"
            "'eval_invalid_count')"
        ).fetchall()
    )
    if "generation" not in meta:
        return None
    (upper_seq,) = db.conn.execute(
        "SELECT coalesce(max(seq), 0) FROM observation"
    ).fetchall()
    (upper_import,) = db.conn.execute(
        "SELECT coalesce(max(run_id), 0) FROM import_run WHERE status != 'running'"
    ).fetchall()
    (clock,) = db.conn.execute(
        "SELECT max(captured_at) FROM observation WHERE seq = ?", upper_seq
    ).fetchone()
    return InputState(
        generation=int(meta["generation"]),
        published_run=int(meta["eval_published_run"]),
        invalid_from=meta["eval_invalid_from"],
        invalid_count=int(meta["eval_invalid_count"]),
        upper_seq=upper_seq[0],
        upper_import=upper_import[0],
        clock=clock,
    )


def read_bindings(db: Database) -> list[RoleBinding]:
    """All bindings of the read roles, by vehicle, role and `valid_from`."""
    roles = READ_ROLES
    rows = db.conn.execute(
        "SELECT binding_id, scope, vehicle_id, role, unit, valid_from, valid_to"
        f" FROM binding WHERE role IN ({','.join('?' * len(roles))})"
        " ORDER BY coalesce(vehicle_id, ''), role, valid_from, binding_id",
        roles,
    ).fetchall()
    return [RoleBinding(*row) for row in rows]


def read_part(
    db: Database, state: InputState, after_seq: int, rows: int
) -> tuple[InputState, int | None]:
    """The next part of a rebuild: at most `rows` observations after `after_seq`.

    What a run would have read when the last of them was captured, and the
    earliest capture time in it. The last part ends with the input state.
    """
    upper = after_seq + rows
    if upper >= state.upper_seq:
        part = state
    else:
        clock = db.conn.execute(
            "SELECT captured_at FROM observation WHERE seq <= ?"
            " ORDER BY seq DESC LIMIT 1",
            (upper,),
        ).fetchone()
        at = None if clock is None else clock[0]
        part = replace(state, upper_seq=upper, clock=at, until=at)
    (earliest,) = db.conn.execute(
        "SELECT min(captured_at) FROM observation WHERE seq > ? AND seq <= ?",
        (after_seq, part.upper_seq),
    ).fetchone()
    return part, earliest


def _value(state: str | None, value_num: float | None) -> tuple[float | None, ...]:
    if state is None or state.strip().lower() in _NO_VALUE:
        return None, None
    if value_num is not None:
        return value_num, None
    return None, state


# Evidence time of an own observation (TRP-07).
_OWN_AT = (
    "CASE kind WHEN 'reported' THEN"
    " coalesce(ha_last_reported_at, ha_last_updated_at, captured_at)"
    " ELSE coalesce(ha_last_updated_at, ha_last_reported_at, captured_at) END"
)
_OWN_COLUMNS = (
    f"SELECT seq, session_no, kind, state, value_num, {_OWN_AT} FROM observation"
)
_IMPORTED_COLUMNS = (
    "SELECT s.import_id, s.at, s.state, s.value_num FROM imported_state s"
    " JOIN import_run r ON r.run_id = s.run_id"
)
_BOUNDARY_PAGE = 50
_PROOF_ROWS = 3_200  # searched for a parking proof, ten days
_CLOCK_ROWS = 20_000  # searched before the start of a window, a few days


def seq_at(db: Database, at_us: int) -> int:
    """The lowest `seq` captured at or after `at_us` (one short job).

    A binary search on the primary key: capture times rise with `seq`.
    """
    first, last = db.conn.execute(  # separately: together they scan an index
        "SELECT (SELECT min(seq) FROM observation), (SELECT max(seq) FROM observation)"
    ).fetchone()
    if first is None:
        return 1
    lo, hi = first, last + 1
    while lo < hi:
        mid = (lo + hi) // 2
        row = db.conn.execute(
            "SELECT captured_at FROM observation WHERE seq >= ? ORDER BY seq LIMIT 1",
            (mid,),
        ).fetchone()
        if row is None or row[0] >= at_us:
            hi = mid
        else:
            lo = mid + 1
    return lo


def window_start(db: Database, at_us: int) -> int:
    """The lowest `seq` of a window from `at_us` on, also after a clock step.

    Where the clock was set back, capture times do not rise and the search
    can end too late: rows shortly before it that belong to the window count.
    """
    first = seq_at(db, at_us)
    while True:
        (earlier,) = db.conn.execute(
            "SELECT min(seq) FROM (SELECT seq, captured_at FROM observation"
            " WHERE seq < ? ORDER BY seq DESC LIMIT ?) WHERE captured_at >= ?",
            (first, _CLOCK_ROWS, at_us),
        ).fetchone()
        if earlier is None:
            return first
        first = earlier


def proof_start(
    db: Database, bindings: Sequence[RoleBinding], before_us: int, upper_import: int
) -> int:
    """Begin of the last parking proof by the odometer before `before_us` (TRP-09).

    A trip after it needs one: the start of its window must not cut it off when
    outages or restarts have interrupted the recording since. The earliest one
    of all vehicles, or `before_us` where none is found.
    """
    found: dict[str | None, int] = {}
    before_seq = seq_at(db, before_us)
    for b in bindings:
        if b.role == "sensor.mileage" and b.valid_from < before_us:
            at = _last_proof(db, b.binding_id, before_seq, before_us, upper_import)
            if at is not None:
                found[b.vehicle_id] = max(at, found.get(b.vehicle_id, at))
    return min(found.values(), default=before_us)


def _last_proof(
    db: Database, binding_id: int, before_seq: int, before_us: int, upper_import: int
) -> int | None:
    params, limit = segments.Params(), _BOUNDARY_PAGE
    while True:
        imported = [
            _imported_row(row, binding_id)
            for row in db.conn.execute(
                _IMPORTED_COLUMNS + " WHERE s.binding_id = ? AND s.at < ?"
                " AND s.run_id <= ? AND r.status != 'running' AND s.own_coverage = 0"
                " ORDER BY s.at DESC LIMIT ?",
                (binding_id, before_us, upper_import, limit),
            )
        ]
        rows = _own_rows(
            db.conn.execute(
                _OWN_COLUMNS + " WHERE binding_id = ? AND seq < ?"
                " ORDER BY seq DESC LIMIT ?",
                (binding_id, before_seq, limit),
            ).fetchall(),
            binding_id,
        )
        full = [found for found in (rows, imported) if len(found) == limit]
        # Before it, one of the two sources is not read yet.
        whole = max((found[-1].at for found in full), default=0)
        readings = [
            segments.Reading(e.at, e.value, "", e.key, e.source, e.session_no)
            for e in sorted(rows + imported, key=lambda e: (e.at, e.key))
            if e.at >= whole
        ]
        for lo, hi in reversed(segments.coverage(readings, 0, params)):
            if hi - lo >= params.park_min:
                return max(r.at for r in readings if r.at <= hi - params.park_min)
        if not full or limit >= _PROOF_ROWS:
            return None
        limit *= 4


def _boundary(rows: list[Evidence]) -> list[Evidence]:
    """The newest row and the newest row with a value, oldest first."""
    if not rows:
        return []
    valued = next((e for e in rows if e.has_value), None)
    picked = [rows[0]] if valued is None or valued is rows[0] else [rows[0], valued]
    return sorted(picked, key=lambda e: e.at)


def read_own_boundary(db: Database, binding_id: int, before_seq: int) -> list[Evidence]:
    """The last own state before `before_seq` and the last one with a value."""
    rows = _own_rows(
        db.conn.execute(
            _OWN_COLUMNS
            + " WHERE binding_id = ? AND seq < ? ORDER BY seq DESC LIMIT ?",
            (binding_id, before_seq, _BOUNDARY_PAGE),
        ).fetchall(),
        binding_id,
    )
    if rows and not any(e.has_value for e in rows):
        rows[1:] = _own_rows(
            db.conn.execute(
                _OWN_COLUMNS + " WHERE binding_id = ? AND seq < ?"
                " AND (value_num IS NOT NULL OR (state IS NOT NULL AND"
                " lower(trim(state)) NOT IN ('unavailable','unknown','')"
                " AND kind NOT IN ('removed','absent')))"
                " ORDER BY seq DESC LIMIT 1",
                (binding_id, before_seq),
            ).fetchall(),
            binding_id,
        )
    return _boundary(rows)


def read_imported_boundary(
    db: Database, binding_id: int, before_us: int, upper_import: int
) -> list[Evidence]:
    """The last imported state before `before_us` and the last with a value."""
    rows = db.conn.execute(
        _IMPORTED_COLUMNS + " WHERE s.binding_id = ? AND s.at < ? AND s.run_id <= ?"
        " AND r.status != 'running' AND s.own_coverage = 0"
        " ORDER BY s.at DESC, s.import_id DESC",
        (binding_id, before_us, upper_import),
    )
    picked: list[Evidence] = []
    for row in rows:
        e = _imported_row(row, binding_id)
        picked.append(e)
        if e.has_value:
            break
    return _boundary(picked)


def read_first_valued(db: Database, binding_id: int) -> Evidence | None:
    """The earliest own or imported state with a value of a binding."""
    own = _own_rows(
        db.conn.execute(
            _OWN_COLUMNS + " WHERE binding_id = ? AND value_num IS NOT NULL"
            " ORDER BY seq LIMIT 1",
            (binding_id,),
        ).fetchall(),
        binding_id,
    )
    row = db.conn.execute(
        _IMPORTED_COLUMNS + " WHERE s.binding_id = ? AND s.value_num IS NOT NULL"
        " AND r.status != 'running' AND s.own_coverage = 0"
        " ORDER BY s.at, s.import_id LIMIT 1",
        (binding_id,),
    ).fetchone()
    found = own
    if row is not None:
        iid, at, state, num = row
        found = [*own, Evidence(binding_id, at, *_value(state, num), "ha_history",
                                f"i:{iid}", None)]  # fmt: skip
    return min(found, key=lambda e: (e.at, e.key), default=None)


def mileage_range(db: Database, vehicle_id: str) -> tuple[int | None, int | None]:
    """The times of the first and the newest odometer value of a vehicle."""
    times: list[int] = []
    for (bid,) in db.conn.execute(
        "SELECT binding_id FROM binding WHERE vehicle_id = ?"
        " AND role = 'sensor.mileage'",
        (vehicle_id,),
    ).fetchall():
        first = read_first_valued(db, bid)
        if first is None:
            continue
        times.append(first.at)
        for (at,) in db.conn.execute(
            f"SELECT * FROM (SELECT {_OWN_AT} FROM observation WHERE binding_id = ?"
            " AND value_num IS NOT NULL ORDER BY seq DESC LIMIT 1) UNION ALL"
            " SELECT max(s.at) FROM imported_state s JOIN import_run r"
            " ON r.run_id = s.run_id WHERE s.binding_id = ?"
            " AND s.value_num IS NOT NULL AND r.status != 'running'"
            " AND s.own_coverage = 0",
            (bid, bid),
        ):
            if at is not None:
                times.append(at)
    return min(times, default=None), max(times, default=None)


def read_own_page(
    db: Database, binding_id: int, after_seq: int, upper_seq: int, limit: int
) -> list[Evidence]:
    """Own observations of a binding after `after_seq`, by the index."""
    rows = db.conn.execute(
        _OWN_COLUMNS + " WHERE binding_id = ? AND seq > ? AND seq <= ?"
        " ORDER BY seq LIMIT ?",
        (binding_id, after_seq, upper_seq, limit),
    ).fetchall()
    return _own_rows(rows, binding_id)


def _own_rows(rows: list[tuple], binding_id: int) -> list[Evidence]:
    result = []
    for seq, session_no, kind, state, value_num, at in rows:
        if kind in ("removed", "absent"):
            state = None
        value, text = _value(state, value_num)
        result.append(
            Evidence(binding_id, at, value, text, "own", f"s:{seq}", session_no)
        )
    return result


def _imported_row(row: tuple, binding_id: int) -> Evidence:
    iid, at, state, num = row
    value, text = _value(state, num)
    return Evidence(binding_id, at, value, text, "ha_history", f"i:{iid}", None)


def read_imported_page(
    db: Database,
    binding_id: int,
    after_id: int,
    upper_import: int,
    limit: int,
    since_us: int | None = None,
    until_us: int | None = None,
) -> list[Evidence]:
    """Imported history of a binding not covered by own recording (TRP-07).

    Only finished runs up to `upper_import`; rows with `own_coverage = 1`
    duplicate own evidence of higher rank and are not read. With `since_us`
    only states at or after it (a window), with `until_us` none later.
    """
    rows = db.conn.execute(
        _IMPORTED_COLUMNS + " WHERE s.binding_id = ? AND s.import_id > ?"
        " AND s.run_id <= ? AND r.status != 'running' AND s.own_coverage = 0"
        " AND s.at >= ? AND s.at <= ? ORDER BY s.import_id LIMIT ?",
        (
            binding_id,
            after_id,
            upper_import,
            -(2**62) if since_us is None else since_us,
            2**62 if until_us is None else until_us,
            limit,
        ),
    ).fetchall()
    return [_imported_row(row, binding_id) for row in rows]


def read_trips_page(
    db: Database, after_id: int, upper_import: int, limit: int
) -> list[tuple[str, Trip]]:
    """Imported MyŠkoda trips of finished runs, by trip ID (TRP-13)."""
    rows = db.conn.execute(
        "SELECT t.vehicle_id, t.trip_id, t.start_at, t.end_at, t.odo_start_km,"
        " t.odo_end_km, t.distance_km, t.time_flags, t.driving_min, t.travel_min,"
        " t.soc_start, t.soc_end, t.public_stops, t.public_soc_gain,"
        " t.inconsistent FROM imported_trip t"
        " JOIN import_run r ON r.run_id = t.run_id"
        " WHERE t.trip_id > ? AND t.run_id <= ? AND r.status != 'running'"
        " ORDER BY t.trip_id LIMIT ?",
        (after_id, upper_import, limit),
    ).fetchall()
    return [(row[0], Trip(*row[1:])) for row in rows]


async def async_read_trips(
    runtime: Runtime, state: InputState, page_rows: int
) -> dict[str, list[Trip]]:
    """All imported MyŠkoda trips inside the input state, per vehicle."""
    result: dict[str, list[Trip]] = {}
    after = 0
    while state.upper_import:
        page = await runtime.async_query(
            lambda db, a=after: read_trips_page(db, a, state.upper_import, page_rows)
        )
        for vehicle_id, trip in page:
            result.setdefault(vehicle_id, []).append(trip)
        if len(page) < page_rows:
            break
        after = page[-1][1].trip_id
    return result


async def async_read_binding(
    runtime: Runtime,
    binding_id: int,
    state: InputState,
    page_rows: int,
    window: tuple[int, int] | None = None,
) -> list[Evidence]:
    """Evidence of a binding inside the input state, in pages (D-33).

    Own evidence first, then imported, each sorted by evidence time. With a
    `window` (start time, first `seq` captured at or after it) only the
    window and the boundary states before it (ANA-05, D-39).
    """
    own: list[Evidence] = []
    imported: list[Evidence] = []
    first_seq = 1
    if window is not None:
        since_us, first_seq = window
        own = await runtime.async_query(
            lambda db: read_own_boundary(db, binding_id, first_seq)
        )
        if state.upper_import:
            imported = await runtime.async_query(
                lambda db: read_imported_boundary(
                    db, binding_id, since_us, state.upper_import
                )
            )
            # An older one is not the state at the start of the window.
            known = max((e.at for e in own if e.has_value), default=None)
            if known is not None:
                imported = [e for e in imported if e.at >= known]
    boundary = len(own)
    while True:
        after = int(own[-1].key[2:]) if len(own) > boundary else first_seq - 1
        page = await runtime.async_query(
            lambda db, a=after: read_own_page(
                db, binding_id, a, state.upper_seq, page_rows
            )
        )
        own += page
        if len(page) < page_rows:
            break
    imported_boundary = len(imported)
    while state.upper_import:
        after = int(imported[-1].key[2:]) if len(imported) > imported_boundary else 0
        page = await runtime.async_query(
            lambda db, a=after: read_imported_page(
                db,
                binding_id,
                a,
                state.upper_import,
                page_rows,
                None if window is None else window[0],
                state.until,
            )
        )
        imported += page
        if len(page) < page_rows:
            break
    return sorted(own, key=lambda e: e.at) + sorted(imported, key=lambda e: e.at)


def coverage_gaps(
    evidence: Iterable[Evidence], obs_max_interval_us: int
) -> list[tuple[int, int]]:
    """Intervals in which a role was not continuously observed (TRP-07).

    Continuous observation: consecutive own observations with a value, in one
    recording session and at most `obs_max_interval` apart. Every other pair
    of consecutive own observations bounds a gap, including session changes
    and `unavailable` periods. Imported history is never continuous.
    """
    own = sorted((e for e in evidence if e.source == "own"), key=lambda e: e.at)
    gaps: list[tuple[int, int]] = []
    for prev, cur in zip(own, own[1:], strict=False):
        if (
            prev.has_value
            and cur.has_value
            and prev.session_no == cur.session_no
            and cur.at - prev.at <= obs_max_interval_us
        ):
            continue
        if gaps and gaps[-1][1] == prev.at:
            gaps[-1] = (gaps[-1][0], cur.at)  # one gap across unavailable states
        else:
            gaps.append((prev.at, cur.at))
    return gaps


# -- published rows for the domain sensors (ANA-06, ANA-07; review M5) -----


class PublishedRow(NamedTuple):
    """One published odometer segment of a vehicle, as the sensors need it."""

    segment_id: int
    cls: str
    state: str
    source: str
    unit: str
    odo_start: float
    odo_end: float
    start_lo: int | None
    start_hi: int
    start_basis: str
    end_lo: int | None
    end_hi: int | None
    end_basis: str | None
    soc_start: int | None
    soc_end: int | None
    soc_after: int | None

    @property
    def distance(self) -> float:
        """Distance in the binding unit."""
        return self.odo_end - self.odo_start


def read_published_page(
    db: Database, vehicle_id: str, after_id: int, limit: int
) -> list[PublishedRow]:
    """Published segments of a vehicle after `after_id`, by segment ID."""
    rows = db.conn.execute(
        "SELECT segment_id, class, state, source, unit, odo_start, odo_end,"
        " start_lo, start_hi, start_basis, end_lo, end_hi, end_basis, soc_start,"
        " soc_end, soc_after FROM segment WHERE vehicle_id = ? AND segment_id > ?"
        " ORDER BY segment_id LIMIT ?",
        (vehicle_id, after_id, limit),
    ).fetchall()
    return [PublishedRow(*row) for row in rows]


# Margin between capture time and evidence time when windows are found by seq.
_EVIDENCE_SLACK: Final = 3_600_000_000


def read_mileage_unit(db: Database, vehicle_id: str) -> str | None:
    """The unit of the newest mileage binding of a vehicle."""
    row = db.conn.execute(
        "SELECT unit FROM binding WHERE vehicle_id = ? AND role = 'sensor.mileage'"
        " ORDER BY valid_from DESC, binding_id DESC LIMIT 1",
        (vehicle_id,),
    ).fetchone()
    return None if row is None else row[0]


def mileage_evidence(
    db: Database, vehicle_id: str, windows: Sequence[tuple[int, int]]
) -> tuple[bool, list[int]]:
    """Whether the vehicle has any odometer value, and per window the first.

    Returns the earliest evidence time (TRP-07) of a value inside each window
    [start, end) that has one, ascending; each a short read by the index.
    """
    bindings = [
        bid
        for (bid,) in db.conn.execute(
            "SELECT binding_id FROM binding WHERE vehicle_id = ?"
            " AND role = 'sensor.mileage'",
            (vehicle_id,),
        )
    ]
    ever = any(read_first_valued(db, bid) is not None for bid in bindings)
    times = set()
    for start, end in windows if ever else ():
        first_seq = seq_at(db, start - _EVIDENCE_SLACK)
        last_seq = seq_at(db, end + _EVIDENCE_SLACK)
        for bid in bindings:
            own = db.conn.execute(
                f"SELECT {_OWN_AT} AS at FROM observation WHERE binding_id = ?"
                " AND seq >= ? AND seq < ? AND value_num IS NOT NULL"
                " AND kind NOT IN ('removed','absent') AND at >= ? AND at < ?"
                " ORDER BY seq LIMIT 1",
                (bid, first_seq, last_seq, start, end),
            ).fetchone()
            imported = db.conn.execute(
                "SELECT min(s.at) FROM imported_state s JOIN import_run r"
                " ON r.run_id = s.run_id WHERE s.binding_id = ?"
                " AND s.value_num IS NOT NULL AND r.status != 'running'"
                " AND s.own_coverage = 0 AND s.at >= ? AND s.at < ?",
                (bid, start, end),
            ).fetchone()
            found = [r[0] for r in (own, imported) if r is not None and r[0]]
            if found:
                times.add(min(found))
    return ever, sorted(times)
