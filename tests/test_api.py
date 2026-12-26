"""Read API: rights, contents, revisions and live state (LOG-04, LOG-05).

T-LOG-03, T-LOG-05, T-LOG-07, T-LOG-10 and T-LOG-11. All rows are synthetic.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.skoda_analytics import api, backup, views
from custom_components.skoda_analytics.const import CONF_VEHICLE_ID, DOMAIN
from custom_components.skoda_analytics.evaluation import Evaluator, config_hash
from custom_components.skoda_analytics.evidence import read_bindings

from .conftest import flushed, setup_hub, until, vehicle
from .synthetic import VIN_A, VIN_B, add_skoda_vehicle

TZ = ZoneInfo("Europe/Berlin")
A, B = "vehicle-synthetic-a", "vehicle-synthetic-b"
KM = {"unit_of_measurement": "km"}
MIN, HOUR, DAY = 60_000_000, 3_600_000_000, 86_400_000_000


def us(*at: int) -> int:
    """Local time in Berlin as µs UTC."""
    moment = datetime(*at, tzinfo=TZ)
    return (moment - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def trip(hi: int, km: float, **changes: Any) -> dict[str, Any]:
    """A trip of 30 minutes with a departure report."""
    return {
        "vehicle_id": A, "class": "candidate_trip", "state": "consolidated",
        "source": "own", "unit": "km", "chain": "s:1", "start_lo": hi - 5 * MIN,
        "start_hi": hi, "start_basis": "departure_report", "end_lo": hi + 25 * MIN,
        "end_hi": hi + 30 * MIN, "end_basis": "first_poll", "flags": 0, "km": km,
    } | changes  # fmt: skip


def charge(lo: int, hi: int | None, **changes: Any) -> dict[str, Any]:
    """An AC charge at the wallbox."""
    return {
        "vehicle_id": A, "evidence_key": f"s:{lo}", "kind": "reported",
        "state": "consolidated", "mapping_version": 1, "charge_type": "ac",
        "site": "wallbox", "start_lo": lo - MIN, "start_hi": lo,
        "start_basis": "wallbox", "end_lo": hi, "end_hi": hi, "end_basis": "wallbox",
        "soc_start": 40, "soc_end": 80, "soc_gain": 40, "peak_power_kw": 10.5,
        "flags": 0, "evidence": "{}",
    } | changes  # fmt: skip


def _insert(db: Any, table: str, row: dict[str, Any]) -> None:
    db.conn.execute(
        f"INSERT INTO {table} ({', '.join(row)})"
        f" VALUES ({', '.join(':' + k for k in row)})",
        row,
    )


async def publish(
    runtime: Any,
    trips: list[dict[str, Any]],
    charges: list[dict[str, Any]] | None = None,
    counts: dict[str, Any] | None = None,
) -> None:
    """Replace the published rows like a run does; row IDs start again at 1."""

    def write(db: Any, _session: int) -> None:
        for table in ("segment_link", "finding", "charging_segment", "segment"):
            db.conn.execute(f"DELETE FROM {table}")
        (run,) = db.conn.execute(
            "SELECT value + 1 FROM meta WHERE key = 'eval_published_run'"
        ).fetchone()
        db.conn.execute("DELETE FROM eval_run")
        db.conn.execute(
            "INSERT INTO eval_run (run_id, kind, generation, upper_seq, config_hash,"
            " as_of, started_at, published_at, counts)"
            " VALUES (?, 'rebuild', 1, 0, 'h', 0, 0, 77, ?)",
            (run, json.dumps(counts or {})),
        )
        db.conn.execute(
            "UPDATE meta SET value = ? WHERE key = 'eval_published_run'", (str(run),)
        )
        odo = 1000.0
        for t in trips:
            row = {k: v for k, v in t.items() if k != "km"}
            _insert(
                db,
                "segment",
                {
                    "run_id": run, "odo_start": odo, "odo_end": odo + t["km"],
                    "evidence": "{}", "first_increase_at": 0, "last_increase_at": 0,
                }
                | row,
            )  # fmt: skip
            odo += t["km"]
        for c in charges or []:
            _insert(db, "charging_segment", {"run_id": run} | c)

    await runtime.async_transaction(write)
    runtime.evaluator.published_run += 1
    runtime.evaluator._set_view("current")


def _same_bindings(db: Any, _session: int) -> None:
    """Rates only count for the bindings of the published run."""
    db.conn.execute(
        "UPDATE eval_run SET config_hash = ?", (config_hash(read_bindings(db)),)
    )


async def evidence_at(runtime: Any, *times: int) -> None:
    """Accepted odometer values from an imported history."""

    def write(db: Any, session: int) -> None:
        (binding,) = db.conn.execute(
            "SELECT binding_id FROM binding WHERE vehicle_id = ?"
            " AND role = 'sensor.mileage'",
            (A,),
        ).fetchone()
        run = db.conn.execute(
            "INSERT INTO import_run (kind, session_no, started_at, status, tz)"
            " VALUES ('ha_history', ?, 0, 'done', 'UTC')",
            (session,),
        ).lastrowid
        for at in times:
            db.conn.execute(
                "INSERT INTO imported_state (run_id, binding_id, kind, at, state,"
                " value_num, own_coverage) VALUES (?, ?, 'changed', ?, '1', 1, 0)",
                (run, binding, at),
            )

    await runtime.async_transaction(write)


class Client:
    """A WebSocket client with short calls."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws

    async def call(self, name: str, **data: Any) -> dict[str, Any]:
        await self.ws.send_json_auto_id({"type": f"{DOMAIN}/{name}", **data})
        return await self.ws.receive_json()

    async def ok(self, name: str, **data: Any) -> dict[str, Any]:
        answer = await self.call(name, **data)
        assert answer["success"], answer
        return answer["result"]

    async def error(self, name: str, **data: Any) -> str:
        answer = await self.call(name, **data)
        assert not answer["success"], answer
        return answer["error"]["code"]

    async def event(self) -> dict[str, Any]:
        async with asyncio.timeout(5):
            return (await self.ws.receive_json())["event"]

    async def silent(self) -> None:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.2):
                await self.ws.receive_json()


