"""Config flows: hub, context, vehicles (ARC-02, SRC-01, SRC-04, SRC-06, DBS-06)."""

from __future__ import annotations

from pathlib import Path

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.skoda_analytics.const import (
    CONF_CONSENTS,
    CONF_DB_UUID,
    CONF_HISTORY_LOCATION,
    CONF_HUB_UUID,
    CONF_LABEL,
    CONF_TEMPERATURE,
    CONF_VEHICLE_ID,
    CONF_WALLBOX,
    DOMAIN,
    SUBENTRY_VEHICLE,
    TITLE,
)
from custom_components.skoda_analytics.runtime import db_path

from .conftest import setup_hub, until, vehicle
from .synthetic import (
    VIN_B,
    add_easee_charger,
    add_skoda_vehicle,
    add_temperature_sensor,
)


async def _hub_flow(hass: HomeAssistant, context: dict | None = None):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "create"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "context"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], context or {}
    )


async def test_hub_creates_data_set_after_confirmation(hass: HomeAssistant) -> None:
    """Confirmation, context sources, data set, single hub (DBS-06, ARC-02)."""
    path = db_path(hass)
    temperature = add_temperature_sensor(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "create"
    assert not await hass.async_add_executor_job(path.exists)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TEMPERATURE: ["sensor.unknown_thing"]}
    )
    assert result["errors"] == {CONF_TEMPERATURE: "unsuitable"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TEMPERATURE: [temperature]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == TITLE
    assert result["options"] == {
        CONF_TEMPERATURE: [hass.data["entity_registry"].async_get(temperature).id],
        CONF_WALLBOX: {},
    }
    entry = result["result"]
    await until(hass, lambda: entry.runtime_data.activated)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_HUB_UUID] and entry.data[CONF_DB_UUID]
    assert await hass.async_add_executor_job(path.exists)

    second = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "single_instance_allowed"


async def test_existing_data_set_menu(hass: HomeAssistant) -> None:
    """An existing data set is taken over or renamed, never deleted (BAK-07)."""
    path = db_path(hass)

    def make() -> None:
        path.parent.mkdir(parents=True)
        path.write_bytes(b"old")
        path.with_name(path.name + "-journal").write_bytes(b"j")

    await hass.async_add_executor_job(make)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["use_existing", "start_over"]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "start_over"}
    )
    assert result["step_id"] == "start_over"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "context"
    names = sorted(
        p.name
        for p in await hass.async_add_executor_job(lambda: list(path.parent.iterdir()))
    )
    assert len(names) == 2
    assert all(n.startswith("observations.") and ".retired.db" in n for n in names)
    hass.config_entries.flow.async_abort(result["flow_id"])


async def test_wallbox_proposal_and_options(hass: HomeAssistant) -> None:
    """Easee proposals, required counter, options change the context (SRC-11)."""
    charger = add_easee_charger(hass)
    result = await _hub_flow(
        hass, {"include_wallbox": True, "wallbox_device": charger.device_id}
    )
    assert result["step_id"] == "wallbox"
    schema = {str(k): k for k in result["data_schema"].schema}
    energy = charger.entity_ids[("sensor", "lifetime_energy")]
    assert schema["wallbox_energy_total"].default() == energy

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"wallbox_energy_total": charger.entity_ids[("sensor", "power")]},
    )
    assert result["errors"] == {"wallbox_energy_total": "unsuitable"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"wallbox_energy_total": energy}
    )
    entry = result["result"]
    roles = {"wallbox_energy_total", "wallbox_session_energy", "wallbox_power"}
    roles |= {"wallbox_status", "wallbox_online"}
    assert set(entry.options[CONF_WALLBOX]) == roles
    await until(hass, lambda: entry.runtime_data.activated)
    assert {b.role for b in entry.runtime_data.bindings.values()} == roles

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "context"}
    )
    assert result["step_id"] == "context"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"include_wallbox": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {CONF_TEMPERATURE: [], CONF_WALLBOX: {}}
    await until(hass, lambda: entry.runtime_data.activated)
    assert not entry.runtime_data.bindings


async def _vehicle_flow(hass: HomeAssistant, entry, device_id: str, label: str):
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_VEHICLE), context={"source": SOURCE_USER}
    )
    if result["type"] is FlowResultType.MENU:
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"next_step_id": "new_vehicle"}
        )
    if result["type"] is not FlowResultType.FORM:
        return result
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"device_id": device_id, CONF_LABEL: label}
    )


