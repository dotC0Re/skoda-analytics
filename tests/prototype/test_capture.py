"""Prototype: listeners and copy in the callback (CAP-01 to CAP-06, SRC-12)."""

from __future__ import annotations

import json
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from prototype.binding import Binding, bind_vehicle, bind_wallbox, propose_easee
from prototype.capture import (
    FLAG_ATTRS_OVERSIZE,
    FLAG_COPY_ERROR,
    FLAG_RESTORED,
    Capture,
    Observation,
    ObsQueue,
)
from prototype.roles import Consent

from ..synthetic import add_easee_charger, add_skoda_vehicle


def _start(
    hass: HomeAssistant, bindings: list[Binding], max_items: int = 100
) -> tuple[Capture, ObsQueue]:
    obs_queue = ObsQueue(max_items, 1 << 20)
    capture = Capture(hass, dict(enumerate(bindings, 1)), obs_queue)
    capture.async_start()
    return capture, obs_queue


def _drain(obs_queue: ObsQueue) -> list[Observation]:
    return [obs_queue.get(timeout=0) for _ in range(obs_queue.qsize())]


def _vehicle(hass: HomeAssistant, *roles: str) -> tuple[dict, list[Binding]]:
    car = add_skoda_vehicle(hass)
    inv = bind_vehicle(hass, "veh", car.device_id, {Consent.STANDARD})
    return car.entity_ids, [b for b in inv.bindings if not roles or b.role in roles]


def _us(seconds: float) -> int:
    return round(seconds * 1_000_000)


async def test_kinds_and_times(hass: HomeAssistant, freezer) -> None:
    """T-CAP-01/02: every kind, identical values stored again, time fields."""
    ids, bindings = _vehicle(hass, "sensor.mileage", "climate.air_conditioning")
    mileage = ids[("sensor", "mileage")]
    climate = ids[("climate", "air_conditioning")]
    m_attrs = hass.states.get(mileage).attributes
    c_attrs = hass.states.get(climate).attributes
    _, obs_queue = _start(hass, bindings)
    t0 = dt_util.utcnow().timestamp()

    steps = (
        lambda: hass.states.async_set(mileage, "12346", m_attrs),
        lambda: hass.states.async_set(mileage, "12346", m_attrs),
        lambda: hass.states.async_set(mileage, "12346", m_attrs, force_update=True),
        lambda: hass.states.async_set(
            climate, "off", {**c_attrs, "current_temperature": 15.0}
        ),
        lambda: hass.states.async_remove(mileage),
    )
    for step in steps:
        freezer.tick(1)
        step()
    await hass.async_block_till_done()
    obs = _drain(obs_queue)

    assert [o.kind for o in obs] == [
        *("snapshot", "snapshot", "changed", "reported"),
        *("forced", "attributes", "removed"),
    ]
    assert [o.ordinal for o in obs] == list(range(1, 8))
    changed, reported, forced, attrs = obs[2:6]
    assert changed.value_num == reported.value_num == forced.value_num == 12346.0
    assert [o.event_at for o in obs[2:]] == [_us(t0 + i) for i in range(1, 6)]
    assert changed.ha_last_changed_at == changed.ha_last_updated_at == _us(t0 + 1)
    assert reported.ha_last_changed_at == _us(t0 + 1)
    assert reported.ha_last_reported_at == _us(t0 + 2)
    assert forced.ha_last_changed_at == _us(t0 + 3)  # force update moves it
    assert changed.ha_last_reported_at is None
    # Only allowlisted attributes, canonical JSON (SRC-07, DBS-04).
    assert attrs.attrs == (
        '{"current_temperature":15.0,"hvac_action":"off","temperature":21.0}'
    )
    assert obs[-1].state is None


async def test_copy_flags(hass: HomeAssistant) -> None:
    """T-CAP-03: copy survives later mutation; oversize, copy error, restored."""
    ids, bindings = _vehicle(hass, "climate.air_conditioning", "sensor.mileage")
    climate, mileage = ids[("climate", "air_conditioning")], ids[("sensor", "mileage")]
    _, obs_queue = _start(hass, bindings)
    base = dict(hass.states.get(climate).attributes)
    nested = [1, 2]

    hass.states.async_set(climate, "heat_cool", {**base, "temperature": nested})
    nested.append(3)  # mutated after the callback
    hass.states.async_set(climate, "off", {**base, "temperature": "x" * 5000})
    hass.states.async_set(climate, "heat_cool", {**base, "temperature": object()})
    hass.states.async_set(mileage, "1", {"restored": True})
    await hass.async_block_till_done()
    first, oversize, bad, restored = _drain(obs_queue)[2:]

    assert '"temperature":[1,2]' in first.attrs and first.flags == 0
    assert (oversize.attrs, oversize.flags) == (None, FLAG_ATTRS_OVERSIZE)
    assert bad.flags == FLAG_COPY_ERROR and '"hvac_action"' in bad.attrs
    assert "temperature" not in json.loads(bad.attrs)
    assert restored.flags == FLAG_RESTORED


async def test_heartbeat_overflow_absent(hass: HomeAssistant, freezer) -> None:
    """SRC-12, WRT-01, CAP-04/06: throttling, discard newest, absent state."""
    charger = add_easee_charger(hass)
    wallbox = bind_wallbox(hass, propose_easee(hass, charger.device_id))
    power = next(b for b in wallbox if b.role == "wallbox_power")
    capture, obs_queue = _start(hass, [power])
    attrs = hass.states.get(power.entity_id).attributes

    for _ in range(3):  # unchanged reports within the heartbeat
        hass.states.async_set(power.entity_id, "0.0", attrs)
    freezer.tick(timedelta(minutes=5, seconds=1))
    hass.states.async_set(power.entity_id, "0.0", attrs)
    hass.states.async_set(power.entity_id, "7.2", attrs)
    await hass.async_block_till_done()
    assert [o.kind for o in _drain(obs_queue)] == ["snapshot", "reported", "changed"]
    assert capture.throttled == 3 and not capture.dropped

    ids, bindings = _vehicle(hass)
    bindings.sort(key=lambda b: b.role != "sensor.mileage")
    hass.states.async_remove(ids[("sensor", "mileage")])
    capture, obs_queue = _start(hass, bindings, max_items=2)
    assert [o.kind for o in _drain(obs_queue)] == ["absent", "snapshot"]
    # The newest messages were discarded; their ordinals prove the loss.
    assert capture.dropped == list(range(3, capture.ordinal + 1))
