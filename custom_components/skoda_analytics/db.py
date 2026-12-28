"""SQLite data set: schema, migration, startup check, statements (DBS-01 to DBS-07).

Used only by the writer thread (ARC-04, DBS-09). No ORM; parameterized SQL.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from .adapter import Observation
    from .binding import Binding

APPLICATION_ID: Final = 0x534B4F41  # 'SKOA'
SCHEMA_VERSION: Final = 4
MIN_SQLITE: Final = (3, 37, 0)  # STRICT tables
SCHEMA: Final = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
# Migration n -> n + 1 by target version (HIS-04); schema.sql stays schema 1.
MIGRATIONS: Final = {
    target: (Path(__file__).parent / f"migration_{target}.sql").read_text(
        encoding="utf-8"
    )
    for target in (2, 3, 4)
}

_OBS_COLUMNS: Final = (
    "ordinal, binding_id, kind, state, value_num, attrs, flags, event_at,"
    " ha_last_changed_at, ha_last_updated_at, ha_last_reported_at,"
    " captured_at, captured_mono"
)
_INSERT_OBS: Final = (
    f"INSERT INTO observation (session_no, {_OBS_COLUMNS})"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)


def now_us() -> int:
    """Wall clock in microseconds since the epoch, UTC (D-01)."""
    return time.time_ns() // 1000


class DataSetError(Exception):
    """The data set cannot be used: missing, foreign, unknown schema, damaged."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ErrorClass(StrEnum):
    """Error classes of WRT-04."""

    TRANSIENT = "transient"
    RESOURCE = "resource"
    IO = "io"  # repeated -> data set
    UNIQUE = "unique"  # capture ID present -> reconciliation (WRT-03)
    SINGLE = "single"
    INTEGRITY = "integrity"
    DATA_SET = "data_set"


def classify(err: BaseException) -> ErrorClass:
    """Map an SQLite error to its class by the (extended) result code."""
    code = getattr(err, "sqlite_errorcode", None)
    if code is None:
        return (
            ErrorClass.SINGLE if isinstance(err, sqlite3.Error) else ErrorClass.DATA_SET
        )
    primary = code & 0xFF
    if primary in (5, 6):  # BUSY, LOCKED
        return ErrorClass.TRANSIENT
    if primary in (8, 13, 14):  # READONLY, FULL, CANTOPEN
        return ErrorClass.RESOURCE
    if primary == 10:  # IOERR
        return ErrorClass.IO
    if primary in (11, 26):  # CORRUPT, NOTADB
        return ErrorClass.DATA_SET
    if primary == 19:  # CONSTRAINT
        if code == 787:  # FOREIGNKEY
            return ErrorClass.INTEGRITY
        if code in (1555, 2067):  # PRIMARYKEY, UNIQUE
            return ErrorClass.UNIQUE
    return ErrorClass.SINGLE


# Errors that may pass by themselves: the opening is repeated (WRT-04).
PASSING: Final = (ErrorClass.TRANSIENT, ErrorClass.RESOURCE, ErrorClass.IO)


@dataclass(frozen=True, slots=True)
class StoredBinding:
    """An active binding as stored (valid_to IS NULL)."""

    binding_id: int
    identity: tuple


@dataclass(frozen=True, slots=True)
class StartState:
    """What the writer found and created at startup."""

    created: bool
    db_uuid: str
    session_no: int
    vehicles: dict[str, str]  # vehicle_id -> label
    bindings: list[StoredBinding]
    next_binding_id: int
    unclean: int  # previous sessions closed as unclean


def _row_to_obs(session_no: int, o: Observation) -> tuple:
    return (
        session_no,
        o.ordinal,
        o.binding_id,
        o.kind,
        o.state,
        o.value_num,
        o.attrs,
        o.flags,
        o.event_at,
        o.ha_last_changed_at,
        o.ha_last_updated_at,
        o.ha_last_reported_at,
        o.captured_at,
        o.captured_mono,
    )


