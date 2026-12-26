"""Synthetic Škoda and Easee registry fixtures (SRC-05, SRC-11, GRD-06).

Everything here is invented. The VIN-like strings contain "SYNTH" and fail
the VIN check digit; coordinates have at most three decimals; the Easee
product ID, site key and network name are invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, MockModule, mock_integration


def _loaded_source(hass: HomeAssistant, domain: str, **kwargs: Any) -> MockConfigEntry:
    """A loaded config entry of a mocked source integration (no real import)."""
    mock_integration(hass, MockModule(domain))
    entry = MockConfigEntry(domain=domain, **kwargs)
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    return entry


VIN_A = "TMBSYNTH0EL000001"
VIN_B = "TMBSYNTH0EL000002"
EASEE_PRODUCT_ID = "EHSYNTH1"


@dataclass(frozen=True, slots=True)
class EntitySpec:
    """One entity as the source integration registers it."""

    domain: str
    key: str
    translation_key: str | None
    device_class: str | None = None
    unit: str | None = None
    state_class: str | None = None
    state: str = "unknown"
    attributes: dict[str, Any] | None = None


# Entity set of the reference vehicle as created by `skoda` in 2026.12.2:
# 10 sensors (incl. licence_plate), 8 binary sensors, climate, device
# tracker, number and switch. `lock` and `parking_position` have no
# translation_key; `remaining_electric_range` has a different one.
SKODA_ENTITIES: tuple[EntitySpec, ...] = (
    EntitySpec(
        "sensor", "mileage", "mileage", "distance", "km", "total_increasing", "12345"
    ),
    EntitySpec(
        "sensor", "battery_percentage", "battery_percentage", "battery", "%", None, "67"
    ),
    EntitySpec(
        "sensor",
        "remaining_electric_range",
        "electric_range",
        "distance",
        "km",
        None,
        "250",
    ),
    EntitySpec("sensor", "remaining_ac_time", "remaining_ac_time", "timestamp"),
    EntitySpec(
        "sensor",
        "charging_power",
        "charging_power",
        "power",
        "kW",
        "measurement",
        "0.0",
    ),
    EntitySpec(
        "sensor",
        "charging_state",
        "charging_state",
        "enum",
        state="ready_for_charging",
        attributes={"options": ["charging", "connect_cable", "ready_for_charging"]},
    ),
    EntitySpec(
        "sensor",
        "remaining_time_to_full_battery",
        "remaining_time_to_full_battery",
        "timestamp",
    ),
    EntitySpec(
        "sensor",
        "charge_type",
        "charge_type",
        "enum",
        state="off",
        attributes={"options": ["ac", "dc", "off", "not_charging"]},
    ),
    EntitySpec(
        "sensor",
        "preset_temperature_value",
        "preset_temperature_value",
        "temperature",
        "°C",
        None,
        "21.0",
    ),
    EntitySpec("sensor", "licence_plate", "licence_plate", state="SYN-TH 1"),
    EntitySpec("binary_sensor", "lock", None, "lock", state="off"),
    EntitySpec("binary_sensor", "doors", "doors", "door", state="off"),
    EntitySpec("binary_sensor", "windows", "windows", "window", state="off"),
    EntitySpec("binary_sensor", "trunk", "trunk", "opening", state="off"),
    EntitySpec("binary_sensor", "bonnet", "bonnet", "opening", state="off"),
    EntitySpec("binary_sensor", "lights", "lights", "light", state="off"),
    EntitySpec(
        "binary_sensor", "charging_cable", "charging_cable", "plug", state="off"
    ),
    EntitySpec(
        "binary_sensor", "air_conditioning", "air_conditioning", "running", state="off"
    ),
    EntitySpec(
        "climate",
        "air_conditioning",
        "air_conditioning",
        state="off",
        attributes={
            "hvac_modes": ["off", "heat_cool"],
            "min_temp": 16,
            "max_temp": 29.5,
            "target_temp_step": 0.5,
            "temperature": 21.0,
            "current_temperature": 14.5,
            "hvac_action": "off",
            "supported_features": 385,
        },
    ),
    EntitySpec(
        "device_tracker",
        "parking_position",
        None,
        state="home",
        attributes={
            "source_type": "gps",
            "latitude": 50.123,
            "longitude": 14.456,
            "gps_accuracy": 0,
            "in_zones": ["zone.home"],
            "entity_picture": "/synthetic.png",
        },
    ),
    EntitySpec(
        "number",
        "charge_limit",
        "charge_limit",
        "battery",
        "%",
        state="80",
        attributes={
            "min": 50,
            "max": 100,
            "step": 10,
            "mode": "auto",
        },
    ),
    EntitySpec("switch", "charging", "charging", state="off"),
)

EASEE_ENTITIES: tuple[EntitySpec, ...] = (
    EntitySpec(
        "sensor",
        "lifetime_energy",
        "lifetime_energy",
        "energy",
        "kWh",
        "total_increasing",
        "1234.5",
    ),
    EntitySpec("sensor", "session_energy", None, "energy", "kWh", None, "0.0"),
    EntitySpec("sensor", "power", "power", "power", "kW", "measurement", "0.0"),
    EntitySpec("sensor", "status", "easee_status", None, None, None, "disconnected"),
    EntitySpec("sensor", "voltage", "voltage", "voltage", "V", "measurement", "230"),
    EntitySpec("binary_sensor", "online", "online", "connectivity", state="on"),
)

# Attributes of the Easee integration are never stored (SRC-07); invented.
EASEE_ATTRIBUTES = {
    "id": EASEE_PRODUCT_ID,
    "site_key": "SYN-SITE-KEY",
    "circuit_id": 47_110_829,  # long enough not to occur by chance in timestamps
    "site_id": 815,
    "wifi_ssid": "synthetic-net",
    "rfid": "SYNTHRFID",
}


@dataclass(frozen=True, slots=True)
class Device:
    """A registered synthetic device."""

    entry: MockConfigEntry
    device_id: str
    entity_ids: dict[tuple[str, str], str]


def _add_device(
    hass: HomeAssistant,
    platform: str,
    identifier: str,
    name: str,
    specs: tuple[EntitySpec, ...],
    *,
    omit: frozenset[tuple[str, str]],
    disabled: frozenset[tuple[str, str]],
    extra_attributes: dict[str, Any] | None = None,
) -> Device:
    entry = _loaded_source(hass, platform, title=name, unique_id=identifier)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(platform, identifier)},
        manufacturer="Synthetic",
        name=name,
    )
    registry = er.async_get(hass)
    entity_ids = {}
    for spec in specs:
        role_key = (spec.domain, spec.key)
        if role_key in omit:
            continue
        reg = registry.async_get_or_create(
            spec.domain,
            platform,
            f"{identifier}_{spec.key}",
            suggested_object_id=f"{name}_{spec.key}",
            config_entry=entry,
            device_id=device.id,
            original_device_class=spec.device_class,
            unit_of_measurement=spec.unit,
            capabilities={"state_class": spec.state_class}
            if spec.state_class
            else None,
            translation_key=spec.translation_key,
            disabled_by=er.RegistryEntryDisabler.USER if role_key in disabled else None,
        )
        entity_ids[role_key] = reg.entity_id
        if role_key not in disabled:
            attributes = dict(spec.attributes or {})
            attributes.update(extra_attributes or {})
            if spec.unit:
                attributes["unit_of_measurement"] = spec.unit
            if spec.device_class:
                attributes["device_class"] = spec.device_class
            hass.states.async_set(reg.entity_id, spec.state, attributes)
    return Device(entry, device.id, entity_ids)


def add_skoda_vehicle(
    hass: HomeAssistant,
    vin: str = VIN_A,
    name: str = "synthetic_a",
    *,
    omit: frozenset[tuple[str, str]] = frozenset(),
    disabled: frozenset[tuple[str, str]] = frozenset(),
    extra: tuple[EntitySpec, ...] = (),
) -> Device:
    """Register a synthetic vehicle like the `skoda` integration does."""
    return _add_device(
        hass, "skoda", vin, name, SKODA_ENTITIES + extra, omit=omit, disabled=disabled
    )


def add_easee_charger(hass: HomeAssistant, name: str = "synthetic_charger") -> Device:
    """Register a synthetic charger like the `easee` integration does."""
    return _add_device(
        hass,
        "easee",
        EASEE_PRODUCT_ID,
        name,
        EASEE_ENTITIES,
        omit=frozenset(),
        disabled=frozenset(),
        extra_attributes=EASEE_ATTRIBUTES,
    )


def add_temperature_sensor(hass: HomeAssistant, name: str = "synthetic_outdoor") -> str:
    """Register an outdoor temperature sensor of some weather integration."""
    entry = _loaded_source(hass, "synthetic_weather", title=name)
    reg = er.async_get(hass).async_get_or_create(
        "sensor",
        "synthetic_weather",
        name,
        suggested_object_id=name,
        config_entry=entry,
        original_device_class="temperature",
        unit_of_measurement="°C",
        capabilities={"state_class": "measurement"},
    )
    hass.states.async_set(
        reg.entity_id,
        "7.5",
        {"unit_of_measurement": "°C", "device_class": "temperature"},
    )
    return reg.entity_id
