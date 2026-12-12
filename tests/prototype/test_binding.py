"""Prototype: binding by role key (SRC-02 to SRC-07, SRC-11; T-SRC-03/09/10)."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from prototype.binding import bind_vehicle, bind_wallbox, propose_easee
from prototype.roles import Consent
from scripts.check_private_data import vin_check_digit_valid

from ..synthetic import (
    EASEE_PRODUCT_ID,
    VIN_A,
    VIN_B,
    EntitySpec,
    add_easee_charger,
    add_skoda_vehicle,
)

ALL = {Consent.STANDARD, Consent.OPTIONAL, Consent.ACTIVITY, Consent.LOCATION}


def test_synthetic_identifiers() -> None:
    """The fixture VINs are marked and fail the check digit (SEC-06)."""
    assert not vin_check_digit_valid(VIN_A)
    assert not vin_check_digit_valid(VIN_B)


async def test_two_vehicles_bind_by_role_key(hass: HomeAssistant) -> None:
    """T-SRC-10: roles from `<VIN>_<key>`, two vehicles kept apart."""
    a = add_skoda_vehicle(hass, VIN_A, "synthetic_a")
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")

    inv_a = bind_vehicle(hass, "veh-a", a.device_id, ALL)
    inv_b = bind_vehicle(hass, "veh-b", b.device_id, {Consent.STANDARD})

    roles_a = {x.role for x in inv_a.bindings}
    # lock and parking_position have no translation_key; both
    # air_conditioning domains are bound separately.
    assert {"binary_sensor.lock", "device_tracker.parking_position"} <= roles_a
    assert {"binary_sensor.air_conditioning", "climate.air_conditioning"} <= roles_a
    assert "sensor.remaining_electric_range" in roles_a
    assert "sensor.licence_plate" not in roles_a  # known exclusion
    assert len(roles_a) == 21 and not inv_a.unknown and not inv_a.missing_core
    assert {x.vehicle_id for x in inv_a.bindings} == {"veh-a"}
    assert {x.device_id for x in inv_b.bindings} == {b.device_id}
    for binding in inv_a.bindings + inv_b.bindings:
        assert VIN_A not in repr(binding) and VIN_B not in repr(binding)


@pytest.mark.parametrize(
    ("consents", "tracker_attrs", "absent"),
    [
        ({Consent.STANDARD}, None, {"binary_sensor.doors", "switch.charging"}),
        ({Consent.STANDARD, Consent.ACTIVITY}, frozenset(), {"switch.charging"}),
        ({Consent.STANDARD, Consent.LOCATION}, {"latitude", "longitude"}, set()),
    ],
)
async def test_consent_levels(
    hass: HomeAssistant, consents, tracker_attrs, absent
) -> None:
    """SRC-06/07: context and coordinates only with their consent."""
    car = add_skoda_vehicle(hass)
    inv = bind_vehicle(hass, "veh", car.device_id, consents)
    by_role = {x.role: x for x in inv.bindings}

    assert not absent & by_role.keys()
    tracker = by_role.get("device_tracker.parking_position")
    if tracker_attrs is None:
        assert tracker is None
    else:
        assert set(tracker_attrs) <= tracker.attributes
        assert bool(tracker.attributes) == bool(tracker_attrs)


async def test_inventory_findings(hass: HomeAssistant) -> None:
    """T-SRC-03/SRC-08/SRC-09: missing, disabled, unknown, unexpected form."""
    car = add_skoda_vehicle(
        hass,
        omit=frozenset({("sensor", "mileage")}),
        disabled=frozenset({("sensor", "battery_percentage")}),
        extra=(EntitySpec("switch", "active_ventilation", "active_ventilation"),),
    )
    odd = er.async_get(hass).async_get_or_create(
        "sensor", "skoda", "OTHERPREFIX_mileage", device_id=car.device_id
    )

    inv = bind_vehicle(hass, "veh", car.device_id, ALL)

    assert inv.missing_core == ["sensor.mileage"]
    assert inv.disabled == ["sensor.battery_percentage"]
    assert inv.unknown == [("switch", "active_ventilation")]
    assert inv.suspended == [odd.id]
    assert len(inv.bindings) == 19  # the rest is bound


async def test_easee_proposal(hass: HomeAssistant) -> None:
    """T-SRC-09: Easee proposals, validation, installation scope."""
    charger = add_easee_charger(hass)
    proposal = propose_easee(hass, charger.device_id)
    assert proposal == {
        role: charger.entity_ids[("sensor", key)]
        for role, key in (
            ("wallbox_energy_total", "lifetime_energy"),
            ("wallbox_session_energy", "session_energy"),
            ("wallbox_power", "power"),
            ("wallbox_status", "status"),
        )
    }

    bindings = bind_wallbox(hass, proposal)
    assert {(x.scope, x.vehicle_id, x.attributes) for x in bindings} == {
        ("installation", None, frozenset())
    }
    assert all(EASEE_PRODUCT_ID not in repr(x) for x in bindings)

    voltage = charger.entity_ids[("sensor", "voltage")]
    with pytest.raises(ValueError, match="wallbox_power"):
        bind_wallbox(hass, {**proposal, "wallbox_power": voltage})
    with pytest.raises(ValueError, match="required"):
        bind_wallbox(hass, {"wallbox_power": proposal["wallbox_power"]})
