"""Binding by role key through the registries (SRC-02, SRC-04, SRC-10, SRC-11).

A binding never holds the `unique_id`: it contains the VIN (Škoda) or the
charger ID (Easee). It holds the entity registry ID, the device ID and the
config entry ID, plus the entity ID at binding time for information only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .roles import (
    EASEE_PLATFORM,
    EASEE_PROFILE,
    EXCLUDED_KEYS,
    LOCATION_ATTRIBUTES,
    ROLES_VERSION,
    SKODA_PLATFORM,
    VEHICLE_ROLES,
    WALLBOX_ROLES,
    Consent,
    Policy,
    source_key,
)


@dataclass(frozen=True, slots=True)
class Binding:
    """Versioned assignment of a role to an entity (DBS-03 `binding`)."""

    role: str
    scope: str  # 'vehicle' or 'installation'
    vehicle_id: str | None
    entity_reg_id: str
    device_id: str | None
    entry_id: str | None
    entity_id: str
    unit: str | None
    consent: Consent
    policy: Policy
    attributes: frozenset[str]
    semantics: dict[str, Any]
    roles_version: int = ROLES_VERSION


@dataclass(slots=True)
class VehicleInventory:
    """Result of binding one vehicle device (SRC-04, SRC-08)."""

    bindings: list[Binding] = field(default_factory=list)
    unknown: list[tuple[str, str]] = field(default_factory=list)
    suspended: list[str] = field(default_factory=list)  # entity registry IDs
    disabled: list[str] = field(default_factory=list)  # roles
    not_consented: list[str] = field(default_factory=list)  # roles
    missing_core: list[str] = field(default_factory=list)  # roles


def _identifier(device: dr.DeviceEntry, platform: str) -> str | None:
    values = [value for domain, value in device.identifiers if domain == platform]
    return values[0] if len(values) == 1 else None


def _semantics(
    entry: er.RegistryEntry, *, control: bool, attributes: frozenset[str]
) -> dict[str, Any]:
    return {
        "domain": entry.domain,
        "device_class": entry.device_class or entry.original_device_class,
        "state_class": (entry.capabilities or {}).get("state_class"),
        "control": control,
        "attributes": sorted(attributes),
    }


def bind_vehicle(
    hass: HomeAssistant,
    vehicle_id: str,
    device_id: str,
    consents: set[Consent],
) -> VehicleInventory:
    """Bind the roles of one Škoda device for one vehicle."""
    inventory = VehicleInventory()
    device = dr.async_get(hass).async_get(device_id)
    if device is None or (vin := _identifier(device, SKODA_PLATFORM)) is None:
        raise ValueError("not a device of the skoda platform")

    entity_registry = er.async_get(hass)
    bound_keys: set[tuple[str, str]] = set()
    entries = er.async_entries_for_device(
        entity_registry, device_id, include_disabled_entities=True
    )
    for entry in entries:
        if entry.platform != SKODA_PLATFORM:
            continue
        key = source_key(entry.unique_id, vin)
        if key is None:
            inventory.suspended.append(entry.id)
            continue
        role_key = (entry.domain, key)
        if role_key in EXCLUDED_KEYS:
            continue
        spec = VEHICLE_ROLES.get(role_key)
        if spec is None:
            inventory.unknown.append(role_key)
            continue
        bound_keys.add(role_key)
        if entry.disabled_by is not None:
            inventory.disabled.append(spec.role)
            continue
        allowed = spec.consent in consents or (
            spec.consent is Consent.ACTIVITY
            and entry.domain == "device_tracker"
            and Consent.LOCATION in consents
        )
        if not allowed:
            inventory.not_consented.append(spec.role)
            continue
        attributes = spec.attributes
        if attributes & LOCATION_ATTRIBUTES and Consent.LOCATION not in consents:
            attributes = attributes - LOCATION_ATTRIBUTES
        inventory.bindings.append(
            Binding(
                role=spec.role,
                scope="vehicle",
                vehicle_id=vehicle_id,
                entity_reg_id=entry.id,
                device_id=device_id,
                entry_id=entry.config_entry_id,
                entity_id=entry.entity_id,
                unit=entry.unit_of_measurement,
                consent=spec.consent,
                policy=spec.policy,
                attributes=attributes,
                semantics=_semantics(
                    entry, control=spec.control, attributes=attributes
                ),
            )
        )
    inventory.missing_core = sorted(
        spec.role
        for role_key, spec in VEHICLE_ROLES.items()
        if spec.core and role_key not in bound_keys
    )
    return inventory


def propose_easee(hass: HomeAssistant, device_id: str) -> dict[str, str]:
    """Propose wallbox roles for an Easee device: role -> entity ID (SRC-11)."""
    device = dr.async_get(hass).async_get(device_id)
    if device is None or (product_id := _identifier(device, EASEE_PLATFORM)) is None:
        raise ValueError("not a device of the easee platform")
    by_key: dict[str, str] = {}
    for entry in er.async_entries_for_device(er.async_get(hass), device_id):
        if entry.platform == EASEE_PLATFORM:
            key = source_key(entry.unique_id, product_id)
            if key is not None:
                by_key[key] = entry.entity_id
    proposal = {}
    for role, key in EASEE_PROFILE.items():
        if (entity_id := by_key.get(key)) and wallbox_entity_ok(hass, role, entity_id):
            proposal[role] = entity_id
    return proposal


def wallbox_entity_ok(hass: HomeAssistant, role: str, entity_id: str) -> bool:
    """Check domain, device class, unit and state class of a selection."""
    spec = WALLBOX_ROLES[role]
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or entry.domain not in spec.domains:
        return False
    device_class = entry.device_class or entry.original_device_class
    state_class = (entry.capabilities or {}).get("state_class")
    return (
        device_class in spec.device_classes
        and entry.unit_of_measurement in spec.units
        and (spec.state_classes is None or state_class in spec.state_classes)
    )


def bind_wallbox(hass: HomeAssistant, selection: dict[str, str]) -> list[Binding]:
    """Bind the confirmed wallbox selection at the hub (SRC-10)."""
    if "wallbox_energy_total" not in selection:
        raise ValueError("wallbox_energy_total is required")
    bindings = []
    entity_registry = er.async_get(hass)
    for role, entity_id in selection.items():
        if not wallbox_entity_ok(hass, role, entity_id):
            raise ValueError(f"unsuitable entity for {role}")
        entry = entity_registry.async_get(entity_id)
        assert entry is not None
        bindings.append(
            Binding(
                role=role,
                scope="installation",
                vehicle_id=None,
                entity_reg_id=entry.id,
                device_id=entry.device_id,
                entry_id=entry.config_entry_id,
                entity_id=entity_id,
                unit=entry.unit_of_measurement,
                consent=Consent.STANDARD,
                policy=Policy.CHANGES_HEARTBEAT,
                attributes=frozenset(),
                semantics=_semantics(entry, control=False, attributes=frozenset()),
            )
        )
    return bindings
