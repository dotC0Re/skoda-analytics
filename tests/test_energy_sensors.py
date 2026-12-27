"""Capacity setting and energy sensors (ENE-31, ANA-09, ANA-10).

T-ANA-05, T-ANA-06, T-ANA-08.

A fake result stands for the energy balance, which has tests of its own: the
sensors must show exactly what it says, of the run it names, or nothing. All
values are synthetic.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import UnitOfEnergyDistance
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.skoda_analytics import sensor
from custom_components.skoda_analytics.const import (
    CONF_CAPACITY,
    CONF_LABEL,
    CONF_WALLBOX,
    DOMAIN,
)
from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.skoda_analytics.energy_model import (
    ChargingEfficiency,
    Coefficient,
    ConsumptionChange,
    ConsumptionModel,
    EnergyResult,
    HubEnergy,
    Learned,
    PeriodEnergy,
    Quantity,
)

from .conftest import flushed, rows, setup_hub, until, vehicle
from .synthetic import VIN_B, add_easee_charger, add_skoda_vehicle
from .synthetic_energy import FakeVehicle
from .test_config_flow import _ALL_OFF, _settings, _vehicle_flow

VID = "vehicle-synthetic-a"
VID_B = "vehicle-synthetic-b"
RECORDING = "sensor.skoda_analytics_recording_status"
CAPACITY = 63.7  # distinctive: must not appear in a log or the diagnostics
KEYS = [
    f"{quantity}{suffix}"
    for quantity in (
        "driving_energy",
        "charging_energy",
        "consumption",
        "standby_energy",
    )  # fmt: skip
    for suffix in ("", "_day", "_week", "_month", "_year")
]
_HA_ATTRIBUTES = {
    "unit_of_measurement",
    "device_class",
    "state_class",
    "friendly_name",
    "last_reset",
}

FULL = PeriodEnergy(
    driving=Quantity(11.5, 10.0, 13.25),
    charging=Quantity(20.0, 19.0, 21.0),
    consumption=Quantity(18.5, 16.0, 21.5),
    estimated=1.25,
    unexplained=0.75,
    wallbox=(22.0, 23.5),
    coverage=0.875,
    charges_without_energy=2,
    flags=("assumed_uncharged", "start_unsettled", "near_full"),
    charging_flags=("provisional",),
    standby=Quantity(0.75, 0.0, 5.5),
    standby_coverage=0.625,
    standby_flags=("assumed_uncharged",),
)
PREVIOUS = PeriodEnergy(
    driving=Quantity(3.0),
    charging=Quantity(4.0),
    consumption=Quantity(17.0),
    standby=Quantity(0.5),
)


Fake = partial(FakeVehicle, capacity=CAPACITY)


def _state(hass: HomeAssistant, key: str, owner: str = VID) -> Any:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{owner}_{key}"
    )
    return None if entity_id is None else hass.states.get(entity_id)


def _own(state: Any) -> dict[str, Any]:
    return {k: v for k, v in state.attributes.items() if k not in _HA_ATTRIBUTES}


async def _hold(hass: HomeAssistant, entry) -> None:
    """Wait for the first run, then take its energy away.

    No later run replaces the fake energy, and no sensor shows the real one.
    """
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.evaluator.view == "current")
    await flushed(hass, entry)
    runtime.evaluator.async_pause()
    await until(hass, lambda: runtime.evaluator._task.done())
    runtime.energy = None
    _notify(runtime)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _setup(hass: HomeAssistant, capacity: float | None = CAPACITY):
    car = add_skoda_vehicle(hass)
    data = vehicle(car.device_id)
    if capacity is not None:
        data["data"][CONF_CAPACITY] = capacity
    entry = await setup_hub(hass, [data])
    await _hold(hass, entry)
    return entry


def _publish(entry, vehicles=None, hub=None, run=None, error=None) -> None:
    """What the computation does: replace the result and send the notice."""
    runtime = entry.runtime_data
    runtime.energy = EnergyResult(
        run_id=runtime.evaluator.published_run if run is None else run,
        revision=1,
        vehicles=vehicles or {},
        hub=hub,
        error=error,
    )
    _notify(runtime)


def _notify(runtime) -> None:
    for listener in list(runtime.evaluator.listeners):
        listener()


async def test_sensors_show_the_energy(hass: HomeAssistant) -> None:
    """ANA-09.1, 09.2, 09.3, 09.4, 09.5, ANA-08.5: states and attributes."""
    entry = await _setup(hass)
    for key in KEYS:  # before the first computation: a unit, but no number
        state = _state(hass, key)
        consumption = key.startswith("consumption")
        assert state.state == "unknown", key
        assert state.attributes["unit_of_measurement"] == (
            UnitOfEnergyDistance.KILO_WATT_HOUR_PER_100_KM if consumption else "kWh"
        )
        assert state.attributes["device_class"] == (
            "energy_distance" if consumption else "energy"
        )
        assert state.attributes["state_class"] == (
            "measurement" if consumption else "total"  # never total_increasing
        )

    fake = Fake(FULL, PREVIOUS)
    _publish(entry, {VID: fake})
    await until(hass, lambda: _state(hass, "driving_energy").state == "11.5")
    common = {"view": "current", "assumed_uncharged": True, "start_unsettled": True}
    driving = common | {
        "lower_bound": 10.0,
        "upper_bound": 13.25,
        "energy_coverage": 0.875,
        "estimated_energy": 1.25,
        "unexplained_energy": 0.75,
    }
    charging = {  # the flags of the charges, not those of the trips
        "view": "current",
        "provisional": True,
        "lower_bound": 19.0,
        "upper_bound": 21.0,
        "wallbox_lower_bound": 22.0,
        "wallbox_upper_bound": 23.5,
        "charges_without_energy": 2,
    }
    consumption = common | {
        "lower_bound": 16.0,
        "upper_bound": 21.5,
        "energy_coverage": 0.875,
    }
    standby = {
        "view": "current",
        "assumed_uncharged": True,
        "lower_bound": 0.0,
        "upper_bound": 5.5,
        "time_coverage": 0.625,
    }
    for key, value, attributes in (
        ("standby_energy", "0.75", standby),
        ("standby_energy_month", "0.75", standby | {"previous": 0.5}),
        ("driving_energy", "11.5", driving),
        ("driving_energy_week", "11.5", driving | {"previous": 3.0}),
        ("charging_energy", "20.0", charging),
        ("charging_energy_day", "20.0", charging | {"previous": 4.0}),
        ("consumption", "18.5", consumption),
        ("consumption_year", "18.5", consumption | {"previous": 17.0}),
    ):
        state = _state(hass, key)
        assert (state.state, _own(state)) == (value, attributes), key

    # ANA-07 periods: a sum resets with its period, a consumption never.
    start = _state(hass, "known_distance_month").attributes["last_reset"]
    assert _state(hass, "driving_energy_month").attributes["last_reset"] == start
    for key in ("driving_energy", "consumption_month"):
        assert "last_reset" not in _state(hass, key).attributes
    # Today has evidence, yesterday none; every sum runs in the executor.
    assert {evidence for evidence, _ in fake.calls} == {True, False}
    assert threading.current_thread() not in {thread for _, thread in fake.calls}

    absent = {"view": "current", "lower_bound": None, "upper_bound": None}
    _publish(entry, {VID: Fake(PeriodEnergy())})
    await until(hass, lambda: _state(hass, "driving_energy").state == "unknown")
    assert _own(_state(hass, "driving_energy")) == absent | {
        "energy_coverage": None,
        "estimated_energy": None,
        "unexplained_energy": None,
    }
    assert _own(_state(hass, "charging_energy")) == absent | {
        "wallbox_lower_bound": None,
        "wallbox_upper_bound": None,
        "charges_without_energy": 0,
    }

    # ENE-30.8: a range and a reason without a value.
    hidden = PeriodEnergy(driving=Quantity(None, 0.5, 2.0), reason="below_resolution")
    _publish(entry, {VID: Fake(hidden)})
    await until(hass, lambda: "reason" in _state(hass, "driving_energy").attributes)
    state = _state(hass, "driving_energy")
    assert state.state == "unknown"
    assert state.attributes["reason"] == "below_resolution"
    assert state.attributes["upper_bound"] == 2.0
    assert "reason" not in _state(hass, "charging_energy").attributes

    zero = Quantity(0.0, 0.0, 0.0)
    _publish(entry, {VID: Fake(PeriodEnergy(driving=zero, charging=zero))})
    await until(hass, lambda: _state(hass, "driving_energy").state == "0.0")
    assert _state(hass, "charging_energy").state == "0.0"  # 0 is a value
    assert _state(hass, "consumption").state == "unknown"

    # The real computation reaches the sensors: evidence, but no trip today.
    _publish(entry, {VID: Fake(PeriodEnergy())})
    await until(hass, lambda: _state(hass, "driving_energy").state == "unknown")
    entry.runtime_data.evaluator.async_capacity_changed()
    await until(hass, lambda: _state(hass, "driving_energy_day").state == "0.0")


async def test_no_energy_instead_of_zero(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ANA-08.6, 08.7, 08.8, ENE-31.2: other run, failure, no capacity."""
    entry = await _setup(hass)
    runtime = entry.runtime_data
    good = {VID: Fake(FULL)}

    async def shown() -> None:
        _publish(entry, good)
        await until(hass, lambda: _state(hass, "driving_energy").state == "11.5")

    async def gone(case: str) -> None:
        await until(hass, lambda: _state(hass, "driving_energy").state == "unknown")
        assert {_state(hass, key).state for key in KEYS} == {"unknown"}, case
        assert _state(hass, "known_distance").state == "0", case  # as before

    run = runtime.evaluator.published_run
    cases: dict[str, dict[str, Any]] = {
        "the run before, still computing": {"vehicles": good, "run": run - 1},
        "a later run": {"vehicles": good, "run": run + 1},
        "failed computation": {"error": "ValueError"},
        "vehicle not computed": {},
        "failing sums": {"vehicles": {VID: Fake(FULL, broken=True)}},
    }
    for case, result in cases.items():
        await shown()
        _publish(entry, **result)
        await gone(case)

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert str(CAPACITY) not in json.dumps(diagnostics, default=str)
    own = [r for r in caplog.records if r.name.startswith("custom_components")]
    assert any(r.levelno == logging.WARNING and "ValueError" in r.message for r in own)
    assert str(CAPACITY) not in "".join(r.getMessage() for r in own)

    # The capacity is removed: the old result still names the vehicle.
    await shown()
    monkeypatch.setattr(
        runtime.evaluator, "async_capacity_changed", lambda: _notify(runtime)
    )  # no computation yet
    subentry = next(iter(entry.subentries.values()))
    data = {k: v for k, v in subentry.data.items() if k != CONF_CAPACITY}
    hass.config_entries.async_update_subentry(entry, subentry, data=data)
    await gone("no capacity")


