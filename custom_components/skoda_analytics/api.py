"""API of the interface over the Home Assistant WebSocket (LOG-04, LOG-05).

Only for administrators, and nothing logs what the messages carry. One command
writes: `command` stores an entry of the logbook (LOG-20, SEC-07); all others
only read.
The live state comes from memory, so it is available during a backup pause and
after a writer error (D-50); everything else is one read job in the writer
thread (`views.py`). The energy of the published run is memory too and is taken
on the event loop for each job (ANA-08.6).
"""

from __future__ import annotations

import logging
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

from . import commands, logbook_rows, statistics, views
from .comparison import Selection
from .const import CONF_LABEL, CONF_VEHICLE_ID, CONF_WALLBOX, DOMAIN
from .db import Database, now_us
from .evaluator import ISSUE_FAILED
from .monitor import signal_status
from .runtime import NoWriter, WriterPaused
from .views import Context, ReadError, Request

if TYPE_CHECKING:
    from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)

# Fixed texts: a message never repeats the input (LOG-04).
ERRORS: Final = {
    "not_loaded": "The hub is not set up",
    "not_found": "Unknown or removed",
    "invalid_format": "Invalid value",
    "revision_changed": "The data has changed",
    "paused": "Paused for a backup",
    "no_writer": "The recorder is stopped",
    "timeout": "No answer in time",
    "unauthorized": "Unauthorized",
    "failed": "The database refused",
    "command_reused": "The command ID was used for another command",
    "name_taken": "Another active driver has this name",
    "driver_inactive": "The driver is inactive",
    "not_ended": "Not ended yet",
    "not_allowed": "Not possible for this target",
    "outside": "Outside the bounds",
    "overlap": "Overlaps another entry",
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

_STATISTICS: Final = {
    vol.Required("vehicle"): _TEXT,
    vol.Required("kind"): _TEXT,
    vol.Required("date"): _TEXT,
    vol.Optional("to"): _TEXT,  # the last day of a range
    vol.Optional("driver"): _TEXT,
    vol.Optional("length"): _TEXT,
}

type Connection = websocket_api.ActiveConnection
type Handler = Callable[[HomeAssistant, Hub, dict[str, Any]], Awaitable[dict[str, Any]]]


class Hub:
    """The API's link to the running hub; it outlives a reload (LOG-05)."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.runtime: Runtime | None = None
        self.token = b""
        self._published: tuple[int, int | None, int] = (0, None, 0)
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

    def ask(self, msg: dict[str, Any]) -> statistics.Ask:
        """The checked request for the statistics of a period (STA-12.3)."""
        vehicle = self.vehicle(msg["vehicle"])
        filters = [(k, msg[k]) for k in ("driver", "length") if k in msg]
        if len(filters) > 1:
            raise ReadError("invalid_format")
        ask = statistics.Ask(
            vehicle,
            msg["kind"],
            _day(msg["date"]),
            _day(msg["to"]) if "to" in msg else None,
            Selection(*filters[0]) if filters else Selection(),
            msg.get("parts"),
            msg.get("figure"),
        )
        statistics.check(ask)
        return ask

    async def read(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Run one read job; a pause or a stopped writer fails at once."""
        runtime, ctx = self._context()

        def job(db: Database) -> Any:
            return fn(db, ctx, *args)

        return await _answered(runtime.async_query(job, wait=READ_WAIT, patient=False))

    async def write(self, connection: Connection, content: dict[str, Any]) -> Any:
        """Carry out one command in its own transaction (LOG-20, SEC-07.6)."""
        user = connection.user

        def allowed() -> bool:
            # `is_admin` alone is true for an inactive owner.
            return user is not None and user.is_active and user.is_admin

        if not allowed():
            raise ReadError("unauthorized")
        checked = commands.check(content)
        runtime, ctx = self._context()

        def job(db: Database, _session: int) -> commands.Done:
            return commands.execute(db, ctx, user.id, allowed, content, checked)

        @callback
        def committed(done: commands.Done) -> None:
            if done.number > runtime.last_command:
                runtime.last_command = done.number
                runtime.evaluator.async_entries_changed(done.energy)

        try:
            done = await _answered(
                runtime.async_transaction(
                    job, wait=READ_WAIT, patient=False, committed=committed
                )
            )
        except ReadError:
            raise
        except Exception as err:  # noqa: BLE001 - the text can hold the input
            _LOGGER.warning("Storing an entry failed: %s", type(err).__name__)
            raise ReadError("failed") from None
        return done.answer

    def _context(self) -> tuple[Runtime, Context]:
        """What a job in the writer thread needs."""
        runtime = self.runtime
        if runtime is None:
            raise ReadError("not_loaded")
        vehicles = [s.data[CONF_VEHICLE_ID] for s in runtime.vehicle_subentries()]
        return runtime, Context(
            self.token,
            dt_util.get_default_time_zone(),
            now_us(),
            runtime.energy,
            frozenset(v for v in vehicles if runtime.capacity(v) is not None),
            frozenset(vehicles),
            runtime.logbooks,
        )

    async def part(self, fn: Callable[..., dict[str, Any]], *args: Any) -> Any:
        """The database part of a response, or why it is missing (D-50)."""
        try:
            return {"data": await self.read(fn, *args), "reason": None}
        except ReadError as err:
            if err.code == "not_loaded":
                raise
            return {"data": None, "reason": err.code}


_HUB: HassKey[Hub] = HassKey(f"{DOMAIN}_api")


async def _answered(job: Awaitable[Any]) -> Any:
    """The result of a job, or the code of the reason why there is none."""
    try:
        return await job
    except WriterPaused:
        raise ReadError("paused") from None
    except NoWriter:
        raise ReadError("no_writer") from None
    except TimeoutError:
        raise ReadError("timeout") from None


def _publication(runtime: Runtime) -> tuple[int, int | None, int]:
    """The published run, the revision of its energy and the last command (D-47).

    The evaluator raises the run after the computation, so a new run is
    announced with its energy, and a new capacity changes only the second.
    """
    energy = runtime.energy
    return (
        runtime.evaluator.published_run,
        energy.revision if energy else None,
        runtime.last_command,
    )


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
        "limits": {
            "items": commands.COMMAND_ITEMS,
            "name": commands.NAME_MAX,
            "note": commands.NOTE_MAX,
            "receipt": commands.RECEIPT_MAX,
        },
    }


