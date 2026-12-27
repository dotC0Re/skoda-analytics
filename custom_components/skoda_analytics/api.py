"""Read API of the interface over the Home Assistant WebSocket (LOG-04, LOG-05).

Commands only read, only for administrators, and never log what they carry.
The live state comes from memory, so it is available during a backup pause and
after a writer error (D-50); everything else is one read job in the writer
thread (`views.py`). The energy of the published run is memory too and is taken
on the event loop for each job (ANA-08.6).
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from datetime import date
from functools import wraps
from typing import TYPE_CHECKING, Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.const import EVENT_CORE_CONFIG_UPDATE, STATE_ON
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from . import views
from .const import CONF_LABEL, CONF_VEHICLE_ID, CONF_WALLBOX, DOMAIN
from .db import Database, now_us
from .evaluation import ISSUE_FAILED
from .monitor import signal_status
from .runtime import NoWriter, WriterPaused
from .views import Context, ReadError, Request

if TYPE_CHECKING:
    from .runtime import Runtime

# Fixed texts: a message never repeats the input (LOG-04).
ERRORS: Final = {
    "not_loaded": "The hub is not set up",
    "not_found": "Unknown vehicle",
    "invalid_format": "Invalid value",
    "revision_changed": "The data has changed",
    "paused": "Paused for a backup",
    "no_writer": "The recorder is stopped",
    "timeout": "No answer in time",
}
READ_WAIT: Final = 10.0  # seconds for one read job
_YEARS: Final = range(1990, 2200)

_TEXT = vol.All(str, vol.Length(max=64))
_PERIOD: Final = {
    vol.Required("vehicle"): _TEXT,
    vol.Required("granularity"): _TEXT,
    vol.Optional("date"): _TEXT,
}
_PAGED: Final = {
    **_PERIOD,
    vol.Optional("revision"): _TEXT,
    vol.Optional("cursor"): _TEXT,
}

type Connection = websocket_api.ActiveConnection
type Handler = Callable[[HomeAssistant, Hub, dict[str, Any]], Awaitable[dict[str, Any]]]


class Hub:
    """The API's link to the running hub; it outlives a reload (LOG-05)."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.runtime: Runtime | None = None
        self.token = b""
        self._published: tuple[int, int | None] = (0, None)
        self._followers: dict[tuple[Connection, int], dict[str, Any]] = {}
        hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, self._on_change)

    # -- the running hub ----------------------------------------------------
    @callback
    def attach(self, runtime: Runtime) -> CALLBACK_TYPE:
        """Follow a hub that was set up; the result ends it."""
        self.runtime = runtime
        self.token = secrets.token_bytes(32)
        self._published = _publication(runtime)
        unsub = async_dispatcher_connect(
            self.hass, signal_status(runtime.entry.entry_id), self._on_change
        )
        runtime.evaluator.listeners.append(self._on_change)
        self._on_change()

        @callback
        def detach() -> None:
            unsub()
            runtime.evaluator.listeners.remove(self._on_change)
            self.runtime = None
            self._on_change()

        return detach

    def live(self) -> dict[str, Any]:
        """The live state, from memory only."""
        runtime = self.runtime
        writer = runtime.writer if runtime else None
        return {
            "loaded": runtime is not None,
            "recording": runtime.monitor.recording if runtime else None,
            "paused": writer is not None and writer.paused.is_set(),
            "view": runtime.evaluator.view if runtime else None,
            "time_zone": self.hass.config.time_zone,
        }

    # -- subscriptions ------------------------------------------------------
    @callback
    def follow(self, connection: Connection, msg_id: int) -> None:
        """Send the live state now and after every change."""
        key = (connection, msg_id)
        connection.subscriptions[msg_id] = lambda: self._followers.pop(key, None)
        connection.send_result(msg_id)
        self._followers[key] = {}
        self._send(key, self.live())

    @callback
    def _on_change(self, *_args: Any) -> None:
        published = False
        if self.runtime is not None:
            now = _publication(self.runtime)
            published, self._published = now != self._published, now
        live = self.live()
        for key in list(self._followers):
            self._send(key, live)
            if published and key in self._followers:
                self._event(key, {"type": "published"})

    @callback
    def _send(self, key: tuple[Connection, int], live: dict[str, Any]) -> None:
        if not key[0].user.is_admin:  # checked before every event (LOG-04)
            self._followers.pop(key, None)
            key[0].subscriptions.pop(key[1], None)
        elif self._followers[key] != live:
            self._followers[key] = live
            self._event(key, {"type": "live", "live": live})

    @staticmethod
    @callback
    def _event(key: tuple[Connection, int], event: dict[str, Any]) -> None:
        key[0].send_message(websocket_api.event_message(key[1], event))

    # -- requests -----------------------------------------------------------
    def vehicle(self, vehicle_id: str) -> str:
        """A configured vehicle, or `not_found`."""
        if self.runtime is None:
            raise ReadError("not_loaded")
        if vehicle_id not in {
            s.data[CONF_VEHICLE_ID] for s in self.runtime.vehicle_subentries()
        }:
            raise ReadError("not_found")
        return vehicle_id

    def request(self, msg: dict[str, Any]) -> Request:
        """The checked request for a period."""
        vehicle = self.vehicle(msg["vehicle"])
        revision, cursor = msg.get("revision"), msg.get("cursor")
        if msg["granularity"] not in views.GRANULARITIES or (
            cursor is not None and revision is None
        ):
            raise ReadError("invalid_format")
        return Request(
            vehicle,
            msg["granularity"],
            _day(msg["date"]) if "date" in msg else dt_util.now().date(),
            revision,
            None if cursor is None else _day(cursor),
        )

    async def read(self, fn: Callable[..., dict[str, Any]], *args: Any) -> Any:
        """Run one read job; a pause or a stopped writer fails at once."""
        runtime = self.runtime
        if runtime is None:
            raise ReadError("not_loaded")
        vehicles = [s.data[CONF_VEHICLE_ID] for s in runtime.vehicle_subentries()]
        ctx = Context(
            self.token,
            dt_util.get_default_time_zone(),
            now_us(),
            runtime.energy,
            frozenset(v for v in vehicles if runtime.capacity(v) is not None),
        )

        def job(db: Database) -> dict[str, Any]:
            return fn(db, ctx, *args)

        try:
            return await runtime.async_query(job, wait=READ_WAIT, patient=False)
        except WriterPaused:
            raise ReadError("paused") from None
        except NoWriter:
            raise ReadError("no_writer") from None
        except TimeoutError:
            raise ReadError("timeout") from None

    async def part(self, fn: Callable[..., dict[str, Any]], *args: Any) -> Any:
        """The database part of a response, or why it is missing (D-50)."""
        try:
            return {"data": await self.read(fn, *args), "reason": None}
        except ReadError as err:
            if err.code == "not_loaded":
                raise
            return {"data": None, "reason": err.code}


