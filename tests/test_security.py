"""Privacy and deletion (SEC-01 to SEC-04, OPS-06; T-SEC-02, T-SEC-03, T-SRC-10)."""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.skoda_analytics.const import CONF_TEMPERATURE, CONF_WALLBOX
from custom_components.skoda_analytics.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.skoda_analytics.evaluation import Evaluator
from custom_components.skoda_analytics.runtime import db_path
from custom_components.skoda_analytics.trips import parse, store

from .conftest import flushed, setup_hub, vehicle
from .synthetic import (
    EASEE_ATTRIBUTES,
    EASEE_PRODUCT_ID,
    VIN_A,
    VIN_B,
    add_easee_charger,
    add_skoda_vehicle,
    add_temperature_sensor,
)
from .synthetic_trips import to_csv, trip_rows

DOC = Path(__file__).parents[1] / "docs" / "offline-deletion.md"
DRIVER = "12345678-synthetic"
ALL = ("activity", "location", "optional", "standard")
TZ = ZoneInfo("Europe/Berlin")

ODOMETER, MOMENT = 123456.789, 1_777_777_777_123_456  # synthetic, must not leak
EVALUATION = (
    "segment_link",
    "finding",
    "charging_segment",
    "wallbox_session",
    "segment",
    "eval_run",
)


