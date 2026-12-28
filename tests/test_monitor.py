"""Periodic check, status and repair issues (OPS-01 to OPS-05, SRC-05, SRC-08).

Deadlines are shortened with `set_params`; the check is triggered directly.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.skoda_analytics import backup, monitor, runtime
from custom_components.skoda_analytics.const import CONF_WALLBOX, DOMAIN
from custom_components.skoda_analytics.db import Database

from .conftest import flushed, rows, setup_hub, until, vehicle
from .synthetic import EntitySpec, add_easee_charger, add_skoda_vehicle

VID = "vehicle-synthetic-a"
RECORDING = "sensor.skoda_analytics_recording"
SOURCE = "sensor.synthetic_a_connection"


def _has(issues: ir.IssueRegistry, key: str, vehicle: str | None = None) -> bool:
    return (DOMAIN, f"{key}_{vehicle}" if vehicle else key) in issues.issues


async def _settle(hass: HomeAssistant, entry, condition) -> None:
    """Run the check until the condition holds."""

    def check() -> bool:
        entry.runtime_data.monitor.async_update()
        return condition()

    await until(hass, check)


async def test_source_conditions(
    hass: HomeAssistant, set_params, issue_registry: ir.IssueRegistry
) -> None:
    """T-OPS-01: missing core source, Škoda entry not loaded, silence, recovery."""
    set_params(source_grace=0.1, silence_default=1.0, silence_regular=1.0)
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    mileage = car.entity_ids[("sensor", "mileage")]
    attrs = dict(hass.states.get(mileage).attributes)
    assert hass.states.get(SOURCE).state == "ok"

    hass.states.async_set(mileage, "unavailable", attrs)
    await _settle(hass, entry, lambda: _has(issue_registry, "source_unavailable", VID))
    assert hass.states.get(SOURCE).state == "unavailable"
    assert not _has(issue_registry, "silence", VID)  # outage, not silence
    hass.states.async_set(mileage, "12345", attrs)
    await _settle(hass, entry, lambda: hass.states.get(SOURCE).state == "ok")
    assert not _has(issue_registry, "source_unavailable", VID)
    gaps = await rows(hass, entry, "SELECT cause, count(*) FROM gap GROUP BY cause")
    assert gaps == [("source_outage", len(monitor.CORE_ROLES))]  # one per core role

    car.entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await _settle(hass, entry, lambda: _has(issue_registry, "source_unavailable", VID))
    car.entry.mock_state(hass, ConfigEntryState.LOADED)
    await _settle(hass, entry, lambda: hass.states.get(SOURCE).state != "unavailable")

    await _settle(hass, entry, lambda: _has(issue_registry, "silence", VID))
    assert hass.states.get(SOURCE).state == "stale"
    for role in monitor.CORE_ROLES:
        domain, key = role.split(".", 1)
        entity_id = car.entity_ids[(domain, key)]
        state = hass.states.get(entity_id)
        hass.states.async_set(entity_id, state.state, state.attributes)  # reported
    await _settle(hass, entry, lambda: hass.states.get(SOURCE).state == "ok")
    assert not _has(issue_registry, "silence", VID)
    assert set(hass.states.get(SOURCE).attributes) >= {"mileage_age_s"}


async def test_issue_once_per_condition(
    hass: HomeAssistant, set_params, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OPS-03: an active condition creates its issue once."""
    set_params(source_grace=0.0)
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    created: list[str] = []
    real = ir.async_create_issue
    monkeypatch.setattr(
        monitor.ir,
        "async_create_issue",
        lambda hass, domain, issue_id, **kw: (
            created.append(issue_id) or real(hass, domain, issue_id, **kw)
        ),
    )
    hass.states.async_set(car.entity_ids[("sensor", "mileage")], "unavailable")
    for _ in range(5):
        await hass.async_block_till_done()
        entry.runtime_data.monitor.async_update()
    assert created.count(f"source_unavailable_{VID}") == 1


