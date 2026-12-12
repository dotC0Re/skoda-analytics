"""Flows through the HTTP API the frontend uses (SRC-01, SRC-06): T-HIS-06."""

from __future__ import annotations

from datetime import datetime

from aiohttp import FormData
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.skoda_analytics.const import SUBENTRY_VEHICLE

from .conftest import rows, setup_hub, until, vehicle
from .synthetic import add_skoda_vehicle
from .synthetic_trips import to_csv, trip_rows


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


async def test_trip_upload_over_http(hass: HomeAssistant, hass_client) -> None:
    """T-HIS-06: menu, upload, preview with counts only, confirmation."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    subentry_id = next(iter(entry.subentries))
    for component in ("config", "file_upload"):
        assert await async_setup_component(hass, component, {})
    client = await hass_client()
    base = "/api/config/config_entries/subentries/flow"

    async def step(url: str, payload: dict) -> dict:
        resp = await client.post(url, json=payload)
        assert resp.status == 200, await resp.text()
        return await resp.json()

    flow = await step(
        base,
        {
            "handler": [entry.entry_id, SUBENTRY_VEHICLE],
            "source": "reconfigure",
            "subentry_id": subentry_id,
        },
    )
    assert flow["type"] == "menu"
    flow = await step(f"{base}/{flow['flow_id']}", {"next_step_id": "import_trips"})
    assert flow["step_id"] == "import_trips"

    form = FormData()
    form.add_field(
        "file",
        to_csv(trip_rows(datetime(2026, 6, 1, 8), 5)),
        filename="tripStatistics_SYNTHETIC.csv",
        content_type="text/csv",
    )
    resp = await client.post("/api/file_upload", data=form)
    assert resp.status == 200, await resp.text()
    file_id = (await resp.json())["file_id"]

    flow = await step(f"{base}/{flow['flow_id']}", {"file": file_id})
    assert flow["step_id"] == "import_preview"
    placeholders = flow["description_placeholders"]
    assert placeholders["new"] == "5" and placeholders["coordinates"] == "–"
    assert "SYNTHETIC" not in str(flow) and "Example" not in str(flow)
    flow = await step(f"{base}/{flow['flow_id']}", {})
    assert flow["type"] == "abort" and flow["reason"] == "trips_imported"
    assert len(await rows(hass, entry, "SELECT 1 FROM imported_trip")) == 5
