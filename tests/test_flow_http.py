"""Vehicle flow through the HTTP API the frontend uses (SRC-01, SRC-06)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.skoda_analytics.const import SUBENTRY_VEHICLE

from .conftest import setup_hub, until
from .synthetic import add_skoda_vehicle


async def test_vehicle_flow_over_http(hass: HomeAssistant, hass_client) -> None:
    """All consents through the frontend API create the vehicle."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass)
    assert await async_setup_component(hass, "config", {})
    client = await hass_client()
    base = "/api/config/config_entries/subentries/flow"

    resp = await client.post(base, json={"handler": [entry.entry_id, SUBENTRY_VEHICLE]})
    assert resp.status == 200, await resp.text()
    flow = await resp.json()
    resp = await client.post(
        f"{base}/{flow['flow_id']}",
        json={"device_id": car.device_id, "label": "Synthetic A"},
    )
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["step_id"] == "consents"
    resp = await client.post(
        f"{base}/{flow['flow_id']}",
        json={
            "standard": True,
            "optional_charging_switch": True,
            "activity": True,
            "location": True,
        },
    )
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["type"] == "create_entry"
    await until(hass, lambda: entry.runtime_data.vehicle_subentries())
    await until(hass, lambda: entry.runtime_data.activated)
