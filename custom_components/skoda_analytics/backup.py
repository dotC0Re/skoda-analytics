"""Backup platform: consistent writer pause (BAK-02 to BAK-04).

Both hooks catch their own errors and never raise: an exception would make
Home Assistant abort the backup. A cancellation is not swallowed.
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)


def _runtimes(hass: HomeAssistant) -> list[Runtime]:
    return [
        entry.runtime_data
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        if isinstance(getattr(entry, "runtime_data", None), Runtime)
    ]


async def async_pre_backup(hass: HomeAssistant) -> None:
    """Pause each active writer at a transaction boundary."""
    for runtime in _runtimes(hass):
        await _async_pause(hass, runtime)


async def async_post_backup(hass: HomeAssistant) -> None:
    """Withdraw the request; repeated or late calls are harmless."""
    for runtime in _runtimes(hass):
        try:
            writer = runtime.writer
            if writer is None:
                continue
            writer.release_pause()
            if runtime.backup_pause_confirmed and not writer.status.pause_overruns > (
                runtime.backup_overruns
            ):
                runtime.monitor.async_backup_consistency(False)
            runtime.backup_pause_confirmed = False
        except Exception:
            _LOGGER.exception("Ending the backup pause failed")


async def _async_pause(hass: HomeAssistant, runtime: Runtime) -> None:
    writer = runtime.writer
    if writer is None or not writer.is_alive() or runtime.monitor.error_reason:
        return  # without an active writer the hook has no effect (BAK-02)
    loop = hass.loop
    confirmed: asyncio.Future[None] = loop.create_future()

    def on_paused() -> None:  # writer thread
        loop.call_soon_threadsafe(
            lambda: confirmed.done() or confirmed.set_result(None)
        )

    runtime.backup_pause_confirmed = False
    runtime.backup_overruns = writer.status.pause_overruns
    try:
        writer.request_pause(on_paused)
        async with asyncio.timeout(runtime.params.backup_pause_wait):
            await confirmed
    except asyncio.CancelledError:
        writer.release_pause()
        raise
    except Exception:  # timeout or internal error: no late pause (BAK-03)
        _LOGGER.warning("Writer pause not confirmed; this backup may be inconsistent")
        writer.release_pause()
        runtime.monitor.async_backup_consistency(True)
    else:
        runtime.backup_pause_confirmed = True
        runtime.monitor.async_update()
