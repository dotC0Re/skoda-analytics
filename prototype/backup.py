"""Backup hooks with the level-triggered writer pause (BAK-02 to BAK-04).

Both hooks catch their own errors and never raise: an exception makes Home
Assistant abort the backup. A cancellation is not swallowed.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

DOMAIN = "skoda_analytics"
ISSUE_CONSISTENCY = "backup_consistency"

_LOGGER = logging.getLogger(__name__)


class Pausable(Protocol):
    """The part of the writer the hooks use."""

    pause_overrun: bool

    def is_alive(self) -> bool: ...
    def request_pause(self, on_paused) -> None: ...
    def release_pause(self) -> None: ...


def _consistency_issue(hass: HomeAssistant) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_CONSISTENCY,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_CONSISTENCY,
    )


async def async_pre_backup(
    hass: HomeAssistant, writer: Pausable | None, wait: float = 30.0
) -> None:
    """Pause the writer at a transaction boundary, at most `wait` seconds."""
    if writer is None or not writer.is_alive():
        return  # without an active writer the hooks have no effect
    loop = hass.loop
    confirmed = loop.create_future()

    def on_paused() -> None:  # writer thread
        loop.call_soon_threadsafe(
            lambda: confirmed.done() or confirmed.set_result(None)
        )

    try:
        writer.request_pause(on_paused)
        async with asyncio.timeout(wait):
            await confirmed
    except asyncio.CancelledError:
        writer.release_pause()
        raise
    except Exception:  # timeout or internal error: no late pause (BAK-03)
        _LOGGER.warning("Writer pause not confirmed; backup may be inconsistent")
        writer.release_pause()
        _consistency_issue(hass)


async def async_post_backup(hass: HomeAssistant, writer: Pausable | None) -> None:
    """Withdraw the request; repeated or late calls are harmless (BAK-04)."""
    if writer is None:
        return
    writer.release_pause()
    if writer.pause_overrun:
        _consistency_issue(hass)
