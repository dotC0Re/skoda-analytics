"""Import of the Home Assistant history (HIS-01, HIS-02, HIS-05): T-HIS-01, T-HIS-02.

The recorder runs in-process (`recorder_mock`); states are set in real time,
so the import period is the few seconds of the test.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.skoda_analytics import history
from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.history import async_import, plan

from .conftest import evaluated, flushed, rows, setup_hub, until, vehicle
from .synthetic import add_skoda_vehicle

MILEAGE = ("sensor", "mileage")
RUNS = "SELECT status FROM import_run ORDER BY run_id"
TRACKER = ("device_tracker", "parking_position")


async def _run(hass: HomeAssistant, entry, start_us: int) -> tuple[str, Any]:
    runtime = entry.runtime_data
    await async_wait_recording_done(hass)
    p = plan(hass, runtime.bindings, start_us, now_us())
    return await async_import(hass, runtime, p)


async def _imported(hass: HomeAssistant, entry, entity_id: str) -> list:
    binding_ids = [
        i for i, b in entry.runtime_data.bindings.items() if b.entity_id == entity_id
    ]
    return await rows(
        hass,
        entry,
        "SELECT kind, at, state, matches_seq, own_coverage FROM imported_state"
        f" WHERE binding_id IN ({','.join('?' * len(binding_ids))}) ORDER BY at",
        *binding_ids,
    )


async def test_identities_and_repetition(
    recorder_mock: Any, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-HIS-01: links to own observations, no duplicates, HA times only."""
    start = now_us()
    car = add_skoda_vehicle(hass)
    mileage = car.entity_ids[MILEAGE]
    hass.states.async_set(mileage, "1000", {"unit_of_measurement": "km"})
    await async_wait_recording_done(hass)  # history before own recording
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    hass.states.async_set(mileage, "1010", {"unit_of_measurement": "km"})
    await flushed(hass, entry)
    observations = await rows(hass, entry, "SELECT count(*) FROM observation")

    status, counts = await _run(hass, entry, start)
    assert status == "done" and counts["conflict"] == 0
    imported = await _imported(hass, entry, mileage)
    by_state = {r[2]: r for r in imported}
    # 1000: the startup snapshot has the same HA time, before own recording
    assert by_state["1000"][3] is not None and by_state["1000"][4] == 0
    assert by_state["1010"][3] is not None and by_state["1010"][4] == 1
    assert {r[0] for r in imported} == {"changed"}
    assert await rows(hass, entry, "SELECT count(*) FROM observation") == observations

    monkeypatch.setattr(history, "now_us", lambda: 0)  # wall clock stepped back
    status, counts = await _run(hass, entry, start)
    assert counts["imported"] == 0 and counts["duplicate"] >= len(imported)
    assert await _imported(hass, entry, mileage) == imported


async def test_boundaries_coordinates_and_limits(
    recorder_mock: Any, hass: HomeAssistant, set_params
) -> None:
    """T-HIS-02: boundary anchor, no coordinates, smaller windows, partial."""
    set_params(import_window=3600.0, import_window_min=0.000_001)
    car = add_skoda_vehicle(hass)
    tracker, mileage = car.entity_ids[TRACKER], car.entity_ids[MILEAGE]
    hass.states.async_set(
        tracker, "home", {"latitude": 1.5, "longitude": 2.5, "gps_accuracy": 10}
    )
    hass.states.async_set(mileage, "500", {"unit_of_measurement": "km"})
    await async_wait_recording_done(hass)
    start = now_us()
    for km in range(501, 1612):  # more than 1,000 changes in one window
        hass.states.async_set(mileage, str(km), {"unit_of_measurement": "km"})
    consents = ["standard", "activity", "location"]
    entry = await setup_hub(hass, [vehicle(car.device_id, consents=consents)])

    status, _ = await _run(hass, entry, start)
    assert status == "done"
    imported = await _imported(hass, entry, mileage)
    boundary = [r for r in imported if r[0] == "boundary"]
    assert len(boundary) == 1 and boundary[0][1:3] == (start, "500")
    assert len([r for r in imported if r[0] == "changed"]) == 1111
    assert [r[2] for r in await _imported(hass, entry, tracker)] == ["home"]

    set_params(import_window=3600.0, import_window_min=3600.0)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await until(hass, lambda: entry.runtime_data.activated)
    await flushed(hass, entry)
    status, counts = await _run(hass, entry, start + 1)  # new period: new run
    assert counts["roles"] > 0 and status == "partial"
    runs = await rows(hass, entry, "SELECT status FROM import_run ORDER BY run_id")
    assert runs == [("done",), ("partial",)]


