"""Škoda Analytics: passive recorder and analytics for Škoda vehicles.

The hub config entry owns the data set, the writer and the runtime object;
vehicles are config subentries (ARC-02, ARC-03).
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from . import api, const, panel
from .const import CONF_CAPACITY, CONF_HISTORY_LOCATION, DOMAIN
from .monitor import async_delete_capacity_issues
from .runtime import Runtime, self_check

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type SkodaAnalyticsConfigEntry = ConfigEntry[Runtime]


def _signature(entry: ConfigEntry) -> tuple:
    """Configuration that requires new bindings: options and vehicles.

    The historical location consent changes no binding (HIS-07), the battery
    capacity none either (ENE-31.3).
    """
    return (
        repr(sorted(entry.options.items())),
        tuple(
            sorted(
                (
                    s.subentry_id,
                    repr(
                        sorted(
                            (k, v)
                            for k, v in s.data.items()
                            if k not in (CONF_HISTORY_LOCATION, CONF_CAPACITY)
                        )
                    ),
                )
                for s in entry.subentries.values()
            )
        ),
    )


def _capacities(entry: ConfigEntry) -> dict[str, float | None]:
    return {s.subentry_id: s.data.get(CONF_CAPACITY) for s in entry.subentries.values()}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the read API once; it answers `not_loaded` without a hub."""
    api.async_setup(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: SkodaAnalyticsConfigEntry
) -> bool:
    """Set up the hub: self-check, writer, capture, status entities."""
    if failed := self_check():
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="self_check_failed",
            translation_placeholders={"failed": ", ".join(failed)},
        )
    integration = await async_get_integration(hass, DOMAIN)
    runtime = Runtime(hass, entry, const.DEFAULT_PARAMS, str(integration.version))
    runtime.signature = _signature(entry)
    runtime.capacities = _capacities(entry)
    entry.runtime_data = runtime
    await runtime.async_start()
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        entry.async_on_unload(entry.add_update_listener(_async_update_listener))
        entry.async_on_unload(api.async_attach(hass, runtime))
        await panel.async_register(hass, runtime.version)
    except BaseException:
        await runtime.async_stop()  # no writer stays behind (WRT-06)
        raise
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: SkodaAnalyticsConfigEntry
) -> None:
    """Reload on changed options or vehicles; not on data written by the runtime.

    A new capacity only computes the energy again (ENE-31.3).
    """
    runtime = entry.runtime_data
    if runtime.signature != _signature(entry):
        await hass.config_entries.async_reload(entry.entry_id)
    elif runtime.capacities != (capacities := _capacities(entry)):
        runtime.capacities = capacities
        runtime.monitor.async_update()  # the repair issue of ENE-31.2
        runtime.evaluator.async_capacity_changed()


async def async_unload_entry(
    hass: HomeAssistant, entry: SkodaAnalyticsConfigEntry
) -> bool:
    """Unload the hub: stop accepting, flush, close the session (WRT-06)."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.async_stop()
    if entry.disabled_by:  # a reload keeps the page open (LOG-06)
        panel.async_remove(hass)
        async_delete_capacity_issues(hass, entry)
    return unloaded


async def async_remove_entry(
    hass: HomeAssistant, entry: SkodaAnalyticsConfigEntry
) -> None:
    """Remove the page with the hub; the data set stays (SEC-04)."""
    panel.async_remove(hass)
    async_delete_capacity_issues(hass, entry)