async def test_wallbox_and_values(
    hass: HomeAssistant, set_params, issue_registry: ir.IssueRegistry
) -> None:
    """T-OPS-01, T-OPS-02: wallbox counter, conspicuous values, constancy."""
    set_params(source_grace=0.1)
    car = add_skoda_vehicle(hass)
    charger = add_easee_charger(hass)
    counter = charger.entity_ids[("sensor", "lifetime_energy")]
    online = charger.entity_ids[("binary_sensor", "online")]
    wallbox = {
        role: er.async_get(hass).async_get(entity_id).id
        for role, entity_id in (
            ("wallbox_energy_total", counter),
            ("wallbox_online", online),
        )
    }
    entry = await setup_hub(
        hass, [vehicle(car.device_id)], options={CONF_WALLBOX: wallbox}
    )
    attrs = dict(hass.states.get(counter).attributes)
    hass.states.async_set(counter, "unavailable", attrs)
    await _settle(hass, entry, lambda: _has(issue_registry, "wallbox_unavailable"))
    hass.states.async_set(counter, "1234.5", attrs)
    await _settle(hass, entry, lambda: not _has(issue_registry, "wallbox_unavailable"))
    # Easee keeps its last values during an outage; only `online` shows it
    hass.states.async_set(online, "off", {"device_class": "connectivity"})
    await _settle(hass, entry, lambda: _has(issue_registry, "wallbox_unavailable"))
    hass.states.async_set(online, "on", {"device_class": "connectivity"})
    await _settle(hass, entry, lambda: not _has(issue_registry, "wallbox_unavailable"))
    hass.states.async_set(counter, "1000.0", attrs)
    await _settle(hass, entry, lambda: _has(issue_registry, "counter_reset"))

    soc = car.entity_ids[("sensor", "battery_percentage")]
    mileage = car.entity_ids[("sensor", "mileage")]
    for _ in range(3):  # constant values are no reason for a warning
        hass.states.async_set(mileage, "12345", hass.states.get(mileage).attributes)
    await hass.async_block_till_done()
    assert not _has(issue_registry, "odometer_decrease", VID)
    hass.states.async_set(soc, "120", hass.states.get(soc).attributes)
    hass.states.async_set(mileage, "12000", hass.states.get(mileage).attributes)
    await hass.async_block_till_done()
    assert _has(issue_registry, "implausible_soc", VID)
    assert _has(issue_registry, "odometer_decrease", VID)
    # Notices ask for no action, and a single event is not reported for ever.
    monitor = entry.runtime_data.monitor
    assert monitor.action_needed  # the implausible SoC
    hass.states.async_set(soc, "80", hass.states.get(soc).attributes)
    await hass.async_block_till_done()
    assert set(monitor.issues) >= {"counter_reset", f"odometer_decrease_{VID}"}
    assert not monitor.action_needed
    hold = monitor.params.event_hold
    for age, there in ((hold - 5, True), (hold, False)):
        monitor._events = {key: time.monotonic() - age for key in monitor._events}
        monitor.async_update()
        assert _has(issue_registry, "counter_reset") is there, age
        assert _has(issue_registry, "odometer_decrease", VID) is there, age
    raw = await rows(
        hass, entry, "SELECT value_num FROM observation WHERE state IN ('120', '12000')"
    )
    assert sorted(raw) == [(120.0,), (12000.0,)]


async def test_write_stall_and_storage(
    hass: HomeAssistant,
    set_params,
    monkeypatch: pytest.MonkeyPatch,
    issue_registry: ir.IssueRegistry,
) -> None:
    """T-OPS-01, T-DBS-04: write stall and low storage; nothing is truncated."""
    set_params(write_stall=0.2, disk_min_free=1 << 62)
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime_ = entry.runtime_data
    await runtime_.monitor.async_tick()
    assert _has(issue_registry, "storage_low")
    assert runtime_.monitor.recording == "degraded"
    stored = await rows(hass, entry, "SELECT count(*) FROM observation")

    real_insert = Database.insert_observations

    def busy(db, session_no, batch) -> None:
        raise _busy()

    monkeypatch.setattr(Database, "insert_observations", busy)
    hass.states.async_set(car.entity_ids[("sensor", "mileage")], "1")
    await _settle(hass, entry, lambda: _has(issue_registry, "write_stall"))
    monkeypatch.setattr(Database, "insert_observations", real_insert)
    await _settle(hass, entry, lambda: not _has(issue_registry, "write_stall"))
    after = await rows(hass, entry, "SELECT count(*) FROM observation")
    assert after[0][0] == stored[0][0] + 1


def _busy():
    import sqlite3  # noqa: PLC0415

    err = sqlite3.OperationalError("synthetic")
    err.sqlite_errorcode = 5
    return err


