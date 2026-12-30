"""Read API: rights, contents, revisions and live state (LOG-04, LOG-05, LOG-10).

T-LOG-03, T-LOG-05, T-LOG-07, T-LOG-10 to T-LOG-12, T-LOG-18 and the parts of
T-ANA-06 for the answers and the diagnostics. All rows and energies are
synthetic; the energies come from `FakeVehicle`, apart from one real
computation.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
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
from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.skoda_analytics.energy_model import (
    AtBaseSpeed,
    ChargeEnergy,
    ChargingEfficiency,
    Coefficient,
    ConsumptionChange,
    ConsumptionModel,
    EnergyResult,
    HubEnergy,
    Learned,
    PeriodEnergy,
    Quantity,
    TripEnergy,
    UsualConsumption,
)
from custom_components.skoda_analytics.evaluator import Evaluator
from custom_components.skoda_analytics.evidence import read_bindings
from custom_components.skoda_analytics.publication import config_hash
from custom_components.skoda_analytics.sensor import ENERGY_QUANTITIES

from .conftest import flushed, setup_hub, until, vehicle
from .synthetic import VIN_A, VIN_B, add_skoda_vehicle
from .synthetic_energy import FakeVehicle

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
) -> int:
    """Replace the published rows like a run does; row IDs start again at 1."""

    def write(db: Any, _session: int) -> int:
        for table in ("segment_link", "finding", "charging_segment", "segment"):
            db.conn.execute(f"DELETE FROM {table}")
        (run,) = db.conn.execute(
            "SELECT value + 1 FROM meta WHERE key = 'eval_published_run'"
        ).fetchone()
        db.conn.execute("DELETE FROM eval_run")
        db.conn.execute(
            "INSERT INTO eval_run (run_id, kind, generation, upper_seq, config_hash,"
            " as_of, started_at, published_at, counts)"
            " VALUES (?, 'rebuild', 1, 0, 'h', ?, 0, 77, ?)",
            (run, now_us(), json.dumps(counts or {})),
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
        return int(run)

    run = await runtime.async_transaction(write)
    runtime.evaluator.published_run += 1
    runtime.evaluator._set_view("current")
    return run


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

    async def call(self, name: str, /, **data: Any) -> dict[str, Any]:
        await self.ws.send_json_auto_id({"type": f"{DOMAIN}/{name}", **data})
        return await self.ws.receive_json()

    async def ok(self, name: str, /, **data: Any) -> dict[str, Any]:
        answer = await self.call(name, **data)
        assert answer["success"], answer
        return answer["result"]

    async def error(self, name: str, /, **data: Any) -> str:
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


DATED = {"date": "2031-05-07"}
OVER = {"date": "2025-05-07"}  # statistics of the future have no figures
ARGS: dict[str, dict[str, Any]] = {
    "info": {},
    "overview": {"vehicle": A, "granularity": "month"},
    "model": {"vehicle": A},
    "quality": {"vehicle": A},
    "logbook": {"vehicle": A, "granularity": "month"},
    "corrections": {"vehicle": A},
    "charge_entries": {"vehicle": A, "granularity": "month", "sessions": True},
    "drivers": {},
    "markers": {"vehicle": A},
    "statistics": {"vehicle": A, "kind": "month"} | OVER,
    "statistics_parts": {
        "vehicle": A,
        "kind": "month",
        "parts": "day",
        "figure": "distance",
    }
    | OVER,
    "command": {
        "command_id": "00000000-0000-4000-8000-000000000001",
        "kind": "create_driver",
        "name": "Synthetic driver",
    },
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
    for name in ("overview", "logbook", "charge_entries", "model", "quality",
                 "statistics", "statistics_parts"):  # fmt: skip
        assert await client.error(name, **ARGS[name] | {"vehicle": "x"}) == "not_found"
    base = ARGS["logbook"]
    for bad in (
        {"granularity": "day"},
        {"date": "SECRET"},
        {"date": "0001-01-01"},
        {"date": "9999-12-31"},
        {"cursor": "2025-01-01"},  # without its revision
        {"cursor": "SECRET", "revision": "r"},
    ):
        answer = await client.call("logbook", **base | bad)
        assert answer["error"]["code"] == "invalid_format"
        assert "SECRET" not in json.dumps(answer)
    for bad in ({"date": 5}, {"extra": 1}, {"date": "x" * 65}):
        assert await client.error("logbook", **base | bad) == "invalid_format"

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
        "energy": None,
    }  # fmt: skip
    assert view["previous"]["known_distance"] == 0  # evidence, no movement
    bars = {b["date"][8:]: b["distance"] for b in view["bars"]}
    assert len(bars) == 31 and bars["01"] is None and bars["07"] == 0
    assert {d: v for d, v in bars.items() if v} == {
        "03": 22, "12": 5, "20": 7, "29": 30, "31": 9,
    }  # fmt: skip
    assert (view["charges"], view["charges_wallbox"]) == (2, 1)
    assert view["last_trip"]["distance"] == 4

    trips = await client.ok("logbook", **month)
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

    listed = await client.ok("charge_entries", **month)
    assert [d["date"] for d in listed["days"]] == ["2025-03-15", "2025-03-07"]
    odd, normal = (d["rows"][0] for d in listed["days"])
    assert odd["marks"] == ["interrupted", "charging_conflict"]
    assert odd["start"]["hi"] is None and odd["end"]["lo"] is None
    assert (normal["soc_gain"], normal["peak_power_kw"]) == (40, 10.5)

    # The trip into April belongs to March, but its strip item to both.
    april = await client.ok("logbook", **month | {"date": "2025-04-10"})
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
    hass: HomeAssistant, hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Current and previous period of every granularity, as the sensors show.

    T-LOG-13: LOG-11.1: there is energy exactly when the sensors show it.
    """
    runtime = hub.runtime_data
    capacity: list[float | None] = [61.234]
    monkeypatch.setattr(runtime, "capacity", lambda _vehicle: capacity[0])
    now = (datetime.now(UTC) - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(
        microseconds=1
    )
    steps = [400, 300, 60, 33, 20, 9, 6, 2, 1, 0]
    rows = [
        trip(now - d * DAY - HOUR, 5 + n, start_lo=now - (d + n % 2) * DAY - 2 * HOUR,
             source="own" if n % 3 else "ha_history")
        for n, d in enumerate(steps)
    ]  # fmt: skip
    run = await publish(runtime, rows)
    registry = er.async_get(hass)

    def state(key: str) -> Any:
        return hass.states.get(
            registry.async_get_entity_id("sensor", DOMAIN, f"{A}_{key}")
        )

    await until(hass, lambda: state("known_distance").state == "95.0")
    for granularity in ("week", "month", "year"):
        view = await client.ok("overview", vehicle=A, granularity=granularity)
        listed = await client.ok("logbook", vehicle=A, granularity=granularity)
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

    driven = [
        PeriodEnergy(
            driving=Quantity(v, v - 1, v + 1), charging=Quantity(v + 2, v, v + 3),
            consumption=Quantity(v + 4, v + 3, v + 5), standby=Quantity(0.5, 0.0, v),
            standby_coverage=0.25, estimated=1.5, unexplained=0.75, coverage=0.875,
            wallbox=(v + 6, None), charges_without_energy=3,
        )
        for v in (41.25, 7.5)
    ]  # fmt: skip
    runtime.energy = EnergyResult(run, 1, {A: FakeVehicle(*driven)})
    for usable, expected in ((61.234, ("41.25", 7.5)), (None, ("unknown", None))):
        capacity[0] = usable
        runtime.evaluator._set_view(runtime.evaluator.view)
        for listener in list(runtime.evaluator.listeners):
            listener()
        await until(
            hass,
            lambda: state("driving_energy_month").state == expected[0],  # noqa: B023
        )
        view = await client.ok("overview", vehicle=A, granularity="month")
        found = [
            (view[n]["energy"] or {}).get("driving") for n in ("current", "previous")
        ]
        assert found == [
            expected[1] and {"value": v} | bounds(v - 1, v + 1) for v in (41.25, 7.5)
        ], usable
        assert state("driving_energy_month").attributes.get("previous") == expected[1]
        if not expected[1]:
            continue
        energy, before = view["current"]["energy"], view["previous"]["energy"]
        shown = {}
        for key, name in ENERGY_QUANTITIES.items():
            sensor = state(f"{key}_month")
            shown |= sensor.attributes
            bound = {"lo": shown["lower_bound"], "hi": shown["upper_bound"]}
            assert energy[name] == {"value": float(sensor.state)} | bound, key
            assert before[name]["value"] == shown["previous"], key
        for key, name in {
            "coverage": "energy_coverage",
            "standby_coverage": "time_coverage",
            "estimated": "estimated_energy",
            "unexplained": "unexplained_energy",
            "charges_without_energy": "charges_without_energy",
        }.items():
            assert energy[key] == shown[name], key
        box = bounds(shown["wallbox_lower_bound"], shown["wallbox_upper_bound"])
        assert energy["wallbox"] == box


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
        pages = [await client.ok("logbook", **year)]
        while pages[-1]["cursor"]:
            last = pages[-1]
            pages.append(
                await client.ok(
                    "logbook", **year, revision=last["revision"], cursor=last["cursor"]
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
    assert await client.error("logbook", **year, **more) == "revision_changed"
    again = await load()
    assert again[0]["revision"] != first["revision"]
    assert [r["key"] for p in again for d in p["days"] for r in d["rows"]] == keys
    await publish(runtime, [*other, *[r | {"km": 1} for r in rows]])
    foreign = await client.ok("logbook", **year | {"vehicle": B})
    assert foreign["days"][0]["rows"][0]["key"] not in keys

    # Restart (also with a restored file) and another time zone.
    first = await client.ok("logbook", **year)
    more = {"revision": first["revision"], "cursor": first["cursor"]}
    await hass.config.async_set_time_zone("America/New_York")
    assert await client.error("logbook", **year, **more) == "revision_changed"
    await hass.config.async_set_time_zone("Europe/Berlin")
    await client.ok("logbook", **year, **more)
    assert await hass.config_entries.async_reload(hub.entry_id)
    await until(hass, lambda: hub.runtime_data.activated)
    assert await client.error("logbook", **year, **more) == "revision_changed"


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
    assert await client.error("logbook", **ARGS["logbook"]) == "paused"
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
    await client.ok("logbook", **ARGS["logbook"])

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
    await client.ws.send_json_auto_id({"type": f"{DOMAIN}/logbook", **ARGS["logbook"]})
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
    month = {"date": "2025-03-14"}
    answers = [
        await client.ok(
            name, **args | (month if "vehicle" in args and len(args) > 1 else {})
        )
        for name, args in ARGS.items()
    ]
    text = json.dumps(answers)
    registry = er.async_get(hass)
    # The names of columns, not the reason `no_evidence` (STA-07.4).
    private = [VIN_A, VIN_B, "s:4711", f"s:{at}", '"evidence']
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


# ------------------------------------------------------------ energy (T-LOG-12)

MARCH = {"vehicle": A, "granularity": "month", "date": "2025-03-14"}
NO_COUNTS = {"conflicts": None, "source_conflicts": None, "assumed_share": None}
NO_HUB = {"unassigned": None, "outside": None}


async def march(runtime: Any) -> int:
    """Two trips and two charges with their own IDs; the published run."""
    return await publish(
        runtime,
        [
            trip(us(2025, 3, 3, 8), 10, segment_id=11),
            trip(us(2025, 3, 4, 8), 3, segment_id=12),
        ],
        [
            charge(us(2025, 3, 7, 22), us(2025, 3, 8, 2), charge_id=21),
            charge(us(2025, 3, 9, 22), us(2025, 3, 10, 2), charge_id=22),
        ],
    )


def fake_march() -> FakeVehicle:
    """Values with more than three digits, and everything that can be missing."""
    return FakeVehicle(
        trips={
            11: TripEnergy(
                1.23456, 1.0, 1.5, None, 12.34567, "window", None, ("provisional",),
                1.11111, AtBaseSpeed(22.34567, 20.0, 25.0, 84.6),
            ),
            12: TripEnergy(
                None, -0.25, 0.9, 0.55555, None, "estimate", "below_resolution"
            ),
        },
        charges={
            21: ChargeEnergy(
                10.55555, 10.0, 11.0, "soc+wallbox", (11.22222, 106 / 9),
                (0.89999, 0.95), None, ("near_full",), None, (0.22222, None),
            ),
            22: ChargeEnergy(reason="end_open"),
        },
        periods={
            us(2025, 3, 1): PeriodEnergy(
                driving=Quantity(3.14159, 2.5, 4.0004),
                charging=Quantity(12.34567, 11.0, 13.0),
                consumption=Quantity(18.66666, None, 22.22222),
                standby=Quantity(0.44444, 0.0, None),
                standby_coverage=0.98765,
                standby_flags=("provisional",),
                estimated=0.56789,
                unexplained=0.0,
                wallbox=(12.99999, None),
                coverage=0.76923,
                charges_without_energy=1,
                flags=("start_unsettled",),
                charging_flags=(
                    "assumed_uncharged", "start_unsettled", "meter_conflict"
                ),
            ),
            us(2025, 2, 1): PeriodEnergy(
                charging=Quantity(0.0, 0.0, 0.0), reason="charging_possible"
            ),
        },
        conflicts=0,
        source_conflicts=2,
        assumed_share=2 / 3,
    )  # fmt: skip


def quantity(value: Any, lo: Any, hi: Any) -> dict[str, Any]:
    return {"value": value, "lo": lo, "hi": hi}


def bounds(lo: Any = None, hi: Any = None) -> dict[str, Any]:
    return {"lo": lo, "hi": hi}


async def energy_answers(client: Client) -> dict[str, Any]:
    names = ("overview", "logbook", "charge_entries")
    answers = {name: await client.ok(name, **MARCH) for name in names}
    return answers | {"quality": await client.ok("quality", vehicle=A)}


def rows_of(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """Newest first, as listed."""
    return [r for d in answer["days"] for r in d["rows"]]


def without_energy(value: Any) -> Any:
    if isinstance(value, dict):
        skipped = ("energy", "energy_state", "revision")
        return {k: without_energy(v) for k, v in value.items() if k not in skipped}
    return [without_energy(v) for v in value] if isinstance(value, list) else value


async def test_energy_in_the_answers(
    hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-LOG-12, T-LOG-13, T-LOG-33: LOG-10.1 to 10.4, 11.1 to 11.3, 43.1, STA-13.5.

    Null and 0 stay apart, and everything is rounded like the distances.
    """
    runtime = hub.runtime_data
    monkeypatch.setattr(runtime, "capacity", lambda v: 61.234 if v == A else None)
    run = await march(runtime)
    before = await energy_answers(client)
    fake = fake_march()
    hub_energy = HubEnergy(Quantity(None, 12.34567, None), 1.23456)
    runtime.energy = EnergyResult(run, 1, {A: fake}, hub_energy)
    after = await energy_answers(client)

    view = after["overview"]
    assert view["current"]["energy"] == {
        "driving": quantity(3.142, 2.5, 4.0),
        "charging": quantity(12.346, 11.0, 13.0),
        "consumption": quantity(18.667, None, 22.222),
        "standby": quantity(0.444, 0.0, None), "standby_coverage": 0.988,
        "estimated": 0.568, "unexplained": 0.0, "wallbox": bounds(13.0),
        "coverage": 0.769, "charges_without_energy": 1, "reason": None,
        "flags": [
            "provisional", "assumed_uncharged", "start_unsettled", "meter_conflict"
        ],
    }  # fmt: skip
    assert view["previous"]["energy"] == {
        "driving": quantity(None, None, None),
        "charging": quantity(0.0, 0.0, 0.0),
        "consumption": quantity(None, None, None),
        "standby": quantity(None, None, None), "standby_coverage": None,
        "estimated": None, "unexplained": None, "wallbox": bounds(),
        "coverage": None, "charges_without_energy": 0,
        "reason": "charging_possible", "flags": [],
    }  # fmt: skip
    estimate, shown = rows_of(after["logbook"])
    # The same fields as in the logbook, except those of entries.
    assert view["last_trip"].items() <= estimate.items()
    # STA-13.5: only trips have a consumption at the base speed, no sum.
    assert "converted" in view["last_trip"]["energy"]
    assert not [k for k in view["current"]["energy"] if "converted" in k]
    assert shown["energy"] == {
        "value": 1.235, "lo": 1.0, "hi": 1.5, "estimate": None,
        "consumption": 12.346, "method": "window", "reason": None,
        "flags": ["provisional"], "expected": 1.111,
        # LOG-43.1: the speed is a whole number
        "converted": {"value": 22.346, "lo": 20.0, "hi": 25.0, "speed": 85},
    }  # fmt: skip
    assert estimate["energy"] == {  # the estimate never stands in `value`
        "value": None, "lo": -0.25, "hi": 0.9, "estimate": 0.556,
        "consumption": None, "method": "estimate", "reason": "below_resolution",
        "flags": [], "expected": None, "converted": None,
    }  # fmt: skip
    assert not any("energy" in s for d in after["logbook"]["days"] for s in d["strip"])
    empty, full = rows_of(after["charge_entries"])
    assert full["energy"] == {
        "value": 10.556, "lo": 10.0, "hi": 11.0, "source": "soc+wallbox",
        "wallbox": bounds(11.222, 11.778), "efficiency": bounds(0.9, 0.95),
        "receipt": None, "on_cable": bounds(0.222),
        "reason": None, "flags": ["near_full"],
    }  # fmt: skip
    assert empty["energy"] == {
        "value": None, "lo": None, "hi": None, "source": None, "wallbox": bounds(),
        "efficiency": bounds(), "reason": "end_open", "flags": [],
        "receipt": None, "on_cable": bounds(),
    }  # fmt: skip
    assert after["quality"]["energy"] == {
        "conflicts": 0, "source_conflicts": 2, "assumed_share": 0.667,
        "capacity_missing": False, "energy_state": "ready",
        "unassigned": bounds(12.346), "outside": 1.235,
    }  # fmt: skip
    assert {
        after[n]["energy_state"] for n in ("overview", "logbook", "charge_entries")
    } == {"ready"}

    # ENE-30: the windows of the period and whether they have a distance (ANA-07).
    current = (us(2025, 3, 1), us(2025, 4, 1), True)
    assert fake.asked == [current, (us(2025, 2, 1), us(2025, 3, 1), False)]
    await evidence_at(runtime, us(2025, 2, 10, 12))  # standing still: 0 km
    fake.asked.clear()
    await client.ok("overview", **MARCH)
    assert fake.asked == [current, (us(2025, 2, 1), us(2025, 3, 1), True)]

    assert without_energy(after) == without_energy(before)


def learned() -> Learned:
    """Different numbers everywhere, with more than three digits."""
    old = ConsumptionModel(
        us(2025, 2, 1),
        3,
        Coefficient(0.2, 0.05, False),
        Coefficient(0.15, 0.1, False),
        Coefficient(0.02, 0.02, False),
    )
    new = ConsumptionModel(
        us(2025, 3, 1),
        45,
        Coefficient(value=0.1765432, uncertainty=0.0045678, learned=True),
        Coefficient(value=0.12345, uncertainty=0.06789, learned=True),
        Coefficient(value=0.02345, uncertainty=0.01678, learned=False),
    )
    changes = (
        ConsumptionChange(
            True, us(2024, 5, 6), us(2024, 6, 7), 0.12345, uncertainty=0.03456
        ),
        ConsumptionChange(False, us(2025, 3, 2), us(2025, 3, 9)),
    )
    charging = ChargingEfficiency(
        6, Quantity(0.91234, lo=0.88888, hi=0.95), 84.44444, True
    )
    usual = tuple(
        UsualConsumption(km, ((10.0, 20.12345 + km), (15.0, 19.87654 + km)))
        for km in (5.0, 10.0, 30.0)
    )
    return Learned(new, (old, new), changes, True, charging, usual, False)


async def test_the_learned_consumption(
    hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-LOG-17, T-LOG-18: LOG-16.1 to 16.3, 17.1, 17.2, 17.4, 17.6 and 17.8.

    The model of the published run, or nothing at all.
    """
    runtime = hub.runtime_data
    capacity: list[float | None] = [61.234]
    monkeypatch.setattr(runtime, "capacity", lambda _vehicle: capacity[0])
    run = await march(runtime)
    fake = fake_march()
    fake.shown = learned()
    other = FakeVehicle()
    full = EnergyResult(run, 1, {A: fake, B: other}, HubEnergy())
    runtime.energy = full
    head = await client.ok("overview", **MARCH)
    before = now_us()
    answer = await client.ok("model", vehicle=A)
    # The sensors may ask at the same time, with a time of their own.
    assert any(before <= t <= now_us() for t in fake.times)

    def one(
        value: float, lo: float, hi: float, uncertainty: float, state: str
    ) -> dict[str, Any]:
        found = {"value": value, "lo": lo, "hi": hi}
        return found | {"uncertainty": uncertainty, "state": state}

    current = {
        "month": us(2025, 3, 1),
        "intervals": 45,
        "base": one(17.654, 16.741, 18.568, 0.457, "learned"),  # kWh/100 km
        "start": one(0.123, 0.0, 0.259, 0.068, "learned"),
        "cold": one(0.023, 0.0, 0.057, 0.017, "uncertain"),
    }
    old = {
        "month": us(2025, 2, 1),
        "intervals": 3,
        "base": one(20.0, 10.0, 30.0, 5.0, "uncertain"),
        "start": one(0.15, 0.0, 0.35, 0.1, "uncertain"),
        "cold": one(0.02, 0.0, 0.06, 0.02, "uncertain"),
    }
    names = ("begin", "detected", "size", "size_lo", "size_hi", "uncertainty")
    assert answer == {
        "revision": head["revision"],
        "published_at": head["published_at"],
        "energy_state": "ready",
        "current": current,
        "history": [old, current],
        "changes": [
            {"direction": d} | dict(zip(names, values, strict=True))
            for d, *values in (
                ("more", us(2024, 5, 6), us(2024, 6, 7), 0.123, 0.054, 0.193, 0.035),
                ("less", us(2025, 3, 2), us(2025, 3, 9), None, None, None, None),
            )
        ],
        "examined": True,
        "charging": {
            "charges": 6,
            "charges_needed": 5,
            "efficiency": quantity(0.912, 0.889, 0.95),
            "wallbox_full": 84.444,
            "capacity_doubtful": True,
        },
        "capacity": 61.234,
        "cold_limit": 15.0,
        "intervals_needed": 20,
        "temperature_missing": False,
        "curve": [
            {
                "distance": km,
                "points": [
                    {"temperature": 10.0, "consumption": cold},
                    {"temperature": 15.0, "consumption": warm},
                ],
            }
            for km, cold, warm in (
                (5, 25.123, 24.877), (10, 30.123, 29.877), (30, 50.123, 49.877)
            )
        ],
    }  # fmt: skip
    nothing = dict.fromkeys(answer.keys() - head.keys())
    assert {"curve", "capacity", "examined"} <= nothing.keys()
    # Another vehicle has nothing of the first one; its curve is unknown.
    young = await client.ok("model", vehicle=B)
    assert (young["changes"], young["curve"], young["capacity"]) == ([], None, 61.234)
    # Without a wallbox role; the temperature is missing.
    runtime.energy = replace(full, hub=None)
    fake.shown = replace(learned(), temperature_missing=True)
    answer = await client.ok("model", vehicle=A)
    assert answer["charging"] is None and answer["temperature_missing"] is True
    for result, usable, state in (
        (None, 61.234, "unavailable"),
        (replace(full, run_id=run - 1), 61.234, "unavailable"),
        (replace(full, vehicles={B: fake}), 61.234, "unavailable"),
        (full, None, "capacity_missing"),
    ):
        runtime.energy, capacity[0] = result, usable
        answer = await client.ok("model", vehicle=A)
        assert answer["energy_state"] == state
        assert {k: answer[k] for k in nothing} == nothing


async def test_the_newest_change(
    hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-LOG-18: LOG-17.1, 17.7, 17.8: for 60 days, in any period, of this vehicle."""
    runtime = hub.runtime_data
    monkeypatch.setattr(runtime, "capacity", lambda _vehicle: 61.234)
    run = await march(runtime)
    now, days = now_us(), 24 * HOUR
    old = ConsumptionChange(True, now - 99 * days, now - 90 * days, 0.1, 0.02)
    fake = fake_march()

    def shown(*changes: ConsumptionChange) -> Any:
        fake.shown = replace(learned(), changes=changes)
        return views._recent_change(fake, now)

    for off, news in ((-1, False), (0, True), (1, True)):
        one = replace(old, detected=now - 60 * days + off)
        assert (shown(one) is not None) is news, off
    assert shown() is None
    # LOG-17.1: the bounds of a size keep their sign
    for size, lo, hi in ((0.03, -0.01, 0.07), (-0.1, -0.14, -0.06)):
        got = shown(replace(old, detected=now, size=size))
        assert (got["size"], got["size_lo"], got["size_hi"]) == (size, lo, hi)
    young = ConsumptionChange(False, now - 9 * days, now - 2 * days)
    assert shown(old, young) == {
        "direction": "less", "begin": young.begin, "detected": young.detected,
        "size": None, "size_lo": None, "size_hi": None, "uncertainty": None,
    }  # fmt: skip
    runtime.energy = EnergyResult(run, 1, {A: fake, B: FakeVehicle()})
    today = {"granularity": "week"}
    for period in (MARCH, {"vehicle": A} | today):
        answer = await client.ok("overview", **period)
        assert answer["change"]["detected"] == young.detected
    assert (await client.ok("overview", vehicle=B, **today))["change"] is None
    runtime.energy = None
    assert (await client.ok("overview", **MARCH))["change"] is None


async def test_no_energy_without_a_result_for_the_run(
    hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-LOG-13: LOG-10.2, LOG-11.1, LOG-11.3 and ANA-08.6.

    Null instead of 0 or the energy of another run; the wallbox needs no capacity.
    """
    runtime = hub.runtime_data
    capacity: list[float | None] = [61.234]

    def usable_of(owner: str) -> float | None:  # the other vehicle: the opposite
        return capacity[0] if owner == A else None if capacity[0] else 50.0

    monkeypatch.setattr(runtime, "capacity", usable_of)
    run = await march(runtime)
    fake = fake_march()
    box = HubEnergy(Quantity(None, None, None), None)  # unknown, not missing
    known = {"unassigned": bounds(), "outside": None}
    full = EnergyResult(run, 1, {A: fake}, box)
    zero = HubEnergy(Quantity(0.0, 0.0, 9.5), 0.0)
    cases = {
        "no computation": (None, 61.234, NO_HUB),
        "the new run is still computed": (replace(full, run_id=run - 1), 61.2, NO_HUB),
        "rows older than the result": (replace(full, run_id=run + 1), 61.2, NO_HUB),
        "failed": (replace(full, error="ValueError"), 61.2, NO_HUB),
        "no capacity": (replace(full, vehicles={B: fake}), None, known),
        "just entered": (replace(full, vehicles={}), 61.2, known),
        "just removed": (full, None, known),
        "wallbox energy 0": (
            replace(full, vehicles={}, hub=zero),
            None,
            {"unassigned": bounds(0.0, 9.5), "outside": 0.0},
        ),
        "no wallbox": (replace(full, hub=None), None, NO_HUB),
    }
    for case, (result, usable, wallbox) in cases.items():
        state = "capacity_missing" if usable is None else "unavailable"
        runtime.energy, capacity[0] = result, usable
        answers = await energy_answers(client)
        view = answers["overview"]
        rows = rows_of(answers["logbook"]) + rows_of(answers["charge_entries"])
        found = [view["current"]["energy"], view["previous"]["energy"]]
        assert [*found, *(r["energy"] for r in rows)] == [None] * 6, case
        assert view["last_trip"]["energy"] is None, case
        names = ("overview", "logbook", "charge_entries")
        assert [answers[n]["energy_state"] for n in names] == [state] * 3, case
        assert answers["quality"]["energy"] == NO_COUNTS | wallbox | {
            "capacity_missing": usable is None, "energy_state": state
        }, case  # fmt: skip
    assert not fake.asked


async def test_quality_without_the_database(
    hass: HomeAssistant, hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LOG-10.1, LOG-11.1: a missing capacity is known without the database."""
    runtime = hub.runtime_data
    capacity: list[float | None] = [61.234]
    monkeypatch.setattr(runtime, "capacity", lambda _vehicle: capacity[0])
    runtime.energy = EnergyResult(await march(runtime), 1, {A: FakeVehicle()})
    data = await client.ok("quality", vehicle=A)
    assert data["energy"]["conflicts"] == 0 and data["energy"]["assumed_share"] is None
    assert "energy" not in data["database"]["data"]
    await backup.async_pre_backup(hass)
    for usable, state in ((61.234, "unavailable"), (None, "capacity_missing")):
        capacity[0] = usable
        data = await client.ok("quality", vehicle=A)
        assert data["energy"] == NO_COUNTS | NO_HUB | {
            "capacity_missing": usable is None, "energy_state": state
        }  # fmt: skip
    await backup.async_post_backup(hass)


async def test_a_new_capacity(
    hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-47 and ANA-08.6, with a real computation: a notice and a new revision."""
    runtime = hub.runtime_data
    capacity: list[float | None] = [None]
    monkeypatch.setattr(runtime, "capacity", lambda _vehicle: capacity[0])
    await march(runtime)
    await runtime.async_transaction(_same_bindings)
    revisions = [(await client.ok("overview", **MARCH))["revision"]]
    await client.ok("subscribe")
    await client.event()

    for usable in (60.0, 70.0):
        capacity[0] = usable
        runtime.evaluator.async_capacity_changed()
        assert await client.event() == {"type": "published"}
        view = await client.ok("overview", **MARCH)
        revisions.append(view["revision"])
        assert view["current"]["energy"] is not None
        trips = await client.ok("logbook", **MARCH)
        # Every row found its energy; rows without evidence have no value.
        found = [r["energy"] for r in rows_of(trips)]
        assert [(e["value"], e["reason"]) for e in found] == [
            (None, "charge_bridged")
        ] * 2
    assert len(set(revisions)) == 3
    old = {"revision": revisions[-2], "cursor": "2025-03-04"}
    assert await client.error("logbook", **MARCH, **old) == "revision_changed"
    await client.ok("logbook", **MARCH, **old | {"revision": revisions[-1]})

    runtime.evaluator._set_view(runtime.evaluator.view)  # nothing new
    await client.silent()


async def test_energy_in_diagnostics_and_logs(
    hass: HomeAssistant,
    hub: Any,
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """T-ANA-06: ANA-08.4, 08.7 and 08.8; counts and states, never a value."""
    caplog.set_level(logging.DEBUG, logger="custom_components.skoda_analytics")
    runtime = hub.runtime_data
    monkeypatch.setattr(runtime, "capacity", lambda v: 61.234 if v == A else None)
    at = us(2025, 3, 3, 8)
    stored = {"departure": {"soc": [at, 87.654]}, "temp": [at, 13.25]}
    run = await publish(
        runtime, [trip(at, 10, evidence=json.dumps({"energy": stored}))]
    )
    fake = FakeVehicle(
        trips={
            1: TripEnergy(13.579, flags=("provisional", "assumed_uncharged")),
            2: TripEnergy(reason="no_anchor", flags=("assumed_uncharged",)),
        },
        charges={
            1: ChargeEnergy(13.579, reason="conflict", flags=("source_conflict",))
        },
        conflicts=1,
        source_conflicts=1,
        assumed_share=2 / 3,
    )
    counts = {
        "conflicts": 1, "source_conflicts": 1, "assumed_share": 0.667,
        "reasons": {"no_anchor": 1, "conflict": 1},
        "flags": {"provisional": 1, "assumed_uncharged": 2, "source_conflict": 1},
    }  # fmt: skip
    texts = []
    for result, state, energy in (
        (None, None, None),
        (EnergyResult(run, 3, {A: fake}, algorithm_version=4), (4, None), counts),
        (EnergyResult(run, 4, error="ValueError"), (0, "ValueError"), None),
    ):
        runtime.energy = result
        data = await async_get_config_entry_diagnostics(hass, hub)
        assert data["energy"] == (
            state
            and {"energy_version": 7, "algorithm_version": state[0], "error": state[1]}
        )
        assert [(v["capacity_set"], v["energy"]) for v in data["vehicles"]] == [
            (True, energy), (False, None),
        ]  # fmt: skip
        texts.append(json.dumps(data))
        answers = json.dumps(await energy_answers(client))
        assert "87.654" not in answers and "13.25" not in answers  # no evidence
    logs = [r.getMessage() for r in caplog.records if "skoda_analytics" in r.name]
    for value in ("13.579", "61.234", "87.654", "13.25"):
        assert value not in "\n".join([*texts, *logs]), value


# --------------------------------------------- the page's stand-in (T-LOG-09)


def _shape(value: Any, path: str = "") -> set[str]:
    """The key paths of an answer, without its values."""
    if isinstance(value, dict):
        return {p for k, v in value.items() for p in _shape(v, f"{path}.{k}")}
    if isinstance(value, list) and any(isinstance(v, dict) for v in value):
        return {p for v in value for p in _shape(v, f"{path}[]")}
    return {path.removeprefix(".")}


async def test_shapes_of_the_answers(
    hub: Any, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test page simulates exactly these answers (format.test.mjs; T-LOG-12).

    T-LOG-26: LOG-30.1 to 30.7, 30.9, 30.10: every field there is, in each form.
    """
    monkeypatch.setattr(hub.runtime_data, "capacity", lambda _vehicle: 61.234)
    start = us(2031, 5, 5, 8)
    counts = {f"vehicle_1.validation.{name}": 0.9 for name in views.RATES}
    lost = {"class": "unallocated", "start_lo": None}
    charges = [
        charge(start + i * DAY + 2 * HOUR, start + i * DAY + 4 * HOUR) for i in range(3)
    ]
    trips = [trip(start, 12), trip(start + HOUR, 8), trip(start + 5 * HOUR, 9)]
    outage = trip(start + 9 * HOUR, 30, **lost)
    await publish(hub.runtime_data, [*trips, outage], charges)

    async def rows(name: str = "logbook") -> list[dict[str, Any]]:
        args = MARCH | {"date": "2031-05-07"}
        found = rows_of(await client.ok(name, **args))
        return sorted(found, key=lambda r: r["start"]["hi"])

    async def do(kind: str, row: dict[str, Any], field: str, **more: Any) -> None:
        numbers[0] += 1
        fields = {"targets": [{"target": row["target"], "expected": 0}]} | more
        command_id = f"00000000-0000-4000-9000-{numbers[0]:012}"
        fields |= {"vehicle": A, "command_id": command_id, "kind": kind}
        assert (await client.ok("command", **fields))["stored"], field

    numbers = [0]
    drivers = []
    for i, name in enumerate(("One", "Two")):
        fields = {"command_id": f"00000000-0000-4000-a000-{i:012}"}
        answer = await client.ok("command", **fields, kind="create_driver", name=name)
        drivers.append(answer["driver"])
    first, second, third, unexplained = await rows()
    await do("assign", first, "driver", driver=drivers[0])
    await do("assign", second, "driver", driver=drivers[1])
    await do("note", third, "note", note="Note")
    times = {"start": start + 9 * HOUR, "end": start + 9 * HOUR + MIN}
    await do("manual_trip", unexplained, "manual", lo=1030, hi=1040, **times)
    for row, kwh in zip(await rows("charge_entries"), (10, 20, 30), strict=True):
        await do("receipt", row, "receipt", kwh=kwh)

    # Afterwards: two trips are one, one has gone, one was recorded; two
    # charges are one. Every list of `attention` has an entry.
    joined = charge(charges[0]["start_hi"], charges[1]["end_hi"], evidence_key="i:1")
    run = await publish(
        hub.runtime_data,
        [
            trip(start, 20),
            trip(start + 9 * HOUR, 9, **lost),
            trip(start + 9 * HOUR, 30),
        ],
        [joined, charges[2]],
        counts,
    )
    sessions = [
        {
            "run_id": run, "evidence_key": f"w:{i}", "state": "consolidated",
            "mapping_version": 1, "start_lo": at, "start_hi": at, "end_lo": at + HOUR,
            "end_hi": at + HOUR, "link": "none", "evidence": "{}",
        }
        for i, at in enumerate((joined["start_hi"], joined["start_hi"] + HOUR))
    ]  # fmt: skip

    def add(db: Any, _session: int) -> None:
        for row in sessions:
            _insert(db, "wallbox_session", row)
        db.conn.execute(
            "UPDATE charging_segment SET session_id = 1 WHERE charge_id = 1"
        )

    await hub.runtime_data.async_transaction(add)
    hub.runtime_data.logbooks._kept.clear()
    await do("split", (await rows())[0], "split", at=1005)
    month = MARCH | {"date": "2031-05-07", "sessions": True}
    listed = rows_of(await client.ok("charge_entries", **month))
    (alone,) = (r for r in listed if r["type"] == "session")
    await do("link", alone, "link", to="other")
    marker = {"vehicle": A, "command_id": "00000000-0000-4000-b000-000000000000"}
    marker |= {
        "kind": "marker",
        "marker": "workshop",
        "at": us(2025, 5, 5),
        "note": "Note",
    }
    marked = await client.ok("command", **marker)
    marker["command_id"] = marker["command_id"][:-1] + "1"
    changed = {"concerns": marked["command"], "expected": marked["command"]}
    await client.ok("command", **marker | {"kind": "change_marker"} | changed)
    ids = (1, 2, 3)
    fake = FakeVehicle(
        trips={i: TripEnergy(converted=AtBaseSpeed(20, 18, 23, 85)) for i in ids},
        charges={i: ChargeEnergy() for i in ids},
    )
    young = replace(learned().changes[0], detected=now_us())
    fake.shown = replace(learned(), changes=(young,))
    hub.runtime_data.energy = EnergyResult(run, 1, {A: fake}, HubEnergy())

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
            dated = DATED if "granularity" in args else {}
            answer = await client.ok(name, **args | dated)
        shapes[name] = sorted(_shape(answer))
    limits = {"items": 500, "name": 50, "note": 500, "receipt": 300}
    assert (await client.ok("info"))["limits"] == limits  # LOG-30.10
    path = Path(__file__).parent / "frontend" / "shapes.json"
    assert shapes == json.loads(path.read_text(encoding="utf-8"))


def test_fields_of_the_requests() -> None:
    """T-LOG-19: LOG-18.1: the simulated backend refuses every other field.

    T-LOG-26: LOG-30.11: the two replaced commands are gone.
    """
    assert not {"trips", "charges"} & {*api.COMMANDS}
    fields = {name: sorted(map(str, c[1])) for name, c in api.COMMANDS.items()}
    path = Path(__file__).parent / "frontend" / "commands.json"
    assert fields == json.loads(path.read_text(encoding="utf-8"))
