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
NEW_TABLES = {"import_run", "imported_state", "imported_trip", "trip_conflict"}


def _schema_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dbmod, "SCHEMA_VERSION", 1)
    monkeypatch.setattr(dbmod, "MIGRATIONS", {})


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


async def _schema_1_data_set(hass: HomeAssistant):
    """Record a little with the schema-1 code path, then unload."""
    with pytest.MonkeyPatch.context() as mp:
        _schema_1(mp)
        car = add_skoda_vehicle(hass)
        entry = await setup_hub(hass, [vehicle(car.device_id)])
        hass.states.async_set(car.entity_ids[("sensor", "mileage")], "12345")
        await flushed(hass, entry)
        assert await hass.config_entries.async_unload(entry.entry_id)
    before = await hass.async_add_executor_job(_dump, db_path(hass))
    assert before["user_version"] == 1
    assert not before["tables"] & NEW_TABLES
    assert before["observation"] and before["binding"]
    return entry, before


async def test_migration_on_start(hass: HomeAssistant) -> None:
    """T-HIS-04: the hub migrates a schema-1 data set; existing rows unchanged."""
    entry, before = await _schema_1_data_set(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.activated or runtime.monitor.error_reason)
    assert runtime.monitor.error_reason is None
    await flushed(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)

    after = await hass.async_add_executor_job(_dump, db_path(hass))
    assert after["user_version"] == 2
    assert after["integrity"] == "ok"
    assert after["tables"] >= NEW_TABLES
    for table in SCHEMA_1_TABLES:
        assert after[table][: len(before[table])] == before[table], table
    migrated = [row for row in after["meta"] if row[0] == "migrated_to_2"]
    assert len(migrated) == 1


async def test_migration_fault_and_versions(hass: HomeAssistant) -> None:
    """T-HIS-04: a failed migration leaves the file unchanged; foreign versions."""
    await _schema_1_data_set(hass)
    path = db_path(hass)
    original = await hass.async_add_executor_job(path.read_bytes)

    def open_db() -> None:
        db, _ = Database.open(path, create=False, busy_timeout=1, version="test")
        db.close()

    broken = {2: dbmod.MIGRATIONS[2] + ";CREATE TABLE vehicle (x)"}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dbmod, "MIGRATIONS", broken)
        with pytest.raises(DataSetError, match="migration"):
            await hass.async_add_executor_job(open_db)
    assert await hass.async_add_executor_job(path.read_bytes) == original
    assert not path.with_name("observations.db-journal").exists()

    await hass.async_add_executor_job(open_db)  # now migrates to 2
    with pytest.MonkeyPatch.context() as mp:
        _schema_1(mp)  # the 0.1.0 startup check refuses schema 2
        with pytest.raises(DataSetError, match="schema"):
            await hass.async_add_executor_job(open_db)

    def set_version_3() -> None:
        sqlite3.connect(path).execute("PRAGMA user_version=3").close()

    await hass.async_add_executor_job(set_version_3)
    unchanged = await hass.async_add_executor_job(path.read_bytes)
    with pytest.raises(DataSetError, match="schema"):
        await hass.async_add_executor_job(open_db)
    assert await hass.async_add_executor_job(path.read_bytes) == unchanged
