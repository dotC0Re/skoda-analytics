"""Schema 2 and its migration (HIS-04, DBS-06): T-HIS-04.

The schema-1 data set is written by the 0.1.0 code path (constants of the
database layer set back to schema 1); the file is read directly only while no
hub is loaded (DBS-09).
"""

from __future__ import annotations

import sqlite3

import pytest
from homeassistant.core import HomeAssistant

from custom_components.skoda_analytics import db as dbmod
from custom_components.skoda_analytics.db import Database, DataSetError
from custom_components.skoda_analytics.runtime import db_path

from .conftest import flushed, setup_hub, until, vehicle
from .synthetic import add_skoda_vehicle

SCHEMA_1_TABLES = ("meta", "vehicle", "binding", "session", "observation", "gap")
NEW_TABLES = {
    2: {"import_run", "imported_state", "imported_trip", "trip_conflict"},
    3: {
        "eval_run",
        "segment",
        "wallbox_session",
        "charging_segment",
        "finding",
        "segment_link",
    },
    4: {"driver", "correction", "correction_target"},
}
CURRENT = dbmod.SCHEMA_VERSION


def _schema(monkeypatch: pytest.MonkeyPatch, version: int) -> None:
    """The startup check and migrations of the release that wrote `version`."""
    migrations = {k: v for k, v in dbmod.MIGRATIONS.items() if k <= version}
    monkeypatch.setattr(dbmod, "SCHEMA_VERSION", version)
    monkeypatch.setattr(dbmod, "MIGRATIONS", migrations)


def _dump(path) -> dict:
    conn = sqlite3.connect(path)
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")
        }
        return {
            "user_version": conn.execute("PRAGMA user_version").fetchone()[0],
            "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0],
            "tables": tables,
            **{
                t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
                for t in SCHEMA_1_TABLES
            },
        }
    finally:
        conn.close()


async def _old_data_set(hass: HomeAssistant, version: int):
    """Record a little with the code path of an older schema, then unload."""
    with pytest.MonkeyPatch.context() as mp:
        _schema(mp, version)
        car = add_skoda_vehicle(hass)
        entry = await setup_hub(hass, [vehicle(car.device_id)])
        hass.states.async_set(car.entity_ids[("sensor", "mileage")], "12345")
        await flushed(hass, entry)
        assert await hass.config_entries.async_unload(entry.entry_id)
    before = await hass.async_add_executor_job(_dump, db_path(hass))
    assert before["user_version"] == version
    assert not before["tables"] & set().union(
        *(NEW_TABLES[v] for v in range(version + 1, CURRENT + 1))
    )
    assert before["observation"] and before["binding"]
    return entry, before


@pytest.mark.parametrize("version", [1, 2, 3])
async def test_migration_on_start(hass: HomeAssistant, version: int) -> None:
    """T-HIS-04, T-TRP-05, T-DBS-05: the hub migrates; rows unchanged (DBS-10.1)."""
    entry, before = await _old_data_set(hass, version)

    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.activated or runtime.monitor.error_reason)
    assert runtime.monitor.error_reason is None
    await flushed(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)

    after = await hass.async_add_executor_job(_dump, db_path(hass))
    assert after["user_version"] == CURRENT
    assert after["integrity"] == "ok"
    assert after["tables"] >= set().union(*NEW_TABLES.values())
    for table in SCHEMA_1_TABLES:
        assert after[table][: len(before[table])] == before[table], table
    meta = dict(after["meta"])
    migrated = {k for k in meta if k.startswith("migrated_to_")}
    assert migrated == {f"migrated_to_{v}" for v in range(version + 1, CURRENT + 1)}
    # The migration invalidates everything; a run may already have published.
    assert meta["generation"] == "1"
    assert meta["eval_invalid_from"] == "all" or meta["eval_published_run"] != "0"


async def test_migration_fault_and_versions(hass: HomeAssistant) -> None:
    """T-HIS-04, T-TRP-05, T-DBS-05 (DBS-10.1): unchanged after a failure.

    The new schema fails at each of its statements; an older version refuses it.
    """
    await _old_data_set(hass, 1)
    path = db_path(hass)
    original = await hass.async_add_executor_job(path.read_bytes)

    def open_db() -> None:
        db, _ = Database.open(path, create=False, busy_timeout=1, version="test")
        db.close()

    statements = dbmod.MIGRATIONS[CURRENT].split(";")[:-1]
    for n in range(len(statements) + 1):
        script = ";".join([*statements[:n], "CREATE TABLE vehicle (x)"])
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(dbmod, "MIGRATIONS", {**dbmod.MIGRATIONS, CURRENT: script})
            with pytest.raises(DataSetError, match="migration"):
                await hass.async_add_executor_job(open_db)
        assert await hass.async_add_executor_job(path.read_bytes) == original
        assert not path.with_name("observations.db-journal").exists()

    await hass.async_add_executor_job(open_db)  # now migrates to CURRENT
    for older in range(1, CURRENT):  # 0.1.0 and 0.1.x refuse a newer schema
        with pytest.MonkeyPatch.context() as mp:
            _schema(mp, older)
            with pytest.raises(DataSetError, match="schema"):
                await hass.async_add_executor_job(open_db)

    def set_newer() -> None:
        sqlite3.connect(path).execute(f"PRAGMA user_version={CURRENT + 1}").close()

    await hass.async_add_executor_job(set_newer)
    unchanged = await hass.async_add_executor_job(path.read_bytes)
    with pytest.raises(DataSetError, match="schema"):
        await hass.async_add_executor_job(open_db)
    assert await hass.async_add_executor_job(path.read_bytes) == unchanged