async def _overview(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    return await hub.read(views.read_overview, hub.request(msg))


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


async def _logbook(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    request = hub.request(msg)
    return await hub.read(
        logbook_rows.read_logbook,
        request,
        _limit(hub),
        msg.get("driver"),
        msg["hidden"],
    )


async def _corrections(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    vehicle, cursor = hub.vehicle(msg["vehicle"]), msg.get("cursor")
    if cursor is not None and "revision" not in msg:
        raise ReadError("invalid_format")
    answer = await hub.read(
        logbook_rows.read_corrections, vehicle, msg.get("revision"), cursor
    )
    names = {user.id: user.name or "" for user in await hass.auth.async_get_users()}
    attention = answer.get("attention", {})
    for part in (answer["commands"], *attention.values()):
        for entry in part:
            if "user" in entry:
                entry["user"] = names.get(entry["user"], "")
    return answer


async def _charge_entries(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    return await hub.read(
        logbook_rows.read_charge_entries, hub.request(msg), _limit(hub), msg["sessions"]
    )


async def _drivers(
    hass: HomeAssistant, hub: Hub, _msg: dict[str, Any]
) -> dict[str, Any]:
    return await hub.read(logbook_rows.read_drivers)


async def _markers(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    return await hub.read(logbook_rows.read_markers, hub.vehicle(msg["vehicle"]))


async def _statistics(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    ask = hub.ask(msg)
    data = await hub.read(statistics.read, ask)
    return await hass.async_add_executor_job(statistics.statistics, data, ask)


async def _statistics_parts(
    hass: HomeAssistant, hub: Hub, msg: dict[str, Any]
) -> dict[str, Any]:
    ask = hub.ask(msg)
    data = await hub.read(statistics.read, ask)
    return await hass.async_add_executor_job(statistics.statistics_parts, data, ask)


COMMANDS: Final[dict[str, tuple[Handler, dict[Any, Any]]]] = {
    "info": (_info, {}),
    "overview": (_overview, _PERIOD),
    "model": (_model, {vol.Required("vehicle"): _TEXT}),
    "quality": (_quality, {vol.Required("vehicle"): _TEXT}),
    "logbook": (
        _logbook,
        _PAGED
        | {
            vol.Optional("driver"): _TEXT,
            vol.Optional("hidden", default=False): bool,
        },
    ),
    "corrections": (
        _corrections,
        {
            vol.Required("vehicle"): _TEXT,
            vol.Optional("revision"): _TEXT,
            vol.Optional("cursor"): vol.All(int, vol.Range(1, 1 << 62)),
        },
    ),
    "charge_entries": (
        _charge_entries,
        _PAGED | {vol.Optional("sessions", default=False): bool},
    ),
    "drivers": (_drivers, {}),
    "markers": (_markers, {vol.Required("vehicle"): _TEXT}),
    "statistics": (_statistics, _STATISTICS),
    "statistics_parts": (
        _statistics_parts,
        _STATISTICS | {vol.Required("parts"): _TEXT, vol.Required("figure"): _TEXT},
    ),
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


# Every field is accepted here and checked later: an error of this schema would
# repeat the input (SEC-07.3).
@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/command", vol.Extra: object}
)
@websocket_api.require_admin
@websocket_api.async_response
async def _write(
    hass: HomeAssistant, connection: Connection, msg: dict[str, Any]
) -> None:
    """Store one entry (LOG-20.1)."""
    content = {k: v for k, v in msg.items() if k not in ("id", "type")}
    try:
        result = await hass.data[_HUB].write(connection, content)
    except ReadError as err:
        connection.send_error(msg["id"], err.code, ERRORS[err.code])
    else:
        connection.send_result(msg["id"], result)


@callback
def async_setup(hass: HomeAssistant) -> None:
    """Register the commands, once per start of Home Assistant."""
    hass.data[_HUB] = Hub(hass)
    for name, (handler, schema) in COMMANDS.items():
        websocket_api.async_register_command(hass, _command(name, handler, schema))
    websocket_api.async_register_command(hass, _subscribe)
    websocket_api.async_register_command(hass, _write)


@callback
def async_attach(hass: HomeAssistant, runtime: Runtime) -> CALLBACK_TYPE:
    """Connect the API with a hub that was set up; the result ends it."""
    return hass.data[_HUB].attach(runtime)