@pytest.fixture
async def hub(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch):
    """A hub with two vehicles; only `publish` changes the published rows."""
    monkeypatch.setattr(Evaluator, "async_schedule", lambda self: None)
    await hass.config.async_set_time_zone("Europe/Berlin")
    for name in ("http", "websocket_api"):
        assert await async_setup_component(hass, name, {})
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    entry = await setup_hub(
        hass, [vehicle(a.device_id), vehicle(b.device_id, "Synthetic B")]
    )
    await flushed(hass, entry)
    return entry


@pytest.fixture
async def client(hass: HomeAssistant, hub: Any, hass_ws_client: Any) -> Client:
    return Client(await hass_ws_client(hass))


ARGS: dict[str, dict[str, Any]] = {
    "info": {},
    "overview": {"vehicle": A, "granularity": "month"},
    "trips": {"vehicle": A, "granularity": "month"},
    "charges": {"vehicle": A, "granularity": "month"},
    "quality": {"vehicle": A},
    "subscribe": {},
}


# ------------------------------------------------------------ rights (T-LOG-05)


async def test_only_administrators_get_data(
    hass: HomeAssistant, hub: Any, client: Client, hass_ws_client: Any,
    hass_admin_user: Any, hass_read_only_access_token: str,
) -> None:  # fmt: skip
    """Every command, for an administrator, a normal and a read-only user."""
    registered = {
        name.removeprefix(f"{DOMAIN}/")
        for name in hass.data["websocket_api"]
        if name.startswith(f"{DOMAIN}/")
    }
    assert registered == set(ARGS)  # a new command needs its arguments here
    for name, args in ARGS.items():
        await client.ok(name, **args)
    assert (await client.event())["live"]  # `subscribe` is the last command

    reader = Client(await hass_ws_client(hass, hass_read_only_access_token))
    for name, args in ARGS.items():
        assert await reader.error(name, **args) == "unauthorized"

    user = await hass.auth.async_get_user(hass_admin_user.id)
    await hass.auth.async_update_user(user, group_ids=[GROUP_ID_USER])
    for name, args in ARGS.items():
        assert await client.error(name, **args) == "unauthorized"