@pytest.mark.parametrize("end", ["cancelled", "killed"])
async def test_interrupted_import(
    recorder_mock: Any, hass: HomeAssistant, monkeypatch, end: str
) -> None:
    """HIS-05, ANA-05: a closed dialog or a restart leaves a failed run, whose
    rows count; the same period continues in a new run."""
    start = now_us()
    car = add_skoda_vehicle(hass)
    mileage = car.entity_ids[MILEAGE]
    hass.states.async_set(mileage, "1000", {"unit_of_measurement": "km"})
    await async_wait_recording_done(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime = entry.runtime_data
    await async_wait_recording_done(hass)
    p = plan(hass, runtime.bindings, start, now_us())
    real, seen = history._get_history, []
    gate, waits = asyncio.Event(), asyncio.Event()

    async def stuck(hass, entity_id, *args):
        if mileage in seen:  # its window is committed
            waits.set()
            await gate.wait()
        seen.append(entity_id)
        return await real(hass, entity_id, *args)

    monkeypatch.setattr(history, "_get_history", stuck)
    finish = history._finish_run
    if end == "killed":  # nothing is written any more
        monkeypatch.setattr(history, "_finish_run", lambda *args: None)
    task = asyncio.create_task(  # not tracked: `until` would wait for it
        runtime.evaluator.async_imported(async_import(hass, runtime, p))
    )
    async with asyncio.timeout(10):
        await waits.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.setattr(history, "_get_history", real)
    monkeypatch.setattr(history, "_finish_run", finish)
    if end == "killed":
        assert await rows(hass, entry, RUNS) == [("running",)]
        assert await hass.config_entries.async_reload(entry.entry_id)
        await until(hass, lambda: entry.runtime_data.activated)
        runtime = entry.runtime_data
    await evaluated(hass, entry)
    assert await rows(hass, entry, RUNS) == [("failed",)]
    (read,) = await rows(hass, entry, "SELECT max(upper_import) FROM eval_run")
    assert read == (1,)

    status, counts = await async_import(hass, runtime, p)
    assert status == "done" and counts["duplicate"] == 0
    assert await rows(hass, entry, RUNS) == [("failed",), ("done",)]
    # a complete run is not continued: everything is looked at again
    status, counts = await async_import(hass, runtime, p)
    assert status == "done" and counts["duplicate"] > 0


async def test_epoch_and_unit(recorder_mock: Any, hass: HomeAssistant) -> None:
    """T-HIS-02, D-30: no history of an earlier entity; unit mismatch skipped."""
    car = add_skoda_vehicle(hass)
    mileage = car.entity_ids[MILEAGE]
    hass.states.async_set(mileage, "100", {"unit_of_measurement": "km"})
    await async_wait_recording_done(hass)
    start = now_us()
    registry = er.async_get(hass)
    old = registry.async_get(mileage)
    registry.async_remove(mileage)
    hass.states.async_remove(mileage)
    registry.deleted_entities.pop(("sensor", "skoda", old.unique_id))  # forgotten
    new = registry.async_get_or_create(  # another entity under the same ID
        "sensor",
        "skoda",
        old.unique_id,
        suggested_object_id=mileage.split(".")[1],
        device_id=old.device_id,
        config_entry=hass.config_entries.async_get_entry(old.config_entry_id),
        original_device_class=old.original_device_class,
        unit_of_measurement=old.unit_of_measurement,
        capabilities=old.capabilities,
    )
    assert new.entity_id == mileage and new.id != old.id
    hass.states.async_set(mileage, "200", {"unit_of_measurement": "km"})
    entry = await setup_hub(hass, [vehicle(car.device_id)])

    await _run(hass, entry, start - 60_000_000)
    assert [r[2] for r in await _imported(hass, entry, mileage)] == ["200"]

    bindings = {
        i: dataclasses.replace(b, unit="mi") if b.entity_id == mileage else b
        for i, b in entry.runtime_data.bindings.items()
    }
    p = plan(hass, bindings, start, now_us())
    assert p.skipped == {"unit_mismatch": 1}
