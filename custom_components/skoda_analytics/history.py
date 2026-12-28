"""Import of the Home Assistant history of the bound roles (HIS-01, HIS-02, HIS-05).

Only the documented service `recorder.get_history` is used (D-28): states
without attributes, no coordinates. Windows are written one by one through
the writer thread together with the import cursor; imported states go into
`imported_state` (D-29), never into `observation`.
"""

from __future__ import annotations

import contextlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .adapter import _number
from .db import now_us
from .evidence import window_start

if TYPE_CHECKING:
    from .binding import Binding
    from .db import Database
    from .runtime import Runtime

RECORDER: Final = "recorder"
GET_HISTORY: Final = "get_history"
# Records per entity and call of recorder.get_history in Core 2026.12.2. A
# window with this many changes may be cut even when the service does not
# say so (the start state can count against the limit).
HISTORY_LIMIT: Final = 1000


class HistoryImportError(Exception):
    """The import cannot run; `reason` is a translation key."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# Why a role is not imported; the texts of the dialog name each (HIS-08).
SKIPPED: Final = ("not_in_registry", "unit_mismatch", "newer_than_period")


@dataclass(frozen=True, slots=True)
class RolePlan:
    """One role to import with the start of its proven epoch (D-30)."""

    binding_id: int
    entity_id: str
    scope: str
    start_us: int
    boundary: bool  # False when the epoch starts later: the earlier state is not ours


@dataclass(slots=True)
class Plan:
    """Roles to import and skipped roles with reasons; no IDs shown (HIS-08)."""

    start_us: int
    end_us: int
    roles: list[RolePlan] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)

    def groups(self) -> Counter[str]:
        return Counter(r.scope for r in self.roles)


def _us(when: datetime) -> int:
    return round(when.timestamp() * 1_000_000)


def _dt(us: int) -> datetime:
    return datetime.fromtimestamp(us / 1_000_000, UTC)


def plan(
    hass: HomeAssistant, bindings: dict[int, Binding], start_us: int, end_us: int
) -> Plan:
    """HIS-05: active bindings within consent; epoch from the registry."""
    result = Plan(start_us, end_us)
    registry = er.async_get(hass)
    for binding_id, binding in sorted(bindings.items()):
        entry = registry.async_get(binding.entity_id)
        if entry is None or entry.id != binding.entity_reg_id:
            result.skipped["not_in_registry"] += 1
            continue
        if (entry.unit_of_measurement or None) != (binding.unit or None):
            result.skipped["unit_mismatch"] += 1
            continue
        role_start = max(start_us, _us(entry.created_at))
        if role_start >= end_us:
            result.skipped["newer_than_period"] += 1
            continue
        result.roles.append(
            RolePlan(
                binding_id,
                binding.entity_id,
                binding.scope,
                role_start,
                boundary=role_start == start_us,
            )
        )
    return result


# -- writer thread -----------------------------------------------------------
def _start_run(db: Database, session_no: int, p: Plan, tz: str) -> tuple[int, dict]:
    """A new run; it continues after the cursor of an unfinished one.

    Always a run of its own: an evaluation may have read the unfinished run,
    and only later runs make its rows invalid (ANA-05).
    """
    row = db.conn.execute(
        "SELECT status, cursor FROM import_run WHERE kind = 'ha_history'"
        " AND window_from = ? AND window_to = ? ORDER BY run_id DESC LIMIT 1",
        (p.start_us, p.end_us),
    ).fetchone()
    cursor = "{}"
    if row is not None and row[0] in ("running", "failed"):
        cursor = row[1] or "{}"
    run_id = db.conn.execute(
        "INSERT INTO import_run (kind, session_no, started_at, status, window_from,"
        " window_to, cursor, tz) VALUES ('ha_history', ?, ?, 'running', ?, ?, ?, ?)",
        (session_no, now_us(), p.start_us, p.end_us, cursor, tz),
    ).lastrowid
    return run_id, {int(k): v for k, v in json.loads(cursor).items()}


def close_interrupted(db: Database) -> int:
    """Runs that a stop has left as `running` have failed (HIS-05).

    Their rows count from then on: the evaluation skips running imports only.
    """
    return db.conn.execute(
        "UPDATE import_run SET status = 'failed', finished_at = ?"
        " WHERE status = 'running'",
        (now_us(),),
    ).rowcount


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _own_states(
    db: Database, binding_id: int, times: list[int]
) -> dict[tuple[int, str], int]:
    """The first own observation per update time and state (HIS-02).

    One read for the whole window: no index covers the update time.
    """
    if not times:
        return {}
    since = min(times) - 1
    result: dict[tuple[int, str], int] = {}
    for seq, at, state in db.conn.execute(
        "SELECT seq, ha_last_updated_at, state FROM observation"
        " WHERE binding_id = ? AND seq >= ? AND ha_last_updated_at BETWEEN ? AND ?"
        " ORDER BY seq",
        (binding_id, window_start(db, since), since, max(times) + 1),
    ):
        result.setdefault((at, state), seq)
    return result


def _write_window(
    db: Database,
    run_id: int,
    binding_id: int,
    rows: list[tuple[str, int, str]],
    cursor: dict[int, int],
    counts: Counter[str],
) -> None:
    """Rows of one window plus the cursor, in the caller's transaction."""
    own = _own_states(db, binding_id, [at for _, at, _ in rows])
    for kind, at, state in rows:
        found = [seq for t in (at - 1, at, at + 1) if (seq := own.get((t, state)))]
        covered = db.conn.execute(
            "SELECT 1 FROM session WHERE activated_at IS NOT NULL"
            " AND activated_at <= ? AND coalesce(ended_at, last_commit_at, ?) >= ?"
            " LIMIT 1",
            (at, now_us(), at),
        ).fetchone()
        cur = db.conn.execute(
            "INSERT INTO imported_state (run_id, binding_id, kind, at, state,"
            " value_num, matches_seq, own_coverage) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT (binding_id, kind, at) DO NOTHING",
            (
                run_id,
                binding_id,
                kind,
                at,
                state,
                _number(state),
                min(found, default=None),
                int(covered is not None),
            ),
        )
        if cur.rowcount:
            counts["imported"] += 1
            counts["matched"] += bool(found)
        else:
            stored = db.conn.execute(
                "SELECT state FROM imported_state WHERE binding_id = ? AND kind = ?"
                " AND at = ?",
                (binding_id, kind, at),
            ).fetchone()
            counts["conflict" if stored[0] != state else "duplicate"] += 1
    db.conn.execute(
        "UPDATE import_run SET cursor = ?, counts = ? WHERE run_id = ?",
        (
            _canonical({str(k): v for k, v in cursor.items()}),
            _canonical(counts),
            run_id,
        ),
    )