async def test_subscription_ends_with_the_right(
    hass: HomeAssistant, hub: Any, client: Client, hass_admin_user: Any
) -> None:
    """No event after the loss of the administrator right."""
    await client.ok("subscribe")
    assert (await client.event())["type"] == "live"
    user = await hass.auth.async_get_user(hass_admin_user.id)
    await hass.auth.async_update_user(user, group_ids=[GROUP_ID_READ_ONLY])
    await publish(hub.runtime_data, [])
    hub.runtime_data.evaluator._set_view("outdated")
    await client.silent()
    assert not hass.data[api._HUB]._followers


async def test_invalid_requests(hass: HomeAssistant, hub: Any, client: Client) -> None:
    """Fixed codes and texts; a message never repeats a checked value."""
    for name in ("overview", "trips", "charges", "quality"):
        assert await client.error(name, **ARGS[name] | {"vehicle": "x"}) == "not_found"
    base = ARGS["trips"]
    for bad in (
        {"granularity": "day"},
        {"date": "SECRET"},
        {"date": "0001-01-01"},
        {"date": "9999-12-31"},
        {"cursor": "2025-01-01"},  # without its revision
        {"cursor": "SECRET", "revision": "r"},
    ):
        answer = await client.call("trips", **base | bad)
        assert answer["error"]["code"] == "invalid_format"
        assert "SECRET" not in json.dumps(answer)
    for bad in ({"date": 5}, {"extra": 1}, {"date": "x" * 65}):
        assert await client.error("trips", **base | bad) == "invalid_format"

    assert await hass.config_entries.async_unload(hub.entry_id)
    for name, args in ARGS.items():
        if name == "subscribe":
            await client.ok(name)
            assert (await client.event())["live"]["loaded"] is False
        else:
            assert await client.error(name, **args) == "not_loaded"


# ---------------------------------------------------------- contents (T-LOG-07)


