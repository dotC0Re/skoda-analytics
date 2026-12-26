"""Static, versioned role table (SRC-05 to SRC-07, SRC-10 to SRC-12).

The role key is (entity domain, source key); the source key is the part of the
registry `unique_id` after the first underscore (SRC-02, D-04). The
`unique_id` itself is never kept.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

ROLES_VERSION: Final = 1

SKODA_PLATFORM: Final = "skoda"
EASEE_PLATFORM: Final = "easee"


class Consent(StrEnum):
    """Consent levels (SRC-06)."""

    STANDARD = "standard"
    OPTIONAL = "optional"
    ACTIVITY = "activity"
    LOCATION = "location"


class Policy(StrEnum):
    """Report policy per role (SRC-12)."""

    ALL = "all"
    CHANGES_HEARTBEAT = "changes_heartbeat"


@dataclass(frozen=True, slots=True)
class RoleSpec:
    """One row of the role table."""

    role: str
    consent: Consent
    policy: Policy = Policy.ALL
    attributes: frozenset[str] = frozenset()
    control: bool = False
    core: bool = False


RESTORED: Final = "restored"

_STANDARD_SENSORS = (
    "charging_state",
    "charging_power",
    "charge_type",
    "remaining_electric_range",
    "remaining_range",
    "remaining_time_to_full_battery",
    "remaining_ac_time",
    "preset_temperature_value",
    "auxiliary_heating_mode",
    "aux_heating_duration",
)
_ACTIVITY_BINARY = ("doors", "windows", "sunroof", "trunk", "bonnet", "lights", "lock")


LOCATION_ATTRIBUTES: Final = frozenset({"latitude", "longitude", "gps_accuracy"})


def _vehicle_roles() -> dict[tuple[str, str], RoleSpec]:
    roles: dict[tuple[str, str], RoleSpec] = {}

    def add(
        domain: str,
        key: str,
        consent: Consent,
        *,
        attributes: frozenset[str] = frozenset(),
        control: bool = False,
        core: bool = False,
    ) -> None:
        roles[(domain, key)] = RoleSpec(
            f"{domain}.{key}",
            consent,
            attributes=attributes,
            control=control,
            core=core,
        )

    add("sensor", "mileage", Consent.STANDARD, core=True)
    add("sensor", "battery_percentage", Consent.STANDARD, core=True)
    for key in _STANDARD_SENSORS:
        add("sensor", key, Consent.STANDARD)
    for key in ("charging_cable", "air_conditioning", "auxiliary_heating"):
        add("binary_sensor", key, Consent.STANDARD)
    add("number", "charge_limit", Consent.STANDARD, control=True)
    add(
        "climate",
        "air_conditioning",
        Consent.STANDARD,
        control=True,
        attributes=frozenset({"hvac_action", "temperature", "current_temperature"}),
    )
    add("switch", "charging", Consent.OPTIONAL, control=True)
    for key in _ACTIVITY_BINARY:
        add("binary_sensor", key, Consent.ACTIVITY)
    # The tracker state is activity context; its coordinates need the location
    # consent of their own (SRC-06), applied per binding in binding.py.
    add(
        "device_tracker",
        "parking_position",
        Consent.ACTIVITY,
        attributes=LOCATION_ATTRIBUTES,
    )
    return roles


VEHICLE_ROLES: Final = _vehicle_roles()

# Attributes Home Assistant itself sets on many entities; not reported as new
# attributes by the inventory (SRC-08) and never stored unless allowed.
STANDARD_ATTRIBUTES: Final = frozenset(
    {
        "friendly_name",
        "icon",
        "unit_of_measurement",
        "device_class",
        "state_class",
        "attribution",
        "assumed_state",
        RESTORED,
    }
)

# Known exclusions: never stored, no repair issue (SRC-05, SRC-08).
EXCLUDED_KEYS: Final = frozenset(
    {("sensor", "licence_plate"), ("sensor", "fuel_level")}
)
EXCLUDED_ATTRIBUTES: Final = frozenset(
    {
        "entity_picture",
        "in_zones",
        "options",
        "min",
        "max",
        "step",
        "mode",
        "hvac_modes",
        "min_temp",
        "max_temp",
        "target_temp_step",
        "temperature_unit",
        "supported_features",
        "source_type",
        "tracking_type",
    }
)


@dataclass(frozen=True, slots=True)
class ContextRole:
    """Vendor-neutral context source role at the hub (SRC-10, SRC-11)."""

    role: str
    domains: frozenset[str]
    device_classes: frozenset[str | None]
    units: frozenset[str | None]
    state_classes: frozenset[str | None] | None = None  # None: not checked
    required: bool = False


WALLBOX_ROLES: Final = {
    "wallbox_energy_total": ContextRole(
        "wallbox_energy_total",
        frozenset({"sensor"}),
        frozenset({"energy"}),
        frozenset({"Wh", "kWh", "MWh"}),
        frozenset({"total_increasing", "total"}),
        required=True,
    ),
    "wallbox_session_energy": ContextRole(
        "wallbox_session_energy",
        frozenset({"sensor"}),
        frozenset({"energy"}),
        frozenset({"Wh", "kWh", "MWh"}),
    ),
    "wallbox_power": ContextRole(
        "wallbox_power",
        frozenset({"sensor"}),
        frozenset({"power"}),
        frozenset({"W", "kW"}),
    ),
    "wallbox_status": ContextRole(
        "wallbox_status",
        frozenset({"sensor", "binary_sensor"}),
        frozenset({None, "enum"}),
        frozenset({None}),
    ),
    "wallbox_online": ContextRole(
        "wallbox_online",
        frozenset({"binary_sensor"}),
        frozenset({"connectivity"}),
        frozenset({None}),
    ),
}

TEMPERATURE_ROLE: Final = ContextRole(
    "outdoor_temperature",
    frozenset({"sensor"}),
    frozenset({"temperature"}),
    frozenset({"°C", "°F", "K"}),
)

# Easee profile (SRC-11, D-14): role -> source key of `<product_id>_<key>`.
EASEE_PROFILE: Final = {
    "wallbox_energy_total": "lifetime_energy",
    "wallbox_session_energy": "session_energy",
    "wallbox_power": "power",
    "wallbox_status": "status",
    "wallbox_online": "online",
}


def source_key(unique_id: str, device_identifier: str) -> str | None:
    """Return the source key of a `<identifier>_<key>` unique_id (SRC-02).

    Both the Škoda integration (`<VIN>_<key>`) and the Easee integration
    (`<product_id>_<key>`) use the device identifier as the prefix. Any other
    form returns None, and the role is suspended (SRC-09).
    """
    prefix, sep, key = unique_id.partition("_")
    if not sep or not key or prefix != device_identifier:
        return None
    return key
