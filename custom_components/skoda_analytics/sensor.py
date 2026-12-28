"""Status entities (OPS-04, OPS-05) and domain sensors (ANA-06, 07, 09 to 11)."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    EVENT_CORE_CONFIG_UPDATE,
    PERCENTAGE,
    UnitOfEnergy,
    UnitOfEnergyDistance,
    UnitOfLength,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from . import SkodaAnalyticsConfigEntry, segments
from .const import (
    CONF_HUB_UUID,
    CONF_LABEL,
    CONF_VEHICLE_ID,
    CONF_WALLBOX,
    DOMAIN,
    TITLE,
)
from .corrections import Shares, shares
from .db import now_us
from .energy_model import Coefficient, HubEnergy, Learned, PeriodEnergy, VehicleEnergy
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
    PeriodValue,
    PublishedSegment,
    compute_periods,
    windows,
)
from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# Per period and "total": the sums of the running one and of the one before.
type EnergySums = dict[str, tuple[PeriodEnergy, PeriodEnergy | None]]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SkodaAnalyticsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hub status, and per vehicle its source status and domain sensors."""
    runtime = entry.runtime_data
    async_add_entities([RecordingStatus(runtime)])
    wallbox = bool(entry.options.get(CONF_WALLBOX))
    if wallbox:  # ANA-09.2
        async_add_entities([UnassignedWallboxSensor(runtime)])
    views = []
    for subentry in runtime.vehicle_subentries():
        view = VehicleView(hass, runtime, subentry.data[CONF_VEHICLE_ID])
        views.append(view)
        async_add_entities(
            [SourceStatus(runtime, subentry), *domain_sensors(view, subentry, wallbox)],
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


def _hub_device(hub: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, hub)}, name=TITLE, entry_type=DeviceEntryType.SERVICE
    )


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
        self._attr_device_info = _hub_device(hub)

    def _compute(self) -> tuple[str, dict[str, Any]]:
        monitor = self._runtime.monitor
        last = monitor.writer_status.last_commit_at
        return monitor.recording, {
            "last_commit": datetime.fromtimestamp(last / 1e6, UTC).isoformat()
            if last
            else None,
            "action_needed": monitor.action_needed,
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
        self.energy: EnergySums | None = None  # of the same run as the above
        self.learned: Learned | None = None  # as `energy`
        self.shares: Shares | None = None  # of the logbook: total, month, year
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
        retry = True
        while self._again:
            self._again = False
            try:
                await self._async_load()
            except Exception:  # noqa: BLE001 - keep the last values (OPS-05)
                _LOGGER.debug("Reading the published rows failed", exc_info=True)
                if not retry:
                    return
                # Once more: the next publication may be hours away.
                retry, self._again = False, True
                await asyncio.sleep(self.runtime.params.retry_backoff_min)
        for sensor in self.sensors:
            if sensor.hass is not None and sensor.entity_id:
                sensor.async_write_ha_state()

    async def _async_load(self) -> None:
        runtime, vehicle = self.runtime, self.vehicle
        limit = runtime.params.eval_page_rows
        # the run and the first page in one job: together they are consistent
        before, page = await runtime.async_query(
            lambda db: (
                read_input_state(db),
                read_published_page(db, vehicle, 0, limit),
            )
        )
        rows: list[PublishedRow] = page
        while len(page) == limit:
            after = rows[-1].segment_id
            page = await runtime.async_query(
                lambda db, a=after: read_published_page(db, vehicle, a, limit)
            )
            rows += page
        tz = dt_util.get_default_time_zone()
        now = now_us()
        ever, evidence = await runtime.async_query(
            lambda db: mileage_evidence(db, vehicle, windows(now, tz))
        )
        state = await runtime.async_query(read_input_state)
        run = 0 if state is None else state.published_run
        if run != (0 if before is None else before.published_run):
            self._again = True  # published meanwhile: the rows may be mixed
            return
        if not rows and not (ever and run):
            self.unit = self.totals = self.last = self.periods = None
            self.energy = self.learned = self.shares = None
            return
        # Home Assistant's statistics keep the unit of the first number: never
        # a number without its unit.
        if rows:
            unit = max(rows, key=lambda r: (r.start_hi, r.segment_id)).unit
        else:
            unit = (
                await runtime.async_query(lambda db: read_mileage_unit(db, vehicle))
                or "km"
            )
        mine = [r for r in rows if r.unit == unit]
        totals = {
            "known_distance": sum(r.distance for r in mine),
            "unexplained_distance": sum(
                r.distance for r in mine if r.cls == segments.UNALLOCATED
            ),
            "detected_sections": sum(r.cls in MOVEMENT for r in mine),
        }
        done = [r for r in mine if r.cls in MOVEMENT and r.state != segments.OPEN]
        periods = compute_periods(
            [
                PublishedSegment(r.cls, r.source, r.distance, r.start_lo, r.start_hi)
                for r in mine
            ],
            evidence,
            now,
            tz,
        )
        energy = await self._async_energy(run, periods, now)
        kinds = (periods.periods[p].current for p in ("month", "year"))
        spans = [(0.0, math.inf), *((_us(p.start), _us(p.end)) for p in kinds)]
        books = runtime.logbooks
        self.shares = await runtime.async_query(
            lambda db: shares(books.get(db, vehicle).rows, unit, spans)
        )
        self.energy, self.learned = energy or (None, None)
        self.unit, self.totals, self.periods = unit, totals, periods
        self.last = max(done, key=lambda r: r.end_hi or 0) if done else None
        if self._timer is not None:
            self._timer()
        self._timer = async_track_point_in_utc_time(
            self.hass, self.async_update, self.periods.next_rollover
        )

    async def _async_energy(
        self, run: int, periods: PeriodResult, now: int
    ) -> tuple[EnergySums, Learned] | None:
        """The energy of the loaded rows; None shows no energy, never 0.

        Only a result of the same run counts (ANA-08.6), only with a capacity
        (ENE-31.2). Each sum reads every row, hence the executor.
        """
        result = self.runtime.energy
        if result is None or result.run_id != run:
            return None
        energy = result.vehicles.get(self.vehicle)
        if energy is None or self.runtime.capacity(self.vehicle) is None:
            return None
        try:
            return await self.hass.async_add_executor_job(
                lambda: (_energy_sums(energy, periods), energy.learned(now))
            )
        except Exception as err:  # noqa: BLE001 - distances stay (ANA-08.7)
            _LOGGER.warning("Summing the energy failed: %s", type(err).__name__)
            return None

    @callback
    def async_stop(self) -> None:
        """Cancel the rollover timer."""
        if self._timer is not None:
            self._timer()
            self._timer = None


def _us(at: datetime) -> int:
    return (at - _EPOCH) // timedelta(microseconds=1)


def _energy_sums(energy: VehicleEnergy, periods: PeriodResult) -> EnergySums:
    def sums(value: PeriodValue) -> PeriodEnergy:
        start, end = _us(value.start), _us(value.end)
        return energy.period(start, end, value.known_distance is not None)

    return {"total": (energy.total(), None)} | {
        name: (sums(pair.current), sums(pair.previous))
        for name, pair in periods.periods.items()
    }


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


# ------------------------------------------------------ energy sensors (ANA-09)

# Sensor key to the quantity of `PeriodEnergy`.
ENERGY_QUANTITIES = {
    "driving_energy": "driving",
    "charging_energy": "charging",
    "consumption": "consumption",
    "standby_energy": "standby",
}
_ENERGY_FLAGS = ("assumed_uncharged", "start_unsettled", "provisional")


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


class EnergySensor(_DomainSensor):
    """Driving, charging or standby energy or consumption, in total or a period.

    Never `total_increasing`: a later charge or import may lower a value
    (ANA-09.4).
    """

    _attr_suggested_display_precision = 1

    def __init__(
        self, view: VehicleView, subentry: ConfigSubentry, quantity: str, period: str
    ) -> None:
        key = quantity if period == "total" else f"{quantity}_{period}"
        super().__init__(view, subentry, key)
        self._quantity = quantity
        self._period = period
        if quantity == "consumption":
            self._attr_device_class = SensorDeviceClass.ENERGY_DISTANCE
            self._attr_native_unit_of_measurement = (
                UnitOfEnergyDistance.KILO_WATT_HOUR_PER_100_KM
            )
            self._attr_state_class = SensorStateClass.MEASUREMENT
        else:
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_state_class = SensorStateClass.TOTAL

    def _sums(self) -> tuple[PeriodEnergy | None, PeriodEnergy | None]:
        energy = self._view.energy
        return (None, None) if energy is None else energy[self._period]

    @property
    def native_value(self) -> float | None:
        """No state without a value (ENE-30.7, 30.8)."""
        current = self._sums()[0]
        if current is None:
            return None
        return _round(getattr(current, ENERGY_QUANTITIES[self._quantity]).value)

    @property
    def last_reset(self) -> datetime | None:
        """The start of the running period of a sum."""
        periods = self._view.periods
        if (
            periods is None
            or self._period == "total"
            or self._attr_state_class != SensorStateClass.TOTAL
        ):
            return None
        return periods.periods[self._period].current.start

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Range, flags and what the value leaves out (ANA-09.1)."""
        attributes = super().extra_state_attributes
        current, previous = self._sums()
        if current is None:
            return attributes
        field = ENERGY_QUANTITIES[self._quantity]
        quantity = getattr(current, field)
        attributes |= {
            "lower_bound": _round(quantity.lo),
            "upper_bound": _round(quantity.hi),
        }
        charging = self._quantity == "charging_energy"
        standby = self._quantity == "standby_energy"
        flags = current.charging_flags if charging else current.flags
        if standby:
            flags = current.standby_flags
        attributes |= {flag: True for flag in _ENERGY_FLAGS if flag in flags}
        if previous is not None:
            attributes["previous"] = _round(getattr(previous, field).value)
        if charging:
            lo, hi = current.wallbox or (None, None)
            return attributes | {
                "wallbox_lower_bound": _round(lo),
                "wallbox_upper_bound": _round(hi),
                "charges_without_energy": current.charges_without_energy,
            }
        if standby:
            return attributes | {"time_coverage": _round(current.standby_coverage)}
        attributes["energy_coverage"] = _round(current.coverage)
        if self._quantity == "driving_energy":
            attributes["estimated_energy"] = _round(current.estimated)
            attributes["unexplained_energy"] = _round(current.unexplained)
            if current.reason is not None:
                attributes["reason"] = current.reason
        return attributes


# ------------------------------------------------------ learned values (ANA-10)


def _percent(share: float | None) -> float | None:
    return None if share is None else round(100 * share, 1)


class _LearnedSensor(_DomainSensor):
    """A value learned over many trips or charges; never a start value or 0."""

    _attr_suggested_display_precision = 1
    _attr_state_class = SensorStateClass.MEASUREMENT


class BaseConsumptionSensor(_LearnedSensor):
    """The energy per distance without the share of the starts (ENE-35)."""

    _attr_device_class = SensorDeviceClass.ENERGY_DISTANCE
    _attr_native_unit_of_measurement = UnitOfEnergyDistance.KILO_WATT_HOUR_PER_100_KM

    @property
    def native_value(self) -> float | None:
        """No state before it is learned (ANA-10.1)."""
        learned = self._view.learned
        if learned is None or not learned.current.base.learned:
            return None
        return _round(100 * learned.current.base.value)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Uncertainty, energy per start and the latest change (ANA-10.3)."""
        attributes = super().extra_state_attributes
        if (learned := self._view.learned) is None:
            return attributes

        def start(key: str, one: Coefficient) -> dict[str, Any]:
            return {
                key: _round(one.value),
                f"{key}_uncertainty": _round(one.uncertainty),
                f"{key}_state": "learned" if one.learned else "uncertain",
            }

        model = learned.current
        attributes |= {
            "uncertainty": _round(100 * model.base.uncertainty),
            "intervals": model.intervals,
            **start("start_energy", model.start),
            **start("cold_energy", model.cold),
            "changes_examined": learned.examined,
        }
        if learned.changes:
            change = learned.changes[-1]
            attributes |= {
                "change": "more" if change.more else "less",
                "change_begin": _utc(change.begin),
                "change_detected": _utc(change.detected),
                "change_size": _percent(change.size),
                "change_size_uncertainty": _percent(change.uncertainty),
            }
        return attributes


class ChargingEfficiencySensor(_LearnedSensor):
    """Energy into the battery per energy from the wallbox (ENE-38)."""

    _attr_native_unit_of_measurement = PERCENTAGE

    @property
    def native_value(self) -> float | None:
        """No state with too few charges (ANA-10.1)."""
        learned = self._view.learned
        return None if learned is None else _percent(learned.charging.efficiency.value)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Range, basis and a doubt about the capacity (ANA-10.4)."""
        attributes = super().extra_state_attributes
        if (learned := self._view.learned) is None:
            return attributes
        charging = learned.charging
        attributes |= {
            "lower_bound": _percent(charging.efficiency.lo),
            "upper_bound": _percent(charging.efficiency.hi),
            "charges": charging.charges,
            "wallbox_energy_full": _round(charging.wallbox_full),
        }
        if charging.capacity_doubtful:
            attributes["capacity_doubtful"] = True
        return attributes


# ------------------------------------------------------- the logbook (ANA-11)


class AssignedDistanceSensor(_DomainSensor):
    """The share of the distance that has a driver; no names (SEC-07.4)."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(
        self, view: VehicleView, subentry: ConfigSubentry, period: str
    ) -> None:
        key = "assigned_distance"
        super().__init__(
            view, subentry, key if period == "total" else f"{key}_{period}"
        )
        self._index = ("total", "month", "year").index(period)
        self._attr_entity_registry_enabled_default = period == "total"

    @property
    def native_value(self) -> float | None:
        """No state without a trip with a driver (ANA-11.3)."""
        found = self._view.shares
        share = None if found is None else found.assigned[self._index]
        return None if share is None else round(share, 1)


