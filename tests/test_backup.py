"""Backup hooks and writer pause (BAK-02 to BAK-04; T-BAK-02, T-BAK-03, T-BAK-04)."""

from __future__ import annotations

import asyncio
import threading

import pytest
from homeassistant.components.backup import DATA_MANAGER
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.skoda_analytics import backup
from custom_components.skoda_analytics.const import DOMAIN
from custom_components.skoda_analytics.db import Database

from .conftest import flushed, setup_hub, until, vehicle
from .synthetic import add_skoda_vehicle

CONSISTENCY = (DOMAIN, "backup_consistency")


async def _hub(hass: HomeAssistant):
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    await flushed(hass, entry)
    return entry, car.entity_ids[("sensor", "mileage")]


async def test_pause_through_backup_manager(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """BAK-02/04: the real backup manager pauses and resumes the writer."""
    entry, mileage = await _hub(hass)
    writer = entry.runtime_data.writer
    assert await async_setup_component(hass, "backup", {})
    manager = hass.data[DATA_MANAGER]

    await manager.async_pre_backup_actions()
    assert writer.paused.is_set()
    stored = writer.status.stored
    hass.states.async_set(mileage, "99999")  # buffered during the pause
    await asyncio.sleep(0.1)
    assert writer.status.stored == stored

    for _ in range(2):  # a repeated post_backup is harmless
        await manager.async_post_backup_actions()
    await until(hass, lambda: writer.status.stored == stored + 1)
    assert not writer.paused.is_set() and CONSISTENCY not in issue_registry.issues


@pytest.mark.parametrize("fail", [False, True])
async def test_pre_backup_never_raises(
    hass: HomeAssistant,
    set_params,
    monkeypatch: pytest.MonkeyPatch,
    issue_registry: ir.IssueRegistry,
    fail: bool,
) -> None:
    """T-BAK-02: blocked writer or error → no exception, withdrawn, issue."""
    set_params(backup_pause_wait=0.1)
    entry, mileage = await _hub(hass)
    writer = entry.runtime_data.writer
    release = threading.Event()
    entered = threading.Event()
    if fail:
        monkeypatch.setattr(writer, "request_pause", _raise)
    else:
        real_insert = Database.insert_observations

        def blocked(db, session_no, batch) -> None:
            entered.set()
            release.wait(10)
            real_insert(db, session_no, batch)

        monkeypatch.setattr(Database, "insert_observations", blocked)
        hass.states.async_set(mileage, "1")
        await hass.async_block_till_done()
        await until(hass, entered.is_set)  # the writer is inside a transaction

    await backup.async_pre_backup(hass)
    assert not writer._pause_request.is_set()  # no late pause
    assert CONSISTENCY in issue_registry.issues
    release.set()
    await until(hass, lambda: not writer.paused.is_set())


def _raise(on_paused) -> None:
    raise RuntimeError("synthetic failure")


async def test_cancellation_propagates(
    hass: HomeAssistant, set_params, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-BAK-03: a cancelled backup task is not swallowed; request withdrawn."""
    set_params(backup_pause_wait=10)
    entry, _ = await _hub(hass)
    writer = entry.runtime_data.writer
    monkeypatch.setattr(writer, "request_pause", lambda on_paused: None)
    task = hass.async_create_task(backup.async_pre_backup(hass))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not writer._pause_request.is_set()


async def test_pause_ends_itself(
    hass: HomeAssistant, set_params, issue_registry: ir.IssueRegistry
) -> None:
    """T-BAK-04: missing post_backup → the writer resumes after the maximum."""
    set_params(backup_pause_max=0.1)
    entry, _ = await _hub(hass)
    writer = entry.runtime_data.writer
    await backup.async_pre_backup(hass)
    await until(
        hass, lambda: writer.status.pause_overruns == 1 and not writer.paused.is_set()
    )
    await backup.async_post_backup(hass)  # late call
    await backup.async_post_backup(hass)  # double call
    assert CONSISTENCY in issue_registry.issues
    assert entry.runtime_data.monitor.error_reason is None


async def test_queries_wait_during_a_pause(hass: HomeAssistant) -> None:
    """ANA-05, BAK-02: reads wait in a pause; an expired job never runs."""
    entry, _mileage = await _hub(hass)
    runtime = entry.runtime_data
    runtime.writer.request_pause(lambda: None)
    await until(hass, runtime.writer.paused.is_set)
    query = hass.async_create_task(runtime.async_query(lambda db: 1, wait=0.2))
    await asyncio.sleep(0.5)  # longer than `wait`, but paused
    assert not query.done()
    runtime.writer.release_pause()
    assert await query == 1

    release = threading.Event()
    ran = []
    blocking = hass.async_create_task(runtime.async_query(lambda db: release.wait(5)))
    with pytest.raises(TimeoutError):
        await runtime.async_query(lambda db: ran.append(1), wait=0.2)
    release.set()
    assert await blocking
    await runtime.async_query(lambda db: None)
    assert ran == []
