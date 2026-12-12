"""Evaluation runs and publication (ANA-05): T-ANA-01, T-ANA-02 (partly)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.skoda_analytics.evaluation import compute, invalidate, publish
from custom_components.skoda_analytics.evidence import (
    Evidence,
    RoleBinding,
    read_input_state,
)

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
