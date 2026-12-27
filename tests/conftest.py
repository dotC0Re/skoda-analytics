"""Shared helpers: fast parameters, hub setup and database reads."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant, ServiceRegistry
from pytest_homeassistant.common import MockConfigEntry

from custom_components.skoda_analytics import const
from custom_components.skoda_analytics.const import (
    CONF_CONSENTS,
    CONF_DEVICE_ID,
    CONF_HUB_UUID,
    CONF_LABEL,
    CONF_VEHICLE_ID,
    DOMAIN,
    SUBENTRY_VEHICLE,
    TITLE,
    Params,
)

# Short deadlines; the periodic check runs only when a test calls it.
FAST = Params(
    batch_wait=0.02,
    backup_pause_wait=5.0,
    backup_pause_max=60.0,
    shutdown_flush=5.0,
    retry_backoff_min=0.01,
    retry_backoff_max=0.05,
    ops_interval=3600.0,
    write_stall=60.0,
    source_grace=60.0,
    startup_snapshot_max_wait=2.0,
    status_min_interval=0.0,
)


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Each test gets its own configuration directory and data set."""
    return hass_tmp_config_dir


@pytest.fixture(autouse=True)
def no_service_calls(monkeypatch: pytest.MonkeyPatch):
    """T-SRC-06: no service call except the history import's (D-28)."""
    calls: list[str] = []
    real = ServiceRegistry.async_call

    async def spy(self, domain: str, service: str, *args: Any, **kwargs: Any) -> Any:
        if (domain, service) != ("recorder", "get_history"):
            calls.append(f"{domain}.{service}")
        return await real(self, domain, service, *args, **kwargs)

    monkeypatch.setattr(ServiceRegistry, "async_call", spy)
    yield
    assert not calls, calls


@pytest.fixture(autouse=True)
def fast_params(monkeypatch: pytest.MonkeyPatch) -> Params:
    """Use FAST unless a test sets other parameters with `set_params`."""
    monkeypatch.setattr(const, "DEFAULT_PARAMS", FAST)
    return FAST


@pytest.fixture
def set_params(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Params]:
    """Override single parameters for the next hub setup."""

    def _set(**changes: Any) -> Params:
        params = replace(FAST, **changes)
        monkeypatch.setattr(const, "DEFAULT_PARAMS", params)
        return params

    return _set


def vehicle(
    device_id: str,
    label: str = "Synthetic A",
    consents: Iterable[str] = ("standard",),
    vehicle_id: str | None = None,
) -> ConfigSubentryData:
    """Subentry data of one vehicle."""
    return ConfigSubentryData(
        data={
            CONF_VEHICLE_ID: vehicle_id or f"vehicle-{label.lower().replace(' ', '-')}",
            CONF_DEVICE_ID: device_id,
            CONF_LABEL: label,
            CONF_CONSENTS: sorted(consents),
        },
        subentry_type=SUBENTRY_VEHICLE,
        title=label,
        unique_id=None,
    )


async def until(
    hass: HomeAssistant, condition: Callable[[], Any], limit: float = 20
) -> None:
    """Wait for a condition that a thread or the event loop makes true."""
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "condition not reached"
        await asyncio.sleep(0.01)
        await hass.async_block_till_done()


async def setup_hub(
    hass: HomeAssistant,
    vehicles: Iterable[ConfigSubentryData] = (),
    options: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
) -> MockConfigEntry:
    """Set up a hub entry and wait until it has stored its start or has failed."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data=data if data is not None else {CONF_HUB_UUID: "hub-synthetic"},
        options=options or {},
        subentries_data=list(vehicles),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.activated or runtime.monitor.error_reason)
    if not runtime.monitor.error_reason:
        await flushed(hass, entry)  # vehicles and bindings are stored
    return entry


async def flushed(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Wait until the queue is written."""
    runtime = entry.runtime_data
    await hass.async_block_till_done()
    await until(
        hass,
        lambda: (
            runtime.queue.qsize() == 0
            and not runtime.writer.status.pending_controls
            and runtime.writer.status.stored + runtime.writer.status.lost
            >= runtime.capture.received - runtime.capture.dropped
        ),
    )


async def evaluated(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Wait for a run that has read everything the start has stored.

    The first run may read before the writer has stored the bindings; the
    second one follows after the debounce, which no test waits for.
    """
    evaluator = entry.runtime_data.evaluator
    await flushed(hass, entry)
    await until(
        hass,
        lambda: (
            evaluator.published_run and evaluator._task.done() and not evaluator._again
        ),
    )
    first = evaluator.published_run
    evaluator.async_schedule()
    await until(
        hass, lambda: evaluator.published_run > first and evaluator._task.done()
    )


async def rows(
    hass: HomeAssistant, entry: MockConfigEntry, sql: str, *args: Any
) -> list:
    """Read through the writer thread, never from the event loop (DBS-09)."""
    await flushed(hass, entry)
    return await entry.runtime_data.async_query(
        lambda db: db.conn.execute(sql, args).fetchall()
    )
