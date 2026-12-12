"""Evidence of the evaluation, read through the writer (TRP-07, ANA-05, D-33).

Every read is a short job of at most `eval_page_rows` rows in the writer
thread; no read transaction spans two jobs. A run first reads its input state
and then only rows inside it, so recording may continue meanwhile.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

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
INSTALLATION_ROLES = ("wallbox_power", "wallbox_status", "wallbox_session_energy")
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
    return InputState(
        generation=int(meta["generation"]),
        published_run=int(meta["eval_published_run"]),
        invalid_from=meta["eval_invalid_from"],
        invalid_count=int(meta["eval_invalid_count"]),
        upper_seq=upper_seq[0],
        upper_import=upper_import[0],
    )


def read_bindings(db: Database) -> list[RoleBinding]:
    """All bindings of the read roles, by vehicle, role and `valid_from`."""
    roles = (*VEHICLE_ROLES, *INSTALLATION_ROLES)
    rows = db.conn.execute(
        "SELECT binding_id, scope, vehicle_id, role, unit, valid_from, valid_to"
        f" FROM binding WHERE role IN ({','.join('?' * len(roles))})"
        " ORDER BY coalesce(vehicle_id, ''), role, valid_from, binding_id",
        roles,
    ).fetchall()
    return [RoleBinding(*row) for row in rows]


def _value(state: str | None, value_num: float | None) -> tuple[float | None, ...]:
    if state is None or state.strip().lower() in _NO_VALUE:
        return None, None
    if value_num is not None:
        return value_num, None
    return None, state


def read_own_page(
    db: Database, binding_id: int, after_seq: int, upper_seq: int, limit: int
) -> list[Evidence]:
    """Own observations of a binding after `after_seq`, by the index."""
    rows = db.conn.execute(
        "SELECT seq, session_no, kind, state, value_num, CASE kind"
        " WHEN 'reported' THEN"
        " coalesce(ha_last_reported_at, ha_last_updated_at, captured_at)"
        " ELSE coalesce(ha_last_updated_at, ha_last_reported_at, captured_at) END"
        " FROM observation WHERE binding_id = ? AND seq > ? AND seq <= ?"
        " ORDER BY seq LIMIT ?",
        (binding_id, after_seq, upper_seq, limit),
    ).fetchall()
    result = []
    for seq, session_no, kind, state, value_num, at in rows:
        if kind in ("removed", "absent"):
            state = None
        value, text = _value(state, value_num)
        result.append(
            Evidence(binding_id, at, value, text, "own", f"s:{seq}", session_no)
        )
    return result


def read_imported_page(
    db: Database, binding_id: int, after_id: int, upper_import: int, limit: int
) -> list[Evidence]:
    """Imported history of a binding not covered by own recording (TRP-07).

    Only finished runs up to `upper_import`; rows with `own_coverage = 1`
    duplicate own evidence of higher rank and are not read.
    """
    rows = db.conn.execute(
        "SELECT s.import_id, s.at, s.state, s.value_num FROM imported_state s"
        " JOIN import_run r ON r.run_id = s.run_id"
        " WHERE s.binding_id = ? AND s.import_id > ? AND s.run_id <= ?"
        " AND r.status != 'running' AND s.own_coverage = 0"
        " ORDER BY s.import_id LIMIT ?",
        (binding_id, after_id, upper_import, limit),
    ).fetchall()
    return [
        Evidence(binding_id, at, *_value(state, num), "ha_history", f"i:{iid}", None)
        for iid, at, state, num in rows
    ]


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
    runtime: Runtime, binding_id: int, state: InputState, page_rows: int
) -> list[Evidence]:
    """All evidence of a binding inside the input state, in pages (D-33).

    Own evidence first, then imported, each sorted by evidence time.
    """
    own: list[Evidence] = []
    while True:
        after = int(own[-1].key[2:]) if own else 0
        page = await runtime.async_query(
            lambda db, a=after: read_own_page(
                db, binding_id, a, state.upper_seq, page_rows
            )
        )
        own += page
        if len(page) < page_rows:
            break
    imported: list[Evidence] = []
    while state.upper_import:
        after = int(imported[-1].key[2:]) if imported else 0
        page = await runtime.async_query(
            lambda db, a=after: read_imported_page(
                db, binding_id, a, state.upper_import, page_rows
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