def _finish_run(
    db: Database, run_id: int, status: str, counts: Counter[str], partial: list[int]
) -> None:
    db.conn.execute(
        "UPDATE import_run SET status = ?, finished_at = ?, counts = ?"
        " WHERE run_id = ?",
        (status, now_us(), _canonical({**counts, "partial_cutoffs": partial}), run_id),
    )


# -- event loop ----------------------------------------------------------------
async def _get_history(
    hass: HomeAssistant, entity_id: str, start_us: int, end_us: int, truncate: bool
) -> dict[str, Any]:
    response = await hass.services.async_call(
        RECORDER,
        GET_HISTORY,
        {
            "entity_id": [entity_id],
            "start_time": _dt(start_us),
            "end_time": _dt(end_us),
            "allow_truncation": truncate,
        },
        blocking=True,
        return_response=True,
    )
    assert isinstance(response, dict)
    return response


async def async_import(
    hass: HomeAssistant, runtime: Runtime, p: Plan
) -> tuple[str, Counter[str]]:
    """Run the plan window by window; returns the run status and counts."""
    if not hass.services.has_service(RECORDER, GET_HISTORY):
        raise HistoryImportError("recorder_unavailable")
    params = runtime.params
    window = round(params.import_window * 1_000_000)
    window_min = round(params.import_window_min * 1_000_000)
    tz = str(dt_util.get_default_time_zone())
    run_id, cursor = await runtime.async_transaction(
        lambda db, session_no: _start_run(db, session_no, p, tz)
    )
    counts: Counter[str] = Counter(roles=len(p.roles))
    partial: list[int] = []
    try:
        for role in p.roles:
            first = role.boundary and role.binding_id not in cursor
            t = max(role.start_us, cursor.get(role.binding_id, role.start_us))
            size = window
            while t < p.end_us:
                end = min(t + size, p.end_us)
                truncate = end - t <= window_min
                try:
                    # The service excludes a change exactly at the start time
                    # (it becomes the clamped start state): start 1 µs earlier.
                    response = await _get_history(
                        hass, role.entity_id, t - 1, end, truncate
                    )
                except ServiceValidationError:
                    if truncate:
                        raise
                    size = max(size // 2, window_min)  # HIS-02: smaller windows
                    continue
                rows: list[tuple[str, int, str]] = []
                intervals = response["history"].get(role.entity_id, [])
                for interval in intervals:
                    at = _us(dt_util.parse_datetime(interval["start"]))
                    if at < t:  # clamped start state: a boundary, no change
                        if first:
                            rows.append(("boundary", t, interval["state"]))
                        continue
                    rows.append(("changed", at, interval["state"]))
                full = sum(row[0] == "changed" for row in rows) >= HISTORY_LIMIT
                if full and not truncate:
                    size = max(size // 2, window_min)  # HIS-02: smaller windows
                    continue
                if intervals and (
                    full or role.entity_id in response.get("truncated", [])
                ):
                    partial.append(_us(dt_util.parse_datetime(intervals[-1]["end"])))
                cursor[role.binding_id] = end
                await runtime.async_transaction(
                    lambda db, _s, rows=rows, binding_id=role.binding_id: _write_window(
                        db, run_id, binding_id, rows, cursor, counts
                    )
                )
                first = False
                t, size = end, window
    except BaseException:  # also a closed dialog, which cancels the task
        # Without a writer the next start does it (`close_interrupted`).
        with contextlib.suppress(Exception):
            await runtime.async_transaction(
                lambda db, _s: _finish_run(db, run_id, "failed", counts, partial)
            )
        raise
    status = "partial" if partial else "done"
    await runtime.async_transaction(
        lambda db, _s: _finish_run(db, run_id, status, counts, partial)
    )
    return status, counts