@pytest.fixture(autouse=True)
def _no_evaluation_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The synthetic evaluation rows below are the only ones (no run races)."""
    monkeypatch.setattr(Evaluator, "async_schedule", lambda self: None)


async def _add_evaluation(runtime, vehicle_id: str, trip_id: int | None = None) -> None:
    """One synthetic row in each of the six evaluation tables."""

    def write(db, _session) -> None:
        run = db.conn.execute(
            "INSERT INTO eval_run (kind, generation, upper_seq, config_hash,"
            " as_of, started_at, published_at, counts)"
            " VALUES ('rebuild', 1, 5, 'h', ?, ?, ?,"
            " '{\"segment.candidate_trip.provisional\": 1}')",
            (MOMENT, MOMENT, MOMENT),
        ).lastrowid
        segment = db.conn.execute(
            "INSERT INTO segment (run_id, vehicle_id, class, state, source, unit,"
            " chain, odo_start, odo_end, start_lo, start_hi, start_basis, evidence,"
            " first_increase_at, last_increase_at)"
            " VALUES (?, ?, 'candidate_trip', 'provisional', 'own', 'km', 's:1', ?, ?,"
            " ?, ?, 'x', '{}', ?, ?)",
            (run, vehicle_id, ODOMETER, ODOMETER + 5, MOMENT, MOMENT, MOMENT, MOMENT),
        ).lastrowid
        session = db.conn.execute(
            "INSERT INTO wallbox_session (run_id, evidence_key, state, mapping_version,"
            " start_lo, start_hi, link, evidence)"
            " VALUES (?, 'k', 'open', 1, ?, ?, 'none', '{}')",
            (run, MOMENT, MOMENT),
        ).lastrowid
        db.conn.execute(
            "INSERT INTO charging_segment (run_id, vehicle_id, evidence_key, kind,"
            " state, mapping_version, site, session_id, start_basis, evidence)"
            " VALUES (?, ?, 'k', 'reported', 'open', 1, 'wallbox', ?, 'x', '{}')",
            (run, vehicle_id, session),
        )
        db.conn.execute(
            "INSERT INTO finding (run_id, vehicle_id, kind, state, at_lo, evidence)"
            " VALUES (?, ?, 'soc_spike', 'quarantined', ?, '{}')",
            (run, vehicle_id, MOMENT),
        )
        if trip_id is not None:
            db.conn.execute(
                "INSERT INTO segment_link VALUES (?, ?, 1.5)", (segment, trip_id)
            )
        db.conn.execute("UPDATE meta SET value = '4' WHERE key = 'eval_published_run'")
        db.conn.execute("UPDATE meta SET value = '' WHERE key = 'eval_invalid_from'")

    await runtime.async_transaction(write)


async def _add_corrections(runtime, vehicle_b: str) -> None:
    """A driver, and an assignment, a note and its undo for each vehicle."""

    def write(db, _session) -> None:
        add = (
            "INSERT INTO correction (command_id, kind, vehicle_id, driver_id,"
            " concerns, user_id, at, digest, fields) VALUES (?,?,?,?,?,'u',1,?,?)"
        )
        note = '{"note": "Synthetic note"}'
        no = 1
        db.conn.execute(add, ("1", "create_driver", None, DRIVER, None, "d1", "{}"))
        db.conn.execute(
            "INSERT INTO driver VALUES (?, 'Synthetic Driver', 1, 1)", (DRIVER,)
        )
        for vehicle_id in ("vehicle-synthetic-a", vehicle_b):
            for kind, driver, back, fields in (
                ("assign", DRIVER, None, "{}"),
                ("note", None, None, note),
                ("undo", None, 1, "{}"),
            ):
                no += 1
                about = no - back if back else None
                row = (str(no), kind, vehicle_id, driver, about, f"d{no}", fields)
                db.conn.execute(add, row)
                if kind != "undo":
                    db.conn.execute(
                        "INSERT INTO correction_target VALUES"
                        " (?, 0, 'row', 'km', 1, 2, NULL, 1, 2)",
                        (no,),
                    )

    await runtime.async_transaction(write)


async def _two_vehicles_and_context(hass: HomeAssistant):
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    charger = add_easee_charger(hass)
    temperature = add_temperature_sensor(hass)
    registry = er.async_get(hass)
    entry = await setup_hub(
        hass,
        [
            vehicle(a.device_id, consents=ALL),
            vehicle(b.device_id, "Synthetic B", consents=ALL),
        ],
        options={
            CONF_WALLBOX: {
                "wallbox_energy_total": registry.async_get(
                    charger.entity_ids[("sensor", "lifetime_energy")]
                ).id
            },
            CONF_TEMPERATURE: [registry.async_get(temperature).id],
        },
    )
    for car in (a, b):
        tracker = car.entity_ids[("device_tracker", "parking_position")]
        state = hass.states.get(tracker)
        hass.states.async_set(tracker, "not_home", state.attributes)
    await flushed(hass, entry)
    return entry, a, b


async def test_no_sensitive_data(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """T-SEC-02, T-SRC-10, T-TRP-07: logs, diagnostics, database: no identifiers."""
    caplog.set_level(logging.DEBUG, logger="custom_components.skoda_analytics")
    entry, a, b = await _two_vehicles_and_context(hass)
    await _add_evaluation(entry.runtime_data, "vehicle-synthetic-a")
    result = await async_get_config_entry_diagnostics(hass, entry)
    diagnostics = json.dumps(result)
    evaluation = result["database"]["evaluation"]  # D-43: counts and states only
    assert evaluation["rows"]["segment"] == 1 and evaluation["rows"]["finding"] == 1
    assert evaluation["segments"] == {"candidate_trip/provisional": 1}
    assert evaluation["findings"] == {"soc_spike/quarantined": 1}
    assert evaluation["meta"]["eval_published_run"] == "4"
    assert evaluation["last_run_counts"] == {"segment.candidate_trip.provisional": 1}
    for value in (ODOMETER, str(int(ODOMETER)), MOMENT, str(MOMENT)[:10]):
        assert str(value) not in diagnostics
    assert await hass.config_entries.async_unload(entry.entry_id)
    logs = "\n".join(
        r.getMessage()
        for r in caplog.records
        if r.name.startswith("custom_components.skoda_analytics")
    )
    database = db_path(hass).read_bytes()

    identifiers = [VIN_A, VIN_B, EASEE_PRODUCT_ID]
    identifiers += [str(v) for k, v in EASEE_ATTRIBUTES.items() if k != "site_id"]
    for value in identifiers:
        assert value.encode() not in database
    registry = er.async_get(hass)
    entities = [
        e for e in registry.entities.values() if e.platform != "skoda_analytics"
    ]
    private = [*identifiers, "SYN-TH 1", "50.123", "14.456", "zone.home"]
    private += [e.id for e in entities] + [e.unique_id for e in entities]
    private += [a.device_id, b.device_id]
    for value in private:
        assert value not in diagnostics, value
        assert value not in logs, value
    assert not re.search(r"\b[A-HJ-NPR-Z0-9]{17}\b", diagnostics + logs)


def _sql_blocks(doc: str) -> dict[str, str]:
    blocks = re.findall(r"```sql\n-- (\w+)(?:: (\w+))?\n(.*?)```", doc, re.S)
    return {f"{kind}{':' + name if name else ''}": sql for kind, name, sql in blocks}


async def test_offline_deletion_path(hass: HomeAssistant, tmp_path: Path) -> None:
    """T-SEC-03, T-TRP-07: the documented SQL on a copy removes the target.

    DBS-10.4: with the entries of the logbook, the name of a driver and notes.
    """
    entry, _, _ = await _two_vehicles_and_context(hass)
    runtime = entry.runtime_data
    b_id = "vehicle-synthetic-b"
    b_binding = next(bid for bid, x in runtime.bindings.items() if x.vehicle_id == b_id)
    runtime.add_gap("source_outage", b_binding, 1, 2)
    for vehicle_id in ("vehicle-synthetic-a", b_id):  # imported data (HIS-04)
        parsed = parse(
            to_csv(trip_rows(datetime(2026, 6, 1, 8), 3)), TZ, 1 << 20, 99, 1
        )
        await runtime.async_transaction(
            lambda db, s, v=vehicle_id, p=parsed: store(db, s, v, p, TZ, 1, True)
        )
    run = await runtime.async_transaction(
        lambda db, s: (
            db.conn.execute(
                "INSERT INTO import_run (kind, session_no, started_at, status, tz)"
                " VALUES ('ha_history', ?, 0, 'done', 'UTC')",
                (s,),
            ).lastrowid
        )
    )
    await runtime.async_transaction(
        lambda db, s: db.conn.execute(
            "INSERT INTO imported_state (run_id, binding_id, kind, at, state,"
            " own_coverage) VALUES (?, ?, 'changed', 1, 'x', 0)",
            (run, b_binding),
        )
    )
    trip_id = await runtime.async_transaction(
        lambda db, s: db.conn.execute(
            "SELECT trip_id FROM imported_trip WHERE vehicle_id = ?", (b_id,)
        ).fetchone()[0]
    )
    await _add_evaluation(runtime, b_id, trip_id)
    await _add_corrections(runtime, b_id)
    await flushed(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    copy = tmp_path / "observations.db"
    shutil.copyfile(db_path(hass), copy)
    blocks = _sql_blocks(DOC.read_text(encoding="utf-8"))
    assert set(blocks) == {
        "delete:vehicle", "delete:location", "delete:driver", "delete:notes", "check"
    }  # fmt: skip

    conn = sqlite3.connect(copy, autocommit=True)
    conn.execute("PRAGMA foreign_keys = ON")
    location = "SELECT count(*) FROM observation WHERE attrs LIKE '%latitude%'"
    assert conn.execute(location).fetchone()[0] > 0
    for table in EVALUATION:
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 1, table
    meta = "SELECT value FROM meta WHERE key = ?"
    assert conn.execute(meta, ("generation",)).fetchone() == ("1",)
    conn.executescript(blocks["delete:vehicle"].replace("VEHICLE_ID", b_id))
    conn.executescript(blocks["delete:location"])
    left = "SELECT command_no, vehicle_id, digest, fields FROM correction"
    a_id, note = "vehicle-synthetic-a", '{"note": "Synthetic note"}'
    assert conn.execute(left).fetchall() == [
        (1, None, "d1", "{}"), (2, a_id, "d2", "{}"), (3, a_id, "d3", note),
        (4, a_id, "d4", "{}"),
    ]  # fmt: skip
    assert conn.execute("SELECT command_no FROM correction_target").fetchall() == [
        (2,), (3,),
    ]  # fmt: skip
    conn.executescript(blocks["delete:driver"].replace("DRIVER_ID", DRIVER))
    conn.executescript(blocks["delete:notes"])
    assert conn.execute(left).fetchall() == [
        (1, None, "", "{}"), (2, a_id, "", "{}"), (3, a_id, "", "{}"),
        (4, a_id, "d4", "{}"),
    ]  # fmt: skip
    assert conn.execute("SELECT * FROM driver").fetchall() == [
        (DRIVER, "Deleted 12345678", 0, 1)
    ]
    conn.execute("VACUUM")
    assert b"Synthetic Driver" not in copy.read_bytes()
    assert b"Synthetic note" not in copy.read_bytes()

    def count(sql: str) -> int:
        return conn.execute(sql).fetchone()[0]

    assert count(f"SELECT count(*) FROM binding WHERE vehicle_id = '{b_id}'") == 0
    assert count("SELECT count(*) FROM imported_state") == 0
    assert count(f"SELECT count(*) FROM imported_trip WHERE vehicle_id = '{b_id}'") == 0
    assert count("SELECT count(*) FROM imported_trip") == 3
    trips_location = (
        "SELECT count(*) FROM imported_trip WHERE start_lat IS NOT NULL"
        " OR raw LIKE '%start%:[%'"
    )
    assert count(trips_location) == 0
    assert count(f"SELECT count(*) FROM vehicle WHERE vehicle_id = '{b_id}'") == 0
    assert count("SELECT count(*) FROM gap WHERE binding_id IS NOT NULL") == 0
    assert count(location) == 0
    assert count("SELECT count(*) FROM binding WHERE vehicle_id IS NOT NULL") > 0
    assert count("SELECT count(*) FROM binding WHERE scope = 'installation'") == 2
    for table in EVALUATION:  # D-35: replaceable, rebuilt at the next start
        assert count(f"SELECT count(*) FROM {table}") == 0, table
    assert conn.execute(meta, ("generation",)).fetchone() == ("3",)  # two paths
    assert conn.execute(meta, ("eval_invalid_from",)).fetchone() == ("all",)
    assert conn.execute(meta, ("eval_invalid_count",)).fetchone() == ("2",)
    assert conn.execute(meta, ("eval_published_run",)).fetchone() == ("4",)
    assert [r[0] for r in conn.execute("PRAGMA integrity_check")] == ["ok"]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()
