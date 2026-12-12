"""Škoda Analytics: passive recorder for Škoda vehicles.

Phase 0 skeleton: the hub config entry loads and unloads without doing
anything. The runtime object, writer and database follow with Recorder 0.1
(docs/specification.md, chapters 2 to 9).
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the hub."""
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the hub."""
    return True
