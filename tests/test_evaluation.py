"""Evaluation runs and publication (ANA-05): T-ANA-01, T-ANA-02, T-ANA-03."""

from __future__ import annotations

import dataclasses
import shutil
import threading
import time
from pathlib import Path

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import async_capture_events

from custom_components.skoda_analytics import (
    balance,
    charging,
    energy_evidence,
    evaluation,
    segments,
)
from custom_components.skoda_analytics.balance import Quantity
from custom_components.skoda_analytics.const import (
    CONF_CAPACITY,
    CONF_TEMPERATURE,
    CONF_WALLBOX,
    DOMAIN,
)
from custom_components.skoda_analytics.energy_model import ENERGY_VERSION
from custom_components.skoda_analytics.evaluation import (
    FAILURES_FOR_ISSUE,
    ISSUE_FAILED,
    Evaluator,
    compute,
    config_hash,
    invalidate,
    publish,
)
from custom_components.skoda_analytics.evidence import (
    Evidence,
    RoleBinding,
    read_input_state,
)
from custom_components.skoda_analytics.runtime import Runtime, db_path
from custom_components.skoda_analytics.validation import Trip

from .conftest import flushed, rows, setup_hub, until, vehicle
from .synthetic import (
    VIN_B,
    add_easee_charger,
    add_skoda_vehicle,
    add_temperature_sensor,
)
from .synthetic_year import DAY_US, YEAR_START_US, fill_year

MIN = 60_000_000
MILEAGE = RoleBinding(1, "vehicle", "car", "sensor.mileage", "km", 0, None)
SOC = RoleBinding(2, "vehicle", "car", "sensor.battery_percentage", "%", 0, None)
STATE = RoleBinding(3, "vehicle", "car", "sensor.charging_state", None, 0, None)


def _series(binding: int, points: list[tuple[int, float]]) -> list[Evidence]:
    return [
        Evidence(binding, minute * MIN, value, None, "own", f"s:{binding}{i:04}", 1)
        for i, (minute, value) in enumerate(points)
    ]


def _day() -> dict[int, list[Evidence]]:
    """Two trips separated by an hour of parking, polls every 5 minutes."""
    mileage = [(m, 1000.0) for m in range(0, 60, 5)]
    mileage += [(60, 1006.0), (65, 1012.0), (70, 1015.0)]
    mileage += [(m, 1015.0) for m in range(75, 140, 5)]
    mileage += [(140, 1020.0), (145, 1030.0)]
    mileage += [(m, 1030.0) for m in range(150, 220, 5)]
    soc = [(0, 80.0), (55, 79.0), (70, 76.0), (135, 76.0), (145, 73.0)]
    return {1: _series(1, mileage), 2: _series(2, soc)}


def test_compute_is_deterministic() -> None:
    """Every increase in one segment; SoC anchors; same input, same rows."""
    outcome = compute([MILEAGE, SOC], _day())
    segs = [s for s, _ in outcome.segments]
    assert sum(s.distance for s in segs) == 30.0
    trips = [(s, soc) for s, soc in outcome.segments if s.cls == "candidate_trip"]
    assert len(trips) == 2
    assert trips[0][1]["soc_start"] == 79 and trips[0][1]["soc_end"] == 76
    assert compute([MILEAGE, SOC], _day()) == outcome  # ANA-05 reproducibility
    assert not any(str(v) in str(outcome.counts) for v in (1000, 1015, 1030))


@pytest.mark.parametrize(
    ("soc", "states", "after"),
    [
        # A SoC at least `soc_lag` after the end (minute 70), before the limit.
        ([(80, 75), (145, 70)], [], 75),
        ([(79, 75), (80, 74), (145, 70)], [], 74),
        # Next departure: the next SoC comes with the second trip.
        ([(145, 70)], [], 76),
        # Charging start: after the arrival, or reported before the last
        # increase, which arrives up to `boundary_lag` late.
        ([(120, 90)], [(75, "charging"), (120, "connect_cable")], 76),
        ([(120, 90)], [(65, "charging"), (120, "connect_cable")], 77),
        # A hidden charge starts before the raised value.
        ([(120, 90)], [], 76),
    ],
)
def test_soc_after_ends_at_the_next_departure_or_charge(
    soc: list, states: list, after: int
) -> None:
    """T-TRP-04: TRP-10, never the SoC of a later trip or charge."""
    evidence = _day()
    evidence[2] = _series(2, [(0, 80), (55, 79), (65, 77), (70, 76), *soc])
    evidence[3] = [
        Evidence(3, m * MIN, None, state, "own", f"s:3{m:04}", 1)
        for m, state in [(0, "connect_cable"), *states]
    ]
    outcome = compute([MILEAGE, SOC, STATE], evidence)
    (first, values), (second, last) = outcome.segments
    assert values["soc_after"] == after
    assert not first.flags & evaluation.SOC_PROVISIONAL
    assert last["soc_after"] is None and second.flags & evaluation.SOC_PROVISIONAL


