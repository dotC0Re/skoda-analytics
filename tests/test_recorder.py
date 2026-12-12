"""Vertical slice and lifecycle (ARC-02/03, CAP-04, SRC-02/03, SEC-03, WRT-06)."""

from __future__ import annotations

import threading
import time

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.skoda_analytics.const import CONF_CONSENTS
from custom_components.skoda_analytics.runtime import Runtime

from .conftest import flushed, rows, setup_hub, until, vehicle
from .synthetic import VIN_B, add_skoda_vehicle


def _writers() -> int:
    return sum(t.name == "skoda_analytics_writer" for t in threading.enumerate())


async def _reloaded(hass: HomeAssistant, entry, old) -> None:
    await until(hass, lambda: entry.runtime_data is not old)
    await until(hass, lambda: entry.runtime_data.activated)
    await flushed(hass, entry)


async def test_records_and_unloads(hass: HomeAssistant) -> None:
    """Snapshot and changes are stored; unload closes the session clean."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime = entry.runtime_data
    mileage = car.entity_ids[("sensor", "mileage")]
    hass.states.async_set(mileage, "12346", {"unit_of_measurement": "km"})

    kinds = await rows(
        hass,
        entry,
        "SELECT o.kind, o.state FROM observation o JOIN binding b USING (binding_id)"
        " WHERE b.role = 'sensor.mileage' ORDER BY o.seq",
    )
    assert kinds == [("snapshot", "12345"), ("changed", "12346")]

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not runtime.writer.is_alive()
    assert runtime.writer.status.state == "stopped"


async def test_lifecycle(hass: HomeAssistant) -> None:
    """T-ARC-02: one runtime and one writer; it ends with the hub; data kept."""
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    entry = await setup_hub(
        hass, [vehicle(a.device_id), vehicle(b.device_id, "Synthetic B")]
    )
    first = entry.runtime_data
    assert _writers() == 1

    removed = next(s for s in entry.subentries.values() if s.title == "Synthetic B")
    hass.config_entries.async_remove_subentry(entry, removed.subentry_id)
    await _reloaded(hass, entry, first)
    assert not first.writer.is_alive() and _writers() == 1
    assert {b.vehicle_id for b in entry.runtime_data.bindings.values()} == {
        "vehicle-synthetic-a"
    }

    second = entry.runtime_data
    await hass.config_entries.async_reload(entry.entry_id)
    await _reloaded(hass, entry, second)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _writers() == 0
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(hass, lambda: entry.runtime_data.activated)
    assert _writers() == 1

    sessions = await rows(hass, entry, "SELECT end_status FROM session")
    assert sessions == [("clean",)] * 3 + [(None,)]
    ended = await rows(
        hass,
        entry,
        "SELECT DISTINCT end_reason FROM binding WHERE valid_to IS NOT NULL",
    )
    assert ended == [("vehicle_removed",)]
    assert await rows(hass, entry, "SELECT count(*) FROM vehicle") == [(2,)]


async def test_rename_unit_change_and_reuse(hass: HomeAssistant) -> None:
    """T-SRC-02: rename keeps the binding; unit change and reuse do not mix."""
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    entry = await setup_hub(
        hass, [vehicle(a.device_id), vehicle(b.device_id, "Synthetic B")]
    )
    runtime = entry.runtime_data
    registry = er.async_get(hass)

    def binding_of(vehicle_id: str, role: str) -> int:
        return next(
            bid
            for bid, x in runtime.bindings.items()
            if x.vehicle_id == vehicle_id and x.role == role
        )

    a_mileage = a.entity_ids[("sensor", "mileage")]
    b_mileage = b.entity_ids[("sensor", "mileage")]
    a_id = binding_of("vehicle-synthetic-a", "sensor.mileage")
    b_id = binding_of("vehicle-synthetic-b", "sensor.mileage")

    registry.async_update_entity(a_mileage, new_entity_id="sensor.renamed_mileage")
    await hass.async_block_till_done()
    assert binding_of("vehicle-synthetic-a", "sensor.mileage") == a_id
    hass.states.async_set("sensor.renamed_mileage", "20000")

    registry.async_remove(b_mileage)
    hass.states.async_remove(b_mileage)
    await hass.async_block_till_done()
    registry.async_update_entity(
        a.entity_ids[("sensor", "battery_percentage")], new_entity_id=b_mileage
    )
    await hass.async_block_till_done()
    hass.states.async_set(b_mileage, "55")  # the reused ID belongs to vehicle A

    registry.async_update_entity("sensor.renamed_mileage", unit_of_measurement="mi")
    await hass.async_block_till_done()
    new_id = binding_of("vehicle-synthetic-a", "sensor.mileage")
    assert new_id != a_id

    by_binding = await rows(
        hass,
        entry,
        "SELECT b.vehicle_id, b.role, o.state FROM observation o"
        " JOIN binding b USING (binding_id) WHERE o.state IN ('20000', '55')",
    )
    assert sorted(by_binding) == [
        ("vehicle-synthetic-a", "sensor.battery_percentage", "55"),
        ("vehicle-synthetic-a", "sensor.mileage", "20000"),
        ("vehicle-synthetic-a", "sensor.mileage", "20000"),  # new binding: snapshot
    ]
    ended = await rows(
        hass,
        entry,
        "SELECT binding_id, end_reason FROM binding WHERE valid_to IS NOT NULL",
    )
    assert sorted(ended) == sorted([(a_id, "unit_changed"), (b_id, "vanished")])


async def test_revoke_location_consent(hass: HomeAssistant) -> None:
    """T-SEC-01: no coordinates from the change on; existing ones kept."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(
        hass, [vehicle(car.device_id, consents=("standard", "activity", "location"))]
    )
    tracker = car.entity_ids[("device_tracker", "parking_position")]
    attrs = dict(hass.states.get(tracker).attributes)
    hass.states.async_set(tracker, "not_home", attrs)
    await flushed(hass, entry)
    old = entry.runtime_data

    subentry = next(iter(entry.subentries.values()))
    hass.config_entries.async_update_subentry(
        entry, subentry, data={**subentry.data, CONF_CONSENTS: ["activity", "standard"]}
    )
    await _reloaded(hass, entry, old)
    hass.states.async_set(tracker, "home", attrs)

    stored = await rows(
        hass,
        entry,
        "SELECT o.state, coalesce(o.attrs, '') LIKE '%latitude%', b.valid_to IS NULL"
        " FROM observation o JOIN binding b USING (binding_id)"
        " WHERE b.role = 'device_tracker.parking_position' ORDER BY o.seq",
    )
    assert stored == [
        ("home", 1, 0),  # snapshot with consent, binding ended
        ("not_home", 1, 0),
        ("not_home", 0, 1),  # snapshot of the new binding, no coordinates
        ("home", 0, 1),
    ]
    reason = await rows(
        hass, entry, "SELECT end_reason FROM binding WHERE valid_to IS NOT NULL"
    )
    assert reason == [("consent_changed",)]


