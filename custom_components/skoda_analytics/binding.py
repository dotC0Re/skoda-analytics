"""Binding by role key through the registries (SRC-02 to SRC-04, SRC-10, SRC-11).

A binding never holds the `unique_id`: it contains the VIN (Škoda) or the
charger ID (Easee). It holds the entity registry ID, the device ID and the
config entry ID, plus the entity ID at binding time for information only.
"""

from __future__ import annotations

from collections import Counter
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
    TEMPERATURE_ROLE,
    VEHICLE_ROLES,
    WALLBOX_ROLES,
    Consent,
    ContextRole,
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
    semantics: dict[str, Any] = field(compare=False, hash=False)
    core: bool = False
    roles_version: int = ROLES_VERSION

    @property
    def identity(self) -> tuple:
        """What must stay equal for a binding to continue (SRC-03).

        The entity ID is not part of it: a rename is not a new binding.
        """
        return (
            self.scope,
            self.vehicle_id,
            self.role,
            self.entity_reg_id,
            self.unit,
            str(self.consent),
            str(self.policy),
            tuple(sorted(self.attributes)),
            self.roles_version,
        )


@dataclass(slots=True)
class VehicleInventory:
    """Result of binding one vehicle device (SRC-04, SRC-08)."""

    bindings: list[Binding] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)  # 'domain.key'
    suspended: list[str] = field(default_factory=list)  # entity IDs
    disabled: list[str] = field(default_factory=list)  # roles
    not_consented: list[str] = field(default_factory=list)  # roles
    missing_core: list[str] = field(default_factory=list)  # roles
    device_found: bool = True


def _identifier(device: dr.DeviceEntry, platform: str) -> str | None:
    values = [value for domain, value in device.identifiers if domain == platform]
    return values[0] if len(values) == 1 else None


def _semantics(
    entry: er.RegistryEntry, *, control: bool, attributes: frozenset[str]
) -> dict[str, Any]:
    # From the registry, never from state attributes (SRC-02).
    return {
        "domain": entry.domain,
        "device_class": entry.device_class or entry.original_device_class,
        "state_class": (entry.capabilities or {}).get("state_class"),
        "control": control,
        "attributes": sorted(attributes),
    }


def is_skoda_device(hass: HomeAssistant, device_id: str) -> bool:
    """True for a device registered by the `skoda` platform."""
    device = dr.async_get(hass).async_get(device_id)
    return device is not None and _identifier(device, SKODA_PLATFORM) is not None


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
        inventory.device_found = False
        inventory.missing_core = sorted(
            s.role for s in VEHICLE_ROLES.values() if s.core
        )
        return inventory

    entries = [
        entry
        for entry in er.async_entries_for_device(
            er.async_get(hass), device_id, include_disabled_entities=True
        )
        if entry.platform == SKODA_PLATFORM
    ]
    keyed: list[tuple[er.RegistryEntry, tuple[str, str]]] = []
    for entry in entries:
        key = source_key(entry.unique_id, vin)
        if key is None:  # unexpected unique_id form (SRC-09)
            inventory.suspended.append(entry.entity_id)
        else:
            keyed.append((entry, (entry.domain, key)))
    counts = Counter(role_key for _, role_key in keyed)

    present: set[tuple[str, str]] = set()
    for entry, role_key in keyed:
        if role_key in EXCLUDED_KEYS:
            continue
        spec = VEHICLE_ROLES.get(role_key)
        if spec is None:
            inventory.unknown.append(".".join(role_key))
            continue
        if counts[role_key] > 1:  # unclear binding: suspend the role (SRC-03)
            inventory.suspended.append(entry.entity_id)
            continue
        present.add(role_key)
        if entry.disabled_by is not None:
            inventory.disabled.append(spec.role)
            continue
        allowed = spec.consent in consents or (
            entry.domain == "device_tracker" and Consent.LOCATION in consents
        )
        if not allowed:
            inventory.not_consented.append(spec.role)
            continue
        attributes = spec.attributes
        if Consent.LOCATION not in consents:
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
                core=spec.core,
            )
        )
    inventory.missing_core = sorted(
        spec.role
        for role_key, spec in VEHICLE_ROLES.items()
        if spec.core and role_key not in present
    )
    return inventory


def propose_easee(hass: HomeAssistant, device_id: str) -> dict[str, str]:
    """Propose wallbox roles for an Easee device: role -> entity ID (SRC-11)."""
    device = dr.async_get(hass).async_get(device_id)
    if device is None or (product_id := _identifier(device, EASEE_PLATFORM)) is None:
        return {}
    by_key: dict[str, str] = {}
    for entry in er.async_entries_for_device(er.async_get(hass), device_id):
        if entry.platform == EASEE_PLATFORM:
            key = source_key(entry.unique_id, product_id)
            if key is not None:
                by_key[key] = entry.entity_id
    return {
        role: entity_id
        for role, key in EASEE_PROFILE.items()
        if (entity_id := by_key.get(key))
        and context_entity_ok(hass, WALLBOX_ROLES[role], entity_id)
    }


def context_entity_ok(hass: HomeAssistant, spec: ContextRole, entity: str) -> bool:
    """Check domain, device class, unit and state class in the registry."""
    entry = er.async_get(hass).async_get(entity)
    if entry is None or entry.domain not in spec.domains:
        return False
    device_class = entry.device_class or entry.original_device_class
    state_class = (entry.capabilities or {}).get("state_class")
    return (
        device_class in spec.device_classes
        and entry.unit_of_measurement in spec.units
        and (spec.state_classes is None or state_class in spec.state_classes)
    )


@dataclass(slots=True)
class ContextInventory:
    """Result of binding the context sources of the hub."""

    bindings: list[Binding] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)  # roles


def bind_context(
    hass: HomeAssistant, wallbox: dict[str, str], temperature: list[str]
) -> ContextInventory:
    """Bind the confirmed context sources at the hub (SRC-10, SRC-11).

    The selection holds entity registry IDs. A source that is gone, disabled
    or no longer suitable is not bound and is reported.
    """
    inventory = ContextInventory()
    registry = er.async_get(hass)
    selection = [(WALLBOX_ROLES[role], reg_id) for role, reg_id in wallbox.items()]
    selection += [(TEMPERATURE_ROLE, reg_id) for reg_id in temperature]
    for spec, reg_id in selection:
        entry = registry.async_get(reg_id)
        if (
            entry is None
            or entry.disabled_by is not None
            or not context_entity_ok(hass, spec, entry.entity_id)
        ):
            inventory.unavailable.append(spec.role)
            continue
        inventory.bindings.append(
            Binding(
                role=spec.role,
                scope="installation",
                vehicle_id=None,
                entity_reg_id=entry.id,
                device_id=entry.device_id,
                entry_id=entry.config_entry_id,
                entity_id=entry.entity_id,
                unit=entry.unit_of_measurement,
                consent=Consent.STANDARD,
                policy=Policy.CHANGES_HEARTBEAT,
                attributes=frozenset(),
                semantics=_semantics(entry, control=False, attributes=frozenset()),
            )
        )
    return inventory