class WithoutDriverSensor(_DomainSensor):
    """Trips since the first one with a driver that have none (ANA-11.2)."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int | None:
        """No state without a trip with a driver."""
        found = self._view.shares
        return None if found is None else found.without_driver


class UnassignedWallboxSensor(SensorEntity):
    """Wallbox energy without a vehicle, at the hub; needs no capacity."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "unassigned_wallbox_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 1

    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime
        hub = _hub_id(runtime)
        self._attr_unique_id = f"{hub}_unassigned_wallbox_energy"
        self._attr_device_info = _hub_device(hub)

    async def async_added_to_hass(self) -> None:
        """Write again with every notice of the evaluation."""
        listeners = self._runtime.evaluator.listeners
        listeners.append(self.async_write_ha_state)
        self.async_on_remove(lambda: listeners.remove(self.async_write_ha_state))

    def _hub(self) -> HubEnergy | None:
        result = self._runtime.energy
        return None if result is None else result.hub

    @property
    def native_value(self) -> float | None:
        """The sum of W_lo of the sessions without a vehicle."""
        hub = self._hub()
        return None if hub is None else _round(hub.unassigned.value)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Range, view state and the energy outside of sessions (ANA-09.1)."""
        attributes = {"view": self._runtime.evaluator.view}
        if (hub := self._hub()) is None:
            return attributes
        return attributes | {
            "lower_bound": _round(hub.unassigned.lo),
            "upper_bound": _round(hub.unassigned.hi),
            "energy_outside_sessions": _round(hub.outside),
        }


def _utc(us: int | None) -> datetime | None:
    return None if us is None else datetime.fromtimestamp(us / 1e6, UTC)


def domain_sensors(
    view: VehicleView, subentry: ConfigSubentry, wallbox: bool
) -> list[SensorEntity]:
    """The domain sensors of one vehicle."""
    result: list[SensorEntity] = [
        TotalSensor(view, subentry, key) for key in QUANTITIES
    ]
    result.append(LastTripSensor(view, subentry, "last_trip"))
    result += [
        PeriodSensor(view, subentry, quantity, period)
        for quantity in QUANTITIES
        for period in GRANULARITIES
    ]
    result += [
        EnergySensor(view, subentry, quantity, period)
        for quantity in ENERGY_QUANTITIES
        for period in ("total", *GRANULARITIES)
    ]
    result.append(BaseConsumptionSensor(view, subentry, "base_consumption"))
    result += [
        AssignedDistanceSensor(view, subentry, period)
        for period in ("total", "month", "year")
    ]
    result.append(WithoutDriverSensor(view, subentry, "trips_without_driver"))
    if wallbox:  # ANA-10.4
        result.append(ChargingEfficiencySensor(view, subentry, "charging_efficiency"))
    return result
