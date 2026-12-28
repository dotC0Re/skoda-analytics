"""Writer thread with its own SQLite connection (WRT-02 to WRT-07, BAK-02 to BAK-04).

The only code that touches `observations.db` (ARC-04, DBS-09). Control items
and the pause use a channel of their own, never the data queue (D-05).
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import logging
import platform
import queue
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .adapter import Observation, ObsQueue
from .binding import Binding
from .const import Params
from .db import (
    PASSING,
    Database,
    DataSetError,
    ErrorClass,
    StartState,
    classify,
    now_us,
)

_LOGGER = logging.getLogger(__name__)
_IO_LIMIT = 3  # repeated SQLITE_IOERR counts as a data set error (WRT-04)


@dataclass(frozen=True, slots=True)
class AddVehicle:
    """Register a vehicle or update its label."""

    vehicle_id: str
    label: str


@dataclass(frozen=True, slots=True)
class AddBinding:
    """Persist a new binding."""

    binding_id: int
    binding: Binding
    at: int


@dataclass(frozen=True, slots=True)
class EndBinding:
    """End an active binding with a reason."""

    binding_id: int
    at: int
    reason: str


@dataclass(frozen=True, slots=True)
class AddGap:
    """Record a gap of the current session."""

    cause: str
    binding_id: int | None
    start_at: int | None
    end_at: int | None
    lost_count: int | None


@dataclass(frozen=True, slots=True)
class Activate:
    """Record the activation time of the session."""

    at: int


Control = AddVehicle | AddBinding | EndBinding | AddGap | Activate


@dataclass(frozen=True, slots=True)
class WriterStatus:
    """Immutable snapshot reported to the event loop (ARC-04)."""

    state: str = "starting"  # starting, running, paused, stopped, error
    fatal: str | None = None  # error class or data set reason
    write_error: str | None = None  # active transient/resource error
    storage_error: bool = False
    last_commit_at: int | None = None
    stored: int = 0
    lost: int = 0  # observations that could not be written
    unclear_commit: bool = False
    pause_overruns: int = 0
    pending_controls: int = 0


class _Fatal(Exception):
    """Stop writing: integrity or data set error."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class _Pending:
    batch: list[Observation]
    controls: list[Control] = field(default_factory=list)
    marker: int = 0  # last_commit_at written by the latest attempt