@pytest.mark.parametrize("loads", [True, False])
async def test_late_source_loading(
    hass: HomeAssistant,
    set_params,
    monkeypatch: pytest.MonkeyPatch,
    loads: bool,
) -> None:
    """T-CAP-04: listeners before the snapshot; snapshot after loading or limit."""
    set_params(startup_snapshot_max_wait=5 if loads else 0.3)
    car = add_skoda_vehicle(hass)
    car.entry.mock_state(hass, ConfigEntryState.SETUP_IN_PROGRESS)
    mileage = car.entity_ids[("sensor", "mileage")]
    rebind = Runtime.async_rebind

    def first_rebind(self: Runtime, initial: bool = False) -> None:
        rebind(self, initial)
        if initial:  # listeners are active, the source is still loading
            hass.states.async_set(mileage, "12399")
            if loads:
                car.entry.mock_state(hass, ConfigEntryState.LOADED)

    monkeypatch.setattr(Runtime, "async_rebind", first_rebind)
    start = time.monotonic()
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    elapsed = time.monotonic() - start
    assert elapsed < 2 if loads else elapsed >= 0.3  # after loading or at the limit

    kinds = await rows(
        hass,
        entry,
        "SELECT o.kind, o.state FROM observation o JOIN binding b USING (binding_id)"
        " WHERE b.role = 'sensor.mileage' ORDER BY o.seq",
    )
    assert kinds == [("changed", "12399"), ("snapshot", "12399")]