async def test_days_and_quantities(hub: Any, client: Client) -> None:
    """Independent values for past periods, with DST, gaps and two units."""
    runtime = hub.runtime_data
    march = [
        trip(us(2025, 3, 3, 8), 10),
        trip(us(2025, 3, 3, 17), 12, **{"class": "combined_segment"}, flags=1),
        # No departure report: parked days before the trip are not listed.
        trip(us(2025, 3, 12, 9), 5, start_lo=us(2025, 3, 3, 17, 30),
             start_basis="open"),
        trip(us(2025, 3, 20, 7), 7, **{"class": "unallocated"}, start_lo=None,
             end_lo=None, source="ha_history", flags=2),
        # Over midnight into the day of the switch to summer time.
        trip(us(2025, 3, 29, 23, 40), 30, end_lo=us(2025, 3, 30, 3, 30),
             end_hi=us(2025, 3, 30, 3, 35)),
        trip(us(2025, 3, 31, 23, 50), 9, end_lo=us(2025, 4, 1, 0, 20),
             end_hi=us(2025, 4, 1, 0, 25)),
        trip(us(2025, 4, 2, 8), 4),
    ]  # fmt: skip
    other = [trip(us(2025, 3, 5, 8), 3, unit="mi", chain="myskoda", source="myskoda")]
    charges = [
        charge(us(2025, 3, 7, 22), us(2025, 3, 8, 2)),
        charge(us(2025, 3, 15, 12), None, start_hi=None, end_lo=None, site="elsewhere",
               start_lo=us(2025, 3, 15, 12), state="open", flags=1 + 8),
    ]  # fmt: skip
    await publish(runtime, [*other, *march], charges)
    await evidence_at(runtime, us(2025, 3, 7, 12), us(2025, 2, 10, 12))

    month = {"vehicle": A, "granularity": "month", "date": "2025-03-14"}
    view = await client.ok("overview", **month)
    period = view["period"]
    assert (period["start"], period["end"]) == (us(2025, 3, 1), us(2025, 4, 1))
    assert (period["earlier"], period["later"]) == (None, "2025-04-01")
    assert (period["unit"], period["other_unit"]) == ("km", 1)
    assert view["current"] == {
        "known_distance": 73, "unexplained_distance": 7, "detected_sections": 5,
        "uncertain_distance": 7, "uncertain_sections": 0, "imported_distance": 7,
    }  # fmt: skip
    assert view["previous"]["known_distance"] == 0  # evidence, no movement
    bars = {b["date"][8:]: b["distance"] for b in view["bars"]}
    assert len(bars) == 31 and bars["01"] is None and bars["07"] == 0
    assert {d: v for d, v in bars.items() if v} == {
        "03": 22, "12": 5, "20": 7, "29": 30, "31": 9,
    }  # fmt: skip
    assert (view["charges"], view["charges_wallbox"]) == (2, 1)
    assert view["last_trip"]["distance"] == 4

    trips = await client.ok("trips", **month)
    days = {d["date"][8:]: d for d in trips["days"]}
    assert list(days) == ["31", "30", "29", "20", "15", "12", "08", "07", "03"]
    assert {d: v["distance"] for d, v in days.items()} == {
        "31": 9, "30": None, "29": 30, "20": 7, "15": None, "12": 5, "08": None,
        "07": 0, "03": 22,
    }  # fmt: skip
    assert sum(d["distance"] or 0 for d in trips["days"]) == 73
    assert days["30"]["end"] - days["30"]["start"] == 23 * HOUR
    assert days["30"]["rows"] == [] and days["08"]["rows"] == []
    assert [s["type"] for s in days["08"]["strip"]] == ["charge"]
    assert days["30"]["strip"][0]["key"] == days["29"]["rows"][0]["key"]
    late, early = days["03"]["rows"]  # newest first
    assert (late["distance"], late["class"]) == (12, "combined_segment")
    assert late["marks"] == ["coverage_gap"] and early["marks"] == []
    assert days["20"]["rows"][0]["start"] == {
        "lo": None, "hi": us(2025, 3, 20, 7), "basis": "departure_report",
    }  # fmt: skip

    listed = await client.ok("charges", **month)
    assert [d["date"] for d in listed["days"]] == ["2025-03-15", "2025-03-07"]
    odd, normal = (d["rows"][0] for d in listed["days"])
    assert odd["marks"] == ["interrupted", "charging_conflict"]
    assert odd["start"]["hi"] is None and odd["end"]["lo"] is None
    assert (normal["soc_gain"], normal["peak_power_kw"]) == (40, 10.5)

    # The trip into April belongs to March, but its strip item to both.
    april = await client.ok("trips", **month | {"date": "2025-04-10"})
    assert [(d["date"], d["distance"]) for d in april["days"]] == [
        ("2025-04-02", 4), ("2025-04-01", None),
    ]  # fmt: skip
    year = await client.ok("overview", **month | {"granularity": "year"})
    assert [b["distance"] for b in year["bars"]][:5] == [None, 0, 73, 4, None]
    week = await client.ok("overview", **month | {"granularity": "week"})
    assert len(week["bars"]) == 7 and week["bars"][0]["date"] == "2025-03-10"

    empty = await client.ok("overview", **month | {"vehicle": B, "date": "2020-01-01"})
    assert empty["current"]["known_distance"] is None and empty["last_trip"] is None