async def test_rows_published_meanwhile_are_read_again(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ANA-08.6: the run of the rows is the one they were read in."""
    entry = await _setup(hass)
    runtime = entry.runtime_data
    reads: list[int] = []
    evidence = sensor.mileage_evidence
    page = sensor.read_published_page

    def publishing(db, *args):
        if len(reads) == 1:  # a publication between the rows and their run
            db.conn.execute(
                "UPDATE meta SET value = CAST(value AS INTEGER) + 1"
                " WHERE key = 'eval_published_run'"
            )
        return evidence(db, *args)

    def counting(db, *args):
        reads.append(1)
        return page(db, *args)

    monkeypatch.setattr(sensor, "mileage_evidence", publishing)
    monkeypatch.setattr(sensor, "read_published_page", counting)
    _publish(entry, {VID: Fake(FULL)}, run=runtime.evaluator.published_run + 1)
    await until(hass, lambda: _state(hass, "driving_energy").state == "11.5")
    assert len(reads) == 2


def _learned(known: bool = True, *changes: ConsumptionChange, **box: Any) -> Learned:
    model = ConsumptionModel(
        0,
        45,
        Coefficient(value=0.1765, uncertainty=0.0045, learned=known),
        Coefficient(0.125, 0.0625, True),
        Coefficient(value=0.0225, uncertainty=0.0175, learned=False),
    )
    return Learned(model, (model,), changes, known, ChargingEfficiency(**box))


async def test_learned_sensors(hass: HomeAssistant) -> None:
    """T-ANA-08: ANA-10.1 to 10.4: nothing before it is learned."""
    entry = await _setup(hass)

    def base() -> Any:
        return _state(hass, "base_consumption")

    def efficiency() -> Any:
        return _state(hass, "charging_efficiency")

    assert efficiency() is None  # no wallbox role
    counter = add_easee_charger(hass).entity_ids[("sensor", "lifetime_energy")]
    wallbox = {"wallbox_energy_total": er.async_get(hass).async_get(counter).id}
    hass.config_entries.async_update_entry(entry, options={CONF_WALLBOX: wallbox})
    await hass.async_block_till_done()
    await until(hass, lambda: entry.runtime_data.activated)
    await _hold(hass, entry)

    def units() -> None:
        found = [
            [s.attributes.get(k) for k in ("unit_of_measurement", "device_class")]
            for s in (base(), efficiency())
        ]
        assert found == [["kWh/100km", "energy_distance"], ["%", None]]
        for state in (base(), efficiency()):
            assert state.attributes["state_class"] == "measurement"
            assert "last_reset" not in state.attributes

    units()
    assert base().state == efficiency().state == "unknown"
    assert _own(base()) == _own(efficiency()) == {"view": "current"}

    # Start values and too few charges: attributes, but no state.
    fake = Fake(FULL, shown=_learned(False, charges=4))
    before = now_us()
    _publish(entry, {VID: fake})
    await until(hass, lambda: "intervals" in base().attributes)
    assert before <= fake.times[-1] <= now_us()
    units()
    assert base().state == efficiency().state == "unknown"
    model = {
        "view": "current",
        "uncertainty": 0.45,
        "intervals": 45,
        "start_energy": 0.125,
        "start_energy_uncertainty": 0.062,
        "start_energy_state": "learned",
        "cold_energy": 0.022,
        "cold_energy_uncertainty": 0.018,
        "cold_energy_state": "uncertain",
        "changes_examined": False,
    }
    assert _own(base()) == model
    assert _own(efficiency()) == {
        "view": "current",
        "lower_bound": None,
        "upper_bound": None,
        "charges": 4,
        "wallbox_energy_full": None,
    }

    # Learned, with two changes: the latest one is shown.
    changes = (
        ConsumptionChange(True, 1, 2, 0.5, 0.25),
        ConsumptionChange(False, 0, 86_400_000_000, -0.125, 0.0312),
    )
    box = {"charges": 5, "wallbox_full": 85.5, "capacity_doubtful": True}
    shown = _learned(True, *changes, efficiency=Quantity(0.905, 0.88, 0.93), **box)
    _publish(entry, {VID: Fake(FULL, shown=shown)})
    await until(hass, lambda: base().state == "17.65")
    units()
    learned = model | {"changes_examined": True}
    assert _own(base()) == learned | {
        "change": "less",
        "change_begin": datetime(1970, 1, 1, tzinfo=UTC),
        "change_detected": datetime(1970, 1, 2, tzinfo=UTC),
        "change_size": -12.5,
        "change_size_uncertainty": 3.1,
    }
    assert efficiency().state == "90.5"
    assert _own(efficiency()) == {
        "view": "current",
        "lower_bound": 88.0,
        "upper_bound": 93.0,
        "charges": 5,
        "wallbox_energy_full": 85.5,
        "capacity_doubtful": True,
    }
    unknown = _learned(True, ConsumptionChange(True, 1, 2))
    _publish(entry, {VID: Fake(FULL, shown=unknown)})
    await until(hass, lambda: base().attributes["change_size"] is None)
    assert "capacity_doubtful" not in _own(efficiency())

    # The energy of another run and a failure show nothing (ANA-08.6, 08.7).
    _publish(entry, {VID: fake}, run=entry.runtime_data.evaluator.published_run + 1)
    await until(hass, lambda: _own(base()) == {"view": "current"})
    assert base().state == efficiency().state == "unknown"


async def test_nothing_learned_without_rows(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ANA-08: ANA-10.1: without any evidence the old values go."""
    entry = await _setup(hass)
    _publish(entry, {VID: Fake(FULL, shown=_learned())})
    await until(hass, lambda: _state(hass, "base_consumption").state == "17.65")
    monkeypatch.setattr(sensor, "read_published_page", lambda *_: [])
    monkeypatch.setattr(sensor, "mileage_evidence", lambda *_: (False, []))
    _notify(entry.runtime_data)
    await until(hass, lambda: _state(hass, "base_consumption").state == "unknown")
    assert _own(_state(hass, "base_consumption")) == {"view": "current"}


async def test_a_new_month_without_a_new_evaluation(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ANA-08: ANA-10.2: the timer of the periods asks for the new model."""
    entry = await _setup(hass)
    fake = Fake(FULL, shown=_learned())
    timers: list[Any] = []
    monkeypatch.setattr(
        sensor,
        "async_track_point_in_utc_time",
        lambda _hass, action, at: timers.append((action, at)) or (lambda: None),
    )
    _publish(entry, {VID: fake})
    await until(hass, lambda: _state(hass, "base_consumption").state == "17.65")
    action, at = timers[-1]
    later = int(at.timestamp() * 1e6) + 1
    monkeypatch.setattr(sensor, "now_us", lambda: later)
    fake.shown = _learned(False)
    action(at)
    await until(hass, lambda: _state(hass, "base_consumption").state == "unknown")
    assert fake.times[-1] == later


async def test_wallbox_energy_of_the_hub(hass: HomeAssistant) -> None:
    """ANA-09.2: the hub sensor needs a wallbox role, but no capacity."""

    def hub_state() -> Any:
        return _state(hass, "unassigned_wallbox_energy", "hub-synthetic")

    entry = await _setup(hass, capacity=None)
    assert hub_state() is None  # no wallbox role
    charger = add_easee_charger(hass)
    counter = charger.entity_ids[("sensor", "lifetime_energy")]
    wallbox = {"wallbox_energy_total": er.async_get(hass).async_get(counter).id}
    hass.config_entries.async_update_entry(entry, options={CONF_WALLBOX: wallbox})
    await hass.async_block_till_done()
    await until(hass, lambda: entry.runtime_data.activated)
    await _hold(hass, entry)
    state = hub_state()
    assert state.state == "unknown"
    assert state.attributes["unit_of_measurement"] == "kWh"
    assert state.attributes["device_class"] == "energy"
    assert state.attributes["state_class"] == "total"

    energy = HubEnergy(unassigned=Quantity(7.5, 7.5, 9.0), outside=1.5)
    _publish(entry, hub=energy)
    await until(hass, lambda: hub_state().state == "7.5")
    assert _own(hub_state()) == {
        "view": "current",
        "lower_bound": 7.5,
        "upper_bound": 9.0,
        "energy_outside_sessions": 1.5,
    }
    assert _state(hass, "driving_energy").state == "unknown"  # no capacity
    _publish(entry, error="ValueError")
    await until(hass, lambda: hub_state().state == "unknown")


async def test_capacity_setting(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENE-31.1, 31.3: limits; a change reloads nothing and starts nothing."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass)
    result = await _vehicle_flow(hass, entry, car.device_id, "Synthetic A")
    with pytest.raises(InvalidData):
        await hass.config_entries.subentries.async_configure(
            result["flow_id"], {CONF_CAPACITY: 9.9, "standard": True}
        )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_CAPACITY: 10, "standard": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await until(hass, lambda: entry.runtime_data.activated)
    await _hold(hass, entry)
    subentry_id = next(iter(entry.subentries))

    def stored() -> float | None:
        return entry.subentries[subentry_id].data.get(CONF_CAPACITY)

    assert stored() == 10

    runtime = entry.runtime_data
    changes: list[None] = []
    scheduled: list[None] = []
    changed = runtime.evaluator.async_capacity_changed
    monkeypatch.setattr(
        runtime.evaluator,
        "async_capacity_changed",
        lambda: changes.append(None) or changed(),
    )
    monkeypatch.setattr(
        runtime.evaluator, "async_schedule", lambda: scheduled.append(None)
    )
    sessions = await rows(hass, entry, "SELECT count(*) FROM session")

    async def settings(capacity: float | None, label: str = "Synthetic A") -> None:
        result = await _settings(hass, entry, subentry_id)
        values = _ALL_OFF | {"standard": True, CONF_LABEL: label}
        if capacity is not None:
            values[CONF_CAPACITY] = capacity
        await hass.config_entries.subentries.async_configure(result["flow_id"], values)
        await hass.async_block_till_done()

    for capacity, accepted, notices in (
        (9.9, False, 0),
        (150, True, 1),
        (150.1, False, 1),
        (10, True, 2),
        (10, True, 2),  # unchanged: no notice
        (None, True, 3),  # the field can be emptied
    ):
        before = stored()
        if accepted:
            await settings(capacity)
        else:
            with pytest.raises(InvalidData):
                await settings(capacity)
        assert stored() == (capacity if accepted else before), capacity
        assert len(changes) == notices, capacity

    assert entry.runtime_data is runtime and not scheduled
    assert await rows(hass, entry, "SELECT count(*) FROM session") == sessions
    # The suggestion of the form is the stored value, not a default.
    await settings(77)
    form = await _settings(hass, entry, subentry_id)
    marker = next(k for k in form["data_schema"].schema if k == CONF_CAPACITY)
    assert marker.description == {"suggested_value": 77}
    hass.config_entries.subentries.async_abort(form["flow_id"])
    await settings(80, label="Renamed")  # together with a change of the label
    assert entry.runtime_data is not runtime
    await until(hass, lambda: entry.runtime_data.activated)


async def test_capacity_repair_issue(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """ENE-31.2, ANA-08.8: once per vehicle; gone when filled or ignored."""
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    entry = await setup_hub(
        hass, [vehicle(a.device_id), vehicle(b.device_id, "Synthetic B")]
    )

    def missing() -> dict[str, ir.IssueEntry]:
        return {
            key.removeprefix("capacity_missing_"): issue
            for (domain, key), issue in issue_registry.issues.items()
            if key.startswith("capacity_missing_")
        }

    await until(hass, lambda: set(missing()) == {VID, VID_B})
    assert missing()[VID].translation_placeholders == {"vehicle": "Synthetic A"}
    assert missing()[VID].severity is ir.IssueSeverity.WARNING
    assert hass.states.get(RECORDING).attributes["action_needed"] is False

    def set_capacity(value: float | None) -> None:
        subentry = next(
            s for s in entry.subentries.values() if s.data["vehicle_id"] == VID
        )
        data = {k: v for k, v in subentry.data.items() if k != CONF_CAPACITY}
        if value is not None:
            data[CONF_CAPACITY] = value
        hass.config_entries.async_update_subentry(entry, subentry, data=data)

    set_capacity(CAPACITY)
    await until(hass, lambda: set(missing()) == {VID_B})
    set_capacity(None)
    await until(hass, lambda: set(missing()) == {VID, VID_B})

    async def reload() -> None:
        assert await hass.config_entries.async_reload(entry.entry_id)
        await until(hass, lambda: entry.runtime_data.activated)

    ir.async_ignore_issue(hass, DOMAIN, f"capacity_missing_{VID}", True)
    await reload()  # also the path of a restart
    assert missing()[VID].dismissed_version is not None
    assert missing()[VID_B].dismissed_version is None

    subentry_b = next(
        k for k, s in entry.subentries.items() if s.data["vehicle_id"] == VID_B
    )
    hass.config_entries.async_remove_subentry(entry, subentry_b)
    await hass.async_block_till_done()
    await until(hass, lambda: set(missing()) == {VID})

    disable = hass.config_entries.async_set_disabled_by
    await disable(entry.entry_id, ConfigEntryDisabler.USER)
    assert not missing()
    await disable(entry.entry_id, None)
    await until(hass, lambda: set(missing()) == {VID})
    await hass.config_entries.async_remove(entry.entry_id)
    assert not missing()


def test_texts_of_the_energy() -> None:
    """ANA-09 names, ENE-33.6 (outside air), ANA-08.8 (no values in the issue)."""
    package = Path(sensor.__file__).parent
    for language, names, shade in (
        (
            "en",
            (
                "Driving energy",
                "Energy into battery this week",
                "Consumption this year",
                "Standby consumption today",
                "Wallbox energy without vehicle",
                "Base consumption",
                "Charging efficiency",
                "Usable battery capacity",
                "Battery capacity missing",
            ),
            "shade",
        ),
        (
            "de",
            (
                "Fahrenergie",
                "Energie in den Akku diese Woche",
                "Verbrauch dieses Jahr",
                "Standverbrauch heute",
                "Wallbox-Energie ohne Fahrzeug",
                "Grundverbrauch",
                "Ladewirkungsgrad",
                "Nutzbare Akkukapazität",
                "Akkukapazität fehlt",
            ),
            "Schatten",
        ),
    ):
        path = package / "translations" / f"{language}.json"
        texts = json.loads(path.read_text(encoding="utf-8"))
        sensors = texts["entity"]["sensor"]
        steps = texts["config_subentries"]["vehicle"]["step"]
        issue = texts["issues"]["capacity_missing"]
        assert (
            sensors["driving_energy"]["name"],
            sensors["charging_energy_week"]["name"],
            sensors["consumption_year"]["name"],
            sensors["standby_energy_day"]["name"],
            sensors["unassigned_wallbox_energy"]["name"],
            sensors["base_consumption"]["name"],
            sensors["charging_efficiency"]["name"],
            steps["settings"]["data"][CONF_CAPACITY],
            issue["title"],
        ) == names
        assert steps["consents"]["data"][CONF_CAPACITY] == names[7]
        context = texts["options"]["step"]["context"]
        assert shade in context["data_description"]["temperature"]
        assert not any(c.isdigit() for c in issue["description"])
