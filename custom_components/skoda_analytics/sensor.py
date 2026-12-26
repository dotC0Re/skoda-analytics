"""Status entities (OPS-04, OPS-05) and domain sensors (ANA-06, ANA-07)."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import EVENT_CORE_CONFIG_UPDATE, UnitOfLength
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from . import SkodaAnalyticsConfigEntry, segments
from .const import CONF_HUB_UUID, CONF_LABEL, CONF_VEHICLE_ID, DOMAIN, TITLE
from .db import now_us
from .evidence import (
    PublishedRow,
    mileage_evidence,
    read_input_state,
    read_mileage_unit,
    read_published_page,
)
from .monitor import RECORDING_STATES, SOURCE_STATES, signal_status
from .periods import (
    GRANULARITIES,
    PeriodResult,
    PublishedSegment,
    compute_periods,
    windows,
)
from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SkodaAnalyticsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hub status, and per vehicle its source status and domain sensors."""
    runtime = entry.runtime_data
    async_add_entities([RecordingStatus(runtime)])
    views = []
    for subentry in runtime.vehicle_subentries():
        view = VehicleView(hass, runtime, subentry.data[CONF_VEHICLE_ID])
        views.append(view)
        async_add_entities(
            [SourceStatus(runtime, subentry), *domain_sensors(view, subentry)],
            config_subentry_id=subentry.subentry_id,
        )

    @callback
    def update(*_args: Any) -> None:
        for view in views:
            view.async_update()

    runtime.evaluator.listeners.append(update)
    entry.async_on_unload(lambda: runtime.evaluator.listeners.remove(update))
    entry.async_on_unload(hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, update))
    for view in views:
        entry.async_on_unload(view.async_stop)
    update()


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


# ----------------------------------------------- domain sensors (ANA-06, ANA-07)

MOVEMENT = (segments.CANDIDATE_TRIP, segments.COMBINED_SEGMENT)
QUANTITIES = ("known_distance", "unexplained_distance", "detected_sections")


class VehicleView:
    """Published values of one vehicle, shared by its domain sensors.

    Read from the published rows (review M5: not from the result of the last
    run in memory, which a bounded run limits to its scope and which is
    empty after a restart). Recomputed on every publication, at every period
    boundary and when the time zone changes (ANA-07); the time zone is no
    input of the runs.
    """

    def __init__(self, hass: HomeAssistant, runtime: Runtime, vehicle: str) -> None:
        self.hass = hass
        self.runtime = runtime
        self.vehicle = vehicle
        self.unit: str | None = None
        self.totals: dict[str, float | int] | None = None
        self.last: PublishedRow | None = None
        self.periods: PeriodResult | None = None
        self.sensors: list[SensorEntity] = []
        self._timer: CALLBACK_TYPE | None = None
        self._task: asyncio.Task | None = None
        self._again = False

    @callback
    def async_update(self, *_args: Any) -> None:
        """Read the published rows again, then notify the sensors."""
        if self._task is not None and not self._task.done():
            self._again = True
            return
        self._task = self.runtime.entry.async_create_background_task(
            self.hass, self._async_refresh(), "skoda_analytics vehicle view"
        )

    async def _async_refresh(self) -> None:
        self._again = True
        while self._again:
            self._again = False
            try:
                await self._async_load()
            except Exception:  # noqa: BLE001 - keep the last values (OPS-05)
                _LOGGER.debug("Reading the published rows failed", exc_info=True)
                return
        for sensor in self.sensors:
            if sensor.hass is not None and sensor.entity_id:
                sensor.async_write_ha_state()

    async def _async_load(self) -> None:
        runtime, vehicle = self.runtime, self.vehicle
        limit = runtime.params.eval_page_rows
        rows: list[PublishedRow] = []
        while True:
            after = rows[-1].segment_id if rows else 0
            page = await runtime.async_query(
                lambda db, a=after: read_published_page(db, vehicle, a, limit)
            )
            rows += page
            if len(page) < limit:
                break
        tz = dt_util.get_default_time_zone()
        now = now_us()
        ever, evidence = await runtime.async_query(
            lambda db: mileage_evidence(db, vehicle, windows(now, tz))
        )
        state = await runtime.async_query(read_input_state)
        evaluated = state is not None and state.published_run != 0
        if not rows and not (ever and evaluated):
            self.unit = self.totals = self.last = self.periods = None
            return
        # Home Assistant's statistics keep the unit of the first number: never
        # a number without its unit.
        if rows:
            self.unit = max(rows, key=lambda r: (r.start_hi, r.segment_id)).unit
        else:
            self.unit = (
                await runtime.async_query(lambda db: read_mileage_unit(db, vehicle))
                or "km"
            )
        mine = [r for r in rows if r.unit == self.unit]
        self.totals = {
            "known_distance": sum(r.distance for r in mine),
            "unexplained_distance": sum(
                r.distance for r in mine if r.cls == segments.UNALLOCATED
            ),
            "detected_sections": sum(r.cls in MOVEMENT for r in mine),
        }
        done = [r for r in mine if r.cls in MOVEMENT and r.state != segments.OPEN]
        self.last = max(done, key=lambda r: r.end_hi or 0) if done else None
        self.periods = compute_periods(
            [
                PublishedSegment(r.cls, r.source, r.distance, r.start_lo, r.start_hi)
                for r in mine
            ],
            evidence,
            now,
            tz,
        )
        if self._timer is not None:
            self._timer()
        self._timer = async_track_point_in_utc_time(
            self.hass, self.async_update, self.periods.next_rollover
        )

    @callback
    def async_stop(self) -> None:
        """Cancel the rollover timer."""
        if self._timer is not None:
            self._timer()
            self._timer = None