async def test_long_pause_is_no_stall_afterwards(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry, monkeypatch
) -> None:
    """OPS-02: data that waited during a confirmed pause is no stall right after
    it; data that keeps waiting afterwards is."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    await flushed(hass, entry)
    rt = entry.runtime_data
    old = time.monotonic() - 600  # waiting since the start of a long pause
    await backup.async_pre_backup(hass)
    monkeypatch.setattr(rt.queue, "oldest_mono", lambda: old)
    rt.monitor.async_update()
    await backup.async_post_backup(hass)
    await until(hass, lambda: not rt.writer.paused.is_set())
    rt.monitor.async_update()
    assert not _has(issue_registry, "write_stall")

    rt.monitor._paused_at -= rt.monitor.params.write_stall + 1
    rt.monitor.async_update()
    assert _has(issue_registry, "write_stall")


async def test_overflow_during_backup_pause(
    hass: HomeAssistant, set_params, issue_registry: ir.IssueRegistry
) -> None:
    """T-WRT-02, T-BAK-05, T-COV-02: overflow during a pause; acute vs history."""
    set_params(write_stall=0.05, loss_hold=0.3)
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    await flushed(hass, entry)
    rt = entry.runtime_data
    rt.queue.max_items = 3  # after the snapshot has been written
    mileage = car.entity_ids[("sensor", "mileage")]

    await backup.async_pre_backup(hass)
    assert rt.writer.paused.is_set()
    await _settle(hass, entry, lambda: rt.monitor.recording == "backup_paused")
    for i in range(10):
        hass.states.async_set(mileage, str(i))
    await _settle(hass, entry, lambda: rt.monitor.recording == "degraded")
    assert rt.capture.dropped == 7 and rt.queue.qsize() == 3
    assert _has(issue_registry, "data_loss")
    assert not _has(issue_registry, "write_stall")  # the pause is no stall

    await backup.async_post_backup(hass)
    await until(hass, lambda: rt.queue.qsize() == 0)
    hass.states.async_set(mileage, "after")  # closes the overflow episode
    gaps = await rows(hass, entry, "SELECT cause, lost_count FROM gap")
    assert gaps == [("overflow", 7)]
    ordinals = await rows(hass, entry, "SELECT ordinal FROM observation")
    assert len(ordinals) + 7 == rt.capture.ordinal  # the gaps match the loss
    await _settle(hass, entry, lambda: rt.monitor.recording == "recording")
    assert not _has(issue_registry, "data_loss")  # acute display ends
    overview = await rt.async_query(lambda db: db.overview())
    assert overview["gaps"]["by_cause"] == {"overflow": 1}  # history remains


async def test_status_priority_and_rate(
    hass: HomeAssistant, set_params, issue_registry: ir.IssueRegistry
) -> None:
    """T-OPS-03: first matching row; attribute updates are rate limited."""
    set_params(status_min_interval=3600)
    entry = await setup_hub(hass)
    mon = entry.runtime_data.monitor
    writer = entry.runtime_data.writer
    first = hass.states.get(RECORDING)
    assert first.state == "recording"

    writer.paused.set()
    mon.async_writer_status(replace(mon.writer_status, write_error="transient"))
    assert hass.states.get(RECORDING).state == "degraded"
    mon.async_writer_status(replace(mon.writer_status, write_error=None))
    assert hass.states.get(RECORDING).state == "backup_paused"
    writer.paused.clear()
    mon.async_writer_status(replace(mon.writer_status, last_commit_at=1))
    state = hass.states.get(RECORDING)
    assert state.state == "recording"
    mon.async_writer_status(replace(mon.writer_status, last_commit_at=2))
    assert hass.states.get(RECORDING).last_updated == state.last_updated
    mon.async_writer_status(replace(mon.writer_status, fatal="integrity"))
    assert hass.states.get(RECORDING).state == "error"
    assert hass.states.get(RECORDING).attributes["action_needed"] is True
    assert _has(issue_registry, "writer_error")


async def test_inventory_issues(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """T-SRC-05, T-SRC-07: new role, new attribute, vanished role, unclear form."""
    car = add_skoda_vehicle(
        hass, extra=(EntitySpec("switch", "active_ventilation", "active_ventilation"),)
    )
    odd = er.async_get(hass).async_get_or_create(
        "sensor", "skoda", "OTHERPREFIX_mileage", device_id=car.device_id
    )
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    entry.runtime_data.monitor.async_update()
    issues = issue_registry.issues
    assert issues[(DOMAIN, f"unknown_roles_{VID}")].translation_placeholders[
        "roles"
    ] == ("switch.active_ventilation")
    assert (
        odd.entity_id
        in issues[(DOMAIN, f"unclear_binding_{VID}")].translation_placeholders[
            "entities"
        ]
    )
    assert not _has(issue_registry, "unknown_attributes", VID)  # known exclusions

    range_id = car.entity_ids[("sensor", "remaining_electric_range")]
    state = hass.states.get(range_id)
    hass.states.async_set(range_id, "251", {**state.attributes, "new_flag": True})
    reg = er.async_get(hass)
    reg.async_remove(car.entity_ids[("number", "charge_limit")])
    await hass.async_block_till_done()
    entry.runtime_data.monitor.async_update()
    assert (
        issues[(DOMAIN, f"vanished_roles_{VID}")].translation_placeholders["roles"]
        == "number.charge_limit"
    )
    # The new attribute is reported only by name and type, never by value.
    assert issues[(DOMAIN, f"unknown_attributes_{VID}")].translation_placeholders[
        "attributes"
    ] == ("sensor.remaining_electric_range: new_flag (bool)")


async def test_hanging_writer(
    hass: HomeAssistant,
    set_params,
    monkeypatch: pytest.MonkeyPatch,
    issue_registry: ir.IssueRegistry,
) -> None:
    """T-WRT-05: hanging writer → error and repair issue; no second writer."""
    set_params(write_stall=0.1)
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    # Opening (quick_check, migrations) may outlast write_stall (review N6).
    mon, writer = entry.runtime_data.monitor, entry.runtime_data.writer
    running, beat = mon.writer_status, writer.heartbeat
    mon.writer_status, writer.heartbeat = replace(running, state="starting"), 0.0
    mon.async_update()
    assert mon.error_reason is None
    mon.writer_status, writer.heartbeat = running, beat
    release = threading.Event()
    real_insert = Database.insert_observations

    def hang(db, session_no, batch) -> None:
        release.wait(10)
        real_insert(db, session_no, batch)

    monkeypatch.setattr(Database, "insert_observations", hang)
    hass.states.async_set(car.entity_ids[("sensor", "mileage")], "1")
    await _settle(hass, entry, lambda: entry.runtime_data.monitor.error_reason)
    assert entry.runtime_data.monitor.error_reason == "hanging"
    assert hass.states.get(RECORDING).state == "error"
    assert _has(issue_registry, "writer_error")
    writers = [t for t in threading.enumerate() if t.name == "skoda_analytics_writer"]
    assert len(writers) == 1
    release.set()
    await _settle(hass, entry, lambda: entry.runtime_data.monitor.error_reason is None)
    assert not _has(issue_registry, "writer_error")


async def test_version_and_self_check(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    issue_registry: ir.IssueRegistry,
) -> None:
    """T-SRC-07: other minor version → issue, recording; failed check → error."""
    monkeypatch.setattr(runtime, "TESTED_MINOR_VERSIONS", frozenset({"2000.1"}))
    entry = await setup_hub(hass)
    assert _has(issue_registry, "untested_version")
    assert entry.runtime_data.activated
    assert await hass.config_entries.async_unload(entry.entry_id)

    monkeypatch.setattr(
        "custom_components.skoda_analytics.self_check", lambda: ["backup"]
    )
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    writers = [t for t in threading.enumerate() if t.name == "skoda_analytics_writer"]
    assert not writers


def test_every_stop_of_the_writer_has_its_text() -> None:
    """OPS-02: only a damaged database is called damaged; each other reason why
    the recording does not start names its own remedy."""
    root = Path(monitor.__file__).parent
    texts = json.loads((root / "strings.json").read_text("utf-8"))["issues"]
    source = "".join(
        (root / name).read_text("utf-8")
        for name in ("db.py", "writer.py", "runtime.py")
    )
    reasons = set(re.findall(r'(?:DataSetError\(|_fail\(|fatal = )\s*"(\w+)"', source))
    assert {"missing", "migration", "internal"} <= reasons
    assert reasons - set(monitor._REASONS) == {"damaged"}
    assert set(monitor._REASONS.values()) <= set(texts)
