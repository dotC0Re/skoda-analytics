"""Vertical slice: setup, capture, writer, database, unload (ARC-02, ARC-03, WRT-06)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .conftest import rows, setup_hub, vehicle
from .synthetic import add_skoda_vehicle


async def test_records_and_unloads(hass: HomeAssistant) -> None:
    """Snapshot and changes are stored; unload closes the session clean."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    runtime = entry.runtime_data
    assert runtime.monitor.error_reason is None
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