def test_config_hash_covers_parameters_and_mappings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ANA-02: a changed parameter or mapping version is a new hash."""
    base = config_hash([MILEAGE, SOC])
    assert config_hash([SOC, MILEAGE]) == base
    original = segments.Params
    monkeypatch.setattr(
        segments, "Params", lambda: dataclasses.replace(original(), max_speed=200.0)
    )
    assert config_hash([MILEAGE, SOC]) != base
    monkeypatch.undo()
    monkeypatch.setattr(charging, "WALLBOX_STATUS_MAPPING_VERSION", 2)
    assert config_hash([MILEAGE, SOC]) != base
    monkeypatch.undo()
    assert config_hash([MILEAGE, SOC]) == base
    evidence = energy_evidence.EvidenceParams  # PAR-59, 65, 82 and 84
    for name, value in dataclasses.asdict(evidence()).items():
        changed = evidence(**{name: value + 1})
        monkeypatch.setattr(energy_evidence, "EvidenceParams", lambda p=changed: p)
        assert config_hash([MILEAGE, SOC]) != base, name
        monkeypatch.undo()


async def test_context_alone_triggers_no_run(hass: HomeAssistant) -> None:
    """T-ANA-07: ANA-08.1, no run for a temperature, the counter, the climate
    control or the charge limit; the next run for another reason reads them."""
    car = add_skoda_vehicle(hass)
    box = add_easee_charger(hass).entity_ids[("sensor", "lifetime_energy")]
    outside = add_temperature_sensor(hass)
    registry = er.async_get(hass)
    entry = await setup_hub(
        hass,
        [vehicle(car.device_id)],
        options={
            CONF_WALLBOX: {"wallbox_energy_total": registry.async_get(box).id},
            CONF_TEMPERATURE: [registry.async_get(outside).id],
        },
    )
    evaluator = entry.runtime_data.evaluator
    await flushed(hass, entry)
    await until(hass, lambda: evaluator.view == "current")
    evaluator._pending_since, timer = None, evaluator._debounce
    context = {
        outside: "3.5",
        box: "1240.0",
        car.entity_ids[("climate", "air_conditioning")]: "heat_cool",
        car.entity_ids[("number", "charge_limit")]: "90",
    }
    bound = {b.entity_id for b in entry.runtime_data.bindings.values()}
    assert context.keys() <= bound
    for entity_id, value in context.items():
        old = hass.states.get(entity_id)
        assert old.state != value
        hass.states.async_set(entity_id, value, old.attributes)
    await hass.async_block_till_done()
    assert evaluator._pending_since is None and evaluator._debounce is timer
    soc = car.entity_ids[("sensor", "battery_percentage")]
    hass.states.async_set(soc, "51", hass.states.get(soc).attributes)
    await hass.async_block_till_done()
    assert evaluator._pending_since is not None and evaluator._debounce is not timer


async def test_runs_publish_and_discard(hass: HomeAssistant) -> None:
    """A run publishes after the start; a changed input state discards it."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime = entry.runtime_data
    # The first run may read before the start snapshot is stored: one follows.
    assert runtime.evaluator._debounce is not None
    hass.states.async_set(
        car.entity_ids[("sensor", "mileage")], "1000", {"unit_of_measurement": "km"}
    )
    await flushed(hass, entry)
    await until(hass, lambda: runtime.evaluator.view == "current")
    meta = dict(await rows(hass, entry, "SELECT key, value FROM meta"))
    assert meta["eval_invalid_from"] == "" and meta["eval_published_run"] != "0"

    state = await runtime.async_query(read_input_state)
    await runtime.async_transaction(lambda db, _s: invalidate(db))
    outcome = compute([], {})
    assert (
        await runtime.async_transaction(
            lambda db, _s: publish(db, state, "incremental", "x", 0, outcome)
        )
        is None
    )  # the invalidation changed the input state meanwhile

    published = runtime.evaluator.published_run
    # The hub option "Rebuild evaluation" (D-35).
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "rebuild_evaluation"}
    )
    assert flow["step_id"] == "rebuild_evaluation"
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {})
    assert flow["reason"] == "evaluation_rebuilding"
    await until(hass, lambda: runtime.evaluator.published_run > published)
    meta = dict(await rows(hass, entry, "SELECT key, value FROM meta"))
    assert meta["generation"] == "2" and meta["eval_invalid_from"] == ""
    assert await rows(hass, entry, "SELECT count(*) FROM eval_run") == [(1,)]


