"""Throwaway writer thread with its own SQLite connection (WRT-02, DBS-02, BAK-02).

Not the Recorder 0.1 writer: no error classes, no reconciliation, no gaps.
It exercises the schema draft, batching, the PRAGMAs, the startup check and
the level-triggered pause of the control channel.
"""

from __future__ import annotations

import json
import platform
import queue
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

from .binding import Binding
from .capture import Observation, ObsQueue

APPLICATION_ID = 0x534B4F41
SCHEMA_VERSION = 1
SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")

_INSERT = (
    "INSERT INTO observation (session_no, ordinal, binding_id, kind, state,"
    " value_num, attrs, flags, event_at, ha_last_changed_at, ha_last_updated_at,"
    " ha_last_reported_at, captured_at, captured_mono)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)


def _now_us() -> int:
    return time.time_ns() // 1000


def connect(path: Path) -> sqlite3.Connection:
    """Open with the PRAGMAs of DBS-02 and explicit transactions."""
    conn = sqlite3.connect(path, autocommit=True)
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA synchronous=EXTRA")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def startup_check(conn: sqlite3.Connection) -> None:
    """DBS-07: file identity, schema version, quick_check, effective PRAGMAs."""
    pragma = {
        name: conn.execute(f"PRAGMA {name}").fetchone()[0]
        for name in (
            "application_id",
            "user_version",
            "journal_mode",
            "synchronous",
            "foreign_keys",
        )
    }
    expected = {
        "application_id": APPLICATION_ID,
        "user_version": SCHEMA_VERSION,
        "journal_mode": "delete",
        "synchronous": 3,  # EXTRA
        "foreign_keys": 1,
    }
    if pragma != expected:
        raise RuntimeError(f"startup check failed: {pragma}")
    if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise RuntimeError("quick_check failed")


class Writer(threading.Thread):
    """Only thread that touches the database (ARC-04)."""

    def __init__(
        self,
        path: Path,
        obs_queue: ObsQueue,
        bindings: Mapping[int, Binding],
        *,
        batch_max: int = 256,
        batch_wait: float = 1.0,
        pause_max: float = 3600.0,
        flush_timeout: float = 10.0,
        ha_version: str = "test",
    ) -> None:
        super().__init__(name="skoda_analytics_writer", daemon=True)
        self._path = path
        self._queue = obs_queue
        self._bindings = dict(bindings)
        self._batch_max = batch_max
        self._batch_wait = batch_wait
        self._pause_max = pause_max
        self._flush_timeout = flush_timeout
        self._ha_version = ha_version
        # Control channel (D-05): never through the data queue.
        self._stop_request = threading.Event()
        self._pause_request = threading.Event()
        self._on_paused: Callable[[], None] | None = None
        self.paused = threading.Event()
        self.pause_overrun = False
        self.session_no: int | None = None
        self.stored = 0
        self.batch_sizes: list[int] = []
        self.commit_seconds: list[float] = []
        self.error: BaseException | None = None

    # -- control channel, callable from any thread -------------------------
    def request_pause(self, on_paused: Callable[[], None]) -> None:
        """Level-triggered: pause at the next transaction boundary."""
        self._on_paused = on_paused
        self._pause_request.set()

    def release_pause(self) -> None:
        """Withdraw the request; harmless when repeated or late."""
        self._pause_request.clear()

    def stop(self) -> None:
        """Stop accepting; write what is queued within flush_timeout."""
        self._stop_request.set()

    # -- thread ------------------------------------------------------------
    def run(self) -> None:
        conn = None
        try:
            conn = self._open()
            self._loop(conn)
        except BaseException as err:  # noqa: BLE001 - reported to the owner
            self.error = err
        finally:
            if conn is not None:
                conn.close()

    def _open(self) -> sqlite3.Connection:
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        new = not self._path.exists()
        conn = connect(self._path)
        if new:
            self._path.chmod(0o600)
            conn.execute("BEGIN IMMEDIATE")
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute(
                "INSERT INTO meta VALUES ('db_uuid', ?), ('created_at', ?)",
                (str(uuid.uuid4()), str(_now_us())),
            )
            conn.execute("COMMIT")
        startup_check(conn)
        conn.execute("BEGIN IMMEDIATE")
        for vehicle_id in {b.vehicle_id for b in self._bindings.values()} - {None}:
            conn.execute(
                "INSERT OR IGNORE INTO vehicle VALUES (?, ?, ?)",
                (vehicle_id, vehicle_id, _now_us()),
            )
        for binding_id, b in self._bindings.items():
            conn.execute(
                "INSERT OR IGNORE INTO binding (binding_id, scope, vehicle_id, role,"
                " roles_version, entity_reg_id, device_id, entry_id, entity_id,"
                " unit, semantics, consent, report_policy, valid_from)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                    _now_us(),
                ),
            )
        cursor = conn.execute(
            "INSERT INTO session (session_uuid, started_at, activated_at, ha_version,"
            " integration_version, python_version, sqlite_version, tz)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                _now_us(),
                _now_us(),
                self._ha_version,
                "prototype",
                platform.python_version(),
                sqlite3.sqlite_version,
                "UTC",
            ),
        )
        self.session_no = cursor.lastrowid
        conn.execute("COMMIT")
        return conn

    def _loop(self, conn: sqlite3.Connection) -> None:
        deadline = None
        while True:
            stopping = self._stop_request.is_set()
            if stopping and deadline is None:
                deadline = time.monotonic() + self._flush_timeout
            batch = self._collect(0.0 if stopping else self._batch_wait)
            if batch:
                self._maybe_pause()  # transaction boundary
                self._write(conn, batch)
            elif not stopping:
                self._maybe_pause()
            if stopping and (not batch or time.monotonic() > deadline):
                break
        conn.execute(
            "UPDATE session SET ended_at = ?, end_status = 'clean'"
            " WHERE session_no = ?",
            (_now_us(), self.session_no),
        )

    def _collect(self, wait: float) -> list[Observation]:
        batch: list[Observation] = []
        end = time.monotonic() + wait
        while len(batch) < self._batch_max:
            remaining = end - time.monotonic()
            try:
                if remaining > 0:
                    batch.append(self._queue.get(timeout=remaining))
                else:
                    batch.append(self._queue.get(timeout=0))
            except queue.Empty:
                break
        return batch

    def _maybe_pause(self) -> None:
        if not self._pause_request.is_set():
            return
        self.paused.set()
        if self._on_paused is not None:
            self._on_paused()
        started = time.monotonic()
        while self._pause_request.is_set() and not self._stop_request.is_set():
            if time.monotonic() - started > self._pause_max:
                self.pause_overrun = True  # BAK-04: end the pause itself
                self._pause_request.clear()
                break
            self._stop_request.wait(0.01)
        self.paused.clear()

    def _write(self, conn: sqlite3.Connection, batch: list[Observation]) -> None:
        started = time.perf_counter()
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            _INSERT,
            [
                (
                    self.session_no,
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
                for o in batch
            ],
        )
        self.stored += len(batch)
        conn.execute(
            "UPDATE session SET last_commit_at = ?, n_stored = ? WHERE session_no = ?",
            (_now_us(), self.stored, self.session_no),
        )
        conn.execute("COMMIT")
        self.commit_seconds.append(time.perf_counter() - started)
        self.batch_sizes.append(len(batch))
