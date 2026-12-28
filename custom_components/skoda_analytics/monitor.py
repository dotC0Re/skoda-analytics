"""Periodic check, status derivation and repair issues (OPS-01 to OPS-05, SRC-08).

Runs in the event loop. Durations use the monotonic clock; each condition
raises its repair issue once and removes it on recovery (OPS-03).
"""

from __future__ import annotations

import shutil
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

from .const import (
    CONF_CAPACITY,
    CONF_LABEL,
    CONF_VEHICLE_ID,
    CONF_WALLBOX,
    DOMAIN,
    Params,
)
from .db import now_us
from .roles import EXCLUDED_ATTRIBUTES, RESTORED, STANDARD_ATTRIBUTES, VEHICLE_ROLES
from .writer import WriterStatus

if TYPE_CHECKING:
    from .binding import Binding
    from .runtime import Runtime

RECORDING_STATES = ["recording", "backup_paused", "degraded", "error"]
SOURCE_STATES = ["ok", "stale", "unavailable", "unbound"]
CORE_ROLES = sorted(spec.role for spec in VEHICLE_ROLES.values() if spec.core)
_ALLOWED_BY_ROLE = {spec.role: spec.attributes for spec in VEHICLE_ROLES.values()}
CAPACITY_ISSUE = "capacity_missing"  # ENE-31.2
# Issues that report something without anything to do about it: no
# `action_needed`, which would silence the notification for real faults.
NOTICES = (
    CAPACITY_ISSUE,
    "untested_version",
    "unknown_roles",
    "unknown_attributes",
    "odometer_decrease",
    "counter_reset",
)
# Texts per group of errors that stop the recording; others: damaged (OPS-03).
_REASONS = {
    "missing": "writer_error_missing",
    "replaced": "writer_error_replaced",
    "foreign": "writer_error_replaced",
    "schema": "writer_error_version",
    "sqlite_version": "writer_error_version",
    "unreadable": "writer_error_unreadable",
    "pragmas": "writer_error_unreadable",
    "migration": "writer_error_migration",
    "hanging": "writer_error_stopped",
    "stopped": "writer_error_stopped",
    "internal": "writer_error_stopped",
}


def signal_status(entry_id: str) -> str:
    """Dispatcher signal for status changes of one hub."""
    return f"{DOMAIN}_status_{entry_id}"