async def test_domain_sensors(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ANA-06, ANA-07: totals, last trip and period sensors per vehicle."""
    car = add_skoda_vehicle(hass)
    changes = async_capture_events(hass, EVENT_STATE_CHANGED)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime = entry.runtime_data
    vehicle_id = next(iter(runtime.vehicle_subentries())).data["vehicle_id"]
    registry = er.async_get(hass)

    def state(key: str):
        entity_id = registry.async_get_entity_id(
            "sensor", "skoda_analytics", f"{vehicle_id}_{key}"
        )
        return hass.states.get(entity_id)

    await until(hass, lambda: runtime.evaluator.view == "current")
    await until(hass, lambda: state("known_distance").state == "0")
    # Evidence, but no movement. The statistics keep the unit of the first
    # number, so no number comes without its unit or before the first run.
    numbers = [
        new.attributes.get("unit_of_measurement")
        for new in (e.data["new_state"] for e in changes)
        if new is not None
        and new.attributes.get("device_class") == "distance"
        and "synthetic_a_" in new.entity_id
        and "view" in new.attributes
        and new.state not in ("unknown", "unavailable")
    ]
    assert numbers and set(numbers) == {"km"}
    mileage = car.entity_ids[("sensor", "mileage")]
    start = float(hass.states.get(mileage).state)
    for value in (start + 1, start + 2):  # within max_speed plus one unit
        hass.states.async_set(mileage, str(value), {"unit_of_measurement": "km"})
        await flushed(hass, entry)
    runtime.evaluator.async_schedule()  # instead of waiting for the debounce
    await until(hass, lambda: state("known_distance").state == "2.0")

    known = state("known_distance")
    assert known.attributes["unit_of_measurement"] == "km"
    assert known.attributes["view"] == "current"
    month = state("known_distance_month")
    assert month.state != "unknown" and month.attributes["last_reset"]
    assert {
        "period_start",
        "period_end",
        "time_zone",
        "previous",
        "uncertain_distance",
        "uncertain_sections",
        "imported_distance",
        "view",
    } <= set(month.attributes)  # ANA-07
    assert state("detected_sections_year") is not None
    assert state("last_trip") is not None

    # M5: after a restart the sensors show the published rows before any run.
    monkeypatch.setattr(Evaluator, "async_schedule", lambda self: None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await until(hass, lambda: state("known_distance").state == "2.0")
    assert entry.runtime_data.evaluator.published_run == 0


async def test_energy_with_every_publication(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """T-ANA-05: ANA-08.5 to 08.7, ENE-31.3, 31.4: one result per published run."""
    car = add_skoda_vehicle(hass)
    capacity: list[float | None] = [None]
    monkeypatch.setattr(Runtime, "capacity", lambda self, _v: capacity[0])
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime, evaluator = entry.runtime_data, entry.runtime_data.evaluator
    notices: list[tuple] = []
    evaluator.listeners.append(
        lambda: notices.append(
            (evaluator.published_run, runtime.energy and runtime.energy.run_id)
        )
    )
    await until(hass, lambda: evaluator.published_run)
    assert runtime.energy.run_id == evaluator.published_run
    versions = runtime.energy.algorithm_version, runtime.energy.energy_version
    assert versions == (evaluation.ALGORITHM_VERSION, ENERGY_VERSION)
    assert (runtime.energy.vehicles, runtime.energy.hub) == ({}, None)

    # The first run may have read before the writer stored the bindings.
    await flushed(hass, entry)
    await until(hass, lambda: evaluator._task.done() and not evaluator._again)
    first = evaluator.published_run
    evaluator.async_schedule()
    await until(
        hass, lambda: evaluator.published_run > first and evaluator._task.done()
    )

    # A new capacity: a new result of the same run, and a notice.
    before, run = runtime.energy, evaluator.published_run
    runs = await rows(hass, entry, "SELECT count(*), max(run_id) FROM eval_run")
    assert runs[0][1] == run and not before.vehicles
    capacity[0] = 77.0
    count = len(notices)
    evaluator.async_capacity_changed()
    evaluator.async_capacity_changed()  # meanwhile: computed again at the end
    await until(hass, lambda: evaluator._task.done() and len(notices) > count + 1)
    assert [v.capacity for v in runtime.energy.vehicles.values()] == [77.0]
    assert runtime.energy.revision == before.revision + 2
    assert (runtime.energy.run_id, evaluator.published_run) == (run, run)
    assert await rows(hass, entry, "SELECT count(*), max(run_id) FROM eval_run") == runs

    # A failure keeps the publication; the reason is a code without values.
    def fail(*_args) -> None:
        raise ValueError("77.0 kWh")

    monkeypatch.setattr(balance, "compute", fail)
    evaluator.async_schedule()
    await until(hass, lambda: evaluator.published_run > run and evaluator._task.done())
    assert (runtime.energy.run_id, runtime.energy.error) == (
        evaluator.published_run,
        "ValueError",
    )
    assert not runtime.energy.vehicles and evaluator.view == "current"
    assert "Energy computation failed: ValueError" in caplog.text
    assert not [r for r in caplog.records if "77.0" in r.getMessage()]
    # No notice ever named a run without its energy.
    assert notices and all(a in (0, b) for a, b in notices)


async def test_energy_without_a_publication(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ANA-05: ENE-31.3, 31.4, ANA-08.5, D-54: energy although the runs fail.

    It needs published rows of the present algorithm version: older ones have
    no evidence for the energy, and would give 0 instead of nothing.
    """
    car = add_skoda_vehicle(hass)
    capacity = 77.0
    monkeypatch.setattr(Runtime, "capacity", lambda self, _v: capacity)
    monkeypatch.setattr(Evaluator, "_on_retry", lambda self, _now: None)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    await until(hass, lambda: entry.runtime_data.evaluator.view == "current")
    await flushed(hass, entry)

    def broken(*_args) -> None:
        raise ValueError

    def shown() -> tuple[str | None, list[float]]:
        energy = entry.runtime_data.energy
        return energy.error, [v.capacity for v in energy.vehicles.values()]

    async def failed(times: int) -> None:
        evaluator = entry.runtime_data.evaluator
        await until(
            hass, lambda: evaluator._failures == times and evaluator._task.done()
        )
        await flushed(hass, entry)
        await until(hass, lambda: evaluator._task.done())

    monkeypatch.setattr(evaluation, "compute", broken)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await failed(1)
    assert shown() == (None, [77.0])
    # A capacity that changes during a failing run.
    entry.runtime_data.evaluator.async_schedule()
    capacity = 60.0
    entry.runtime_data.evaluator.async_capacity_changed()
    await failed(2)
    assert shown() == (None, [60.0])

    monkeypatch.setattr(evaluation, "ALGORITHM_VERSION", 99)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await failed(1)
    entry.runtime_data.evaluator.async_capacity_changed()
    await until(hass, lambda: entry.runtime_data.evaluator._task.done())
    assert entry.runtime_data.energy is None
    monkeypatch.setattr(evaluation, "compute", compute)
    entry.runtime_data.evaluator.async_schedule()
    await until(hass, lambda: entry.runtime_data.energy is not None)
    assert shown() == (None, [60.0])


async def test_energy_of_a_simulated_recording(hass: HomeAssistant) -> None:
    """T-ANA-05: ANA-08.1, 08.5: from the recording to the energy, all modules.

    The vehicles use 1 point for 4 km and lose nothing while they stand; A
    charges at the wallbox, B elsewhere.
    """
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    charger = add_easee_charger(hass)
    wallbox = {
        role: er.async_get(hass).async_get(charger.entity_ids[(domain, key)]).id
        for role, domain, key in (
            ("wallbox_session_energy", "sensor", "session_energy"),
            ("wallbox_power", "sensor", "power"),
            ("wallbox_status", "sensor", "status"),
            ("wallbox_online", "binary_sensor", "online"),
        )
    }
    vehicles = [vehicle(a.device_id), vehicle(b.device_id, "Synthetic B")]
    for v in vehicles:
        v["data"][CONF_CAPACITY] = 77.0
    entry = await setup_hub(hass, vehicles, options={CONF_WALLBOX: wallbox})
    await flushed(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    driven = await hass.async_add_executor_job(fill_year, db_path(hass), 16)
    assert await hass.config_entries.async_setup(entry.entry_id)
    evaluator = entry.runtime_data.evaluator
    await until(hass, lambda: evaluator.published_run, 60)
    energy = entry.runtime_data.energy
    assert (energy.error, energy.run_id) == (None, evaluator.published_run)
    for vehicle_id, km in driven.items():
        v = energy.vehicles[vehicle_id]
        # Without the jump to the mileage that the test states of today have.
        days = v.period(YEAR_START_US, YEAR_START_US + 16 * DAY_US, True)
        assert (v.conflicts, days.coverage, days.charges_without_energy) == (0, 1, 0)
        assert days.driving.lo <= km / 4 * 0.77 <= days.driving.hi
        # What stays open: 4 points between two charges and standing at 20 W.
        width = days.driving.hi - days.driving.lo
        assert width <= 4 * 0.77 * (len(v.charges) + 1) + 16 * 24 * 0.02
        assert days.driving.value == pytest.approx(km / 4 * 0.77, abs=2 * 0.77)
        # The battery began at 80 % and is charged to 80 % again.
        used = days.driving.value - days.charging.value
        assert -0.77 <= used <= 25 * 0.77
        assert (days.wallbox is None) is (vehicle_id == "vehicle-synthetic-b")
        for t in v.trips.values():
            assert t.value is None or t.lo <= t.value <= t.hi
    # B charges elsewhere during the first session, so that one is ambiguous,
    # and the recording began in it: its energy is unknown, not 0.
    assert energy.hub.unassigned == Quantity(None, None, None)


async def test_failing_runs_raise_an_issue(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-30: `evaluation_failed` after repeated failures, gone on success."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    evaluator = entry.runtime_data.evaluator
    await until(hass, lambda: evaluator.view == "current")
    registry = ir.async_get(hass)

    def broken(*_args):
        raise ValueError

    monkeypatch.setattr(evaluation, "compute", broken)
    for n in range(1, FAILURES_FOR_ISSUE + 1):
        assert (DOMAIN, ISSUE_FAILED) not in registry.issues
        evaluator.async_schedule()
        await until(hass, lambda n=n: evaluator._failures == n)
    issue = registry.issues[(DOMAIN, ISSUE_FAILED)]
    assert issue.translation_placeholders == {"reason": "ValueError"}
    monkeypatch.undo()
    evaluator.async_schedule()
    await until(hass, lambda: (DOMAIN, ISSUE_FAILED) not in registry.issues)
    assert evaluator.view == "current"


def test_compute_with_myskoda_trips() -> None:
    """TRP-13, F-22: an app trip before own recording becomes a segment."""
    trip = Trip(7, -600 * MIN, -560 * MIN, 950, 990, 40, soc_start=90, soc_end=82)
    outcome = compute([MILEAGE, SOC], _day(), {"car": [trip]})
    imported = [s for s, _ in outcome.segments if s.source == "myskoda"]
    assert [(s.odo_start, s.odo_end) for s in imported] == [(950.0, 990.0)]
    assert any(k.startswith("vehicle_1.validation.") for k in outcome.counts)


async def test_revised_and_outdated(hass: HomeAssistant) -> None:
    """ANA-01: changed consolidated rows are revised; ANA-05: outdated view."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime = entry.runtime_data
    evaluator = runtime.evaluator
    await until(hass, lambda: evaluator.view == "current")
    evaluator.async_pause()  # no background run replaces the rows below

    outcome = compute([MILEAGE, SOC], _day())
    outcome.segments = [
        (
            dataclasses.replace(
                s, vehicle_id="vehicle-synthetic-a", state="consolidated"
            ),
            soc,
        )
        for s, soc in outcome.segments
    ]

    async def publish_now() -> list:
        state = await runtime.async_query(read_input_state)
        assert await runtime.async_transaction(
            lambda db, _s: publish(db, state, "incremental", "x", 0, outcome)
        )
        return await rows(hass, entry, "SELECT state FROM segment ORDER BY odo_start")

    assert set(await publish_now()) == {("consolidated",)}
    first, soc = outcome.segments[0]
    outcome.segments[0] = (dataclasses.replace(first, odo_end=first.odo_end + 1), soc)
    states = await publish_now()
    assert states[0] == ("revised",) and set(states[1:]) == {("consolidated",)}
    assert (await publish_now())[0] == ("revised",)  # stays revised

    evaluator._pending_since = time.monotonic() - 2 * runtime.params.eval_interval - 1
    evaluator._on_tick(None)
    assert evaluator.view == "outdated"


async def test_binding_change_triggers_a_run(hass: HomeAssistant) -> None:
    """ANA-05: the evaluator follows renamed entities; a new binding runs."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    evaluator = entry.runtime_data.evaluator
    await until(hass, lambda: evaluator.view == "current")
    registry = er.async_get(hass)
    mileage = car.entity_ids[("sensor", "mileage")]

    evaluator._debounce()  # the second run after the start
    evaluator._debounce = None
    registry.async_update_entity(mileage, new_entity_id="sensor.renamed_mileage")
    await hass.async_block_till_done()
    assert evaluator._debounce is None  # the same binding: no run
    hass.states.async_set("sensor.renamed_mileage", "20000")
    await hass.async_block_till_done()
    assert evaluator._debounce is not None  # the renamed entity is followed

    evaluator._debounce()
    evaluator._debounce = None
    registry.async_update_entity("sensor.renamed_mileage", unit_of_measurement="mi")
    await hass.async_block_till_done()
    assert evaluator._debounce is not None  # a new binding: a run follows


async def test_restart_in_a_rebuild_and_restored_copy(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """T-ANA-01: restart in the middle of a rebuild; T-ANA-03: older copy."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    registry = er.async_get(hass)
    mileage = car.entity_ids[("sensor", "mileage")]
    start = float(hass.states.get(mileage).state)

    def known():
        state = hass.states.get(
            registry.async_get_entity_id(
                "sensor", "skoda_analytics", f"{_vehicle_id(entry)}_known_distance"
            )
        )
        return None if state is None else state.state

    async def drive(km: float) -> None:
        # Earlier, the value would be part of the start snapshot (ANA-05).
        await until(hass, lambda: entry.runtime_data.activated)
        hass.states.async_set(mileage, str(start + km), {"unit_of_measurement": "km"})
        await flushed(hass, entry)
        entry.runtime_data.evaluator.async_schedule()
        await until(hass, lambda: known() == f"{km:.1f}")

    await drive(2)
    release, entered = threading.Event(), threading.Event()
    real = evaluation.compute

    def blocked(*args):
        entered.set()
        release.wait(10)
        return real(*args)

    monkeypatch.setattr(evaluation, "compute", blocked)
    await entry.runtime_data.evaluator.async_rebuild()
    await until(hass, entered.is_set)
    monkeypatch.setattr(evaluation, "compute", real)
    try:
        assert await hass.config_entries.async_reload(entry.entry_id)
    finally:
        release.set()
    await until(hass, lambda: entry.runtime_data.evaluator.view == "current")
    meta = dict(await rows(hass, entry, "SELECT key, value FROM meta"))
    assert (meta["generation"], meta["eval_invalid_from"]) == ("2", "")
    assert known() == "2.0"

    entity_id = registry.async_get_entity_id(
        "sensor", "skoda_analytics", f"{_vehicle_id(entry)}_known_distance"
    )
    assert await hass.config_entries.async_unload(entry.entry_id)
    copy = tmp_path / "copy.db"
    shutil.copy2(db_path(hass), copy)  # offline, as from a backup (DBS-09)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await drive(5)
    assert await hass.config_entries.async_unload(entry.entry_id)
    shutil.copy2(copy, db_path(hass))
    monkeypatch.setattr(Evaluator, "async_schedule", lambda self: None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(hass, lambda: known() == "2.0")  # the published rows of the copy
    assert (
        registry.async_get_entity_id(
            "sensor", "skoda_analytics", f"{_vehicle_id(entry)}_known_distance"
        )
        == entity_id
    )  # stable unique IDs


def _vehicle_id(entry) -> str:
    return next(iter(entry.runtime_data.vehicle_subentries())).data["vehicle_id"]


async def test_no_state_without_odometer_evidence(hass: HomeAssistant) -> None:
    """T-ANA-03, ANA-06: no state instead of 0 without odometer evidence."""
    car = add_skoda_vehicle(hass, omit=frozenset({("sensor", "mileage")}))
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    await until(hass, lambda: entry.runtime_data.evaluator.view == "current")
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", "skoda_analytics", f"{_vehicle_id(entry)}_known_distance"
    )
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unknown"
