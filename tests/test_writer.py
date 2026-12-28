"""Writer and data set (WRT-01 to WRT-06, DBS-01 to DBS-07, COV-01, QAS-02/03).

Errors are injected into the database layer of the writer thread; the file
is read directly only after the hub has been unloaded (DBS-09).
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.skoda_analytics import panel
from custom_components.skoda_analytics.const import (
    CONF_DB_UUID,
    CONF_HUB_UUID,
    CONF_WALLBOX,
    DOMAIN,
)
from custom_components.skoda_analytics.db import Database
from custom_components.skoda_analytics.evaluator import Evaluator
from custom_components.skoda_analytics.runtime import db_path
from custom_components.skoda_analytics.writer import AddGap

from .conftest import FAST, MockConfigEntry, flushed, rows, setup_hub, until, vehicle
from .synthetic import VIN_B, add_easee_charger, add_skoda_vehicle


def _error(code: int | None) -> sqlite3.Error:
    err = sqlite3.OperationalError("synthetic")
    if code is not None:
        err.sqlite_errorcode = code
    return err


def _read(path: Path, sql: str, *args) -> list:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


async def _hub_with_car(hass: HomeAssistant):
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    await flushed(hass, entry)
    return entry, car.entity_ids[("sensor", "mileage")]


async def test_new_data_set_and_constraints(hass: HomeAssistant) -> None:
    """T-DBS-01, T-DBS-03: path, permissions, PRAGMAs, constraints, sequence."""
    entry, _ = await _hub_with_car(hass)
    pragmas = await entry.runtime_data.async_query(lambda db: db.pragmas())
    assert pragmas == {
        "application_id": 0x534B4F41,
        "user_version": 4,
        "journal_mode": "delete",
        "synchronous": 3,
        "foreign_keys": 1,
    }
    assert await hass.config_entries.async_unload(entry.entry_id)
    path = db_path(hass)
    assert path == Path(hass.config.config_dir, "skoda_analytics", "observations.db")
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700

    insert = (
        "INSERT INTO observation (session_no, ordinal, binding_id, kind, value_num,"
        " captured_at, captured_mono) VALUES (1, ?, ?, ?, ?, 0, 0)"
    )

    def check() -> None:
        conn = sqlite3.connect(path, autocommit=True)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(insert, (1001, 1, "changed", float("nan")))  # NaN -> NULL
        for args in (
            (1002, 1, "guessed", 1.0),
            (1003, 999, "changed", 1.0),
            (1001, 1, "changed", 1.0),
            (1004, 1, "changed", float("inf")),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(insert, args)  # kind, FK, UNIQUE capture ID, finite
        assert conn.execute(
            "SELECT value_num FROM observation WHERE ordinal = 1001"
        ).fetchone() == (None,)
        top = conn.execute("SELECT max(seq) FROM observation").fetchone()[0]
        conn.execute("DELETE FROM observation WHERE seq = ?", (top,))
        conn.execute(insert, (1005, 1, "changed", 1.0))
        assert conn.execute("SELECT max(seq) FROM observation").fetchone()[0] == top + 1
        conn.close()

    await hass.async_add_executor_job(check)


@pytest.mark.parametrize(
    "case", ["missing", "foreign", "schema", "damaged", "replaced"]
)
async def test_data_set_errors(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry, case: str
) -> None:
    """T-DBS-02, T-BAK-06: repair issue, nothing overwritten, no empty fallback."""
    path = db_path(hass)
    data = {CONF_DB_UUID: "known-uuid"}
    if case in ("schema", "replaced"):
        first = await setup_hub(hass)
        assert await hass.config_entries.async_unload(first.entry_id)
        await hass.config_entries.async_remove(first.entry_id)
        if case == "schema":
            data = dict(first.data)
            await hass.async_add_executor_job(
                lambda: sqlite3.connect(path).execute("PRAGMA user_version=5").close()
            )
    elif case in ("foreign", "damaged"):

        def make() -> None:
            path.parent.mkdir(parents=True)
            if case == "damaged":
                path.write_bytes(b"not a database" * 100)
            else:
                sqlite3.connect(path).execute("CREATE TABLE t (x)").close()

        await hass.async_add_executor_job(make)
    before = path.read_bytes() if path.exists() else None

    entry = await setup_hub(hass, data=data)

    runtime = entry.runtime_data
    assert runtime.monitor.error_reason == case
    assert runtime.monitor.recording == "error"
    assert (DOMAIN, "writer_error") in issue_registry.issues
    assert (path.read_bytes() if path.exists() else None) == before
    assert not path.with_name("observations.db-journal").exists()
    assert hass.states.get("sensor.skoda_analytics_recording").state == "error"


@pytest.mark.parametrize("step", ["open", "create", "session"])
@pytest.mark.parametrize("code", [5, 13, 10])  # locked, disk full, I/O error
async def test_start_repeats_what_may_pass(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    set_params,
    step: str,
    code: int,
) -> None:
    """WRT-04, DBS-07: an error that passes only delays the start; no open
    transaction of a failed attempt stays behind and blocks the next one."""
    set_params(retry_backoff_min=0.05, retry_backoff_max=0.05, busy_timeout=0.1)
    failures = []

    def failing(real, at_end: bool = False):
        def call(self, *args):
            if len(failures) < 2:
                failures.append(self.conn)
                if step == "session":
                    self.begin()  # as in `Database.start` before the error
                raise _error(code)
            return real(self, *args)

        return call

    name = {"open": "_configure", "create": "_create", "session": "start"}[step]
    monkeypatch.setattr(Database, name, failing(getattr(Database, name)))
    entry = await setup_hub(hass)
    runtime = entry.runtime_data
    assert len(failures) == 2
    for conn in failures:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.total_changes  # noqa: B018 - closed
    assert runtime.monitor.error_reason is None
    assert runtime.writer.status.write_error is None
    assert not runtime.writer.status.storage_error
    assert await rows(hass, entry, "SELECT count(*) FROM session") == [(1,)]


async def test_start_that_never_succeeds(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, set_params
) -> None:
    """WRT-04: a full disk shows as `degraded`, and a stop ends the waiting;
    a repeated I/O error counts as a damaged data set."""
    set_params(retry_backoff_min=0.05, retry_backoff_max=0.05)
    codes = [13]

    def start(self, *args):
        raise _error(codes[0])

    monkeypatch.setattr(Database, "start", start)
    entry = MockConfigEntry(domain=DOMAIN, title="x", data={CONF_HUB_UUID: "hub"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.monitor.recording == "degraded")
    assert runtime.writer.status.storage_error and not runtime.activated
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not runtime.writer.is_alive()

    codes[0] = 10
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.monitor.error_reason == "damaged")
    assert not runtime.writer.is_alive()


async def test_failed_setup_leaves_no_writer(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WRT-06: an error of a later step of the setup ends the writer."""
    monkeypatch.setattr(
        panel, "async_register", AsyncMock(side_effect=RuntimeError("synthetic"))
    )
    entry = MockConfigEntry(domain=DOMAIN, title="x", data={CONF_HUB_UUID: "hub"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert not entry.runtime_data.writer.is_alive()


async def test_queries_during_a_backoff(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, set_params
) -> None:
    """DBS-09, WRT-04: the page can read while writing waits for the disk."""
    set_params(retry_backoff_min=30.0, retry_backoff_max=30.0)
    entry, mileage = await _hub_with_car(hass)
    runtime = entry.runtime_data
    insert = Database.insert_observations

    def full(self, *args):
        raise _error(13)

    monkeypatch.setattr(Database, "insert_observations", full)
    hass.states.async_set(mileage, "1")
    await until(hass, lambda: runtime.writer.status.write_error is not None)
    async with asyncio.timeout(5):
        assert await runtime.async_query(lambda db: 7) == 7
    monkeypatch.setattr(Database, "insert_observations", insert)


@pytest.mark.parametrize("mode", ["all", "none", "partial", "different"])
async def test_unclear_commit(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """T-WRT-01: reconcile by capture ID, never blind writing or duplicates."""
    # No queries in between: they would end the writer's batch after '1'.
    monkeypatch.setattr(Evaluator, "async_schedule", lambda self: None)
    entry, mileage = await _hub_with_car(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    runtime = entry.runtime_data
    real_commit = Database.commit
    armed = []

    def commit(db: Database) -> None:
        if (
            not armed
            or not db.conn.execute(
                "SELECT 1 FROM observation WHERE state = '2'"
            ).fetchone()
        ):
            real_commit(db)
            return
        armed.clear()
        if mode == "none":
            raise _error(5)
        real_commit(db)
        if mode == "partial":
            db.conn.execute("DELETE FROM observation WHERE state = '2'")
        elif mode == "different":
            db.conn.execute("UPDATE observation SET state = 'x' WHERE state = '2'")
        raise _error(5)

    monkeypatch.setattr(Database, "commit", commit)
    armed.append(True)
    runtime.writer.request_pause(lambda: None)  # both values in one batch
    await until(hass, runtime.writer.paused.is_set)
    hass.states.async_set(mileage, "1")
    hass.states.async_set(mileage, "2")
    await hass.async_block_till_done()
    runtime.writer.release_pause()
    if mode == "different":
        await until(hass, lambda: runtime.monitor.error_reason == "integrity")
        return
    stored = await rows(
        hass,
        entry,
        "SELECT state, count(*) FROM observation WHERE state IN ('1', '2')"
        " GROUP BY state",
    )
    assert stored == [("1", 1), ("2", 1)]
    assert runtime.writer.status.unclear_commit is (mode == "partial")
    assert runtime.monitor.error_reason is None


@pytest.mark.parametrize("mode", ["all", "none"])
async def test_unclear_commit_of_control_items(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """T-WRT-01: without capture IDs the session marker decides (review M4)."""
    entry, _mileage = await _hub_with_car(hass)
    runtime = entry.runtime_data
    real_commit = Database.commit
    armed = [True]

    def commit(db: Database) -> None:
        if (
            not armed
            or not db.conn.execute(
                "SELECT 1 FROM gap WHERE cause = 'source_outage'"
            ).fetchone()
        ):
            real_commit(db)
            return
        armed.clear()
        if mode == "all":
            real_commit(db)
        raise _error(5)

    monkeypatch.setattr(Database, "commit", commit)
    runtime.writer.submit(AddGap("source_outage", None, 1, 2, None))
    await until(hass, lambda: not armed)
    count = "SELECT count(*) FROM gap WHERE cause = 'source_outage'"
    for _ in range(200):  # queries are also answered before the retry
        if (gaps := await rows(hass, entry, count)) != [(0,)]:
            break
        await asyncio.sleep(0.05)
    assert gaps == [(1,)]


@pytest.mark.parametrize(
    ("code", "outcome"),
    [(5, "retry"), (13, "storage"), (None, "single"), (11, "fatal")],
)
async def test_error_classes(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    issue_registry: ir.IssueRegistry,
    code: int | None,
    outcome: str,
) -> None:
    """T-WRT-03: reaction per error class, continuation after the fix."""
    entry, mileage = await _hub_with_car(hass)
    runtime = entry.runtime_data
    real_insert = Database.insert_observations
    failures = []

    def insert(db: Database, session_no: int, batch: list) -> None:
        poisoned = any(o.state == "poison" for o in batch)
        if (outcome == "single" and poisoned) or (outcome != "single" and failures):
            if outcome != "single":
                failures.pop()
            raise _error(code)
        real_insert(db, session_no, batch)

    monkeypatch.setattr(Database, "insert_observations", insert)
    failures.extend([True] * 3)
    for value in ("1", "poison", "2"):
        hass.states.async_set(mileage, value)
    await hass.async_block_till_done()
    if outcome == "fatal":
        await until(hass, lambda: runtime.monitor.error_reason == "data_set")
        assert (DOMAIN, "writer_error") in issue_registry.issues
        return
    if outcome == "storage":
        await until(hass, lambda: runtime.monitor.recording == "degraded")
        assert (DOMAIN, "storage_low") in issue_registry.issues
    states = [r[0] for r in await rows(hass, entry, "SELECT state FROM observation")]
    if outcome == "single":
        assert "poison" not in states and states[-2:] == ["1", "2"]
        gaps = await rows(hass, entry, "SELECT cause, lost_count FROM gap")
        assert gaps == [("write_error", 1)]
        assert runtime.writer.status.lost == 1
        await until(hass, lambda: (DOMAIN, "data_loss") in issue_registry.issues)
    else:
        assert states[-3:] == ["1", "poison", "2"]
        await until(hass, lambda: runtime.writer.status.write_error is None)
    runtime.monitor.async_update()
    assert (DOMAIN, "storage_low") not in issue_registry.issues
    assert runtime.monitor.error_reason is None


async def test_unclean_end(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-COV-01: an open session becomes unclean with a gap from its last commit."""
    entry, _ = await _hub_with_car(hass)
    writer = entry.runtime_data.writer
    monkeypatch.setattr(writer, "_finish", lambda: None)  # hard end: no close
    last_commit = writer.status.last_commit_at
    assert await hass.config_entries.async_unload(entry.entry_id)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(hass, lambda: entry.runtime_data.activated)
    sessions = await rows(
        hass, entry, "SELECT session_no, end_status FROM session ORDER BY session_no"
    )
    assert sessions == [(1, "unclean"), (2, None)]
    gaps = await rows(hass, entry, "SELECT session_no, cause, start_at FROM gap")
    assert gaps == [(1, "unclean_end", last_commit)]
    # Same bindings again: no new binding rows after the restart.
    assert await rows(hass, entry, "SELECT count(*) FROM binding") == [(13,)]


async def test_burst_and_stop_under_load(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-QAS-01, T-WRT-04, T-ARC-01, T-CAP-05: two vehicles, wallbox, clean stop.

    Home Assistant's blocking-call detection is active in every test: no
    SQLite access happens in the event loop.
    """
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    charger = add_easee_charger(hass)
    registry = er.async_get(hass)
    counter = registry.async_get(charger.entity_ids[("sensor", "lifetime_energy")])
    power = registry.async_get(charger.entity_ids[("sensor", "power")])
    sizes: list[int] = []
    real_insert = Database.insert_observations

    def insert(db: Database, session_no: int, batch: list) -> None:
        sizes.append(len(batch))
        real_insert(db, session_no, batch)

    monkeypatch.setattr(Database, "insert_observations", insert)
    entry = await setup_hub(
        hass,
        [vehicle(a.device_id), vehicle(b.device_id, "Synthetic B")],
        options={
            CONF_WALLBOX: {
                "wallbox_energy_total": counter.id,
                "wallbox_power": power.id,
            }
        },
    )
    runtime = entry.runtime_data
    for i in range(40):  # 40 polls of every bound entity, all at once
        for binding in runtime.bindings.values():
            state = hass.states.get(binding.entity_id)
            hass.states.async_set(binding.entity_id, str(i), state.attributes)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)

    capture = runtime.capture
    assert not capture.dropped and max(sizes) <= FAST.batch_max
    counts = await hass.async_add_executor_job(
        _read,
        db_path(hass),
        "SELECT end_status, n_received, n_stored, n_dropped,"
        " (SELECT count(DISTINCT ordinal) FROM observation) FROM session",
    )
    assert counts == [
        ("clean", capture.received, capture.received, 0, capture.received)
    ]
    # One observation per message at installation level, despite two vehicles.
    per_context = await hass.async_add_executor_job(
        _read,
        db_path(hass),
        "SELECT count(*) FROM observation JOIN binding USING (binding_id)"
        " WHERE scope = 'installation' GROUP BY binding_id",
    )
    assert per_context == [(41,), (41,)]