class Database:
    """One connection, explicit transactions (DBS-02)."""

    def __init__(self, path: Path, conn: sqlite3.Connection) -> None:
        self.path = path
        self.conn = conn

    # -- opening -----------------------------------------------------------
    @classmethod
    def open(
        cls, path: Path, *, create: bool, busy_timeout: float, version: str
    ) -> tuple[Database, bool]:
        """Open or, only on a confirmed first setup, create the data set."""
        if sqlite3.sqlite_version_info < MIN_SQLITE:
            raise DataSetError("sqlite_version")
        exists = path.exists()
        if exists and create and path.stat().st_size == 0:
            exists = False  # left by a first setup that could not write
        if not exists and not create:
            raise DataSetError("missing")  # BAK-06: never re-initialize silently
        if not exists:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(path.parent, 0o700)
        try:
            conn = sqlite3.connect(path, autocommit=True, check_same_thread=True)
        except sqlite3.Error as err:
            if classify(err) in PASSING:
                raise
            raise DataSetError("unreadable") from err
        db = cls(path, conn)
        try:
            db._configure(busy_timeout)
            if not exists:
                os.chmod(path, 0o600)
                db._create(version)
            db.startup_check(version)
        except DataSetError:
            conn.close()
            raise
        except sqlite3.Error as err:
            conn.close()
            if classify(err) in PASSING:
                raise
            raise DataSetError("damaged") from err
        except BaseException:
            conn.close()
            raise
        return db, not exists

    @classmethod
    def in_memory(cls) -> Database:
        """The empty tables of a data set, for rows that are not stored yet.

        Without foreign keys, and for one thread at a time, not always the same.
        """
        conn = sqlite3.connect(":memory:", autocommit=True, check_same_thread=False)
        db = cls(Path(":memory:"), conn)
        db.begin()
        for script in (SCHEMA, *MIGRATIONS.values()):
            db._script(script)
        db.commit()
        return db

    def _configure(self, busy_timeout: float) -> None:
        self.conn.execute("PRAGMA journal_mode=DELETE")
        self.conn.execute("PRAGMA synchronous=EXTRA")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute(f"PRAGMA busy_timeout={int(busy_timeout * 1000)}")

    def _create(self, version: str) -> None:
        """Schema 1 and every migration in one transaction."""
        self.begin()
        try:
            self._script(SCHEMA)
            self.conn.executemany(
                "INSERT INTO meta VALUES (?, ?)",
                [
                    ("db_uuid", str(uuid.uuid4())),
                    ("created_at", str(now_us())),
                    ("created_by_version", version),
                ],
            )
            for target in sorted(MIGRATIONS):
                self._script(MIGRATIONS[target])
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.commit()
        except BaseException:
            self.rollback()
            raise

    def _script(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.conn.execute(statement)

    def _migrate(self, current: int, version: str) -> None:
        """DBS-06/HIS-04: one transaction to SCHEMA_VERSION; unchanged on error."""
        self.begin()
        try:
            for target in range(current + 1, SCHEMA_VERSION + 1):
                self._script(MIGRATIONS[target])
                self.conn.execute(
                    "INSERT INTO meta VALUES (?, ?)",
                    (f"migrated_to_{target}", f"{now_us()} {version}"),
                )
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.commit()
        except BaseException:
            self.rollback()
            raise

    def pragmas(self) -> dict[str, Any]:
        """Effective PRAGMAs and identity of the file."""
        return {
            name: self.conn.execute(f"PRAGMA {name}").fetchone()[0]
            for name in (
                "application_id",
                "user_version",
                "journal_mode",
                "synchronous",
                "foreign_keys",
            )
        }

    def startup_check(self, version: str) -> None:
        """DBS-07: identity, schema version, quick_check, PRAGMAs, migration."""
        pragma = self.pragmas()
        if pragma["application_id"] != APPLICATION_ID:
            raise DataSetError("foreign")
        current = pragma["user_version"]
        if not 1 <= current <= SCHEMA_VERSION:
            raise DataSetError("schema")  # unknown or newer: never written
        if self.conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise DataSetError("damaged")
        if (pragma["journal_mode"], pragma["synchronous"], pragma["foreign_keys"]) != (
            "delete",
            3,  # EXTRA
            1,
        ):
            raise DataSetError("pragmas")
        if current < SCHEMA_VERSION:
            try:
                self._migrate(current, version)
            except sqlite3.Error as err:
                if classify(err) in PASSING:
                    raise
                raise DataSetError("migration") from err

    def close(self) -> None:
        """Close the connection (no open transaction is left behind)."""
        if self.conn.in_transaction:
            self.conn.execute("ROLLBACK")
        self.conn.close()

    # -- transactions ------------------------------------------------------
    def begin(self) -> None:
        """Start a write transaction."""
        self.conn.execute("BEGIN IMMEDIATE")

    def commit(self) -> None:
        """Commit the open transaction."""
        self.conn.execute("COMMIT")

    def rollback(self) -> None:
        """Roll back if a transaction is still open; never raises."""
        try:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    # -- startup and sessions ----------------------------------------------
    def start(
        self, created: bool, session: dict[str, Any], expected_uuid: str | None
    ) -> StartState:
        """Close open sessions as unclean, load state, register a session.

        A data set other than the expected one is not written (BAK-06).
        """
        db_uuid = self.conn.execute(
            "SELECT value FROM meta WHERE key = 'db_uuid'"
        ).fetchone()
        if db_uuid is None:
            raise DataSetError("damaged")
        if expected_uuid is not None and db_uuid[0] != expected_uuid:
            raise DataSetError("replaced")
        started_at = session["started_at"]
        self.begin()
        open_sessions = self.conn.execute(
            "SELECT session_no, started_at, last_commit_at FROM session"
            " WHERE end_status IS NULL"
        ).fetchall()
        for session_no, started, last_commit in open_sessions:
            self.conn.execute(
                "UPDATE session SET end_status = 'unclean' WHERE session_no = ?",
                (session_no,),
            )
            self.conn.execute(
                "INSERT INTO gap (session_no, binding_id, cause, start_at, end_at,"
                " lost_count) VALUES (?, NULL, 'unclean_end', ?, ?, NULL)",
                (session_no, last_commit or started, started_at),
            )
        cursor = self.conn.execute(
            "INSERT INTO session (session_uuid, started_at, ha_version,"
            " integration_version, python_version, sqlite_version, tz)"
            " VALUES (:session_uuid, :started_at, :ha_version, :integration_version,"
            " :python_version, :sqlite_version, :tz)",
            session,
        )
        session_no = cursor.lastrowid
        self.commit()
        vehicles = dict(self.conn.execute("SELECT vehicle_id, label FROM vehicle"))
        bindings = [
            StoredBinding(row[0], _identity(row[1:]))
            for row in self.conn.execute(
                "SELECT binding_id, scope, vehicle_id, role, entity_reg_id, unit,"
                " consent, report_policy, semantics, roles_version FROM binding"
                " WHERE valid_to IS NULL"
            )
        ]
        max_id = self.conn.execute("SELECT max(binding_id) FROM binding").fetchone()[0]
        return StartState(
            created=created,
            db_uuid=db_uuid[0],
            session_no=session_no,
            vehicles=vehicles,
            bindings=bindings,
            next_binding_id=(max_id or 0) + 1,
            unclean=len(open_sessions),
        )

    def activate(self, session_no: int, at: int) -> None:
        """Record when capture became active (COV-01)."""
        self.conn.execute(
            "UPDATE session SET activated_at = ? WHERE session_no = ?",
            (at, session_no),
        )

    def end_session(self, session_no: int, at: int, counters: Sequence[int]) -> None:
        """Close the session as clean on an orderly end (WRT-06)."""
        self.conn.execute(
            "UPDATE session SET ended_at = ?, end_status = 'clean', n_received = ?,"
            " n_stored = ?, n_dropped = ? WHERE session_no = ?",
            (at, *counters, session_no),
        )

    def update_session(
        self, session_no: int, last_commit_at: int, counters: Sequence[int]
    ) -> None:
        """Persist the counters with every commit (WRT-02, WRT-05)."""
        self.conn.execute(
            "UPDATE session SET last_commit_at = ?, n_received = ?, n_stored = ?,"
            " n_dropped = ? WHERE session_no = ?",
            (last_commit_at, *counters, session_no),
        )

    # -- control items -----------------------------------------------------
    def upsert_vehicle(self, vehicle_id: str, label: str, at: int) -> None:
        """Register a vehicle or update its label."""
        self.conn.execute(
            "INSERT INTO vehicle VALUES (?, ?, ?)"
            " ON CONFLICT (vehicle_id) DO UPDATE SET label = excluded.label",
            (vehicle_id, label, at),
        )

    def add_binding(self, binding_id: int, b: Binding, at: int) -> None:
        """Persist a binding; idempotent by its ID."""
        self.conn.execute(
            "INSERT INTO binding (binding_id, scope, vehicle_id, role, roles_version,"
            " entity_reg_id, device_id, entry_id, entity_id, unit, semantics,"
            " consent, report_policy, valid_from) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT (binding_id) DO NOTHING",
            (
                binding_id,
                b.scope,
                b.vehicle_id,
                b.role,
                b.roles_version,
                b.entity_reg_id,
                b.device_id,
                b.entry_id,
                b.entity_id,
                b.unit,
                json.dumps(b.semantics, sort_keys=True, separators=(",", ":")),
                str(b.consent),
                str(b.policy),
                at,
            ),
        )

    def end_binding(self, binding_id: int, at: int, reason: str) -> None:
        """End an active binding with a reason (SRC-03)."""
        self.conn.execute(
            "UPDATE binding SET valid_to = ?, end_reason = ?"
            " WHERE binding_id = ? AND valid_to IS NULL",
            (at, reason, binding_id),
        )

    def add_gap(
        self,
        session_no: int,
        cause: str,
        binding_id: int | None,
        start_at: int | None,
        end_at: int | None,
        lost_count: int | None,
    ) -> None:
        """Record a gap (COV-02)."""
        self.conn.execute(
            "INSERT INTO gap (session_no, binding_id, cause, start_at, end_at,"
            " lost_count) VALUES (?,?,?,?,?,?)",
            (session_no, binding_id, cause, start_at, end_at, lost_count),
        )

    # -- observations ------------------------------------------------------
    def insert_observations(
        self, session_no: int, batch: Iterable[Observation]
    ) -> None:
        """Insert a batch; plain INSERT, no OR IGNORE/REPLACE (WRT-03)."""
        self.conn.executemany(_INSERT_OBS, [_row_to_obs(session_no, o) for o in batch])

    def stored_rows(self, session_no: int, ordinals: list[int]) -> dict[int, tuple]:
        """Rows already stored for these capture IDs, for reconciliation."""
        found: dict[int, tuple] = {}
        for start in range(0, len(ordinals), 500):
            chunk = ordinals[start : start + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.conn.execute(
                f"SELECT session_no, {_OBS_COLUMNS} FROM observation"
                f" WHERE session_no = ? AND ordinal IN ({marks})",
                (session_no, *chunk),
            ):
                found[row[1]] = row
        return found

    # -- read-only queries for diagnostics and setup -----------------------
    def overview(self) -> dict[str, Any]:
        """Sessions, gaps, bindings and size for diagnostics (OPS-06)."""
        sessions = self.conn.execute(
            "SELECT count(*), sum(n_stored), sum(n_dropped),"
            " sum(end_status = 'unclean') FROM session"
        ).fetchone()
        recent = [
            dict(
                zip(
                    (
                        "started_at",
                        "ended_at",
                        "end_status",
                        "n_received",
                        "n_stored",
                        "n_dropped",
                    ),
                    row,
                    strict=True,
                )
            )
            for row in self.conn.execute(
                "SELECT started_at, ended_at, end_status, n_received, n_stored,"
                " n_dropped FROM session ORDER BY session_no DESC LIMIT 10"
            )
        ]
        gaps = dict(self.conn.execute("SELECT cause, count(*) FROM gap GROUP BY cause"))
        recent_gaps = [
            dict(zip(("cause", "start_at", "end_at", "lost_count"), row, strict=True))
            for row in self.conn.execute(
                "SELECT cause, start_at, end_at, lost_count FROM gap"
                " ORDER BY gap_id DESC LIMIT 10"
            )
        ]
        roles = dict(
            self.conn.execute(
                "SELECT role, count(*) FROM binding WHERE valid_to IS NULL"
                " GROUP BY role ORDER BY role"
            )
        )
        imports = {
            "runs": [
                {
                    "kind": kind,
                    "status": status,
                    "format": fmt,
                    "counts": json.loads(counts),
                }
                for kind, status, fmt, counts in self.conn.execute(
                    "SELECT kind, status, format, counts FROM import_run"
                    " ORDER BY run_id DESC LIMIT 10"
                )
            ],
            **{
                table: self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("imported_state", "imported_trip", "trip_conflict")
            },
        }
        page = self.conn.execute("PRAGMA page_count").fetchone()[0]
        size = self.conn.execute("PRAGMA page_size").fetchone()[0]
        return {
            "evaluation": self._evaluation_overview(),
            "corrections": dict(  # by kind only (SEC-07.4)
                self.conn.execute("SELECT kind, count(*) FROM correction GROUP BY kind")
            ),
            "sessions": {
                "count": sessions[0],
                "stored": sessions[1] or 0,
                "dropped": sessions[2] or 0,
                "unclean": sessions[3] or 0,
                "recent": recent,
            },
            "gaps": {"by_cause": gaps, "recent": recent_gaps},
            "active_roles": roles,
            "imports": imports,
            "vehicles": self.conn.execute("SELECT count(*) FROM vehicle").fetchone()[0],
            "size_bytes": page * size,
            "pragmas": self.pragmas(),
            "sqlite_version": sqlite3.sqlite_version,
        }

    def _evaluation_overview(self) -> dict[str, Any]:
        """Counts, states and meta keys of the evaluation, no values (D-43)."""

        def grouped(table: str, *columns: str) -> dict[str, int]:
            keys = ", ".join(columns)
            return {
                "/".join(map(str, row[:-1])): row[-1]
                for row in self.conn.execute(
                    f"SELECT {keys}, count(*) FROM {table}"  # noqa: S608
                    f" GROUP BY {keys} ORDER BY {keys}"
                )
            }

        tables = (
            "eval_run",
            "segment",
            "wallbox_session",
            "charging_segment",
            "finding",
            "segment_link",
        )
        meta = dict(
            self.conn.execute(
                "SELECT key, value FROM meta WHERE key IN ('generation',"
                " 'eval_published_run', 'eval_invalid_from', 'eval_invalid_count')"
            )
        )
        last = self.conn.execute(
            "SELECT counts FROM eval_run ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
        return {
            "rows": {
                table: self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
                for table in tables
            },
            "segments": grouped("segment", "class", "state"),
            "findings": grouped("finding", "kind", "state"),
            "meta": meta,
            "last_run_counts": json.loads(last[0]) if last else None,
        }

    def vehicles_with_last_observation(self) -> list[tuple[str, str, int | None]]:
        """Vehicles of the data set with their last capture time (SRC-01)."""
        return [
            (vehicle_id, label, last)
            for vehicle_id, label, last in self.conn.execute(
                # The newest row of each binding, by the index.
                "SELECT v.vehicle_id, v.label, (SELECT max((SELECT o.captured_at"
                " FROM observation o WHERE o.binding_id = b.binding_id"
                " ORDER BY o.seq DESC LIMIT 1)) FROM binding b"
                " WHERE b.vehicle_id = v.vehicle_id) FROM vehicle v ORDER BY v.label"
            )
        ]


def _identity(row: Sequence[Any]) -> tuple:
    scope, vehicle_id, role, reg_id, unit, consent, policy, semantics, version = row
    attributes = tuple(sorted(json.loads(semantics).get("attributes", [])))
    return (scope, vehicle_id, role, reg_id, unit, consent, policy, attributes, version)
