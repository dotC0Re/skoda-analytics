"""Evaluation runs and publication (ANA-05): T-ANA-01, T-ANA-02 (partly)."""

from __future__ import annotations

import dataclasses
import time

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.skoda_analytics import evaluation
from custom_components.skoda_analytics.const import DOMAIN
from custom_components.skoda_analytics.evaluation import (
    FAILURES_FOR_ISSUE,
    ISSUE_FAILED,
    Evaluator,
    compute,
    invalidate,
    publish,
)
from custom_components.skoda_analytics.evidence import (
    Evidence,
    RoleBinding,
    read_input_state,
)
from custom_components.skoda_analytics.validation import Trip

from .conftest import flushed, rows, setup_hub, until, vehicle
from .synthetic import add_skoda_vehicle

MIN = 60_000_000
MILEAGE = RoleBinding(1, "vehicle", "car", "sensor.mileage", "km", 0, None)
SOC = RoleBinding(2, "vehicle", "car", "sensor.battery_percentage", "%", 0, None)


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


async def test_runs_publish_and_discard(hass: HomeAssistant) -> None:
    """A run publishes after the start; a changed input state discards it."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime = entry.runtime_data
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
    await runtime.evaluator.async_rebuild()
    await until(hass, lambda: runtime.evaluator.published_run > published)
    meta = dict(await rows(hass, entry, "SELECT key, value FROM meta"))
    assert meta["generation"] == "2" and meta["eval_invalid_from"] == ""
    assert await rows(hass, entry, "SELECT count(*) FROM eval_run") == [(1,)]


async def test_domain_sensors(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ANA-06, ANA-07: totals, last trip and period sensors per vehicle."""
    car = add_skoda_vehicle(hass)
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
    assert float(state("known_distance").state) == 0.0  # evidence, no movement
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
