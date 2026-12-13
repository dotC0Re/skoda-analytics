"""Notification blueprint (OPS-07; T-OPS-04, place P).

The blueprint runs as an automation against simulated status entities; the
notification action is a mock service.
"""

from __future__ import annotations

import asyncio
import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed, async_mock_service

BLUEPRINT = Path(__file__).parents[1] / (
    "blueprints/automation/skoda_analytics/status_notify.yaml"
)
RECORDING = "sensor.skoda_analytics_recording_status"
SOURCE = "sensor.synthetic_a_source_status"

# The template rechecks every minute; its timer ends with the automation.
pytestmark = pytest.mark.parametrize("expected_lingering_timers", [True])


@pytest.fixture
def no_service_calls():
    """The blueprint is no part of the integration: it calls its action."""
    return


async def _automation(hass: HomeAssistant) -> list:
    target = Path(hass.config.path("blueprints/automation/skoda_analytics"))
    await hass.async_add_executor_job(
        lambda: (target.mkdir(parents=True), shutil.copy(BLUEPRINT, target))
    )
    calls = async_mock_service(hass, "test", "notify")
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": "skoda_analytics/status_notify.yaml",
                    "input": {
                        "recording_status": RECORDING,
                        "source_statuses": [SOURCE],
                        "notify": [
                            {
                                "action": "test.notify",
                                "data": {"message": "{{ message }}"},
                            }
                        ],
                    },
                }
            }
        },
    )
    await hass.async_block_till_done()
    return calls


async def _later(hass: HomeAssistant, minutes: int) -> None:
    """Fire the timers due `minutes` after now (the clock itself stands)."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
    await hass.async_block_till_done()


async def _yield(hass: HomeAssistant) -> None:
    """Let running automations proceed (block_till_done would wait for them)."""
    for _ in range(20):
        await asyncio.sleep(0)


def _set(hass: HomeAssistant, recording: str, source: str = "ok", **attrs) -> None:
    hass.states.async_set(RECORDING, recording, {"action_needed": False} | attrs)
    hass.states.async_set(SOURCE, source)


async def test_notifies_once_after_the_waiting_time(hass: HomeAssistant) -> None:
    """T-OPS-04: once after blueprint_wait, again after recovery; no pause alarm."""
    _set(hass, "recording")
    calls = await _automation(hass)

    _set(hass, "backup_paused")  # a normal backup pause
    await _later(hass, 40)
    assert calls == []

    _set(hass, "error")  # e.g. the writer failed
    await _later(hass, 29)
    assert calls == []
    await _later(hass, 31)
    assert [c.data["message"] for c in calls] == ["recording status: error"]
    await _later(hass, 180)
    assert len(calls) == 1  # once per episode

    _set(hass, "recording")
    _set(hass, "recording", "stale", action_needed=True)  # issue and vehicle
    await _later(hass, 31)
    assert len(calls) == 2
    assert calls[1].data["message"] == (f"a repair issue is open; {SOURCE}: stale")


async def test_fault_present_at_start(hass: HomeAssistant) -> None:
    """T-OPS-04: a setup failure before the start notifies after the wait."""
    hass.set_state(CoreState.starting)  # automations arm during the start
    _set(hass, "error")
    calls = await _automation(hass)
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await _yield(hass)  # the run now waits up to the waiting time
    await _later(hass, 31)
    assert len(calls) == 1

    # A recovery within the waiting time after a reload: nothing.
    _set(hass, "recording", "unavailable")
    hass.bus.async_fire("automation_reloaded")
    await _yield(hass)
    _set(hass, "recording")
    await _later(hass, 31)
    assert len(calls) == 1
