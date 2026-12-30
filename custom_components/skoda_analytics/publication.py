"""The published rows of the evaluation: scope, publication, invalidation (ANA-05).

Everything runs in the writer thread, or on the rows of a rebuild in parts
(`Parts`), which has the same tables in memory.

* `revised` (ANA-01) compares with the published rows by their D-38 keys,
  so it depends on what was published before, unlike every other column.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, Final

from . import charging, energy_evidence, evaluation, segments, validation
from .db import Database, now_us
from .evaluation import SOC_PROVISIONAL, Outcome, Scope
from .evidence import InputState, RoleBinding, read_bindings, read_input_state
from .published import (
    CHARGE_BEGIN,
    CHARGE_ENDED,
    FINDING_BEGIN,
    SEGMENT_BEGIN,
    SESSION_BEGIN,
)
from .units import canonical

# Flags of `segments.py` (the others are added by the evaluation).
_RAW_FLAGS: Final = segments.COVERAGE_GAP | segments.RECONSTRUCTED


def config_hash(bindings: Sequence[RoleBinding]) -> str:
    """ANA-05: algorithm, parameters, mapping versions and bindings read."""
    payload = {
        "algorithm": evaluation.ALGORITHM_VERSION,
        "segments": dataclasses.asdict(segments.Params()),
        "charging": dataclasses.asdict(charging.ChargingParams()),
        "link": dataclasses.asdict(validation.LinkParams()),
        "energy": dataclasses.asdict(energy_evidence.EvidenceParams()),
        "mappings": [
            charging.CHARGING_STATE_MAPPING_VERSION,
            charging.WALLBOX_STATUS_MAPPING_VERSION,
        ],
        "bindings": sorted(b.binding_id for b in bindings),
    }
    return hashlib.sha256(canonical(payload).encode()).hexdigest()[:16]


def rows_are_current(db: Database) -> bool:
    """Whether the published rows have the present configuration (ANA-05)."""
    row = db.conn.execute(
        "SELECT config_hash FROM eval_run WHERE run_id ="
        " (SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'eval_published_run')"
    ).fetchone()
    return row is not None and row[0] == config_hash(read_bindings(db))


_COUNTS: Final = (
    ("segment", "SELECT class, state, count(*) FROM segment GROUP BY 1, 2"),
    ("charging", "SELECT kind, state, count(*) FROM charging_segment GROUP BY 1, 2"),
    ("wallbox_session", "SELECT link, count(*) FROM wallbox_session GROUP BY 1"),
    ("finding", "SELECT kind, state, count(*) FROM finding GROUP BY 1, 2"),
)


def _counts(db: Database) -> dict[str, Any]:
    """Counts and states of all published rows only (D-43)."""
    counts: dict[str, Any] = {}
    for prefix, sql in _COUNTS:
        for *names, n in db.conn.execute(sql):
            counts[".".join((prefix, *names))] = n
    return counts


# The published rows, in the order in which references allow to insert them.
_TABLES: Final = (
    "segment", "segment_link", "wallbox_session", "charging_segment", "finding",
)  # fmt: skip
_SPIKE_REACH: Final = evaluation.WINDOW_MARGIN + charging.ChargingParams().soc_spike_max
# Rows that may not be kept: settled rows begin before the cutoff, all others
# after it. So: not settled, or begun but not ended before the
# cutoff. Only the begin matters: a lower bound before it comes from the last
# state before the window, which a bounded run reads (`evidence.py`).
_SCOPE_QUERIES: Final = (
    f"SELECT min({SEGMENT_BEGIN}) FROM segment WHERE {SEGMENT_BEGIN} < :c"
    " AND (state NOT IN ('consolidated','revised') OR flags & 32"
    " OR end_hi IS NULL OR end_hi >= :c)",
    f"SELECT min({CHARGE_BEGIN}) FROM charging_segment WHERE {CHARGE_BEGIN} < :c"
    " AND (state NOT IN ('consolidated','revised')"
    f" OR {CHARGE_ENDED} IS NULL OR {CHARGE_ENDED} >= :c)",
    f"SELECT min({SESSION_BEGIN}) FROM wallbox_session WHERE {SESSION_BEGIN} < :c"
    " AND (state NOT IN ('consolidated','revised') OR end_hi IS NULL"
    " OR end_hi >= :c)",
    # A spike is never resolved; it matters while the window can cut it off from
    # the values beside it.
    f"SELECT min({FINDING_BEGIN}) FROM finding WHERE state = 'quarantined'"
    f" AND {FINDING_BEGIN} < :c"
    f" AND (kind != 'soc_spike' OR {FINDING_BEGIN} >= :c - {_SPIKE_REACH})",
    # A charging segment and its wallbox session are kept or replaced together.
    "SELECT min(min(charge, session)) FROM"
    f" (SELECT session_id, {CHARGE_BEGIN} AS charge FROM charging_segment) JOIN"
    f" (SELECT session_id, {SESSION_BEGIN} AS session FROM wallbox_session)"
    " USING (session_id) WHERE (charge < :c) != (session < :c)",
    # So are a session and the one before it, from which the cable may still be
    # connected (TRP-12).
    "SELECT min(a.start_hi) FROM wallbox_session a JOIN wallbox_session b"
    " ON b.link = 'none' AND b.start_hi >= :c AND b.start_hi - a.end_hi <= :s"
    " WHERE a.start_hi < :c",
)


def read_scope(
    db: Database, state: InputState, chash: str, consolidate_after: int
) -> Scope | None:
    """The cutoff of a bounded run and its settled sections, or None (D-39)."""
    if state.published_run == 0 or state.invalid_from == "all":
        return None
    row = db.conn.execute(
        "SELECT as_of, config_hash, generation, upper_seq FROM eval_run"
        " WHERE run_id = ?",
        (state.published_run,),
    ).fetchone()
    if row is None or row[1] != chash or row[2] != state.generation:
        return None
    cutoff = row[0] - consolidate_after
    (captured,) = db.conn.execute(
        "SELECT min(captured_at) FROM observation WHERE seq > ?", (row[3],)
    ).fetchone()
    if captured is not None and captured < cutoff:
        return None  # the clock was set far back: everything anew
    if state.invalid_from:
        cutoff = min(cutoff, int(state.invalid_from))
    while True:
        found = [
            v
            for sql in _SCOPE_QUERIES
            for (v,) in db.conn.execute(
                sql, {"c": cutoff, "s": consolidate_after}
            ).fetchall()
            if v is not None
        ]
        earlier = min(found, default=cutoff)
        if earlier >= cutoff:
            break
        cutoff = earlier
    scope = Scope(cutoff)
    for row in db.conn.execute(
        "SELECT vehicle_id, class, source, unit, odo_start, odo_end, start_lo,"
        " start_hi, start_basis, end_lo, end_hi, end_basis, flags, first_increase_at,"
        " last_increase_at, departure_at, evidence, chain, raw_bounds FROM segment"
        " WHERE source IN ('own','ha_history') AND start_hi < ?"
        " ORDER BY vehicle_id, start_hi, odo_start",
        (cutoff,),
    ).fetchall():
        (vid, cls, source, unit, odo_start, odo_end, *bounds, flags, first_at,
         last_at, departure_at, evidence, chain, raw) = row  # fmt: skip
        if raw is not None:
            bounds = json.loads(raw)
        keys = json.loads(evidence)
        keys.pop("energy", None)  # it stays in its row (ANA-08.4)
        scope.sections.setdefault(vid, []).append(
            segments.Segment(
                vid,
                cls,
                segments.CONSOLIDATED,
                source,
                unit,
                odo_start,
                odo_end,
                *bounds,
                flags & _RAW_FLAGS,
                first_at,
                last_at,
                departure_at,
                keys,
                chain,
            )  # fmt: skip
        )
    kinds = (segments.ODOMETER_REGRESSION, segments.ODOMETER_JUMP)
    for vid, kind, found, at, evidence in db.conn.execute(
        "SELECT vehicle_id, kind, state, at_lo, evidence FROM finding"
        " WHERE kind IN (?, ?) AND at_lo < ? ORDER BY at_lo",
        (*kinds, cutoff),
    ).fetchall():
        keys = json.loads(evidence)["keys"]
        if found == segments.RESOLVED:
            scope.outliers.update(keys)
        elif kind == segments.ODOMETER_REGRESSION:
            scope.restarts[vid] = at, keys[0]
    _read_tails(db, scope)
    return scope


def _read_tails(db: Database, scope: Scope) -> None:
    """The kept rows from which the energy evidence continues (ANA-08.2)."""
    for (vid,) in db.conn.execute("SELECT vehicle_id FROM vehicle").fetchall():
        tails = []
        row = db.conn.execute(
            "SELECT segment_id, start_hi, odo_start, end_lo, end_hi, evidence"
            " FROM segment WHERE vehicle_id = ? AND start_hi < ?"
            " ORDER BY start_hi DESC, odo_start DESC LIMIT 1",
            (vid, scope.cutoff),
        ).fetchone()
        if row is not None:
            tails.append(
                energy_evidence.Tail(
                    "segment",
                    row[0],
                    energy_evidence.segment_order(row[1], row[2]),
                    energy_evidence.segment_park(row[1], row[3], row[4]),
                    json.loads(row[5]),
                )
            )
        row = db.conn.execute(
            "SELECT charge_id, start_hi, evidence_key, kind, end_lo, end_hi, evidence"
            " FROM charging_segment WHERE vehicle_id = ? AND start_hi < ?"
            " AND kind != 'imported_public'"
            " ORDER BY start_hi DESC, evidence_key DESC LIMIT 1",
            (vid, scope.cutoff),
        ).fetchone()
        if row is not None:
            tails.append(
                energy_evidence.Tail(
                    "charging_segment",
                    row[0],
                    energy_evidence.charge_order(row[1], row[2]),
                    energy_evidence.charge_park(*row[3:6]),
                    json.loads(row[6]),
                )
            )
        if tails:
            scope.tails[vid] = max(tails, key=lambda t: t.order)
    row = db.conn.execute(
        "SELECT end_hi, evidence FROM wallbox_session WHERE start_hi < ?"
        " ORDER BY start_hi DESC, evidence_key DESC LIMIT 1",
        (scope.cutoff,),
    ).fetchone()
    if row is not None:
        energy = json.loads(row[1])["energy"]
        scope.session = energy_evidence.PreviousSession(
            energy["high"], energy["peak"], row[0]
        )


def publish(
    db: Database,
    state: InputState,
    kind: str,
    chash: str,
    started_at: int,
    found: Outcome | Parts,
) -> int | None:
    """One transaction: check the meta keys, replace the rows of the scope."""
    current = read_input_state(db)
    if current is None or (
        current.generation,
        current.published_run,
        current.invalid_count,
    ) != (
        state.generation,
        state.published_run,
        state.invalid_count,
    ):
        return None
    settled = _read_settled(db, found.cutoff)
    run_id = _store(db, state, kind, chash, started_at, found)
    _mark_revised(db, settled, run_id)
    _finish(db, run_id, found.counts)
    return run_id


class Parts:
    """The rows of a rebuild in parts, before their publication (ANA-05).

    A part is computed like a bounded run after the one before, so that the
    evidence of one part only is in memory. The rows are small and stay here,
    in the tables of the data set, until all are published at once.
    """

    cutoff: None = None  # all rows are replaced

    def __init__(self, bindings: Sequence[RoleBinding]) -> None:
        self._db = Database.in_memory()
        self._db.conn.executemany(
            "INSERT INTO vehicle VALUES (?, '', 0)",
            sorted({(b.vehicle_id,) for b in bindings if b.vehicle_id}),
        )
        self.as_of = 0
        self.counts: dict[str, Any] = {}
        # A run can be cancelled while one of its jobs still runs in a thread:
        # closing a connection in use ends the process.
        self._in_use = threading.Lock()
        self._closed = False

    @contextmanager
    def _use(self) -> Iterator[None]:
        with self._in_use:
            if self._closed:
                raise RuntimeError("closed")
            try:
                yield
            finally:
                if self._closed:
                    self._db.close()

    def close(self) -> None:
        """Free the memory, now or when the job that uses it ends."""
        self._closed = True
        if self._in_use.acquire(blocking=False):
            self._db.close()
            self._in_use.release()

    def scope(
        self, state: InputState, chash: str, consolidate_after: int
    ) -> Scope | None:
        """Where the next part begins; None before the first one."""
        with self._use():
            return read_scope(self._db, self._own(state), chash, consolidate_after)

    def add(self, state: InputState, chash: str, outcome: Outcome) -> None:
        """Take over the rows of a part."""
        with self._use():
            self._db.begin()
            run_id = _store(self._db, self._own(state), "rebuild", chash, 0, outcome)
            _finish(self._db, run_id, outcome.counts)
            self._db.commit()
        self.as_of, self.counts = outcome.as_of, outcome.counts

    def _own(self, state: InputState) -> InputState:
        own = read_input_state(self._db)
        assert own is not None
        return replace(state, published_run=own.published_run, invalid_from="")

    def copy(self, db: Database, run_id: int) -> None:
        """Insert all rows into the data set, as rows of this run."""
        with self._use():
            for table in _TABLES:
                cursor = self._db.conn.execute(f"SELECT * FROM {table}")  # noqa: S608
                names = [column[0] for column in cursor.description]
                values = ["?" if n != "run_id" else str(run_id) for n in names]
                at = names.index("run_id") if "run_id" in names else len(names)
                db.conn.executemany(
                    f"INSERT INTO {table} ({', '.join(names)})"  # noqa: S608
                    f" VALUES ({', '.join(values)})",
                    (row[:at] + row[at + 1 :] for row in cursor),
                )


def _store(
    db: Database,
    state: InputState,
    kind: str,
    chash: str,
    started_at: int,
    found: Outcome | Parts,
) -> int:
    """Replace the rows of the scope by those of a new run."""
    cutoff = found.cutoff
    for table, begin in (
        ("segment_link", None),
        ("finding", FINDING_BEGIN),
        ("charging_segment", CHARGE_BEGIN),
        ("wallbox_session", SESSION_BEGIN),
        ("segment", SEGMENT_BEGIN),
    ):
        if cutoff is None:
            db.conn.execute(f"DELETE FROM {table}")  # noqa: S608 - constants
        elif begin is None:
            db.conn.execute(
                "DELETE FROM segment_link WHERE segment_id IN"
                f" (SELECT segment_id FROM segment WHERE {SEGMENT_BEGIN} >= ?)",
                (cutoff,),
            )
        else:
            db.conn.execute(
                f"DELETE FROM {table} WHERE {begin} IS NULL OR {begin} >= ?",  # noqa: S608
                (cutoff,),
            )
    # Run IDs keep rising although rows are replaced (eval_published_run).
    run_id = state.published_run + 1
    db.conn.execute(
        "INSERT INTO eval_run (run_id, kind, generation, upper_seq, upper_import,"
        " config_hash, scope_from, as_of, started_at, published_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            kind,
            state.generation,
            state.upper_seq,
            state.upper_import or None,
            chash,
            cutoff,
            found.as_of,
            started_at,
            now_us(),
        ),
    )
    if isinstance(found, Parts):
        found.copy(db, run_id)
    else:
        _insert(db, run_id, found)
    return run_id


def _insert(db: Database, run_id: int, outcome: Outcome) -> None:
    for table, row_id, grown in outcome.grown:
        key = "segment_id" if table == "segment" else "charge_id"
        db.conn.execute(
            f"UPDATE {table} SET evidence = ? WHERE {key} = ?",  # noqa: S608
            (canonical(grown), row_id),
        )
    db.conn.executemany(
        "INSERT INTO segment (run_id, vehicle_id, class, state, source, unit, chain,"
        " odo_start, odo_end, start_lo, start_hi, start_basis, end_lo, end_hi,"
        " end_basis, soc_start, soc_end, soc_after, flags, evidence,"
        " first_increase_at, last_increase_at, departure_at, raw_bounds)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
        " ?)",
        [
            (
                run_id, s.vehicle_id, s.cls, s.state, s.source, s.unit,
                s.chain, s.odo_start, s.odo_end, s.start_lo, s.start_hi,
                s.start_basis, s.end_lo, s.end_hi, s.end_basis, soc["soc_start"],
                soc["soc_end"], soc["soc_after"], s.flags, canonical(s.evidence),
                s.first_increase_at, s.last_increase_at, s.departure_at,
                _raw(outcome.raw_bounds.get(validation.segment_key(s))),
            )
            for s, soc in outcome.segments
        ],
    )  # fmt: skip
    segment_ids = {
        (vid, unit, chain, odo): sid
        for sid, vid, unit, chain, odo in db.conn.execute(
            "SELECT segment_id, vehicle_id, unit, chain, odo_start FROM segment"
            " WHERE run_id = ?",
            (run_id,),
        )
    }
    db.conn.executemany(
        "INSERT INTO segment_link (segment_id, trip_id, overlap_km) VALUES (?, ?, ?)",
        [
            (segment_ids[link.segment_key], link.trip_id, link.overlap_km)
            for link in outcome.links
            if link.segment_key in segment_ids
        ],
    )
    session_ids = {}
    for w in outcome.sessions:
        session_ids[w.evidence_key] = db.conn.execute(
            "INSERT INTO wallbox_session (run_id, evidence_key, state,"
            " mapping_version, connected_at, disconnected_at, start_lo, start_hi,"
            " end_lo, end_hi, link, flags, evidence)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, w.evidence_key, w.state, w.mapping_version,
                w.connected_at,
                w.disconnected_at, w.start_lo, w.start_hi, w.end_lo, w.end_hi,
                w.link, w.flags, canonical(w.evidence),
            ),
        ).lastrowid  # fmt: skip
    db.conn.executemany(
        "INSERT INTO charging_segment (run_id, vehicle_id, evidence_key, kind,"
        " state, mapping_version, charge_type, site, session_id, start_lo,"
        " start_hi, start_basis, end_lo, end_hi, end_basis, soc_start, soc_end,"
        " soc_gain, stop_count, peak_power_kw, flags, evidence)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                run_id, c.vehicle_id, c.evidence_key, c.kind, c.state,
                c.mapping_version, c.charge_type, c.site,
                session_ids.get(c.session_key or ""), c.start_lo, c.start_hi,
                c.start_basis, c.end_lo, c.end_hi, c.end_basis, c.soc_start,
                c.soc_end, c.soc_gain, c.stop_count, c.peak_power_kw, int(c.flags),
                canonical(c.evidence),
            )
            for c in outcome.charges
        ],
    )  # fmt: skip
    db.conn.executemany(
        "INSERT INTO finding (run_id, vehicle_id, kind, state, at_lo, at_hi,"
        " evidence) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(run_id, *f[:5], canonical(f[5])) for f in outcome.findings],
    )


def _finish(db: Database, run_id: int, counts: dict[str, Any]) -> None:
    """Drop runs without rows, count the rows, declare the run published."""
    db.conn.execute(
        "DELETE FROM eval_run WHERE run_id != :r AND run_id NOT IN"
        " (SELECT run_id FROM segment UNION SELECT run_id FROM charging_segment"
        " UNION SELECT run_id FROM wallbox_session UNION SELECT run_id FROM finding)",
        {"r": run_id},
    )
    db.conn.execute(
        "UPDATE eval_run SET counts = ? WHERE run_id = ?",
        (canonical(_counts(db) | counts), run_id),
    )
    db.conn.executemany(
        "UPDATE meta SET value = ? WHERE key = ?",
        [(str(run_id), "eval_published_run"), ("", "eval_invalid_from")],
    )


def _raw(bounds: list | None) -> str | None:
    return None if bounds is None else canonical(bounds)


# ANA-01: a consolidated row whose content changes becomes `revised`. Rows are
# matched by their D-38 keys; a revised row stays revised.
_REVISIONS: Final = (  # table, key, content, begin
    (
        "segment",
        ("vehicle_id", "unit", "chain", "odo_start"),
        f"class, odo_end, start_lo, start_hi, end_lo, end_hi,"
        f" flags & ~{SOC_PROVISIONAL}",
        SEGMENT_BEGIN,
    ),
    (
        "charging_segment",
        ("vehicle_id", "evidence_key"),
        "kind, start_lo, start_hi, end_lo, end_hi, soc_gain",
        CHARGE_BEGIN,
    ),
    (
        "wallbox_session",
        ("evidence_key",),
        "start_lo, start_hi, end_lo, end_hi, link",
        SESSION_BEGIN,
    ),
)


def _read_settled(db: Database, cutoff: int | None) -> list[dict[tuple, tuple]]:
    """State and content of the settled rows that a publication replaces."""
    found = []
    for table, key, content, begin in _REVISIONS:
        n = len(key)
        sql = (
            f"SELECT {', '.join(key)}, state, {content} FROM {table}"  # noqa: S608
            f" WHERE state IN ('consolidated','revised')"
            f" AND ({begin} IS NULL OR {begin} >= ?)"
        )
        rows = db.conn.execute(sql, (-(2**62) if cutoff is None else cutoff,))
        found.append({row[:n]: row[n:] for row in rows})
    return found


def _mark_revised(db: Database, settled: list[dict[tuple, tuple]], run_id: int) -> None:
    for (table, key, content, _begin), old in zip(_REVISIONS, settled, strict=True):
        n = len(key)
        revised = [
            row[:n]
            for row in db.conn.execute(
                f"SELECT {', '.join(key)}, state, {content} FROM {table}"  # noqa: S608
                " WHERE run_id = ?",
                (run_id,),
            )
            if (before := old.get(row[:n])) is not None
            and (before[0] == "revised" or before[1:] != row[n + 1 :])
        ]
        db.conn.executemany(
            f"UPDATE {table} SET state = 'revised' WHERE"  # noqa: S608
            f" {' AND '.join(f'{k} = ?' for k in key)}",
            revised,
        )


def invalidate(db: Database, raise_generation: bool = False) -> None:
    """Mark everything invalid (ANA-05); with a rebuild request also D-35."""
    _mark_invalid(db, None)
    db.conn.execute(
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
        " WHERE key = 'eval_invalid_count'"
        + (" OR key = 'generation'" if raise_generation else "")
    )


def invalidate_imports(db: Database) -> None:
    """ANA-05: an import marks invalid from its earliest imported time.

    The imported rows not yet included in the published run (import runs
    above its `upper_import`) decide; with none, nothing becomes invalid,
    but a run that read the old state is still discarded.
    """
    (upper,) = db.conn.execute(
        "SELECT coalesce(max(upper_import), 0) FROM eval_run WHERE run_id ="
        " (SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'eval_published_run')"
    ).fetchone()
    earliest = [
        v
        for sql in (
            "SELECT min(at) FROM imported_state WHERE run_id > ?",
            "SELECT min(start_at) FROM imported_trip WHERE run_id > ?",
        )
        for (v,) in db.conn.execute(sql, (upper,)).fetchall()
        if v is not None
    ]
    if earliest:
        _mark_invalid(db, min(earliest))
    db.conn.execute(
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
        " WHERE key = 'eval_invalid_count'"
    )


def _mark_invalid(db: Database, at: int | None) -> None:
    (current,) = db.conn.execute(
        "SELECT value FROM meta WHERE key = 'eval_invalid_from'"
    ).fetchone()
    if at is None or current == "all":
        value = "all"
    else:
        value = str(at if current == "" else min(at, int(current)))
    db.conn.execute(
        "UPDATE meta SET value = ? WHERE key = 'eval_invalid_from'", (value,)
    )