def _distance_unit(unit: str | None) -> str | None:
    return {"km": UnitOfLength.KILOMETERS, "mi": UnitOfLength.MILES}.get(unit or "")


class _DomainSensor(SensorEntity):
    """A domain sensor of one vehicle device (ANA-06)."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, view: VehicleView, subentry: ConfigSubentry, key: str) -> None:
        self._view = view
        self._attr_translation_key = key
        self._attr_unique_id = f"{view.vehicle}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, view.vehicle)},
            name=subentry.data[CONF_LABEL],
            entry_type=DeviceEntryType.SERVICE,
        )
        view.sensors.append(self)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Every domain sensor carries the view state (ANA-05)."""
        return {"view": self._view.runtime.evaluator.view}


class TotalSensor(_DomainSensor):
    """known_distance, unexplained_distance, detected_sections (totals)."""

    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, view: VehicleView, subentry: ConfigSubentry, key: str) -> None:
        super().__init__(view, subentry, key)
        self._key = key
        if key != "detected_sections":
            self._attr_device_class = SensorDeviceClass.DISTANCE

    @property
    def native_unit_of_measurement(self) -> str | None:
        """The unit of the mileage binding."""
        if self._key == "detected_sections":
            return None
        return _distance_unit(self._view.unit)

    @property
    def native_value(self) -> float | int | None:
        """No state until the vehicle has odometer evidence."""
        totals = self._view.totals
        return None if totals is None else totals[self._key]


class LastTripSensor(_DomainSensor):
    """End of the newest movement section that is not open."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Upper end bound of the newest section."""
        last = self._view.last
        return None if last is None else _utc(last.end_hi)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Distance, classification, boundaries and SoC; no places (ANA-06)."""
        attributes = super().extra_state_attributes
        if self._view.last is None:
            return attributes
        seg = self._view.last
        return attributes | {
            "distance": seg.distance,
            "classification": seg.cls,
            "state": seg.state,
            "source": seg.source,
            "start_lo": _utc(seg.start_lo),
            "start_hi": _utc(seg.start_hi),
            "start_basis": seg.start_basis,
            "end_lo": _utc(seg.end_lo),
            "end_hi": _utc(seg.end_hi),
            "end_basis": seg.end_basis,
            "soc_start": seg.soc_start,
            "soc_end": seg.soc_end,
            "soc_after": seg.soc_after,
        }


class PeriodSensor(_DomainSensor):
    """A quantity in the running day, ISO week, month or year (ANA-07)."""

    _attr_state_class = SensorStateClass.TOTAL

    def __init__(
        self, view: VehicleView, subentry: ConfigSubentry, quantity: str, period: str
    ) -> None:
        super().__init__(view, subentry, f"{quantity}_{period}")
        self._quantity = quantity
        self._period = period
        if quantity != "detected_sections":
            self._attr_device_class = SensorDeviceClass.DISTANCE

    @property
    def native_unit_of_measurement(self) -> str | None:
        """The unit of the mileage binding."""
        if self._quantity == "detected_sections":
            return None
        return _distance_unit(self._view.unit)

    def _pair(self) -> Any:
        periods = self._view.periods
        return None if periods is None else periods.periods[self._period]

    @property
    def native_value(self) -> float | int | None:
        """Value of the running period; no state until it has evidence."""
        pair = self._pair()
        return None if pair is None else getattr(pair.current, self._quantity)

    @property
    def last_reset(self) -> datetime | None:
        """The start of the running period."""
        pair = self._pair()
        return None if pair is None else pair.current.start

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The period, the completed one and the uncertain transitions."""
        attributes = super().extra_state_attributes
        periods = self._view.periods
        if periods is None:
            return attributes
        pair = periods.periods[self._period]
        return attributes | {
            "period_start": pair.current.start,
            "period_end": pair.current.end,
            "time_zone": periods.time_zone,
            "previous": getattr(pair.previous, self._quantity),
            "uncertain_distance": pair.current.uncertain_distance,
            "uncertain_sections": pair.current.uncertain_sections,
            "imported_distance": pair.current.imported_distance,
        }


def _utc(us: int | None) -> datetime | None:
    return None if us is None else datetime.fromtimestamp(us / 1e6, UTC)


def domain_sensors(view: VehicleView, subentry: ConfigSubentry) -> list[SensorEntity]:
    """The 16 domain sensors of one vehicle."""
    result: list[SensorEntity] = [
        TotalSensor(view, subentry, key) for key in QUANTITIES
    ]
    result.append(LastTripSensor(view, subentry, "last_trip"))
    result += [
        PeriodSensor(view, subentry, quantity, period)
        for quantity in QUANTITIES
        for period in GRANULARITIES
    ]
    return result
