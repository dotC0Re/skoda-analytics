"""Status entities `recording_status` and `source_status` (OPS-04, OPS-05)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SkodaAnalyticsConfigEntry
from .const import CONF_HUB_UUID, CONF_LABEL, CONF_VEHICLE_ID, DOMAIN, TITLE
from .monitor import RECORDING_STATES, SOURCE_STATES, signal_status
from .runtime import Runtime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SkodaAnalyticsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hub status and one source status per vehicle."""
    runtime = entry.runtime_data
    async_add_entities([RecordingStatus(runtime)])
    for subentry in runtime.vehicle_subentries():
        async_add_entities(
            [SourceStatus(runtime, subentry)], config_subentry_id=subentry.subentry_id
        )


def _hub_id(runtime: Runtime) -> str:
    return runtime.entry.data.get(CONF_HUB_UUID, runtime.entry.entry_id)


class _StatusSensor(SensorEntity):
    """Enum status updated at most every PAR-21, except on a state change."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime
        self._written = 0.0

    async def async_added_to_hass(self) -> None:
        """Follow the status of the hub."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_status(self._runtime.entry.entry_id), self._on_status
            )
        )
        self._on_status()

    def _compute(self) -> tuple[str, dict[str, Any]]:
        raise NotImplementedError

    @callback
    def _on_status(self) -> None:
        state, attributes = self._compute()
        now = time.monotonic()
        changed = state != self._attr_native_value
        if not changed and (
            attributes == self._attr_extra_state_attributes
            or now - self._written < self._runtime.params.status_min_interval
        ):
            return
        self._attr_native_value = state
        self._attr_extra_state_attributes = attributes
        self._written = now
        if self.hass is not None and self.entity_id:
            self.async_write_ha_state()


class RecordingStatus(_StatusSensor):
    """Hub status: recording, backup_paused, degraded, error."""

    _attr_translation_key = "recording_status"
    _attr_options = RECORDING_STATES

    def __init__(self, runtime: Runtime) -> None:
        super().__init__(runtime)
        hub = _hub_id(runtime)
        self._attr_unique_id = f"{hub}_recording_status"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub)},
            name=TITLE,
            entry_type=DeviceEntryType.SERVICE,
        )

    def _compute(self) -> tuple[str, dict[str, Any]]:
        monitor = self._runtime.monitor
        last = monitor.writer_status.last_commit_at
        return monitor.recording, {
            "last_commit": datetime.fromtimestamp(last / 1e6, UTC).isoformat()
            if last
            else None,
            "action_needed": bool(monitor.issues),
        }


class SourceStatus(_StatusSensor):
    """Vehicle status: ok, stale, unavailable, unbound."""

    _attr_translation_key = "source_status"
    _attr_options = SOURCE_STATES

    def __init__(self, runtime: Runtime, subentry: ConfigSubentry) -> None:
        super().__init__(runtime)
        self._vehicle = subentry.data[CONF_VEHICLE_ID]
        self._attr_unique_id = f"{self._vehicle}_source_status"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vehicle)},
            name=subentry.data[CONF_LABEL],
            entry_type=DeviceEntryType.SERVICE,
        )

    def _compute(self) -> tuple[str, dict[str, Any]]:
        state, ages = self._runtime.monitor.vehicle_status.get(
            self._vehicle, ("unbound", {})
        )
        return state, {
            f"{role.split('.', 1)[1]}_age_s": age for role, age in ages.items()
        }
