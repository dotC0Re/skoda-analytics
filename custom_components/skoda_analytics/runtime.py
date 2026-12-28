"""Runtime object of the hub (ARC-03): vehicles, bindings, capture, writer, status."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .adapter import Capture, ObsQueue
from .binding import (
    Binding,
    ContextInventory,
    VehicleInventory,
    bind_context,
    bind_vehicle,
)
from .const import (
    CONF_CAPACITY,
    CONF_CONSENTS,
    CONF_DB_UUID,
    CONF_DEVICE_ID,
    CONF_LABEL,
    CONF_TEMPERATURE,
    CONF_VEHICLE_ID,
    CONF_WALLBOX,
    DB_DIR,
    DB_FILE,
    SUBENTRY_VEHICLE,
    TESTED_MINOR_VERSIONS,
    Params,
)
from .db import Database, StartState, now_us
from .energy_model import EnergyResult
from .entries import Logbooks
from .evaluator import Evaluator
from .evidence import INSTALLATION_ROLES, VEHICLE_ROLES
from .history import close_interrupted
from .monitor import Monitor
from .publication import invalidate_imports
from .roles import Consent
from .writer import Activate, AddBinding, AddGap, AddVehicle, EndBinding, Writer

_LOGGER = logging.getLogger(__name__)


def db_path(hass: HomeAssistant) -> Path:
    """Location of the data set (DBS-01)."""
    return Path(hass.config.path(DB_DIR, DB_FILE))


def self_check() -> list[str]:
    """SRC-09: required public interfaces and versions; returns what failed."""
    from homeassistant.helpers import event

    failed = [
        name
        for name in ("async_track_state_change_event", "async_track_state_report_event")
        if not hasattr(event, name)
    ]
    if "unique_id" not in {f.name for f in er.RegistryEntry.__attrs_attrs__}:
        failed.append("entity_registry.unique_id")
    try:
        from homeassistant.components import backup  # noqa: F401
    except ImportError:
        failed.append("backup")
    if sqlite3.sqlite_version_info < (3, 37, 0):
        failed.append("sqlite")
    return failed


def tested_version(version: str = HA_VERSION) -> bool:
    """True if the Home Assistant minor version is in the support matrix."""
    return ".".join(version.split(".")[:2]) in TESTED_MINOR_VERSIONS


class NoWriter(RuntimeError):
    """The writer is not active; nothing can be read."""


def _close_imports(db: Database, _session: int) -> None:
    """Imports that a stop has interrupted count with what they have."""
    if close_interrupted(db):
        invalidate_imports(db)


class WriterPaused(RuntimeError):
    """A confirmed backup pause, for a caller that does not wait for its end."""


class Runtime:
    """Created with the setup of the hub, ends with its unload (ARC-03)."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        params: Params,
        integration_version: str,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.params = params
        self.version = integration_version
        self.queue = ObsQueue(params.queue_max, params.queue_bytes_max)
        self.capture = Capture(
            hass,
            self.queue,
            self,
            payload_max=params.obs_payload_max,
            heartbeat=params.report_heartbeat,
        )
        self.monitor = Monitor(hass, entry, self, params)
        self.evaluator = Evaluator(hass, self)
        self.energy: EnergyResult | None = None  # ANA-08.5, D-54
        self.logbooks = Logbooks()  # writer thread only (D-73)
        self.last_command = 0  # announced since the start; part of a publication
        self.writer: Writer | None = None
        self.start_state: StartState | None = None
        self.fatal: str | None = None
        self.activated = False
        self.activated_mono = time.monotonic()
        self.stopping = False
        self.bindings: dict[int, Binding] = {}
        self._ids: dict[tuple, int] = {}
        self._next_id = 1
        self.vehicles: dict[str, VehicleInventory] = {}
        self.context = ContextInventory()
        self.known_vehicles: dict[str, str] = {}
        self._ready: asyncio.Future[StartState] | None = None
        self._unsub: list[Callable[[], None]] = []
        self.signature: tuple = ()
        self.capacities: dict[str, float | None] = {}
        self.backup_pause_confirmed = False
        self.backup_overruns = 0
        self.versions = {
            "ha": HA_VERSION,
            "integration": integration_version,
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
            "tz": str(hass.config.time_zone),
        }

    # -- lifecycle ---------------------------------------------------------
    async def async_start(self) -> None:
        """Start the writer; activation continues in the background."""
        loop = self.hass.loop
        self._ready = loop.create_future()
        self.writer = Writer(
            loop,
            db_path(self.hass),
            self.queue,
            self.params,
            create=self.entry.data.get(CONF_DB_UUID) is None,
            expected_uuid=self.entry.data.get(CONF_DB_UUID),
            versions=self.versions,
            counters=lambda: (self.capture.received, self.capture.dropped),
            on_status=self.monitor.async_writer_status,
            on_ready=self._on_ready,
        )
        self.writer.start()
        self.monitor.async_start()
        self.entry.async_on_unload(
            self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STOP, self._async_on_stop
            )
        )
        self.entry.async_create_background_task(
            self.hass, self._async_activate(), "skoda_analytics activation"
        )

    @callback
    def _on_ready(self, start: StartState | None, err: BaseException | None) -> None:
        if self._ready is not None and not self._ready.done():
            if start is None:
                self._ready.set_exception(err or RuntimeError("writer start failed"))
            else:
                self._ready.set_result(start)

    async def _async_activate(self) -> None:
        assert self._ready is not None and self.writer is not None
        try:
            start = await self._ready
        except Exception as err:  # data set error: no recording (DBS-07)
            self.fatal = getattr(err, "reason", "unreadable")
            self.monitor.async_update()
            return
        stored_uuid = self.entry.data.get(CONF_DB_UUID)
        if stored_uuid is None:
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, CONF_DB_UUID: start.db_uuid}
            )
        elif stored_uuid != start.db_uuid:
            self.fatal = "replaced"  # unclear data set (BAK-06)
            self.writer.stop()
            self.monitor.async_update()
            return
        self.start_state = start
        self.known_vehicles = dict(start.vehicles)
        self._ids = {b.identity: b.binding_id for b in start.bindings}
        self._next_id = start.next_binding_id
        self.async_rebind(initial=True)
        self._unsub = [
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_entity_registry
            ),
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._on_device_registry
            ),
        ]
        await self._async_wait_for_sources()
        if self.stopping:
            return
        self.capture.async_snapshot(list(self.bindings))
        self.writer.submit(Activate(now_us()))
        self.activated = True
        self.activated_mono = time.monotonic()
        self.monitor.async_update()
        self.evaluator.async_pause()  # changes are followed, the first run waits
        self.evaluator.async_start(self._evaluated_entities())
        try:
            await self.async_transaction(_close_imports)
        except Exception as err:  # noqa: BLE001 - tried again at the next start
            _LOGGER.warning("Closing old imports failed: %s", type(err).__name__)
        self.evaluator.async_resume()

    def _evaluated_entities(self) -> list[str]:
        return [
            b.entity_id
            for b in self.bindings.values()
            if b.role in VEHICLE_ROLES or b.role in INSTALLATION_ROLES
        ]

    async def _async_wait_for_sources(self) -> None:
        """Snapshot when all bound sources are loaded, at most PAR-18 (CAP-04)."""
        deadline = time.monotonic() + self.params.startup_snapshot_max_wait
        while not self.stopping and time.monotonic() < deadline:
            if all(
                entry is None or entry.state is ConfigEntryState.LOADED
                for entry in self._source_entries()
            ):
                return
            await asyncio.sleep(0.5)

    def _source_entries(self) -> list[ConfigEntry | None]:
        entry_ids = {b.entry_id for b in self.bindings.values() if b.entry_id}
        entry_ids |= self.vehicle_source_entries()
        return [self.hass.config_entries.async_get_entry(e) for e in entry_ids]

    def vehicle_source_entries(self, device_id: str | None = None) -> set[str]:
        """Config entries of the bound Škoda devices."""
        devices = dr.async_get(self.hass)
        result: set[str] = set()
        for subentry in self.vehicle_subentries():
            if device_id is not None and subentry.data[CONF_DEVICE_ID] != device_id:
                continue
            if device := devices.async_get(subentry.data[CONF_DEVICE_ID]):
                result.add(device.config_entry_id)
        return result

    async def _async_on_stop(self, _event: Event) -> None:
        await self.async_stop()

    async def async_stop(self) -> None:
        """Stop accepting, flush the queue, close the session (WRT-06)."""
        if self.stopping:
            return
        self.stopping = True
        for unsub in self._unsub:
            unsub()
        self._unsub = []
        self.monitor.async_stop()
        self.evaluator.async_stop()
        self.capture.async_stop()
        if self.writer is not None:
            self.writer.stop()
            await self.hass.async_add_executor_job(
                self.writer.join, self.params.shutdown_flush + 5
            )
            if self.writer.is_alive():
                _LOGGER.warning("Writer did not end within its deadline")

    # -- vehicles and bindings ---------------------------------------------
    def vehicle_subentries(self) -> list[Any]:
        """Active vehicle subentries of the hub (ARC-02)."""
        return [
            s
            for s in self.entry.subentries.values()
            if s.subentry_type == SUBENTRY_VEHICLE
        ]

    def capacity(self, vehicle_id: str) -> float | None:
        """Usable battery capacity in kWh from the vehicle settings (ENE-31)."""
        for subentry in self.vehicle_subentries():
            if subentry.data[CONF_VEHICLE_ID] == vehicle_id:
                return subentry.data.get(CONF_CAPACITY)
        return None

    @callback
    def async_rebind(self, initial: bool = False) -> None:
        """Compute the bindings, persist changes, re-register listeners (SRC-03)."""
        if self.writer is None or self.start_state is None or self.stopping:
            return
        now = now_us()
        desired: list[Binding] = []
        vehicles: dict[str, VehicleInventory] = {}
        controls: list = []
        for subentry in self.vehicle_subentries():
            data = subentry.data
            vehicle_id = data[CONF_VEHICLE_ID]
            inventory = bind_vehicle(
                self.hass,
                vehicle_id,
                data[CONF_DEVICE_ID],
                {Consent(c) for c in data.get(CONF_CONSENTS, [])},
            )
            vehicles[vehicle_id] = inventory
            desired += inventory.bindings
            if self.known_vehicles.get(vehicle_id) != data[CONF_LABEL]:
                controls.append(AddVehicle(vehicle_id, data[CONF_LABEL]))
                self.known_vehicles[vehicle_id] = data[CONF_LABEL]
        options = self.entry.options
        context = bind_context(
            self.hass, options.get(CONF_WALLBOX, {}), options.get(CONF_TEMPERATURE, [])
        )
        desired += context.bindings

        previous = dict(self._ids)
        new_ids: dict[tuple, int] = {}
        new_bindings: dict[int, Binding] = {}
        added: list[int] = []
        for binding in desired:
            binding_id = previous.pop(binding.identity, None)
            if binding_id is None:
                binding_id = self._next_id
                self._next_id += 1
                controls.append(AddBinding(binding_id, binding, now))
                added.append(binding_id)
            new_ids[binding.identity] = binding_id
            new_bindings[binding_id] = binding
        vanished: dict[str, list[str]] = {}
        for identity, binding_id in previous.items():
            reason = self._end_reason(identity, desired, vehicles)
            controls.append(EndBinding(binding_id, now, reason))
            if reason == "vanished" and identity[1] is not None:
                vanished.setdefault(identity[1], []).append(identity[2])
        self.writer.submit(*controls)
        self._ids, self.bindings = new_ids, new_bindings
        self.vehicles, self.context = vehicles, context
        self.capture.async_set_bindings(
            new_bindings, None if initial or not self.activated else added
        )
        self.monitor.async_inventory(vanished)
        if self.activated:  # a rename keeps the binding but moves the entity
            self.evaluator.async_bindings_changed(
                self._evaluated_entities(), changed=bool(added or previous)
            )

    def _end_reason(
        self, identity: tuple, desired: list[Binding], vehicles: dict
    ) -> str:
        scope, vehicle_id, role, reg_id, unit, consent, _, attributes, _ = identity
        for binding in desired:
            if (binding.scope, binding.vehicle_id, binding.role) == (
                scope,
                vehicle_id,
                role,
            ):
                if binding.unit != unit:
                    return "unit_changed"
                if binding.entity_reg_id != reg_id:
                    return "source_changed"
                if tuple(sorted(binding.attributes)) != attributes:
                    return "consent_changed"
                return "changed"
        if scope == "vehicle" and vehicle_id not in vehicles:
            return "vehicle_removed"
        entry = er.async_get(self.hass).async_get(reg_id)
        if entry is None:
            return "vanished"
        if entry.disabled_by is not None:
            return "disabled"
        if scope == "vehicle" and role in vehicles[vehicle_id].not_consented:
            return "consent_revoked"
        return "deselected" if scope == "installation" else "unbound"

    def _context_ids(self) -> set[str]:
        """Registry IDs named in the options, bound or not (SRC-10)."""
        options = self.entry.options
        return {
            *options.get(CONF_WALLBOX, {}).values(),
            *options.get(CONF_TEMPERATURE, []),
        }

    @callback
    def _on_entity_registry(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        entity_id = event.data["entity_id"]
        relevant = any(b.entity_id == entity_id for b in self.bindings.values())
        if not relevant and (entry := er.async_get(self.hass).async_get(entity_id)):
            devices = {s.data[CONF_DEVICE_ID] for s in self.vehicle_subentries()}
            relevant = entry.device_id in devices or entry.id in self._context_ids()
        if not relevant and event.data["action"] == "update":
            old = event.data.get("old_entity_id")
            relevant = any(b.entity_id == old for b in self.bindings.values())
        if relevant:
            self.async_rebind()

    @callback
    def _on_device_registry(
        self, event: Event[dr.EventDeviceRegistryUpdatedData]
    ) -> None:
        devices = {s.data[CONF_DEVICE_ID] for s in self.vehicle_subentries()}
        if event.data["device_id"] in devices:
            self.async_rebind()

    # -- capture hooks -----------------------------------------------------
    @callback
    def on_value(self, binding_id: int, binding: Binding, value: float | None) -> None:
        """Check conspicuous values and counter resets (OPS-02)."""
        self.monitor.async_value(binding_id, binding, value)

    @callback
    def on_attributes(self, binding_id: int, binding: Binding, names: dict) -> None:
        """Attribute inventory of a vehicle binding (SRC-08)."""
        self.monitor.async_attributes(binding, names)

    @callback
    def on_loss(self, start_at: int, end_at: int, lost: int) -> None:
        """An overflow episode: gap and loss status (WRT-01, COV-02)."""
        if self.writer is not None:
            self.writer.submit(AddGap("overflow", None, start_at, end_at, lost))
        self.monitor.async_loss()

    @callback
    def add_gap(
        self, cause: str, binding_id: int | None, start_at: int, end_at: int
    ) -> None:
        """Record a gap such as a source outage (COV-02)."""
        if self.writer is not None:
            self.writer.submit(AddGap(cause, binding_id, start_at, end_at, None))

    # -- queries -----------------------------------------------------------
    async def async_query(
        self,
        fn: Callable[[Database], Any],
        wait: float = 30,
        patient: bool = True,
    ) -> Any:
        """Run a read-only query in the writer thread (DBS-09).

        `wait` counts only while the writer is not paused: jobs wait during a
        confirmed backup pause (BAK-02, ANA-05), which `backup_pause_max`
        bounds. A job that timed out before it started never runs. A caller
        that is not `patient` gets `WriterPaused` instead of waiting (LOG-04).
        """
        writer = self.writer
        if writer is None or not writer.is_alive() or self.fatal:
            raise NoWriter("no active writer")
        loop = self.hass.loop
        future: asyncio.Future = loop.create_future()
        expired = threading.Event()

        def run(db: Database) -> Any:
            if expired.is_set():
                raise TimeoutError("expired before it started")
            return fn(db)

        def done(result: Any, err: BaseException | None) -> None:
            if not future.done():
                if err is not None:
                    future.set_exception(err)
                else:
                    future.set_result(result)

        writer.query(run, done)
        deadline = loop.time() + wait
        stopped = False
        while not future.done():
            if writer.paused.is_set():
                if not patient:
                    expired.set()
                    future.cancel()
                    raise WriterPaused
                deadline = loop.time() + wait
            if stopped and not future.done():
                future.cancel()
                raise NoWriter("the writer stopped")
            # One more round: the writer may have answered before it stopped.
            stopped = not writer.is_alive()
            remaining = deadline - loop.time()
            if remaining <= 0:
                expired.set()
                future.cancel()  # a late result or error goes nowhere
                raise TimeoutError
            await asyncio.wait([future], timeout=min(remaining, 0.5))
        return future.result()

    async def async_transaction(
        self,
        fn: Callable[[Database, int], Any],
        wait: float = 300,
        patient: bool = True,
        committed: Callable[[Any], None] | None = None,
    ) -> Any:
        """Run fn(db, session_no) in one write transaction of the writer thread.

        `committed` gets the result in the event loop after the commit, also
        if the caller has stopped waiting (LOG-28.2).

        Used by the history import (HIS-05, HIS-06); waits during a backup
        pause like every write (BAK-02). The writer itself keeps running if fn
        fails; the transaction is rolled back.
        """
        writer = self.writer

        def run(db: Database) -> Any:
            assert writer is not None and writer.session_no is not None
            db.begin()
            try:
                result = fn(db, writer.session_no)
                db.commit()
            except BaseException:
                db.rollback()
                raise
            if committed is not None:
                self.hass.loop.call_soon_threadsafe(committed, result)
            return result

        return await self.async_query(run, wait, patient)
