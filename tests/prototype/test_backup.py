"""Prototype: backup hooks and writer pause (BAK-02 to BAK-04; T-BAK-02/03/04)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.components.backup import DATA_MANAGER
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockModule, mock_integration, mock_platform

from prototype import backup
from prototype.binding import bind_vehicle
from prototype.capture import Capture, ObsQueue
from prototype.roles import Consent
from prototype.writer import Writer

from ..synthetic import add_skoda_vehicle


async def _writer(hass: HomeAssistant, path: Path, **kwargs) -> tuple[Writer, dict]:
    car = add_skoda_vehicle(hass)
    inv = bind_vehicle(hass, "veh", car.device_id, {Consent.STANDARD})
    bindings = dict(enumerate(inv.bindings, 1))
    obs_queue = ObsQueue(1000, 1 << 20)
    Capture(hass, bindings, obs_queue).async_start()
    writer = Writer(path, obs_queue, bindings, batch_wait=0.01, **kwargs)
    writer.start()
    return writer, car.entity_ids


async def _until(hass: HomeAssistant, condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await hass.async_add_executor_job(time.sleep, 0.01)


async def test_pause_through_backup_manager(
    hass: HomeAssistant, tmp_path: Path, issue_registry
) -> None:
    """BAK-02/04: the real backup manager pauses and resumes the writer."""
    writer, ids = await _writer(hass, tmp_path / "observations.db")
    await _until(hass, lambda: writer.stored > 0)  # snapshot written
    platform = SimpleNamespace(
        async_pre_backup=lambda h: backup.async_pre_backup(h, writer, wait=5),
        async_post_backup=lambda h: backup.async_post_backup(h, writer),
    )
    mock_integration(hass, MockModule(backup.DOMAIN))
    mock_platform(hass, f"{backup.DOMAIN}.backup", platform)
    assert await async_setup_component(hass, backup.DOMAIN, {})
    assert await async_setup_component(hass, "backup", {})
    manager = hass.data[DATA_MANAGER]

    await manager.async_pre_backup_actions()
    assert writer.paused.is_set()
    stored = writer.stored
    hass.states.async_set(ids[("sensor", "mileage")], "99999")  # buffered
    await hass.async_add_executor_job(time.sleep, 0.1)
    assert writer.stored == stored

    for _ in range(2):  # repeated post_backup is harmless
        await manager.async_post_backup_actions()
    await _until(hass, lambda: writer.stored == stored + 1)
    assert not writer.paused.is_set() and not issue_registry.issues
    writer.stop()
    await hass.async_add_executor_job(writer.join, 10)


class _StuckWriter:
    """A writer that never confirms, or fails on the request."""

    pause_overrun = False

    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.requested = False

    def is_alive(self) -> bool:
        return True

    def request_pause(self, on_paused) -> None:
        self.requested = True
        if self.fail:
            raise RuntimeError("synthetic failure")

    def release_pause(self) -> None:
        self.requested = False


@pytest.mark.parametrize("fail", [False, True])
async def test_pre_backup_never_raises(
    hass: HomeAssistant, issue_registry, fail: bool
) -> None:
    """T-BAK-02: timeout or error -> no exception, request withdrawn, issue."""
    stuck = _StuckWriter(fail)
    await backup.async_pre_backup(hass, stuck, wait=0.05)
    assert not stuck.requested
    assert (backup.DOMAIN, backup.ISSUE_CONSISTENCY) in issue_registry.issues


async def test_cancellation_propagates(hass: HomeAssistant) -> None:
    """T-BAK-03: a cancelled backup task is not swallowed."""
    stuck = _StuckWriter(False)
    task = hass.async_create_task(backup.async_pre_backup(hass, stuck, wait=10))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not stuck.requested


async def test_pause_ends_itself(
    hass: HomeAssistant, tmp_path: Path, issue_registry
) -> None:
    """T-BAK-04: missing post_backup -> the writer resumes after pause_max."""
    writer, _ = await _writer(hass, tmp_path / "observations.db", pause_max=0.1)
    await backup.async_pre_backup(hass, writer, wait=5)
    await _until(hass, lambda: writer.pause_overrun and not writer.paused.is_set())
    await backup.async_post_backup(hass, writer)  # late call
    assert (backup.DOMAIN, backup.ISSUE_CONSISTENCY) in issue_registry.issues
    writer.stop()
    await hass.async_add_executor_job(writer.join, 10)
    assert writer.error is None