async def test_vehicle_subentry(hass: HomeAssistant) -> None:
    """Add, refuse a double binding and non-Škoda devices, limit, reconfigure."""
    car = add_skoda_vehicle(hass)
    other = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    charger = add_easee_charger(hass)
    entry = await setup_hub(hass)

    result = await _vehicle_flow(hass, entry, charger.device_id, "Wallbox")
    assert result["errors"] == {"device_id": "not_skoda"}
    result = await _vehicle_flow(hass, entry, car.device_id, "Synthetic A")
    assert result["step_id"] == "consents"
    assert "sensor.mileage" in result["description_placeholders"]["available"]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"standard": True, "location": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await until(hass, lambda: entry.runtime_data.activated)
    subentry = next(iter(entry.subentries.values()))
    assert subentry.data[CONF_CONSENTS] == ["standard"]
    assert entry.runtime_data.bindings

    result = await _vehicle_flow(hass, entry, car.device_id, "Again")
    assert result["errors"] == {"device_id": "already_bound"}

    result = await _vehicle_flow(hass, entry, other.device_id, "Synthetic B")
    await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"standard": True}
    )
    await hass.async_block_till_done()
    await until(hass, lambda: entry.runtime_data.activated)
    result = await _vehicle_flow(hass, entry, other.device_id, "Third")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "max_vehicles"

    result = await _settings(hass, entry, subentry.subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_LABEL: "Renamed", "standard": True, "activity": True}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    updated = entry.subentries[subentry.subentry_id]
    assert updated.data[CONF_LABEL] == "Renamed"
    assert updated.data[CONF_CONSENTS] == ["activity", "standard"]


async def _settings(hass: HomeAssistant, entry, subentry_id: str):
    result = await entry.start_subentry_reconfigure_flow(hass, subentry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )


# The frontend always sends every field; omitted ones would get the defaults.
_ALL_OFF = {
    CONF_LABEL: "Synthetic A",
    "standard": False,
    "optional_charging_switch": False,
    "activity": False,
    "location": False,
    "location_history": False,
}


async def test_history_location_consent(hass: HomeAssistant) -> None:
    """T-HIS-05: needs location, revoked with it, changes no binding."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass)
    result = await _vehicle_flow(hass, entry, car.device_id, "Synthetic A")
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"standard": True, "location_history": True}
    )
    assert result["errors"] == {"base": "history_needs_location"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"standard": True, "location": True, "location_history": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await until(hass, lambda: entry.runtime_data.activated)
    subentry = next(iter(entry.subentries.values()))
    assert subentry.data[CONF_HISTORY_LOCATION] is True

    runtime = entry.runtime_data
    result = await _settings(hass, entry, subentry.subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {**_ALL_OFF, "standard": True, "location": True},
    )
    await hass.async_block_till_done()
    assert entry.subentries[subentry.subentry_id].data[CONF_HISTORY_LOCATION] is False
    assert entry.runtime_data is runtime  # no reload, no binding change

    async def settings(values: dict) -> dict:
        result = await _settings(hass, entry, subentry.subentry_id)
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {**_ALL_OFF, "standard": True, **values}
        )
        await hass.async_block_till_done()
        return result

    await settings({"location": True, "location_history": True})
    assert entry.subentries[subentry.subentry_id].data[CONF_HISTORY_LOCATION]
    await settings({"location_history": True})  # revoking location revokes it
    data = entry.subentries[subentry.subentry_id].data
    assert data[CONF_HISTORY_LOCATION] is False
    assert data[CONF_CONSENTS] == ["standard"]
    result = await settings({"location_history": True})
    assert result["errors"] == {"base": "history_needs_location"}


async def test_reattach_known_vehicle(hass: HomeAssistant) -> None:
    """A vehicle of the data set is offered for re-attachment (SRC-01)."""
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id, vehicle_id="v-known")])
    subentry_id = next(iter(entry.subentries))
    hass.config_entries.async_remove_subentry(entry, subentry_id)
    await hass.async_block_till_done()
    await until(hass, lambda: entry.runtime_data.activated)

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_VEHICLE), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "reattach"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_VEHICLE_ID: "v-known", "device_id": car.device_id}
    )
    before = entry.runtime_data
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"standard": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_VEHICLE_ID] == "v-known"
    assert result["data"][CONF_LABEL] == "Synthetic A"
    await until(hass, lambda: entry.runtime_data is not before)
    await until(hass, lambda: entry.runtime_data.activated)


async def test_unload(hass: HomeAssistant) -> None:
    """The hub unloads cleanly and keeps its data set (WRT-06)."""
    entry = await setup_hub(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert await hass.async_add_executor_job(Path(db_path(hass)).exists)


async def test_reinstall_with_existing_data_set(hass: HomeAssistant) -> None:
    """T-SRC-01: a new hub takes over the data set; vehicles can be re-attached."""
    car = add_skoda_vehicle(hass)
    old = await setup_hub(hass, [vehicle(car.device_id, vehicle_id="v-known")])
    db_uuid = old.data[CONF_DB_UUID]
    await hass.config_entries.async_remove(old.entry_id)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "use_existing"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    entry = result["result"]
    await until(hass, lambda: entry.runtime_data.activated)
    assert entry.data[CONF_DB_UUID] == db_uuid

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_VEHICLE), context={"source": SOURCE_USER}
    )
    assert result["menu_options"] == ["new_vehicle", "reattach"]