_HUB: HassKey[Hub] = HassKey(f"{DOMAIN}_api")


def _publication(runtime: Runtime) -> tuple[int, int | None]:
    """The published run and the revision of its energy (D-47).

    The evaluator raises the run after the computation, so a new run is
    announced with its energy, and a new capacity changes only the second.
    """
    energy = runtime.energy
    return runtime.evaluator.published_run, energy.revision if energy else None


def _day(text: str) -> date:
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise ReadError("invalid_format") from None
    if day.year not in _YEARS:
        raise ReadError("invalid_format")
    return day


# ------------------------------------------------------------------ commands


async def _info(hass: HomeAssistant, hub: Hub, _msg: dict[str, Any]) -> dict[str, Any]:
    if (runtime := hub.runtime) is None:
        raise ReadError("not_loaded")
    return {
        "version": runtime.version,
        "vehicles": [
            {"id": s.data[CONF_VEHICLE_ID], "label": s.data[CONF_LABEL]}
            for s in runtime.vehicle_subentries()
        ],
        "live": hub.live(),
        "database": await hub.part(views.read_head),
    }


async def _overview(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    return await hub.read(views.read_overview, hub.request(msg))


async def _trips(hass: HomeAssistant, hub: Hub, msg: dict[str, Any]) -> dict[str, Any]:
    return await hub.read(views.read_trips, hub.request(msg), _limit(hub))


async def _charges(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    return await hub.read(views.read_charges, hub.request(msg), _limit(hub))


def _limit(hub: Hub) -> int:
    assert hub.runtime is not None
    return hub.runtime.params.api_page_days


async def _model(hass: HomeAssistant, hub: Hub, msg: dict[str, Any]) -> dict[str, Any]:
    return await hub.read(views.read_model, hub.vehicle(msg["vehicle"]))


async def _quality(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    vehicle = hub.vehicle(msg["vehicle"])
    runtime = hub.runtime
    assert runtime is not None
    source, ages = runtime.monitor.vehicle_status.get(vehicle, ("unbound", {}))
    known = [age for age in ages.values() if age is not None]
    database = await hub.part(views.read_quality, vehicle)
    data = database["data"]
    missing = runtime.capacity(vehicle) is None
    if data:
        energy = data.pop("energy")
    else:
        state = views.CAPACITY_MISSING if missing else views.UNAVAILABLE
        energy = views.quality_energy() | {"energy_state": state}
    return {
        "live": hub.live(),
        "source": source,
        "report_age": min(known) if known else None,
        "wallbox": _wallbox(hass, runtime),
        "issues": _issues(hass, runtime, vehicle),
        "energy": energy | {"capacity_missing": missing},
        "database": database,
    }


def _wallbox(hass: HomeAssistant, runtime: Runtime) -> str | None:
    """`online`, `offline`, `unknown`, or None without a wallbox."""
    if not runtime.entry.options.get(CONF_WALLBOX):
        return None
    for b in runtime.bindings.values():
        if b.role == "wallbox_online":
            state = hass.states.get(b.entity_id)
            if state is None or state.state not in (STATE_ON, "off"):
                return "unknown"
            return "online" if state.state == STATE_ON else "offline"
    return "unknown"


def _issues(hass: HomeAssistant, runtime: Runtime, vehicle: str) -> list[str]:
    """Issue keys of this vehicle and of the installation (LOG-05)."""
    vehicles = {s.data[CONF_VEHICLE_ID] for s in runtime.vehicle_subentries()}
    keys = set()
    for issue in runtime.monitor.issues:
        owner = next((v for v in vehicles if issue.endswith(f"_{v}")), None)
        if owner in (None, vehicle):
            keys.add(issue if owner is None else issue.removesuffix(f"_{owner}"))
    if ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_FAILED) is not None:
        keys.add(ISSUE_FAILED)
    return sorted(keys)


COMMANDS: Final[dict[str, tuple[Handler, dict[Any, Any]]]] = {
    "info": (_info, {}),
    "overview": (_overview, _PERIOD),
    "trips": (_trips, _PAGED),
    "charges": (_charges, _PAGED),
    "model": (_model, {vol.Required("vehicle"): _TEXT}),
    "quality": (_quality, {vol.Required("vehicle"): _TEXT}),
}


def _command(name: str, handler: Handler, schema: dict[Any, Any]) -> Any:
    """One WebSocket command: administrators only, fixed error texts."""

    @websocket_api.websocket_command(
        {vol.Required("type"): f"{DOMAIN}/{name}"} | schema
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    @wraps(handler)
    async def command(
        hass: HomeAssistant, connection: Connection, msg: dict[str, Any]
    ) -> None:
        try:
            result = await handler(hass, hass.data[_HUB], msg)
        except ReadError as err:
            connection.send_error(msg["id"], err.code, ERRORS[err.code])
        else:
            connection.send_result(msg["id"], result)

    return command


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@websocket_api.require_admin
@callback
def _subscribe(
    hass: HomeAssistant, connection: Connection, msg: dict[str, Any]
) -> None:
    """Follow the live state and the publications."""
    hass.data[_HUB].follow(connection, msg["id"])


@callback
def async_setup(hass: HomeAssistant) -> None:
    """Register the commands, once per start of Home Assistant."""
    hass.data[_HUB] = Hub(hass)
    for name, (handler, schema) in COMMANDS.items():
        websocket_api.async_register_command(hass, _command(name, handler, schema))
    websocket_api.async_register_command(hass, _subscribe)


@callback
def async_attach(hass: HomeAssistant, runtime: Runtime) -> CALLBACK_TYPE:
    """Connect the API with a hub that was set up; the result ends it."""
    return hass.data[_HUB].attach(runtime)