async def test_equal_to_the_sensors(
    hass: HomeAssistant, hub: Any, client: Client
) -> None:
    """Current and previous period of every granularity, as the sensors show."""
    now = (datetime.now(UTC) - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(
        microseconds=1
    )
    steps = [400, 300, 60, 33, 20, 9, 6, 2, 1, 0]
    rows = [
        trip(now - d * DAY - HOUR, 5 + n, start_lo=now - (d + n % 2) * DAY - 2 * HOUR,
             source="own" if n % 3 else "ha_history")
        for n, d in enumerate(steps)
    ]  # fmt: skip
    await publish(hub.runtime_data, rows)
    registry = er.async_get(hass)

    def state(key: str) -> Any:
        return hass.states.get(
            registry.async_get_entity_id("sensor", DOMAIN, f"{A}_{key}")
        )

    await until(hass, lambda: state("known_distance").state == "95.0")
    for granularity in ("week", "month", "year"):
        view = await client.ok("overview", vehicle=A, granularity=granularity)
        listed = await client.ok("trips", vehicle=A, granularity=granularity)
        for quantity in ("known_distance", "unexplained_distance", "detected_sections"):
            sensor = state(f"{quantity}_{granularity}")
            assert float(sensor.state) == view["current"][quantity]
            assert sensor.attributes["previous"] == view["previous"][quantity]
        for name in ("uncertain_distance", "uncertain_sections", "imported_distance"):
            assert sensor.attributes[name] == view["current"][name]
        assert (
            sum(d["distance"] or 0 for d in listed["days"])
            == view["current"]["known_distance"]
        )


async def test_quality(hass: HomeAssistant, hub: Any, client: Client) -> None:
    """Issues, findings and rates of one vehicle; null where unknown."""
    runtime = hub.runtime_data
    monitor = runtime.monitor
    monitor._issue("silence", True, A, {"vehicle": "x"})
    monitor._issue("unknown_roles", True, B, {"vehicle": "x", "roles": "r"})
    monitor._issue("data_loss", True)
    counts = {f"vehicle_{n}.validation.recall": n / 4 for n in (1, 2)}
    await publish(runtime, [], counts=counts)

    def findings(db: Any, _session: int) -> None:
        for owner, at in ((A, 5), (A, 9), (B, 7), (None, 3)):
            db.conn.execute(
                "INSERT INTO finding (run_id, vehicle_id, kind, state, at_lo, evidence)"
                " SELECT run_id, ?, 'soc_spike', 'quarantined', ?, '{}' FROM eval_run",
                (owner, at),
            )

    await runtime.async_transaction(findings)
    quality = await client.ok("quality", vehicle=A)
    # the hub of this test has no battery capacity (ENE-31.2)
    assert quality["issues"] == ["capacity_missing", "data_loss", "silence"]
    assert quality["source"] in ("ok", "stale") and quality["report_age"] is not None
    assert quality["wallbox"] is None
    data = quality["database"]["data"]
    assert [(f["count"], f["newest"], f["installation"]) for f in data["findings"]] == [
        (2, 9, False), (1, 3, True),
    ]  # fmt: skip
    assert data["rates"] is None  # the bindings are not those of the run
    assert data["last_import"] is None and data["unassigned_sessions"] == 0

    await runtime.async_transaction(_same_bindings)
    for owner, recall in ((A, 0.25), (B, 0.5)):
        data = (await client.ok("quality", vehicle=owner))["database"]["data"]
        assert data["rates"]["recall"] == recall
        assert data["rates"]["precision"] is None


# ---------------------------------------------------- pages, revisions (T-LOG-03)


async def test_pages_and_revisions(
    hass: HomeAssistant, hub: Any, client: Client
) -> None:
    """Whole days, once each; an old revision never continues a list."""
    runtime = hub.runtime_data
    days = [us(2025, 1, 1, 8) + n * DAY for n in range(0, 300, 3)]
    rows = [trip(at + k * 2 * HOUR, 1) for at in days for k in range(3)]
    await publish(runtime, rows)
    year = {"vehicle": A, "granularity": "year", "date": "2025-06-01"}

    async def load() -> list[dict[str, Any]]:
        pages = [await client.ok("trips", **year)]
        while pages[-1]["cursor"]:
            last = pages[-1]
            pages.append(
                await client.ok(
                    "trips", **year, revision=last["revision"], cursor=last["cursor"]
                )
            )
        return pages

    pages = await load()
    assert [len(p["days"]) for p in pages] == [31, 31, 31, 7]
    listed = [d["date"] for p in pages for d in p["days"]]
    assert listed == sorted(set(listed), reverse=True) and len(listed) == 100
    keys = [r["key"] for p in pages for d in p["days"] for r in d["rows"]]
    assert len(set(keys)) == 300

    first = pages[0]
    more = {"revision": first["revision"], "cursor": first["cursor"]}
    # Row IDs start again with rows of the other vehicle: keys stay with a row.
    other = [trip(us(2025, 1, 1, 6), 1, vehicle_id=B, chain="s:9")]
    await publish(runtime, rows)
    assert await client.error("trips", **year, **more) == "revision_changed"
    again = await load()
    assert again[0]["revision"] != first["revision"]
    assert [r["key"] for p in again for d in p["days"] for r in d["rows"]] == keys
    await publish(runtime, [*other, *[r | {"km": 1} for r in rows]])
    foreign = await client.ok("trips", **year | {"vehicle": B})
    assert foreign["days"][0]["rows"][0]["key"] not in keys

    # Restart (also with a restored file) and another time zone.
    first = await client.ok("trips", **year)
    more = {"revision": first["revision"], "cursor": first["cursor"]}
    await hass.config.async_set_time_zone("America/New_York")
    assert await client.error("trips", **year, **more) == "revision_changed"
    await hass.config.async_set_time_zone("Europe/Berlin")
    await client.ok("trips", **year, **more)
    assert await hass.config_entries.async_reload(hub.entry_id)
    await until(hass, lambda: hub.runtime_data.activated)
    assert await client.error("trips", **year, **more) == "revision_changed"


# ------------------------------------------------------------ live state (T-LOG-11)


async def test_pause_and_stopped_writer(
    hass: HomeAssistant, hub: Any, client: Client
) -> None:
    """The live state stays available; the content names the reason."""
    runtime = hub.runtime_data
    await client.ok("subscribe")
    assert (await client.event())["live"]["paused"] is False
    await backup.async_pre_backup(hass)
    assert (await client.event())["live"]["paused"] is True
    assert await client.error("trips", **ARGS["trips"]) == "paused"
    for name in ("info", "quality"):
        answer = await client.ok(name, **ARGS[name])
        assert answer["live"]["paused"] is True
        assert answer["database"] == {"data": None, "reason": "paused"}
    # The evaluation still waits for the end of the pause.
    waiting = hass.async_create_task(runtime.async_query(lambda db: 5))
    await asyncio.sleep(0.6)
    assert not waiting.done()
    await backup.async_post_backup(hass)
    assert await waiting == 5
    assert (await client.event())["live"]["paused"] is False
    await client.ok("trips", **ARGS["trips"])

    runtime.writer.stop()
    await until(hass, lambda: not runtime.writer.is_alive())
    runtime.monitor.async_update()
    assert (await client.event())["live"]["recording"] == "error"
    assert await client.error("overview", **ARGS["overview"]) == "no_writer"
    quality = await client.ok("quality", **ARGS["quality"])
    assert "writer_error" in quality["issues"]
    assert quality["database"]["reason"] == "no_writer"


async def test_writer_stops_during_a_request(hub: Any, client: Client) -> None:
    """The request ends at once, not after its timeout."""
    runtime = hub.runtime_data
    runtime.writer.query = lambda fn, done: None  # accepted, never answered
    await client.ws.send_json_auto_id({"type": f"{DOMAIN}/trips", **ARGS["trips"]})
    await asyncio.sleep(0.1)
    runtime.writer.stop()
    async with asyncio.timeout(3):
        assert (await client.ws.receive_json())["error"]["code"] == "no_writer"


async def test_subscription_across_a_reload(
    hass: HomeAssistant, hub: Any, client: Client
) -> None:
    """One notice per publication, no equal live state twice."""
    await client.ok("subscribe")
    first = await client.event()
    assert first["live"]["loaded"] and first["live"]["time_zone"] == "Europe/Berlin"
    for _ in range(2):  # also runs without new data
        await publish(hub.runtime_data, [])
        event = await client.event()
        if event["type"] == "live":  # only the first run changes the view
            assert event["live"]["view"] == "current"
            event = await client.event()
        assert event == {"type": "published"}
    hub.runtime_data.monitor.async_update()
    await client.silent()

    assert await hass.config_entries.async_reload(hub.entry_id)
    states = [await client.event()]
    while not states[-1]["live"]["loaded"]:
        states.append(await client.event())
    assert any(not s["live"]["loaded"] for s in states)
    await until(hass, lambda: hub.runtime_data.activated)
    await publish(hub.runtime_data, [])
    while (event := await client.event())["type"] == "live":
        pass
    assert event == {"type": "published"}


# --------------------------------------------------------------- privacy (T-LOG-10)


async def test_nothing_sensitive(
    hass: HomeAssistant, hub: Any, client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    """Responses and own logs carry no identifiers; logs carry no content."""
    caplog.set_level(logging.DEBUG, logger="custom_components.skoda_analytics")
    at = us(2025, 3, 3, 8)
    await publish(
        hub.runtime_data, [trip(at, 77.7, chain="s:4711")], [charge(at, at + HOUR)]
    )
    month = {"vehicle": A, "granularity": "month", "date": "2025-03-14"}
    answers = [
        await client.ok(name, **(month if "granularity" in args else args))
        for name, args in ARGS.items()
    ]
    text = json.dumps(answers)
    registry = er.async_get(hass)
    private = [VIN_A, VIN_B, "s:4711", f"s:{at}", "evidence"]
    for e in registry.entities.values():
        private += [e.id, e.entity_id]
        private += [e.unique_id] if e.platform != DOMAIN else []
    private += [s.data["device_id"] for s in hub.subentries.values()]
    for value in private:
        assert value not in text, value
    logs = "\n".join(
        r.getMessage() for r in caplog.records if "skoda_analytics" in r.name
    )
    for value in ("77.7", str(at), "2025-03-14", *private[:2]):
        assert value not in logs
    assert {s.data[CONF_VEHICLE_ID] for s in hub.subentries.values()} == {A, B}
    folder = Path(api.__file__).parent / "frontend"
    for file in folder.glob("*"):
        assert VIN_A not in file.read_text(encoding="utf-8")


# --------------------------------------------- the page's stand-in (T-LOG-09)


def _shape(value: Any, path: str = "") -> set[str]:
    """The key paths of an answer, without its values."""
    if isinstance(value, dict):
        return {p for k, v in value.items() for p in _shape(v, f"{path}.{k}")}
    if isinstance(value, list) and any(isinstance(v, dict) for v in value):
        return {p for v in value for p in _shape(v, f"{path}[]")}
    return {path.removeprefix(".")}


async def test_shapes_of_the_answers(hub: Any, client: Client) -> None:
    """The test page simulates exactly these answers (format.test.mjs)."""
    start = us(2031, 5, 5, 8)
    counts = {f"vehicle_1.validation.{name}": 0.9 for name in views.RATES}
    await publish(
        hub.runtime_data,
        [trip(start, 12)],
        [charge(start + 2 * HOUR, start + 4 * HOUR)],
        counts,
    )

    def finding(db: Any, _session: int) -> None:
        (run,) = db.conn.execute("SELECT run_id FROM eval_run").fetchone()
        row = {"run_id": run, "vehicle_id": A, "kind": "soc_spike"}
        row |= {"state": "quarantined", "at_lo": start, "at_hi": start}
        _insert(db, "finding", row | {"evidence": "{}"})

    await hub.runtime_data.async_transaction(finding)
    await hub.runtime_data.async_transaction(_same_bindings)
    shapes = {}
    for name, args in ARGS.items():
        if name == "subscribe":
            await client.ok(name)
            answer = await client.event()
        else:
            dated = {"date": "2031-05-07"} if "granularity" in args else {}
            answer = await client.ok(name, **args, **dated)
        shapes[name] = sorted(_shape(answer))
    path = Path(__file__).parent / "frontend" / "shapes.json"
    assert shapes == json.loads(path.read_text(encoding="utf-8"))