@callback
def async_delete_capacity_issues(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """For a hub that is removed or disabled; a reload keeps them."""
    for subentry in entry.subentries.values():
        vehicle = subentry.data.get(CONF_VEHICLE_ID)
        ir.async_delete_issue(hass, DOMAIN, f"{CAPACITY_ISSUE}_{vehicle}")


def _bad_state(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    if state is None:
        return True
    return state.state in (
        STATE_UNAVAILABLE,
        STATE_UNKNOWN,
    ) and not state.attributes.get(RESTORED)


class Monitor:
    """Derives the status and keeps the repair issues of one hub."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, runtime: Runtime, params: Params
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.runtime = runtime
        self.params = params
        self.writer_status = WriterStatus()
        self.recording = "recording"
        self.error_reason: str | None = None
        self.vehicle_status: dict[str, tuple[str, dict[str, int | None]]] = {}
        self.free_bytes: int | None = None
        self.consistency_risk = False
        self._issues: dict[str, tuple] = {}
        self._since: dict[str, float] = {}
        self._outage: dict[str, int] = {}
        self._last_loss: float | None = None
        self._paused_at = float("-inf")  # last check that saw a backup pause
        self._seen_lost = 0
        self._seen_dropped = 0
        self._seen_overruns = 0
        self._last_values: dict[int, float] = {}
        self._events: dict[tuple[str, str | None], float] = {}  # when seen last
        self._vanished: dict[str, set[str]] = {}
        self._unknown_attributes: dict[str, set[str]] = {}
        self._unsub: Any = None

    # -- lifecycle ---------------------------------------------------------
    @callback
    def async_start(self) -> None:
        """Start the periodic check (OPS-01)."""
        from .runtime import tested_version

        self._issue("untested_version", not tested_version())
        self._unsub = async_track_time_interval(
            self.hass,
            self._async_timer,
            timedelta(seconds=self.params.ops_interval),
            cancel_on_shutdown=True,
        )

    @callback
    def async_stop(self) -> None:
        """Stop the periodic check and remove the issues of this hub.

        The capacity issue of an active vehicle stays: deleting it would
        forget that the user has ignored it (ENE-31.2).
        """
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        keep = {
            f"{CAPACITY_ISSUE}_{s.data[CONF_VEHICLE_ID]}"
            for s in self.runtime.vehicle_subentries()
            if s.data.get(CONF_CAPACITY) is None
        }
        for issue_id in self._issues.keys() - keep:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        self._issues.clear()

    async def _async_timer(self, _now: Any) -> None:
        await self.async_tick()

    async def async_tick(self) -> None:
        """One periodic check: storage, then all conditions."""
        path = self.hass.config.path()
        try:
            usage = await self.hass.async_add_executor_job(shutil.disk_usage, path)
        except OSError:
            self.free_bytes = None
        else:
            self.free_bytes = usage.free
        self.async_update()

    # -- issues ------------------------------------------------------------
    def _issue(
        self,
        key: str,
        active: bool,
        vehicle: str | None = None,
        placeholders: dict[str, str] | None = None,
        text: str | None = None,
    ) -> None:
        issue_id = f"{key}_{vehicle}" if vehicle else key
        if not active:
            if self._issues.pop(issue_id, None) is not None:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        values = dict(placeholders or {})
        signature = (text, *sorted(values.items()))
        if self._issues.get(issue_id) == signature:
            return
        self._issues[issue_id] = signature
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            config_entry_id=self.entry.entry_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR
            if key in ("writer_error", "storage_low")
            else ir.IssueSeverity.WARNING,
            translation_key=text or key,
            translation_placeholders=values,
        )

    def _held(self, key: str, condition: bool, now: float) -> float:
        if condition:
            return now - self._since.setdefault(key, now)
        self._since.pop(key, None)
        return 0.0

    @property
    def issues(self) -> list[str]:
        """IDs of the active issues of this hub."""
        return sorted(self._issues)

    @property
    def action_needed(self) -> bool:
        """Whether something is wrong; a mere notice is no fault."""
        return any(not i.startswith(NOTICES) for i in self._issues)

    # -- inputs ------------------------------------------------------------
    @callback
    def async_writer_status(self, status: WriterStatus) -> None:
        """Immutable snapshot from the writer thread."""
        self.writer_status = status
        if status.pause_overruns > self._seen_overruns:
            self._seen_overruns = status.pause_overruns
            self.consistency_risk = True  # BAK-04
        self.async_update()

    @callback
    def async_backup_consistency(self, risk: bool) -> None:
        """Result of a backup pause (BAK-03, BAK-04)."""
        self.consistency_risk = risk
        self.async_update()

    @callback
    def async_loss(self) -> None:
        """A loss happened (WRT-01)."""
        self._last_loss = time.monotonic()
        self.async_update()

    @callback
    def async_inventory(self, vanished: dict[str, list[str]]) -> None:
        """Binding results: unknown, unclear and vanished roles (SRC-03, SRC-08)."""
        for vehicle_id, roles in vanished.items():
            self._vanished.setdefault(vehicle_id, set()).update(roles)
        bound = {(b.vehicle_id, b.role) for b in self.runtime.bindings.values()}
        for vehicle_id, roles in self._vanished.items():
            roles -= {role for v, role in bound if v == vehicle_id}
        self.async_update()

    @callback
    def async_attributes(self, binding: Binding, names: dict[str, str]) -> None:
        """New attributes of a vehicle role: names and types only (SRC-08)."""
        known = (
            STANDARD_ATTRIBUTES
            | EXCLUDED_ATTRIBUTES
            | _ALLOWED_BY_ROLE.get(binding.role, set())
        )
        new = {f"{binding.role}: {n} ({t})" for n, t in names.items() if n not in known}
        if new and binding.vehicle_id:
            self._unknown_attributes.setdefault(binding.vehicle_id, set()).update(new)
            self.async_update()

    @callback
    def async_value(
        self, binding_id: int, binding: Binding, value: float | None
    ) -> None:
        """Conspicuous values and counter resets; raw values stay stored."""
        if value is None:
            return
        previous = self._last_values.get(binding_id)
        self._last_values[binding_id] = value
        vehicle = binding.vehicle_id
        label = self._label(vehicle)
        if binding.role == "sensor.battery_percentage":
            self._issue(
                "implausible_soc", not 0 <= value <= 100, vehicle, {"vehicle": label}
            )
        elif (
            binding.role == "sensor.mileage"
            and previous is not None
            and value < previous
        ):
            self._events["odometer_decrease", vehicle] = time.monotonic()
        elif (
            binding.role == "wallbox_energy_total"
            and previous is not None
            and value < previous
        ):
            self._events["counter_reset", None] = time.monotonic()
        else:
            return
        self._update_events(time.monotonic())

    def _update_events(self, now: float) -> None:
        """A single event is reported for a while, then the issue goes."""
        for (key, vehicle), seen in list(self._events.items()):
            active = now - seen < self.params.event_hold
            if not active:
                del self._events[key, vehicle]
            label = {"vehicle": self._label(vehicle)} if vehicle else None
            self._issue(key, active, vehicle, label)

    def _label(self, vehicle_id: str | None) -> str:
        for subentry in self.runtime.vehicle_subentries():
            if subentry.data[CONF_VEHICLE_ID] == vehicle_id:
                return subentry.data[CONF_LABEL]
        return "?"

    # -- evaluation --------------------------------------------------------
    @callback
    def async_update(self) -> None:
        """Evaluate all conditions without I/O and publish the status."""
        now = time.monotonic()
        rt = self.runtime
        ws = self.writer_status
        writer = rt.writer
        params = self.params

        hanging = (
            writer is not None
            and writer.is_alive()
            and ws.fatal is None
            # Opening runs quick_check and migrations, which grow with the
            # file (DBS-07); the writer's loop has not started yet (review N6).
            and ws.state != "starting"
            and now - writer.heartbeat > params.write_stall
        )
        dead = (
            writer is not None
            and not writer.is_alive()
            and not rt.stopping
            and ws.fatal is None
            and rt.fatal is None
            and ws.state != "starting"
        )
        self.error_reason = (
            rt.fatal
            or ws.fatal
            or ("hanging" if hanging else None)
            or ("stopped" if dead else None)
        )
        self._issue(
            "writer_error",
            self.error_reason is not None,
            text=_REASONS.get(self.error_reason or ""),
        )
        self._update_events(now)

        paused = writer is not None and writer.paused.is_set()
        oldest = rt.queue.oldest_mono()
        write_error_for = self._held("write_error", ws.write_error is not None, now)
        if paused:
            self._paused_at = now
        # Waiting during a pause does not count, also right after its end.
        stall = not paused and (
            (
                oldest is not None
                and now - max(oldest, self._paused_at) > params.write_stall
            )
            or write_error_for > params.write_stall
        )
        self._issue("write_stall", stall and self.error_reason is None)

        storage_low = ws.storage_error or (
            self.free_bytes is not None and self.free_bytes < params.disk_min_free
        )
        self._issue(
            "storage_low",
            storage_low,
            placeholders={"free_mib": str((self.free_bytes or 0) // 2**20)},
        )

        if ws.lost > self._seen_lost or rt.capture.dropped > self._seen_dropped:
            self._seen_lost, self._seen_dropped = ws.lost, rt.capture.dropped
            self._last_loss = now
        loss = self._last_loss is not None and now - self._last_loss < params.loss_hold
        self._issue("data_loss", loss)
        self._issue("backup_consistency", self.consistency_risk)

        if self.error_reason is not None:
            self.recording = "error"
        elif (
            ws.write_error is not None
            or loss
            or storage_low
            or rt.queue.fill() >= params.queue_warn
        ):
            self.recording = "degraded"
        elif paused:
            self.recording = "backup_paused"
        else:
            self.recording = "recording"

        self._update_vehicles(now)
        self._update_context(now)
        async_dispatcher_send(self.hass, signal_status(self.entry.entry_id))

    def _update_vehicles(self, now: float) -> None:
        rt = self.runtime
        params = self.params
        statuses: dict[str, tuple[str, dict[str, int | None]]] = {}
        for subentry in rt.vehicle_subentries():
            vehicle = subentry.data[CONF_VEHICLE_ID]
            label = {"vehicle": subentry.data[CONF_LABEL]}
            self._issue(
                CAPACITY_ISSUE,
                subentry.data.get(CONF_CAPACITY) is None,
                vehicle,
                label,
            )
            inventory = rt.vehicles.get(vehicle)
            core = {
                b.role: (bid, b)
                for bid, b in rt.bindings.items()
                if b.vehicle_id == vehicle and b.core
            }
            unbound = inventory is not None and len(core) < len(CORE_ROLES)
            entries = [
                self.hass.config_entries.async_get_entry(e)
                for e in rt.vehicle_source_entries(subentry.data["device_id"])
            ]
            unavailable = not unbound and (
                not entries
                or any(
                    e is None or e.state is not ConfigEntryState.LOADED for e in entries
                )
                or any(_bad_state(self.hass, b.entity_id) for _, b in core.values())
            )
            missing_for = self._held(f"missing_{vehicle}", unbound, now)
            unavailable_for = self._held(f"unavailable_{vehicle}", unavailable, now)
            outage = unavailable_for > params.source_grace
            self._issue(
                "source_unavailable",
                rt.activated and (outage or missing_for > params.source_grace),
                vehicle,
                label,
            )
            if outage and vehicle not in self._outage:
                self._outage[vehicle] = now_us() - round(unavailable_for * 1e6)
            elif not unavailable and vehicle in self._outage:
                start = self._outage.pop(vehicle)
                for bid, _ in core.values():
                    rt.add_gap("source_outage", bid, start, now_us())

            ages: dict[str, int | None] = {}
            silent = False
            for role in CORE_ROLES:
                if role not in core:
                    ages[role] = None
                    continue
                bid = core[role][0]
                last = max(rt.capture.last_seen.get(bid, 0.0), rt.activated_mono)
                ages[role] = round(now - last) if bid in rt.capture.last_seen else None
                limit = (
                    params.silence_regular
                    if bid in rt.capture.regular
                    else params.silence_default
                )
                silent |= rt.activated and now - last > limit
            self._issue("silence", silent and not unavailable, vehicle, label)

            if unbound:
                state = "unbound"
            elif outage:
                state = "unavailable"
            elif silent:
                state = "stale"
            else:
                state = "ok"
            statuses[vehicle] = (state, ages)

            if inventory is not None:
                self._issue(
                    "unknown_roles",
                    bool(inventory.unknown),
                    vehicle,
                    {**label, "roles": ", ".join(sorted(inventory.unknown))},
                )
                self._issue(
                    "unclear_binding",
                    bool(inventory.suspended),
                    vehicle,
                    {**label, "entities": ", ".join(sorted(inventory.suspended))},
                )
            vanished = self._vanished.get(vehicle, set())
            self._issue(
                "vanished_roles",
                bool(vanished),
                vehicle,
                {**label, "roles": ", ".join(sorted(vanished))},
            )
            attributes = self._unknown_attributes.get(vehicle, set())
            self._issue(
                "unknown_attributes",
                bool(attributes),
                vehicle,
                {**label, "attributes": ", ".join(sorted(attributes))},
            )
        self.vehicle_status = statuses

    def _update_context(self, now: float) -> None:
        rt = self.runtime
        wallbox = rt.entry.options.get(CONF_WALLBOX, {})
        if "wallbox_energy_total" in wallbox:
            counter = [
                b for b in rt.bindings.values() if b.role == "wallbox_energy_total"
            ]
            bad = not counter or _bad_state(self.hass, counter[0].entity_id)
            # A source may keep its last values during an outage (SRC-11).
            for b in rt.bindings.values():
                if b.role == "wallbox_online":
                    state = self.hass.states.get(b.entity_id)
                    bad = bad or state is None or state.state != STATE_ON
        else:
            bad = False
        bad_for = self._held("wallbox", bad, now)
        self._issue(
            "wallbox_unavailable", rt.activated and bad_for > self.params.source_grace
        )
        self._issue(
            "context_unavailable",
            bool(rt.context.unavailable),
            placeholders={"roles": ", ".join(sorted(set(rt.context.unavailable)))},
        )