class Writer(threading.Thread):
    """The only thread that touches the database (ARC-04)."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        path: Path,
        obs_queue: ObsQueue,
        params: Params,
        *,
        create: bool,
        expected_uuid: str | None,
        versions: dict[str, str],
        counters: Callable[[], tuple[int, int]],
        on_status: Callable[[WriterStatus], None],
        on_ready: Callable[[StartState | None, BaseException | None], None],
    ) -> None:
        super().__init__(name="skoda_analytics_writer", daemon=True)
        self._loop = loop
        self._path = path
        self._queue = obs_queue
        self._params = params
        self._create = create
        self._expected_uuid = expected_uuid
        self._versions = versions
        self._counters = counters  # (received, dropped) from the capture
        self._on_status = on_status
        self._on_ready = on_ready
        # Control channel (D-05): deques are thread-safe for append/popleft.
        self._controls: collections.deque[Control] = collections.deque()
        self._queries: collections.deque[tuple[Callable, Callable]] = (
            collections.deque()
        )
        self._stop_request = threading.Event()
        self._pause_request = threading.Event()
        self._on_paused: Callable[[], None] | None = None
        self.paused = threading.Event()
        self.heartbeat = time.monotonic()
        self.status = WriterStatus()
        self.session_no: int | None = None
        self._db: Database | None = None
        self._io_errors = 0
        self._last_commit_at: int | None = None
        self._stored = 0
        self._lost = 0

    # -- control channel, callable from any thread -------------------------
    def submit(self, *items: Control) -> None:
        """Queue control items; persisted with the next transaction."""
        self._controls.extend(items)

    def query(self, fn: Callable[[Database], Any], done: Callable) -> None:
        """Run a read-only function in the writer thread, outside transactions.

        Wakes the writer: otherwise each query waits up to `batch_wait` for
        observations, which made the history import take about a second per
        window and role.
        """
        self._queries.append((fn, done))
        self._queue.wake()

    def request_pause(self, on_paused: Callable[[], None]) -> None:
        """Level-triggered: pause at the next transaction boundary (BAK-02)."""
        self._on_paused = on_paused
        self._pause_request.set()

    def release_pause(self) -> None:
        """Withdraw the request; harmless when repeated or late (BAK-04)."""
        self._pause_request.clear()

    def stop(self) -> None:
        """Stop accepting; write what is queued within shutdown_flush (WRT-06)."""
        self._stop_request.set()

    # -- reporting ---------------------------------------------------------
    def _publish(self, **changes: Any) -> None:
        self.status = replace(
            self.status,
            last_commit_at=self._last_commit_at,
            stored=self._stored,
            lost=self._lost,
            pending_controls=len(self._controls),
            **changes,
        )
        self._call(self._on_status, self.status)

    def _call(self, fn: Callable, *args: Any) -> None:
        with contextlib.suppress(RuntimeError):  # loop closed during shutdown
            self._loop.call_soon_threadsafe(fn, *args)

    def _counter_values(self) -> tuple[int, int, int]:
        received, dropped = self._counters()
        return received, self._stored, dropped + self._lost

    # -- thread ------------------------------------------------------------
    def run(self) -> None:
        try:
            start = self._open()
        except DataSetError as err:
            self._fail(err.reason)
            self._call(self._on_ready, None, err)
            return
        except Exception as err:
            _LOGGER.error("Opening the data set failed: %s", type(err).__name__)
            self._fail("unreadable")
            self._call(self._on_ready, None, err)
            return
        if start is None:  # stopped before the data set could be opened
            self._publish(state="stopped")
            return
        self.session_no = start.session_no
        self.heartbeat = time.monotonic()  # opening may take long (DBS-07)
        self._io_errors = 0
        self._publish(state="running", write_error=None, storage_error=False)
        self._call(self._on_ready, start, None)
        try:
            self._loop_forever()
        except _Fatal as err:
            self._fail(err.reason)
        except Exception as err:
            _LOGGER.error("Writer stopped: %s", type(err).__name__)
            self._fail("internal")
        finally:
            self._db.close()

    def _open(self) -> StartState | None:
        """Open the data set and register the session (DBS-07).

        An error that may pass, such as a full disk, is repeated like a write
        (WRT-04); a failed attempt leaves no open connection. None: stopped.
        """
        delay = self._params.retry_backoff_min
        while not self._stop_request.is_set():
            db = None
            try:
                db, created = Database.open(
                    self._path,
                    create=self._create,
                    busy_timeout=self._params.busy_timeout,
                    version=self._versions["integration"],
                )
                start = db.start(created, self._session_info(), self._expected_uuid)
            except BaseException as err:
                if db is not None:
                    db.close()
                if not isinstance(err, sqlite3.Error):
                    raise
                cls = self._classify(err)
                if cls not in PASSING:
                    raise DataSetError(
                        "damaged" if cls is ErrorClass.DATA_SET else "unreadable"
                    ) from err
                _LOGGER.warning("Opening the data set failed (%s); retrying", cls)
                self._publish(
                    write_error=str(cls), storage_error=cls is ErrorClass.RESOURCE
                )
                self._stop_request.wait(delay)
                delay = min(delay * 2, self._params.retry_backoff_max)
            else:
                self._db = db
                return start
        return None

    def _fail(self, reason: str) -> None:
        _LOGGER.error("Writer stopped with a data set or integrity error: %s", reason)
        self._publish(state="error", fatal=reason)

    def _session_info(self) -> dict[str, Any]:
        return {
            "session_uuid": str(uuid.uuid4()),
            "started_at": now_us(),
            "ha_version": self._versions["ha"],
            "integration_version": self._versions["integration"],
            "python_version": platform.python_version(),
            "sqlite_version": sqlite3.sqlite_version,
            "tz": self._versions["tz"],
        }

    def _loop_forever(self) -> None:
        deadline: float | None = None
        while True:
            self.heartbeat = time.monotonic()
            stopping = self._stop_request.is_set()
            if stopping and deadline is None:
                deadline = time.monotonic() + self._params.shutdown_flush
            self._run_queries()
            if not stopping:
                self._maybe_pause()  # transaction boundary
            batch = self._collect(0.0 if stopping else self._params.batch_wait)
            if (batch or self._controls) and not self._write(batch, deadline):
                return  # gave up during stop: the session stays open (unclean)
            if stopping and (
                not (batch or self._controls) or time.monotonic() > deadline
            ):
                break
        self._finish()

    def _finish(self) -> None:
        assert self._db is not None and self.session_no is not None
        remaining = 0
        while True:
            try:
                self._queue.get(0)
                remaining += 1
            except queue.Empty:
                break
        try:
            self._db.begin()
            if remaining:
                self._lost += remaining
                self._db.add_gap(
                    self.session_no, "write_error", None, now_us(), None, remaining
                )
            self._db.end_session(self.session_no, now_us(), self._counter_values())
            self._db.commit()
        except sqlite3.Error as err:
            self._db.rollback()
            _LOGGER.warning("Closing the session failed: %s", type(err).__name__)
            return
        self._publish(state="stopped")

    def _run_queries(self) -> None:
        while self._queries:
            fn, done = self._queries.popleft()
            try:
                result = fn(self._db)
            except Exception as err:
                self._call(done, None, err)
            else:
                self._call(done, result, None)

    def _collect(self, wait: float) -> list[Observation]:
        batch: list[Observation] = []
        end = time.monotonic() + wait
        while len(batch) < self._params.batch_max:
            if (self._pause_request.is_set() or self._queries) and batch:
                break  # reach the transaction boundary quickly
            try:
                batch.append(self._queue.get(max(end - time.monotonic(), 0.0)))
            except queue.Empty:
                break
        return batch

    def _maybe_pause(self) -> None:
        if not self._pause_request.is_set():
            return
        self.paused.set()
        self._publish(state="paused")
        if self._on_paused is not None:
            self._on_paused()
        started = time.monotonic()
        while self._pause_request.is_set() and not self._stop_request.is_set():
            self.heartbeat = time.monotonic()
            if time.monotonic() - started > self._params.backup_pause_max:
                self._pause_request.clear()  # BAK-04: end the pause itself
                self.paused.clear()
                self._publish(
                    state="running", pause_overruns=self.status.pause_overruns + 1
                )
                return
            self._stop_request.wait(0.05)
        self.paused.clear()
        self._publish(state="running")

    def _backoff(self, delay: float, deadline: float | None) -> bool:
        """Wait before a retry; honours pause and stop. False: give up.

        No transaction is open: queries are answered meanwhile (DBS-09).
        """
        end = time.monotonic() + delay
        while time.monotonic() < end:
            self.heartbeat = time.monotonic()
            if self._stop_request.is_set():
                if deadline is None:
                    deadline = time.monotonic() + self._params.shutdown_flush
                if time.monotonic() > deadline:
                    return False
            else:
                self._run_queries()
                self._maybe_pause()  # the pause also applies during a backoff
            self._stop_request.wait(min(0.05, max(end - time.monotonic(), 0)))
        return True

    # -- writing -----------------------------------------------------------
    def _take_controls(self) -> list[Control]:
        items = []
        while self._controls:
            items.append(self._controls.popleft())
        return items

    def _write(self, batch: list[Observation], deadline: float | None) -> bool:
        pending = _Pending(batch, self._take_controls())
        delay = self._params.retry_backoff_min
        while True:
            try:
                self._transaction(pending)
            except _Unclear as unclear:
                outcome = self._reconcile(pending)
                if outcome == "all":
                    self._committed(pending.batch)
                    return True
                if outcome == "partial":
                    return self._write_partial(pending, unclear.present)
                # Nothing present: retry the unchanged batch after a backoff.
                if not self._backoff(delay, deadline):
                    return False
                delay = min(delay * 2, self._params.retry_backoff_max)
                continue
            except sqlite3.Error as err:
                self._db.rollback()
                cls = self._classify(err)
                if cls is ErrorClass.UNIQUE:
                    outcome = self._reconcile(pending)
                    if outcome == "all":
                        self._committed(pending.batch)
                        return True
                    return self._write_partial(pending, self._present(pending.batch))
                if cls in (ErrorClass.INTEGRITY, ErrorClass.DATA_SET):
                    raise _Fatal(str(cls)) from err
                if cls is ErrorClass.SINGLE:
                    return self._write_singles(pending, deadline)
                _LOGGER.warning("Write failed (%s); retrying", cls)
                self._publish(
                    write_error=str(cls),
                    storage_error=cls is ErrorClass.RESOURCE
                    or self.status.storage_error,
                )
                if not self._backoff(delay, deadline):
                    return False
                delay = min(delay * 2, self._params.retry_backoff_max)
                continue
            self._committed(pending.batch)
            return True

    def _classify(self, err: sqlite3.Error) -> ErrorClass:
        cls = classify(err)
        if cls is ErrorClass.IO:
            self._io_errors += 1
            return (
                ErrorClass.DATA_SET
                if self._io_errors >= _IO_LIMIT
                else ErrorClass.RESOURCE
            )
        return cls

    def _transaction(self, pending: _Pending) -> None:
        db = self._db
        assert db is not None and self.session_no is not None
        # Strictly rising: the session row shows whether this attempt committed.
        now = max(now_us(), (self._last_commit_at or 0) + 1)
        pending.marker = now
        db.begin()
        for item in pending.controls:
            self._apply(item, now)
        if pending.batch:
            db.insert_observations(self.session_no, pending.batch)
        received, stored, dropped = self._counter_values()
        db.update_session(
            self.session_no, now, (received, stored + len(pending.batch), dropped)
        )
        try:
            db.commit()
        except sqlite3.Error as err:  # unclear commit (WRT-03)
            db.rollback()
            if classify(err) in (ErrorClass.INTEGRITY, ErrorClass.DATA_SET):
                raise _Fatal(str(classify(err))) from err
            raise _Unclear(self._present(pending.batch)) from err
        self._last_commit_at = now

    def _apply(self, item: Control, now: int) -> None:
        db = self._db
        assert db is not None and self.session_no is not None
        match item:
            case AddVehicle(vehicle_id, label):
                db.upsert_vehicle(vehicle_id, label, now)
            case AddBinding(binding_id, binding, at):
                db.add_binding(binding_id, binding, at)
            case EndBinding(binding_id, at, reason):
                db.end_binding(binding_id, at, reason)
            case AddGap(cause, binding_id, start_at, end_at, lost):
                db.add_gap(self.session_no, cause, binding_id, start_at, end_at, lost)
            case Activate(at):
                db.activate(self.session_no, at)

    def _committed(self, batch: list[Observation]) -> None:
        self._stored += len(batch)
        self._io_errors = 0
        self._publish(write_error=None, storage_error=False)

    def _present(self, batch: list[Observation]) -> dict[int, tuple]:
        if not batch:
            return {}
        try:
            return self._db.stored_rows(self.session_no, [o.ordinal for o in batch])
        except sqlite3.Error:
            return {}

    def _reconcile(self, pending: _Pending) -> str:
        """Compare the batch with what is stored under its capture IDs.

        A transaction of control items only has no capture IDs; the
        `last_commit_at` it wrote to the session row tells whether it
        committed (review M4: it was taken as committed and could be lost).
        """
        batch = pending.batch
        if not batch:
            return "all" if self._marker_stored(pending.marker) else "none"
        present = self._present(batch)
        for obs in batch:
            row = present.get(obs.ordinal)
            if row is not None and row != _as_row(self.session_no, obs):
                raise _Fatal("integrity")  # same ID, different content
        if len(present) == len(batch):
            return "all"
        return "partial" if present else "none"

    def _marker_stored(self, marker: int) -> bool:
        try:
            row = self._db.conn.execute(
                "SELECT last_commit_at FROM session WHERE session_no = ?",
                (self.session_no,),
            ).fetchone()
        except sqlite3.Error:
            return False
        if row is not None and row[0] == marker:
            self._last_commit_at = marker
            return True
        return False

    def _write_partial(self, pending: _Pending, present: dict[int, tuple]) -> bool:
        """Partial presence: warn and write only what is missing, one by one."""
        _LOGGER.warning("Unclear commit with partial presence; reconciled")
        self._publish(unclear_commit=True)
        missing = [o for o in pending.batch if o.ordinal not in present]
        self._stored += len(pending.batch) - len(missing)
        return self._write_singles(_Pending(missing, pending.controls), None)

    def _write_singles(self, pending: _Pending, deadline: float | None) -> bool:
        """Write one by one; an unwritable observation is a loss (D-08)."""
        if pending.controls and not self._single(
            _Pending([], pending.controls), deadline
        ):
            return False
        return all(self._single(_Pending([obs]), deadline) for obs in pending.batch)

    def _single(self, pending: _Pending, deadline: float | None) -> bool:
        delay = self._params.retry_backoff_min
        while True:
            try:
                self._transaction(pending)
            except _Unclear:
                if self._reconcile(pending) == "all":
                    self._committed(pending.batch)
                    return True
                if not self._backoff(delay, deadline):
                    return False
                delay = min(delay * 2, self._params.retry_backoff_max)
                continue
            except sqlite3.Error as err:
                self._db.rollback()
                cls = self._classify(err)
                if cls in (ErrorClass.INTEGRITY, ErrorClass.DATA_SET):
                    raise _Fatal(str(cls)) from err
                if cls in (ErrorClass.SINGLE, ErrorClass.UNIQUE):
                    if not pending.batch:  # a control that cannot be written
                        raise _Fatal(str(ErrorClass.INTEGRITY)) from err
                    self._lose(pending.batch[0])
                    return True
                if not self._backoff(delay, deadline):
                    return False
                delay = min(delay * 2, self._params.retry_backoff_max)
                continue
            self._committed(pending.batch)
            return True

    def _lose(self, obs: Observation) -> None:
        _LOGGER.warning("Observation could not be written; recorded as a loss")
        self._lost += 1
        self.submit(
            AddGap("write_error", obs.binding_id, obs.captured_at, obs.captured_at, 1)
        )
        self._publish()


class _Unclear(Exception):
    def __init__(self, present: dict[int, tuple]) -> None:
        super().__init__("unclear commit")
        self.present = present


def _as_row(session_no: int | None, o: Observation) -> tuple:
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
