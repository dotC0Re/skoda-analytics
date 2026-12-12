"""Evidence reader of the evaluation (TRP-07, ANA-05, D-33)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.evidence import (
    Evidence,
    async_read_binding,
    coverage_gaps,
    read_bindings,
    read_input_state,
)

from .conftest import flushed, setup_hub, until, vehicle
from .synthetic import add_skoda_vehicle

MILEAGE = ("sensor", "mileage")


async def test_pages_values_and_gaps(hass: HomeAssistant) -> None:
    """Paged reads inside the input state; values, imports and coverage gaps."""
    car = add_skoda_vehicle(hass)
    mileage = car.entity_ids[MILEAGE]
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    for state in ("1000", "1003", "unavailable", "1007"):
        hass.states.async_set(mileage, state, {"unit_of_measurement": "km"})
        await flushed(hass, entry)
    assert await hass.config_entries.async_reload(entry.entry_id)  # new session
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.activated)
    hass.states.async_set(mileage, "1010", {"unit_of_measurement": "km"})
    await flushed(hass, entry)

    bindings = await runtime.async_query(read_bindings)
    binding = next(b for b in bindings if b.role == "sensor.mileage")
    assert binding.unit == "km" and binding.scope == "vehicle"

    def add_import(db, session_no: int) -> None:
        at = now_us()
        run = db.conn.execute(
            "INSERT INTO import_run (kind, session_no, started_at, status, tz)"
            " VALUES ('ha_history', ?, ?, 'done', 'UTC')",
            (session_no, at),
        ).lastrowid
        db.conn.executemany(
            "INSERT INTO imported_state (run_id, binding_id, kind, at, state,"
            " value_num, own_coverage) VALUES (?, ?, 'changed', ?, ?, ?, ?)",
            [
                (run, binding.binding_id, 1, "900", 900.0, 0),
                (run, binding.binding_id, 2, "1000", 1000.0, 1),  # covered: skipped
            ],
        )

    await runtime.async_transaction(add_import)
    state = await runtime.async_query(read_input_state)
    assert (state.generation, state.invalid_from, state.published_run) == (1, "all", 0)
    assert state.upper_import == 1
    hass.states.async_set(mileage, "1020", {"unit_of_measurement": "km"})
    await flushed(hass, entry)  # beyond the input state: not read

    evidence = await async_read_binding(runtime, binding.binding_id, state, 2)
    own = [e for e in evidence if e.source == "own"]
    imported = [e for e in evidence if e.source == "ha_history"]
    values = [e.value for e in own]
    assert values[-1] == 1010.0 and 1020.0 not in values
    assert None in values and 1007.0 in values  # unavailable: no value
    assert all(e.state is None for e in own)  # numeric role: never raw text
    assert [(e.value, e.key[:2], e.session_no) for e in imported] == [
        (900.0, "i:", None)
    ]
    assert len({e.session_no for e in own}) == 2

    gaps = coverage_gaps(evidence, 3_600_000_000)
    unavailable = next(e for e in own if e.value is None)
    assert any(lo < unavailable.at < hi for lo, hi in gaps)


def test_coverage_gaps() -> None:
    """Session changes, long intervals and missing values bound gaps."""

    def own(at: int, value: float | None, session: int = 1) -> Evidence:
        return Evidence(1, at, value, None, "own", f"s:{at}", session)

    evidence = [
        own(0, 1.0),
        own(10, 1.0),
        own(20, None),  # unavailable
        own(30, 2.0),
        own(40, 2.0, session=2),
        own(50, 2.0, session=2),
        own(100, 3.0, session=2),  # too long after 50
        own(105, 3.0, session=2),
        Evidence(1, 200, 4.0, None, "ha_history", "i:1", None),  # never continuous
    ]
    assert coverage_gaps(evidence, 10) == [(10, 40), (50, 100)]
