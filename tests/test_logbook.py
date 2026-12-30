"""Commands and views of the logbook over the API (LOG-20 to LOG-29, SEC-07).

T-LOG-02, T-LOG-21 to T-LOG-24, T-SEC-05 and the end-to-end part of T-ENE-29.
The rules themselves are tested in `test_corrections.py`. All rows, names and
texts are invented (GRD-06).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.skoda_analytics import api, backup, commands
from custom_components.skoda_analytics.charging import ChargingParams
from custom_components.skoda_analytics.const import CONF_WALLBOX, DOMAIN
from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.skoda_analytics.energy_model import (
    EnergyResult,
    HubEnergy,
    TripEnergy,
)
from custom_components.skoda_analytics.entries import Logbooks
from custom_components.skoda_analytics.publication import invalidate, invalidate_imports

from .conftest import until
from .synthetic_energy import FakeVehicle
from .synthetic_polls import CAR, Story, data_set, store
from .test_api import (  # noqa: F401 - fixtures
    HOUR,
    MIN,
    A,
    B,
    Client,
    _insert,
    _same_bindings,
    charge,
    client,
    hub,
    publish,
    trip,
    us,
)
from .test_bounded import _run, _Runtime

START = us(2025, 3, 3, 8)
MARCH = {"vehicle": A, "granularity": "month", "date": "2025-03-14"}
TRIPS = [
    trip(START, 10),
    trip(START + 5 * HOUR, 20),
    trip(START + 10 * HOUR, 30, **{"class": "unallocated", "start_basis": "open"}),
    trip(START + 24 * HOUR, 40),
]


class Book(Client):
    """A client that writes."""

    def __init__(self, ws: Any, runtime: Any) -> None:
        super().__init__(ws)
        self.runtime = runtime

    def message(self, kind: str, **data: Any) -> dict[str, Any]:
        if not kind.endswith(("_driver", "_active")):
            data = {"vehicle": A} | data
        return {"command_id": str(uuid.uuid4()), "kind": kind} | data

    async def do(self, kind: str, **data: Any) -> dict[str, Any]:
        """A command that is stored."""
        answer = await self.ok("command", **self.message(kind, **data))
        assert answer["stored"], answer
        return answer

    async def refused(self, kind: str, **data: Any) -> str:
        """The code of a command that must not be stored."""
        before = await self.log()
        answer = await self.call("command", **self.message(kind, **data))
        assert await self.log() == before
        if answer["success"]:
            assert answer["result"]["stored"] is False
            return answer["result"]["code"]
        code = answer["error"]["code"]
        assert answer["error"]["message"] == api.ERRORS[code]
        return code

    async def driver(self, name: str) -> str:
        return (await self.do("create_driver", name=name))["driver"]

    async def rows(self, **more: Any) -> list[dict[str, Any]]:
        """All rows of the month, the oldest first."""
        answer = await self.ok("logbook", **MARCH | more)
        return [r for d in reversed(answer["days"]) for r in reversed(d["rows"])]

    async def on(self, field: str, *rows: int) -> list[dict[str, Any]]:
        """Targets for rows of the month, with their expected state."""
        found = await self.rows(hidden=True)
        return [target(found[i], field) for i in rows]

    async def log(self) -> list[Any]:
        """The three tables."""
        return await self.runtime.async_query(
            lambda db: [
                db.conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall()
                for t in ("correction", "correction_target", "driver")
            ]
        )


def target(row: dict[str, Any], field: str) -> dict[str, Any]:
    return {"target": row["target"], "expected": row["numbers"][field]}


@pytest.fixture
async def book(hub: Any, client: Client) -> Book:  # noqa: F811
    """The logbook of a vehicle with four rows."""
    await publish(hub.runtime_data, TRIPS)
    return Book(client.ws, hub.runtime_data)


# ---------------------------------------------------------------- drivers


async def test_drivers(book: Book) -> None:
    """T-LOG-22: LOG-21.1 to 21.4, 23.1, 28.6; no name in the log (D-77)."""
    one = await book.driver("Änne")
    # the same letters, also typed as a letter and an accent
    for same in ("ÄNNE", "A\u0308nne"):
        assert await book.refused("create_driver", name=same) == "name_taken"
    assert await book.driver("x" * 50)
    for bad in ("", "x" * 51, " a", "a ", "a\nb", None, 5):
        assert await book.refused("create_driver", name=bad) == "invalid_format"
    drivers = (await book.ok("drivers"))["drivers"]
    assert [d["name"] for d in drivers] == ["x" * 50, "Änne"]
    number = drivers[1]["number"]
    assert drivers[1] == {
        "driver": one, "name": "Änne", "active": True, "number": number,
    }  # fmt: skip

    await book.do("assign", driver=one, targets=await book.on("driver", 0))
    off = {"driver": one, "expected": number, "active": False}
    assert await book.refused("set_driver_active", **off | {"expected": 0}) == (
        "conflict"
    )
    done = await book.do("set_driver_active", **off)
    assert await book.refused("set_driver_active", **off) == "conflict"
    assert (await book.rows())[0]["driver"] == one  # keeps the trip
    more = {"driver": one, "targets": await book.on("driver", 1)}
    assert await book.refused("assign", **more) == "driver_inactive"
    assert await book.refused("assign", **more | {"driver": "unknown"}) == "not_found"

    # The name of an inactive driver is free, and then taken for the old one.
    await book.driver("änne")
    on = off | {"active": True, "expected": done["command"]}
    assert await book.refused("set_driver_active", **on) == "name_taken"
    rename = {"driver": one, "expected": done["command"], "name": "Berta"}
    assert await book.refused("rename_driver", **rename | {"driver": "x"}) == (
        "not_found"
    )
    done = await book.do("rename_driver", **rename)
    await book.do("set_driver_active", **on | {"expected": done["command"]})
    names = {d["name"]: d["active"] for d in (await book.ok("drivers"))["drivers"]}
    assert names == {"x" * 50: True, "Berta": True, "änne": True}
    assert await book.refused("undo", concerns=done["command"]) == "not_found"
    correction, targets, _ = await book.log()
    for name in ("nne", "Berta", "xxx"):
        assert name not in json.dumps([correction, targets], ensure_ascii=False)


# -------------------------------------------------- repetition and storage


def everything(book: Book, driver: str) -> list[tuple[str, Any]]:
    """Each kind of command once, with a function that gives its fields."""

    async def rows(field: str, *index: int, **more: Any) -> dict[str, Any]:
        return {"targets": await book.on(field, *index)} | more

    async def items(field: str, **more: Any) -> dict[str, Any]:
        wanted = "charge" if field == "receipt" else "session"
        days = (await book.ok("charge_entries", **MARCH, sessions=True))["days"]
        row = next(r for d in days for r in d["rows"] if r["type"] == wanted)
        return {"targets": [target(row, field)]} | more

    async def none(**more: Any) -> dict[str, Any]:
        return more

    async def last(kind: str, **more: Any) -> dict[str, Any]:
        log = (await book.ok("corrections", vehicle=A))["commands"]
        return {"concerns": next(c["command"] for c in log if c["kind"] == kind)} | more

    async def marker(**more: Any) -> dict[str, Any]:
        (found,) = (await book.ok("markers", vehicle=A))["markers"]
        return {"concerns": found["command"], "expected": found["number"]} | more

    time = {"start": START + 10 * HOUR, "end": START + 10 * HOUR + 10 * MIN}
    return [
        ("assign", lambda: rows("driver", 0, 1, driver=driver)),
        ("hide", lambda: rows("hidden", 0)),
        ("restore", lambda: rows("hidden", 0)),
        ("note", lambda: rows("note", 1, note="A note")),
        ("split", lambda: rows("split", 1, at=1015)),
        ("remove_split", lambda: last("split")),
        ("manual_trip", lambda: rows("manual", 2, lo=1030, hi=1060, **time)),
        ("remove_manual_trip", lambda: last("manual_trip")),
        ("marker", lambda: none(marker="software", at=START, note="m")),
        ("change_marker", lambda: marker(marker="workshop", at=START)),
        ("remove_marker", lambda: marker()),
        ("undo", lambda: last("note")),
        ("rename_driver", lambda: none(driver=driver, expected=1, name="Berta")),
        ("create_driver", lambda: none(name="Conny")),
        ("receipt", lambda: items("receipt", kwh=30.5)),
        ("link", lambda: items("link", to="other")),
    ]  # fmt: skip


def session(at: int, **changes: Any) -> dict[str, Any]:
    """A wallbox session of two hours."""
    return {
        "evidence_key": f"w:{at}", "state": "consolidated", "mapping_version": 1,
        "start_lo": at - MIN, "start_hi": at, "end_lo": at + 2 * HOUR,
        "end_hi": at + 2 * HOUR + MIN, "link": "none", "evidence": "{}",
    } | changes  # fmt: skip


async def add_sessions(runtime: Any, *rows: dict[str, Any]) -> None:
    def write(db: Any, _session: int) -> None:
        (run,) = db.conn.execute("SELECT run_id FROM eval_run").fetchone()
        for row in rows:
            _insert(db, "wallbox_session", {"run_id": run} | row)

    await runtime.async_transaction(write)
    runtime.logbooks._kept.clear()


CHARGED = START + 48 * HOUR


async def test_every_command_once(
    hass: HomeAssistant, hub: Any, book: Book,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """T-LOG-21: LOG-20.1 to 20.6: once, completely, and the same after a restart.

    LOG-20.5: the rows of the evaluation and the overview stay as they are.
    """
    runtime = book.runtime
    await publish(runtime, TRIPS, [charge(CHARGED, CHARGED + 2 * HOUR)])
    await add_sessions(runtime, session(CHARGED))
    driver = await book.driver("Synthetic driver")

    def dump(db: Any) -> list[Any]:
        tables = db.conn.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT IN"
            " ('correction', 'correction_target', 'driver', 'sqlite_sequence')"
        ).fetchall()
        # The recording goes on; its tables are not ours to compare.
        own = [t for (t,) in tables if t not in ("observation", "session", "gap")]
        return [db.conn.execute(f"SELECT * FROM {t}").fetchall() for t in own]

    async def old() -> list[Any]:
        answer = await book.ok("overview", **MARCH)
        answer.pop("revision")
        return [await runtime.async_query(dump), answer]

    before = await old()
    sent = []
    broken = 0
    for kind, fields in everything(book, driver):
        message = book.message(kind, **await fields())
        # A failure at each statement and at the commit leaves nothing.
        log = await book.log()
        for statement in range(4):
            count = [0]

            def fail(sql: str, *args: Any, n: int = statement, c: list = count) -> None:
                c[0] += 1
                if c[0] == n + 1:
                    raise sqlite3.OperationalError(f"disk {sql}")

            with Failing(runtime, fail) as armed:
                answer = await book.call("command", **message)
            if not armed.fired:
                break
            broken += 1
            assert answer["error"] == {
                "code": "failed", "message": api.ERRORS["failed"],
            }  # fmt: skip
            assert await book.log() == log, (kind, statement)
        answer = await book.ok("command", **message)
        assert answer["stored"], (kind, answer)
        assert await book.ok("command", **message) == answer
        sent.append((message, answer))
    assert broken >= 2 * len(sent)
    assert {m["kind"] for m, _ in sent} | {"set_driver_active"} == {*commands._SCHEMAS}
    numbers = [a["command"] for _, a in sent]
    assert numbers == sorted(set(numbers))
    assert await old() == before

    log = await book.log()
    assert len(log[0]) == len(sent) + 1
    state = [
        (await book.rows(hidden=True)),
        (await book.ok("corrections", vehicle=A))["commands"],
    ]
    assert await hass.config_entries.async_reload(hub.entry_id)
    await until(hass, lambda: hub.runtime_data.activated)
    book.runtime = hub.runtime_data
    for message, answer in sent:  # long after, the state has changed since
        assert await book.ok("command", **message) == answer
        assert await book.call("command", **message | {"vehicle": B}) != answer
    message, _ = sent[3]
    changed = message | {"note": "Another"}
    assert await book.error("command", **changed) == "command_reused"
    assert await book.log() == log
    rows = await book.rows(hidden=True)
    names = ("target", "key", "group")  # new after a restart
    assert [{k: v for k, v in r.items() if k not in names} for r in rows] == [
        {k: v for k, v in r.items() if k not in names} for r in state[0]
    ]
    assert (await book.ok("corrections", vehicle=A))["commands"] == state[1]


class Failing:
    """Lets the writer's connection fail at a statement of a command."""

    def __init__(self, runtime: Any, fail: Any) -> None:
        self.db = runtime.writer._db
        self.fail = fail
        self.fired = False

    def __enter__(self) -> Failing:
        self.conn = conn = self.db.conn
        outer = self

        class Conn:
            def _count(self, sql: str) -> None:
                if sql.lstrip().startswith("INSERT INTO") and (
                    "correction" in sql or "driver" in sql
                ):
                    try:
                        outer.fail(sql)
                    except sqlite3.Error:
                        outer.fired = True
                        raise

            def execute(self, sql: str, *args: Any) -> Any:
                self._count(sql)
                return conn.execute(sql, *args)

            def executemany(self, sql: str, *args: Any) -> Any:
                self._count(sql)
                return conn.executemany(sql, *args)

            def __getattr__(self, name: str) -> Any:
                return getattr(conn, name)

        self.db.conn = Conn()
        self.commit = self.db.commit

        def commit() -> None:
            if conn.in_transaction and conn.total_changes != self.changes:
                try:
                    self.fail("commit")
                except sqlite3.Error:
                    self.fired = True
                    raise
            self.commit()

        self.changes = conn.total_changes
        self.db.commit = commit
        return self

    def __exit__(self, *_args: Any) -> None:
        self.db.conn = self.conn
        del self.db.commit


# ------------------------------------------------------------------ the form

GOOD: dict[str, dict[str, Any]] = {
    "assign": {"targets": [{"target": "t", "expected": 0}], "driver": None},
    "note": {"targets": [{"target": "t", "expected": 0}], "note": ""},
    "split": {"targets": [{"target": "t", "expected": 0}], "at": 5},
    "receipt": {"targets": [{"target": "t", "expected": 0}], "kwh": 1},
    "link": {"targets": [{"target": "t", "expected": 0}], "to": "other"},
    "marker": {"marker": "software", "at": 5},
    "undo": {"concerns": 1},
    "create_driver": {"name": "A"},
    "set_driver_active": {"driver": "d", "expected": 1, "active": True},
}


def _many(n: int) -> list[dict[str, Any]]:
    return [{"target": f"t{i}", "expected": 0} for i in range(n)]


CHARGE = {"target": "c", "expected": 0}
NAN, INF = float("nan"), float("inf")
FORMS: list[tuple[str, str, list[Any], list[Any]]] = [
    ("assign", "targets", [_many(1), _many(500)],
     [_many(0), _many(501), _many(1) * 2, None, "t", [{"target": "t"}],
      [{"target": "t", "expected": -1}], [{"target": "t", "expected": True}],
      [{"target": "t", "expected": 0, "x": 1}], [{"target": "", "expected": 0}],
      [{"target": "t" * 201, "expected": 0}]]),
    ("note", "targets", [_many(1)], [_many(2)]),
    ("assign", "driver", [None, "d"], [5, "", "d" * 201]),
    ("note", "note", ["", "x" * 500, "a\nb\r\n", "'; DROP TABLE driver; --",
                      "<img src=x onerror=alert(1)>", "\U0001f697"],
     ["x" * 501, "a\tb", "a\x00", "\x7f", "\ud800", None, 5]),
    ("split", "at", [5, 5.0, 0], [5.5, NAN, INF, True, "5", None, 1 << 62]),
    ("split", "time", [None, 0, 5], [-1, 5.0, "5", True, 1 << 62]),
    ("receipt", "kwh", [None, 0.05, 300, 300.0], [0, -1, 300.01, NAN, INF, True, "5"]),
    ("link", "to", ["other", "automatic"], ["charge", "x", None]),
    ("link", "charge", [], [CHARGE, None]),
    ("marker", "marker", ["tyres_summer", "tyres_winter", "software", "workshop"],
     ["tyres", None]),
    ("marker", "at", [0], [-1, 1.5, None]),
    ("marker", "note", ["x" * 500], ["x" * 501]),
    ("undo", "concerns", [1], [None, "1", -1, True]),
    ("create_driver", "vehicle", [], [A]),
    ("set_driver_active", "active", [True, False], [1, None]),
    ("undo", "command_id", ["00000000-0000-4000-8000-00000000000a"],
     ["", "x", "00000000-0000-4000-8000-00000000000A", "0" * 36, "0" * 32, 5, None]),
    ("undo", "vehicle", [A], [None, 5, ""]),
    ("undo", "kind", ["undo"], ["x", None, 5, [], "UNDO"]),
    ("undo", "extra", [], [1]),
]  # fmt: skip


def test_the_form_of_a_command() -> None:
    """T-SEC-05: SEC-07.3, LOG-20.6, 23.2, ENE-40.1: types, limits, numbers."""
    for kind, name, good, bad in FORMS:
        base = {"command_id": str(uuid.uuid4()), "kind": kind} | GOOD[kind]
        base |= {} if kind.endswith(("driver", "active")) else {"vehicle": A}
        commands.check(base)
        for value in good:
            assert commands.check(base | {name: value})[name] == value
        for value in bad:
            with pytest.raises(commands.ReadError) as err:
                commands.check(base | {name: value})
            assert err.value.code == "invalid_format", (kind, name, value)
        for key in base:
            if key != "note" or kind == "note":
                with pytest.raises(commands.ReadError):
                    commands.check({k: v for k, v in base.items() if k != key})
    link = {"command_id": str(uuid.uuid4()), "kind": "link", "vehicle": A}
    link |= {"targets": _many(1), "to": "charge", "charge": CHARGE}
    assert commands.check(link)["charge"] == CHARGE


# ------------------------------------------------------- expected state, undo


async def test_expected_state(hass: HomeAssistant, hub: Any, book: Book) -> None:  # noqa: F811
    """T-LOG-02: LOG-24.1 to 24.5, 29.1, SEC-07.2; one of two is stored."""
    one, two = await book.driver("One"), await book.driver("Two")
    targets = await book.on("driver", 0)
    sent = [book.message("assign", driver=d, targets=targets) for d in (one, two, None)]
    for message in sent:
        await book.ws.send_json_auto_id({"type": f"{DOMAIN}/command", **message})
    answers = [(await book.ws.receive_json())["result"] for _ in sent]
    assert [a["stored"] for a in answers] == [True, False, False]
    conflict = answers[1]
    assert (conflict["code"], conflict["targets"]) == (
        "conflict", [targets[0]["target"]],
    )  # fmt: skip
    assert conflict["rows"] == [(await book.rows())[0]]
    assert conflict["rows"][0]["driver"] == one
    # Another field of the same row does not matter, nor does its own answer.
    await book.do("note", note="x", targets=await book.on("note", 0))
    targets = await book.on("driver", 0, 1)
    await book.do("note", note="y", targets=await book.on("note", 0))
    # A run that leaves the row as it was does not matter either.
    await publish(book.runtime, TRIPS)
    await book.do("assign", driver=two, targets=targets)

    # One target that has changed: nothing of the command is stored.
    both = await book.on("driver", 0, 1)
    moved = [trip(START, 10), trip(START + 5 * HOUR, 21), *TRIPS[2:]]
    await publish(book.runtime, moved)
    before = await book.log()
    gone = await book.ok("command", **book.message("assign", driver=one, targets=both))
    assert (gone["code"], gone["targets"]) == ("outdated", [both[1]["target"]])
    assert gone["rows"] == [(await book.rows())[1]]
    assert await book.log() == before
    # The same words for another vehicle or for something that never was one.
    for wrong in (
        {"vehicle": B, "targets": [both[0]]},
        {"targets": [{"target": "x", "expected": 0}]},
        {"targets": [{"target": both[0]["target"] + "0", "expected": 0}]},
    ):
        message = book.message("assign", driver=one, **wrong)
        answer = await book.ok("command", **message)
        assert (answer["code"], answer["rows"]) == ("outdated", [])
    assert await book.refused("hide", vehicle="x", targets=both) == "not_found"

    both = await book.on("driver", 0)
    assert await hass.config_entries.async_reload(hub.entry_id)
    await until(hass, lambda: hub.runtime_data.activated)
    book.runtime = hub.runtime_data
    assert await book.refused("assign", driver=one, targets=both) == "outdated"


async def test_undo(book: Book) -> None:
    """T-LOG-02: LOG-24.6 to 24.8, 26.2, ENE-39.1: rules hold after an undo."""
    one, two = await book.driver("One"), await book.driver("Two")

    async def drivers() -> list[str | None]:
        return [r["driver"] for r in await book.rows()]

    first = await book.do("assign", driver=one, targets=await book.on("driver", 0, 1))
    later = await book.do("assign", driver=two, targets=await book.on("driver", 1))
    numbers = [r["numbers"].get("driver") for r in await book.rows()]
    assert numbers == [first["command"], later["command"], None, 0]
    assert await book.refused("undo", concerns=first["command"]) == "conflict"
    undone = await book.do("undo", concerns=later["command"])
    assert await drivers() == [one, one, None, None]
    assert (await book.rows())[1]["numbers"]["driver"] == undone["command"]
    assert await book.refused("undo", concerns=later["command"]) == "not_found"
    await book.do("undo", concerns=undone["command"])
    assert await drivers() == [one, two, None, None]
    assert await book.refused("undo", vehicle=B, concerns=first["command"]) == (
        "not_found"
    )

    time = {"start": START + 10 * HOUR, "end": START + 10 * HOUR + 10 * MIN}

    async def manual(lo: int, hi: int, **more: Any) -> dict[str, Any]:
        rows = await book.rows()
        i = next(
            i for i, r in enumerate(rows)
            if r["driver_state"] is None and r["odometer"]["start"] <= lo
            < r["odometer"]["end"]
        )  # fmt: skip
        targets = await book.on("manual", i)
        return {"targets": targets, "lo": lo, "hi": hi} | time | more

    a = await book.do("manual_trip", **await manual(1030, 1040))
    gone = await book.do("undo", concerns=a["command"])
    b = await book.do("manual_trip", **await manual(1035, 1045))
    assert await book.refused("undo", concerns=gone["command"]) == "overlap"
    await book.do("remove_manual_trip", concerns=b["command"])
    assert await book.refused("remove_manual_trip", concerns=b["command"]) == (
        "not_found"
    )
    await book.do("undo", concerns=gone["command"])
    assert [r["manual"] for r in await book.rows()].count(a["command"]) == 1

    summer = await book.do("marker", marker="tyres_summer", at=START)
    gone = await book.do("undo", concerns=summer["command"])
    await book.do("marker", marker="tyres_winter", at=START)
    assert await book.refused("undo", concerns=gone["command"]) == "overlap"


async def test_markers(book: Book) -> None:
    """ENE-39.1, LOG-24.3, 28.6."""
    now = now_us()
    assert await book.refused("marker", marker="workshop", at=now + HOUR) == "outside"
    made = await book.do("marker", marker="tyres_winter", at=START, note="Shop")
    for kind, code in (("tyres_summer", "overlap"), ("software", None)):
        fields = {"marker": kind, "at": START}
        if code:
            assert await book.refused("marker", **fields) == code
        else:
            await book.do("marker", **fields)
    (winter, _software) = (await book.ok("markers", vehicle=A))["markers"]
    assert winter == {
        "command": made["command"], "marker": "tyres_winter", "at": START,
        "note": "Shop", "number": made["command"],
    }  # fmt: skip
    assert (await book.ok("markers", vehicle=B))["markers"] == []
    change = {"concerns": made["command"], "expected": made["command"]}
    change |= {"marker": "tyres_winter", "at": START + 1}
    await book.do("change_marker", **change)
    assert await book.refused("change_marker", **change) == "conflict"
    assert await book.refused("remove_marker", concerns=1, expected=1) == "conflict"
    assert await book.refused("remove_marker", concerns=9, expected=1) == "not_found"
    assert await book.refused("remove_split", concerns=1) == "not_found"


# ------------------------------------------- split, manual trip, hidden rows


async def test_bounds_of_a_split(book: Book) -> None:
    """T-LOG-23: LOG-23.5, 25.1, 29.2: value and time inside the row."""
    row = (await book.rows())[1]
    lo, hi = row["start"]["lo"], row["end"]["hi"]
    for at, moment, code in (
        (1010, None, "outside"), (1030, None, "outside"), (1040, None, "outside"),
        (1011, lo - 1, "outside"), (1011, hi + 1, "outside"),
        (1011, lo, None), (1029, hi, None),
    ):  # fmt: skip
        fields = {"targets": [target(row, "split")], "at": at, "time": moment}
        if code:
            assert await book.refused("split", **fields) == code
        else:
            done = await book.do("split", **fields)
            await book.do("remove_split", concerns=done["command"])
            row = (await book.rows())[1]
    unexplained = [t | {"expected": 0} for t in await book.on("manual", 2)]
    for kind, fields in (
        ("split", {"at": 1035}), ("assign", {"driver": None}), ("note", {"note": "x"}),
        ("hide", {}),
    ):  # fmt: skip
        assert await book.refused(kind, targets=unexplained, **fields) == "not_allowed"
    manual = {"lo": 1001, "hi": 1005, "start": START, "end": START + 1}
    assert await book.refused(
        "manual_trip", targets=await book.on("driver", 0), **manual
    ) == ("not_allowed")

    await publish(book.runtime, [*TRIPS[:3], TRIPS[3] | {"state": "open"}])
    for kind, fields in (
        ("split", {"at": 1070}), ("assign", {"driver": None}), ("note", {"note": "x"}),
        ("hide", {}),
    ):  # fmt: skip
        targets = await book.on("driver", 3)
        assert await book.refused(kind, targets=targets, **fields) == "not_ended"


async def test_bounds_of_a_manual_trip(book: Book) -> None:
    """T-LOG-23: LOG-26.1, 26.2; without a lower bound the trip before counts."""
    begin, end = START + 10 * HOUR - 5 * MIN, START + 10 * HOUR + 30 * MIN
    trips = [dict(t) for t in TRIPS]
    for bound, earliest in ((begin, begin), (None, START + 5 * HOUR + 30 * MIN)):
        trips[2]["start_lo"] = bound
        await publish(book.runtime, trips)
        targets = await book.on("manual", 2)
        good = {"lo": 1030, "hi": 1060, "start": earliest, "end": end}
        for bad in (
            {"lo": 1029}, {"hi": 1061}, {"hi": 1030}, {"start": earliest - 1},
            {"end": end + 1}, {"start": end}, {"start": end, "end": begin},
        ):  # fmt: skip
            fields = {"targets": targets} | good | bad
            assert await book.refused("manual_trip", **fields) == "outside", bad
        done = await book.do("manual_trip", targets=targets, **good)
        rows = await book.rows()
        assert [r["class"] for r in rows] == [
            "candidate_trip", "candidate_trip", "confirmed_manual", "candidate_trip",
        ]  # fmt: skip
        await book.do("undo", concerns=done["command"])
    # Without a trip before there is no limit.
    await publish(book.runtime, trips[2:])
    fields = {"lo": 1000, "hi": 1001, "start": 1, "end": 2}
    await book.do("manual_trip", targets=await book.on("manual", 0), **fields)
    targets = await book.on("manual", 0)  # the rest; the other one is in 1970
    fields |= {"lo": 1000, "hi": 1002}
    assert await book.refused("manual_trip", targets=targets, **fields) == "outside"
    fields |= {"lo": 1001, "start": 1, "end": 3}
    assert await book.refused("manual_trip", targets=targets, **fields) == "overlap"


async def test_a_split_trip_has_its_energy_once(
    book: Book, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-LOG-23, T-LOG-26: LOG-25.2, 25.3, 26.3, 26.5, 27.3, 28.1, 30.1, 30.3, 30.4."""
    monkeypatch.setattr(book.runtime, "capacity", lambda _vehicle: 60.0)
    run = await publish(book.runtime, TRIPS)
    fake = FakeVehicle(trips={2: TripEnergy(value=4.0), 3: TripEnergy(value=6.0)})
    book.runtime.energy = EnergyResult(run, 1, {A: fake}, HubEnergy())
    before = [(r["distance"], r["energy"] and r["energy"]["value"])
              for r in await book.rows()]  # fmt: skip
    assert before == [(10, None), (20, 4.0), (30, 6.0), (40, None)]
    split = await book.do("split", targets=await book.on("split", 1), at=1012)
    time = {"start": START + 10 * HOUR, "end": START + 10 * HOUR + MIN}
    await book.do(
        "manual_trip", targets=await book.on("manual", 3), lo=1040, hi=1050, **time
    )
    rows = await book.rows()
    assert [r["distance"] for r in rows] == [10, 2, 18, 10, 10, 10, 40]
    a, b = rows[1:3]
    assert a["group"] == b["group"]
    assert (a["group"]["distance"], a["group"]["energy"]["value"]) == (20, 4.0)
    ends = [r["splits"] for r in rows]
    no = split["command"]
    assert ends[1:3] == [{"start": None, "end": no}, {"start": no, "end": None}]
    assert ends[:1] + ends[3:] == [{"start": None, "end": None}] * 5
    # A manual trip and what is left beside it have no energy of their own.
    assert [r["energy"] for r in rows] == [None] * 7
    assert all(r["group"] is None for r in rows[:1] + rows[3:])
    assert {(r["origin"], r["source"]) for r in rows} == {
        ("recorded", "own"), ("split", "own"), ("manual", None),
    }  # fmt: skip

    # A split manual trip is a whole, too, without a known energy.
    await book.do("split", targets=await book.on("split", 4), at=1045)
    parts = [r for r in await book.rows() if r["origin"] == "split" and r["manual"]]
    assert [r["distance"] for r in parts] == [5, 5]
    assert [r["group"] for r in parts] == [parts[0]["group"]] * 2
    assert (parts[0]["group"]["distance"], parts[0]["group"]["energy"]) == (10, None)
    await book.do("remove_split", concerns=parts[0]["splits"]["end"])
    assert [r["key"] for r in await book.rows()] == [r["key"] for r in rows]

    await book.do("hide", targets=await book.on("hidden", 0))
    (day,) = (await book.ok("logbook", **MARCH))["days"][1:]
    assert (day["distance"], day["hidden"]) == (60, {"rows": 1, "distance": 10})
    assert len(day["rows"]) == len(rows) - 2
    assert len(await book.rows(hidden=True)) == len(rows)


async def test_filters_and_pages(book: Book) -> None:
    """T-LOG-24: LOG-28.1, 28.2: no page mixes two states."""
    one, two = await book.driver("One"), await book.driver("Two")
    await book.do("assign", driver=one, targets=await book.on("driver", 0, 3))
    await book.do("assign", driver=two, targets=await book.on("driver", 1))

    async def shown(**filters: Any) -> list[float]:
        return [r["odometer"]["start"] for r in await book.rows(**filters)]

    assert await shown() == [1000, 1010, 1030, 1060]
    assert await shown(driver=one) == [1000, 1060]
    assert await shown(driver=two) == [1010]
    assert await shown(driver="open") == []
    merged = [trip(START, 30), *TRIPS[2:]]
    await publish(book.runtime, merged)
    assert await shown(driver="open") == [1000]  # `mixed`
    assert await shown(driver=two) == []
    await book.do("hide", targets=await book.on("hidden", 0))
    assert await shown(driver="open") == []
    assert await shown(driver="open", hidden=True) == [1000]

    book.runtime.params = replace(book.runtime.params, api_page_days=1)
    first = await book.ok("logbook", **MARCH)
    more = {"revision": first["revision"], "cursor": first["cursor"]}
    assert [d["date"] for d in first["days"]] == ["2025-03-04"]
    second = await book.ok("logbook", **MARCH, **more)
    assert ([d["date"] for d in second["days"]], second["cursor"]) == (
        ["2025-03-03"], None,
    )  # fmt: skip
    await book.do("marker", marker="software", at=START)
    assert await book.error("logbook", **MARCH, **more) == "revision_changed"


async def test_corrections(hass: HomeAssistant, book: Book) -> None:
    """T-LOG-24: LOG-28.3, 28.4, 26.4: the log and what needs a look."""
    issues = set(ir.async_get(hass).issues)
    one, two = await book.driver("One"), await book.driver("Two")
    await book.do("assign", driver=one, targets=await book.on("driver", 0))
    await book.do("assign", driver=two, targets=await book.on("driver", 1))
    await book.do("note", note="Gone", targets=await book.on("note", 3))
    time = {"start": START + 10 * HOUR, "end": START + 10 * HOUR + MIN}
    made = await book.do(
        "manual_trip", targets=await book.on("manual", 2), lo=1030, hi=1050, **time
    )
    for _ in range(50):
        await book.do("marker", marker="software", at=START)
    empty = {"orphaned": [], "superseded": [], "unused": [], "mixed": []}
    first = await book.ok("corrections", vehicle=A)
    assert first["attention"] == empty
    assert [c["kind"] for c in first["commands"]] == ["marker"] * 50
    more = {"vehicle": A, "cursor": first["cursor"]}
    second = await book.ok("corrections", **more, revision=first["revision"])
    assert "attention" not in second and second["cursor"] is None
    manual, note, *_ = second["commands"]
    user = (await hass.auth.async_get_users())[-1]
    assert (manual["command"], manual["user"]) == (made["command"], user.name)
    assert note["fields"] == {"note": "Gone"}
    assert "targets" not in note
    assert (note["count"], note["distance"]) == (1, 40)
    assert (note["start"], note["end"]) == (START + 24 * HOUR, START + 24.5 * HOUR)
    assert note["effective"] and note["undo"]
    assert await book.error("corrections", **more) == "invalid_format"
    assert await book.error("corrections", **more, revision="x") == "revision_changed"
    assert (await book.ok("corrections", vehicle=B))["commands"] == []

    def forget(db: Any, _session: int) -> None:
        db.conn.execute("UPDATE correction SET user_id = 'gone' WHERE kind = 'note'")

    await book.runtime.async_transaction(forget)
    second = await book.ok("corrections", **more, revision=first["revision"])
    assert [c["user"] for c in second["commands"][:2]] == [user.name, ""]

    # Trips merged, the unexplained distance recorded, the last trip gone.
    await publish(book.runtime, [trip(START, 30), trip(START + 10 * HOUR, 30)])
    listed = (await book.ok("corrections", vehicle=A))["attention"]
    assert [c["command"] for c in listed["orphaned"]] == [note["command"]]
    assert [c["command"] for c in listed["superseded"]] == [made["command"]]
    assert [r["distance"] for r in listed["mixed"]] == [30]
    assert set(ir.async_get(hass).issues) == issues


async def test_charges_and_sessions(book: Book) -> None:
    """T-LOG-24, T-ENE-29: LOG-28.5, 22.7, ENE-40.1, 41.1 to 41.3 over the API.

    T-LOG-26: LOG-30.6, 30.7: what is offered is what `link` accepts.
    """
    at = [START + 48 * HOUR + i * 6 * HOUR for i in range(4)]
    imported = {"kind": "imported_public", "evidence_key": "m:9"}
    charges = [
        charge(at[0], at[0] + HOUR), charge(at[1], at[1] + HOUR),
        charge(at[2], at[2] + HOUR, **imported), charge(at[3], None, state="open"),
    ]  # fmt: skip
    tolerance = ChargingParams().link_tolerance
    late = at[1] + HOUR + tolerance + MIN  # its start is up to a minute earlier
    await publish(book.runtime, TRIPS, charges)
    await add_sessions(
        book.runtime, session(at[0]), session(late), session(late + 1),
        session(at[2]), session(at[3], state="open", end_lo=None, end_hi=None),
    )  # fmt: skip

    async def entries() -> tuple[list[Any], list[Any]]:
        days = (await book.ok("charge_entries", **MARCH, sessions=True))["days"]
        rows = [r for d in reversed(days) for r in reversed(d["rows"])]
        there = [r for r in rows if r["type"] == "charge"]
        # Every session once: at its charge, else as a row.
        found = [r | {"charge": None} for r in rows if r["type"] == "session"]
        found += [
            r["session"] | {"type": "session", "charge": r["target"]}
            for r in there
            if r["session"]
        ]
        return there, sorted(found, key=lambda s: s["start"]["hi"])

    async def receipt(i: int, kwh: Any, **more: Any) -> str | None:
        fields = {"targets": [target((await entries())[0][i], "receipt")], "kwh": kwh}
        answer = await book.call("command", **book.message("receipt", **fields | more))
        return None if answer["success"] else answer["error"]["code"]

    assert [await receipt(i, 30) for i in range(4)] == [None, None, None, "not_ended"]
    first = (await entries())[0][0]
    assert first["receipt"] == {"command": 1, "kwh": 30}
    assert first["numbers"] == {"receipt": 1, "link": 0}
    old = [{"target": first["target"], "expected": 0}]
    assert await book.refused("receipt", targets=old, kwh=5) == "conflict"
    assert await receipt(0, 31.5) is None
    assert (await entries())[0][0]["receipt"]["kwh"] == 31.5
    assert await receipt(0, None) is None
    assert (await entries())[0][0]["receipt"] is None
    gone = [{"target": "x", "expected": 0}]
    assert await book.refused("receipt", targets=gone, kwh=5) == "outdated"

    async def link(i: int, to: int | str) -> str | None:
        there, sessions = await entries()
        fields: dict[str, Any] = {"targets": [target(sessions[i], "link")], "to": to}
        if isinstance(to, int):
            fields |= {"to": "charge", "charge": target(there[to], "link")}
        answer = await book.call("command", **book.message("link", **fields))
        return None if answer["success"] else answer["error"]["code"]

    async def unassigned() -> int:
        answer = await book.ok("quality", vehicle=A)
        return answer["database"]["data"]["unassigned_sessions"]

    # Heating after the first session has its fate: no row beside a charge.
    after = json.dumps({"after": f"w:{at[0]}"})
    heating = session(at[0] + 3 * HOUR, evidence=after)
    await add_sessions(book.runtime, heating)
    assert await unassigned() == 6 and len((await entries())[1]) == 6
    assert await link(0, 0) is None
    assert await unassigned() == 4 and len((await entries())[1]) == 5
    assert await link(0, "automatic") is None
    await book.runtime.async_transaction(
        lambda db, _s: db.conn.execute(
            "DELETE FROM wallbox_session WHERE evidence = ?", (after,)
        )
    )
    assert await unassigned() == 5
    for i, to, code in (
        (0, 1, "outside"), (1, 1, None), (2, 1, "outside"), (3, 2, "not_allowed"),
        (4, 3, "not_ended"), (4, "other", "not_ended"), (0, 0, None),
    ):  # fmt: skip
        assert await link(i, to) == code, (i, to)
    assert await unassigned() == 3
    there, sessions = await entries()
    assert sessions[0]["charge"] == there[0]["target"]
    assert there[0]["session"]["target"] == sessions[0]["target"]
    assert sessions[0]["link"]["to"] == "charge" and sessions[3]["charge"] is None
    assert await link(0, "other") is None
    assert (await entries())[0][0]["session"] is None
    assert await unassigned() == 4
    assert await link(0, "automatic") is None
    assert (await entries())[1][0]["link"] is None
    offered = [{c["target"]: c for c in s["candidates"]} for s in sessions]
    first, second = there[0]["target"], there[1]["target"]
    assert [set(o) for o in offered] == [{first}, {second}, set(), set(), set()]
    ((_, offer),) = offered[1].items()
    number = there[1]["numbers"]["link"]
    assert (offer["start"], offer["soc_gain"], offer["number"]) == (
        there[1]["start"], 40, number,
    )  # fmt: skip
    without = (await book.ok("charge_entries", **MARCH))["days"]
    assert {r["type"] for d in without for r in d["rows"]} == {"charge"}  # LOG-30.6

    # Linked by the evaluation to one session and by hand to the other.
    def automatic(session: int | None) -> Any:
        return lambda db, _s: db.conn.execute(
            "UPDATE charging_segment SET session_id = ? WHERE charge_id = 2", (session,)
        )

    await book.runtime.async_transaction(automatic(1))
    there, sessions = await entries()
    assert there[1]["session"]["target"] == sessions[1]["target"]
    assert [s["charge"] for s in sessions[:2]] == [None, there[1]["target"]]
    await book.runtime.async_transaction(automatic(None))

    # A second session at a charge that is taken by hand.

    def again(db: Any, _session: int) -> None:
        db.conn.execute(
            "UPDATE wallbox_session SET start_lo = ?, start_hi = ?, end_lo = ?,"
            " end_hi = ? WHERE session_id <= 2",
            (at[0], at[0], at[0] + HOUR, at[0] + HOUR),
        )

    await book.runtime.async_transaction(again)
    book.runtime.logbooks._kept.clear()
    assert await link(0, 0) is None
    assert await link(1, 0) == "overlap"


# ------------------------------------------------ what the page needs (LOG-30)


async def test_days_with_entries(book: Book) -> None:
    """T-LOG-26: LOG-30.1, 30.4: distance and strip of a day with entries."""
    late = us(2025, 3, 10, 23, 50)  # until 0:20 of the next day
    end = us(2025, 3, 31, 23, 50)
    lost = {"class": "unallocated", "start_basis": "open", "start_lo": None}
    trips = [
        trip(START, 10), trip(late, 20),
        trip(us(2025, 3, 20, 12), 30, **lost), trip(end, 40),
    ]  # fmt: skip
    await publish(book.runtime, trips)
    driver = await book.driver("Synthetic driver")

    async def days(**more: Any) -> dict[str, tuple]:
        """Per day: distance, listed, hidden, rows, trips of the strip."""
        answer = await book.ok("logbook", **MARCH, **more)
        assert [d["driver"] for d in answer["drivers"]] == [driver]
        found[0] = answer["hidden"]
        return {
            d["date"][8:]: (
                d["distance"], d["listed"], (*d["hidden"].values(),),
                [r["distance"] for r in d["rows"]], len(d["strip"]),
            )
            for d in answer["days"]
        }  # fmt: skip

    found = [0]
    none = (0, 0)
    plain = {
        "31": (40, 40, none, [40], 1), "20": (30, 30, none, [30], 1),
        "11": (None, 0, none, [], 1), "10": (20, 20, none, [20], 1),
        "03": (10, 10, none, [10], 1),
    }  # fmt: skip
    assert await days() == plain

    # Parts stay on the day of the whole trip, also after midnight.
    await book.do("split", targets=await book.on("split", 1), at=1015)
    time = us(2025, 3, 11, 0, 10)
    await book.do("split", targets=await book.on("split", 2), at=1020, time=time)
    await book.do(
        "split", targets=await book.on("split", 5), at=1080, time=end + 20 * MIN
    )
    parts = {"31": (40, 40, none, [20, 20], 1), "10": (20, 20, none, [10, 5, 5], 1)}
    assert await days() == plain | parts
    april = await book.ok("logbook", **MARCH | {"date": "2025-04-01"})
    assert [(d["distance"], d["rows"], len(d["strip"])) for d in april["days"]] == [
        (None, [], 1)
    ]

    # A hidden part counts; the trip leaves the strip with its last part.
    await book.do("hide", targets=await book.on("hidden", 0, 2))
    part = {"10": (20, 15, (1, 5), [10, 5], 1), "03": (10, 0, (1, 10), [], 0)}
    assert await days() == plain | parts | part
    assert found == [2]
    await book.do("hide", targets=await book.on("hidden", 1, 3))
    gone = {"10": (20, 0, (3, 20), [], 0), "03": (10, 0, (1, 10), [], 0)}
    assert await days() == {
        k: v for k, v in (plain | parts | gone).items() if k != "11"
    } | {"11": (None, 0, none, [], 0)}
    assert found == [4]
    everything = await days(hidden=True)
    assert everything["10"] == (20, 20, (3, 20), [10, 5, 5], 1)
    assert (everything["11"][-1], found) == (1, [4])

    # With a driver only days with a row of theirs.
    await book.do("assign", driver=driver, targets=await book.on("driver", 1, 6))
    assert await days(driver=driver) == {"31": (40, 20, none, [20], 1)}
    shown = await days(driver=driver, hidden=True)
    assert shown["10"] == (20, 5, (3, 20), [5], 1)
    assert [*shown] == ["31", "10"] and found == [4]
    assert await days(driver="open") == {"31": (40, 20, none, [20], 1)}

    # A trip by hand during an outage has its own day.
    fields = {"lo": 1030, "hi": 1040, "start": us(2025, 3, 15, 8)}
    fields["end"] = fields["start"] + HOUR
    await book.do("manual_trip", targets=await book.on("manual", 4), **fields)
    outage = await days()
    assert outage["15"] == (10, 10, none, [10], 0)
    assert outage["20"] == (20, 20, none, [20], 1)


REFUSED = ("outside", "overlap", "not_ended")  # a trip by hand beside it: overlap


async def test_what_is_offered_is_accepted(book: Book) -> None:
    """T-LOG-26: LOG-30.2, 25.1, 26.1: `places` and `times` against the commands.

    Known truth: every whole number near the row is tried.
    """

    async def accepts(row: dict[str, Any], **fields: Any) -> bool:
        kind = "split" if row["class"] != "unallocated" else "manual_trip"
        field = "split" if kind == "split" else "manual"
        message = book.message(kind, targets=[target(row, field)], **fields)
        answer = await book.call("command", **message)
        if not answer["success"]:
            assert answer["error"]["code"] in REFUSED, answer
            return False
        await book.do("undo", concerns=answer["result"]["command"])
        return True

    async def again(row: dict[str, Any]) -> dict[str, Any]:
        """The row with its present number."""
        return next(r for r in await book.rows() if r["target"] == row["target"])

    async def check(row: dict[str, Any]) -> tuple[Any, Any]:
        lo, hi = (round(row["odometer"][k]) for k in ("start", "end"))
        near = range(lo - 2, hi + 3)
        first, last = row["times"]["lo"], row["times"]["hi"]
        whole = {"start": first or 1, "end": last}
        if row["class"] != "unallocated":
            good = [n for n in near if await accepts(await again(row), at=n)]
            found = good and {"lo": good[0], "hi": good[-1]}
            assert good == [*range(good[0], good[-1] + 1)] if good else True
        else:
            pairs = [
                (a, b) for a in near for b in near
                if a < b and await accepts(await again(row), lo=a, hi=b, **whole)
            ]  # fmt: skip
            found = pairs and {
                "lo": min(a for a, _ in pairs), "hi": max(b for _, b in pairs)
            }  # fmt: skip
        assert (found or None) == row["places"], row["odometer"]
        if not found:
            return None, None
        if row["class"] != "unallocated":
            for moment, fits in (
                (first, True), (first - 1, False), (last, True), (last + 1, False),
            ):  # fmt: skip
                fields = {"at": found["lo"], "time": moment}
                assert await accepts(await again(row), **fields) == fits, moment
            return (found["lo"], found["hi"]), (first, last)
        limits = [({}, True), ({"end": last + 1}, False)]
        limits += [({"start": first - 1}, False)] if first else []
        for change, fits in limits:
            fields = found | whole | change
            assert await accepts(await again(row), **fields) == fits, change
        return (found["lo"], found["hi"]), (first, last)

    at = [START + i * 5 * HOUR for i in range(9)]
    lost = {"class": "unallocated", "start_basis": "open"}
    free = {"start_lo": None}
    await publish(
        book.runtime,
        [
            trip(at[0], 1), trip(at[1], 2), trip(at[2], 3),
            trip(at[3], 0.5), trip(at[4], 1, **lost), trip(at[5], 1.5, **lost),
            trip(at[6], 1, **free), trip(at[7], 2.5, **lost | free),
            trip(at[8], 9, state="open"),
        ],
    )  # fmt: skip
    found = [await check(r) for r in (await book.rows())[:-1]]
    trips = [(t - 5 * MIN, t + 30 * MIN) for t in at]
    assert found == [
        (None, None), ((1002, 1002), trips[1]), ((1004, 1005), trips[2]),
        (None, None),  # 1006 to 1006.5
        (None, None),  # 1006.5 to 1007.5: no whole kilometre
        ((1008, 1009), trips[5]),
        (None, None),  # 1009 to 1010
        ((1010, 1012), (trips[6][1], trips[7][1])),  # from the trip before
        ]  # fmt: skip
    running = (await book.rows())[-1]
    assert running["places"] is None
    assert not await accepts(running, at=1015)

    # Trips by hand beside each other narrow the times.
    await publish(book.runtime, [trip(at[0], 1), trip(at[1], 9, **lost)])
    begin, end = trips[1]
    for lo, hi, start, stop in (
        (1003, 1005, begin + 5 * MIN, begin + 10 * MIN),
        (1007, 1009, begin + 15 * MIN, end),
    ):
        row = next(
            r for r in await book.rows()
            if r["class"] == "unallocated" and r["odometer"]["end"] > hi
        )  # fmt: skip
        times = {"start": start, "end": stop}
        await book.do(
            "manual_trip", targets=[target(row, "manual")], lo=lo, hi=hi, **times
        )
    rows = {r["odometer"]["start"]: r for r in await book.rows()}
    assert sorted(rows) == [1000, 1001, 1003, 1005, 1007, 1009]
    assert await check(rows[1001]) == ((1001, 1003), (begin, begin + 5 * MIN))
    assert await check(rows[1005]) == (
        (1005, 1007), (begin + 10 * MIN, begin + 15 * MIN),
    )  # fmt: skip
    # No time is left behind the last one.
    assert rows[1009]["places"] is None
    fields = {"lo": 1009, "hi": 1010, "start": end - 1, "end": end}
    row = target(rows[1009], "manual")
    assert await book.refused("manual_trip", targets=[row], **fields) == "overlap"


async def test_entries_and_what_is_left_of_them(book: Book) -> None:
    """T-LOG-26: LOG-30.5, 30.9: numbers instead of targets; undo of the lost."""
    driver = await book.driver("Synthetic driver")
    many = 500
    trips = [trip(START + i * HOUR, 2) for i in range(many)]
    await publish(book.runtime, trips)
    rows = [r for r in await book.rows() if r["driver"] is None]
    all_rows = [target(r, "driver") for r in rows]
    assert len(all_rows) == many
    big = await book.do("assign", driver=driver, targets=all_rows)
    one = await book.do("note", note="x", targets=await book.on("note", many - 1))
    undone = await book.do("undo", concerns=one["command"])
    again = await book.do("undo", concerns=undone["command"])
    third = await book.do("undo", concerns=again["command"])
    await book.do("undo", concerns=third["command"])
    made = await book.do("marker", marker="software", at=START)
    fields = {"concerns": made["command"], "expected": made["command"]}
    await book.do("change_marker", **fields, marker="workshop", at=START)

    async def log() -> dict[str, Any]:
        return await book.ok("corrections", vehicle=A)

    last = START + (many - 1) * HOUR
    extent = {
        "count": 1,
        "distance": 2,
        "unit": "km",
        "start": last,
        "end": last + 30 * MIN,
    }
    commands_ = (await log())["commands"]
    shown = [
        (c["kind"], c["concerned"], {k: c[k] for k in extent}) for c in commands_
    ]  # fmt: skip
    # an undo of an undo restores, and so on
    assert [c["redone"] for c in commands_[2:7]] == [True, False, True, False, False]
    assert [c["undone"] for c in commands_[2:7]] == [False, True, False, True, False]
    nothing = {"count": 0, "distance": None, "unit": None, "start": None, "end": None}
    whole = {
        "count": many,
        "distance": 2 * many,
        "unit": "km",
        "start": START,
        "end": last + 30 * MIN,
    }
    assert shown == [
        ("change_marker", "marker", nothing), ("marker", None, nothing),
        *[("undo", "note", extent)] * 4, ("note", None, extent),
        ("assign", None, whole),
    ]  # fmt: skip
    assert not any("targets" in c for c in commands_)
    assert commands_[6]["fields"] == {"note": "x"}

    # Two of them vanish: only these are named, and nothing is offered that
    # would take the driver from the others.
    await publish(book.runtime, trips[:-2])
    (lost, first) = (await log())["attention"]["orphaned"]
    assert (lost["command"], lost["of"], lost["undo"]) == (one["command"], 1, True)
    assert (first["command"], first["of"], first["undo"]) == (
        big["command"], many, False,
    )  # fmt: skip
    assert {k: first[k] for k in extent} == {
        "count": 2, "distance": 4, "unit": "km", "start": last - HOUR,
        "end": last + 30 * MIN,
    }  # fmt: skip
    in_log = next(c for c in (await log())["commands"] if c["kind"] == "assign")
    assert (in_log["count"], in_log["undo"]) == (many, True)
    # All of them.
    await publish(book.runtime, [])
    found = {c["command"]: c for c in (await log())["attention"]["orphaned"]}
    assert (found[big["command"]]["count"], found[big["command"]]["undo"]) == (
        many, True,
    )  # fmt: skip


async def test_sessions_of_two_vehicles(book: Book) -> None:
    """T-LOG-26: LOG-30.7, 30.8: "another vehicle" takes nothing from the other."""
    at = CHARGED
    charges = [
        charge(at, at + HOUR), charge(at + HOUR, at + 2 * HOUR),
        charge(at + 50 * HOUR, at + 51 * HOUR), charge(at, at + HOUR, vehicle_id=B),
    ]  # fmt: skip
    await publish(book.runtime, TRIPS, charges)
    await add_sessions(book.runtime, session(at), session(at + 20 * HOUR))

    async def seen(vehicle: str) -> dict[str, Any]:
        """Per session: the start of its charge, the candidates, its row."""
        out = {}
        month = MARCH | {"vehicle": vehicle, "sessions": True}
        for d in (await book.ok("charge_entries", **month))["days"]:
            for r in d["rows"]:
                if s := r if r["type"] == "session" else r["session"]:
                    own = None if r is s else r["start"]["hi"]
                    starts = [c["start"]["hi"] for c in s["candidates"]]
                    out[s["start"]["hi"]] = own, sorted(starts), s
        return out

    async def automatic(charge_id: int, session: int | None) -> None:
        await book.runtime.async_transaction(
            lambda db, _s: db.conn.execute(
                "UPDATE charging_segment SET session_id = ? WHERE charge_id = ?",
                (session, charge_id),
            )
        )
        book.runtime.logbooks._kept.clear()

    async def other(vehicle: str, to: str) -> None:
        row = (await seen(vehicle))[at][2]
        await book.do("link", vehicle=vehicle, targets=[target(row, "link")], to=to)

    own = [at, at + HOUR]
    assert [v[:2] for v in (await seen(A)).values()] == [(None, []), (None, own)]
    assert (await seen(B))[at][:2] == (None, [at])

    # Entered for A while the session had no charge, then B gets it.
    await other(A, "other")
    assert (await seen(A))[at][2]["link"]["to"] == "other"
    await automatic(4, 1)
    assert at not in await seen(A) and (await seen(B))[at][0] == at
    # The other way round it counts.
    await other(B, "other")
    assert (await seen(B))[at][0] is None and (await seen(A))[at][0] is None
    await other(B, "automatic")
    assert (await seen(B))[at][0] == at

    # Taken by hand for A: no longer B's.
    await automatic(4, None)
    row = (await seen(A))[at][2]
    offer = next(c for c in row["candidates"] if c["start"]["hi"] == at + HOUR)
    there = {"target": offer["target"], "expected": offer["number"]}
    await book.do("link", targets=[target(row, "link")], to="charge", charge=there)
    await automatic(4, 1)
    assert (await seen(A))[at][:2] == (at + HOUR, own)
    assert at not in await seen(B)


async def test_digest(book: Book) -> None:
    """T-SEC-03: DBS-10.3: only the key of the data set makes a digest fit."""
    message = book.message("create_driver", name="A")
    first = await book.ok("command", **message)

    async def change(sql: str) -> None:
        await book.runtime.async_transaction(lambda db, _s: db.conn.execute(sql))

    key = "UPDATE meta SET value = '{}' WHERE key = 'digest_key'"
    ((old,),) = await book.runtime.async_query(
        lambda db: db.conn.execute(
            "SELECT value FROM meta WHERE key = 'digest_key'"
        ).fetchall()
    )
    assert re.fullmatch("[0-9a-f]{64}", old)
    await change(key.format("0" * 64))
    assert await book.error("command", **message) == "command_reused"
    await change(key.format(old))
    assert await book.ok("command", **message) == first
    await change("UPDATE correction SET digest = ''")  # after a deletion
    assert await book.error("command", **message) == "command_reused"


# ------------------------------------------------------- notices and rights


async def test_a_command_is_announced(book: Book) -> None:
    """T-LOG-24: LOG-28.2, ANA-11.4: one notice per stored command."""
    await book.ok("subscribe")
    await book.event()
    message = book.message("marker", marker="software", at=START)
    for repeated in (False, True):
        await book.ws.send_json_auto_id({"type": f"{DOMAIN}/command", **message})
        answers = [await book.ws.receive_json()]
        if not repeated:
            answers.append(await book.ws.receive_json())
        kinds = sorted(a["type"] for a in answers)
        assert kinds == (["result"] if repeated else ["event", "result"])
        await book.silent()
    # Stored, but the commit had reported an error: told with the repetition.
    message = book.message("marker", marker="software", at=START)
    store = book.runtime.async_transaction
    book.runtime.async_transaction = lambda job, **more: store(
        job, **more | {"committed": None}
    )
    await book.ok("command", **message)
    await book.silent()
    book.runtime.async_transaction = store
    await book.ws.send_json_auto_id({"type": f"{DOMAIN}/command", **message})
    async with asyncio.timeout(5):
        kinds = sorted([(await book.ws.receive_json())["type"] for _ in range(2)])
    assert kinds == ["event", "result"]


async def test_rights(
    hass: HomeAssistant, book: Book, hass_ws_client: Any, hass_admin_user: Any,
    hass_read_only_access_token: str,
) -> None:  # fmt: skip
    """T-SEC-05: SEC-07.1, 07.5: at the time of the command and of the storage."""
    services = hass.services.async_services().get(DOMAIN, {})
    assert not [s for s in services if s not in ("import_history", "import_trips")]
    message = book.message("create_driver", name="A")
    reader = Client(await hass_ws_client(hass, hass_read_only_access_token))
    assert await reader.error("command", **message) == "unauthorized"
    user = await hass.auth.async_get_user(hass_admin_user.id)

    async def refused() -> str:
        answer = await book.call("command", **message)
        assert await book.log() == [[], [], []]
        return answer["error"]["code"]

    user.is_active = False  # an inactive owner keeps `is_admin`
    assert await refused() == "unauthorized"
    user.is_active = True
    # The right goes while the job waits.
    release = asyncio.Event()
    loop = hass.loop
    held = book.runtime.writer
    gate = threading.Event()
    held.query(lambda _db: gate.wait(5), lambda *_: loop.call_soon(release.set))
    await book.ws.send_json_auto_id({"type": f"{DOMAIN}/command", **message})
    await asyncio.sleep(0.1)
    await hass.auth.async_update_user(user, group_ids=[GROUP_ID_USER])
    gate.set()
    answer = await book.ws.receive_json()
    assert answer["error"]["code"] == "unauthorized"
    assert await book.log() == [[], [], []]


async def test_pause_and_stopped_writer(hass: HomeAssistant, book: Book) -> None:
    """T-SEC-05, T-LOG-21: SEC-07.6, LOG-20.2, 20.7, 29.2."""
    message = book.message("create_driver", name="A")
    await backup.async_pre_backup(hass)
    assert await book.error("command", **message) == "paused"
    await backup.async_post_backup(hass)
    await until(hass, lambda: not book.runtime.writer.paused.is_set())
    assert await book.log() == [[], [], []]  # not begun, so never stored

    # Stored, but the answer is lost: the same command gives it again.
    query = book.runtime.writer.query
    book.runtime.writer.query = lambda fn, done: query(fn, lambda *_: None)
    lost = api.READ_WAIT
    api.READ_WAIT = 0.2
    try:
        assert await book.error("command", **message) == "timeout"
    finally:
        api.READ_WAIT = lost
        book.runtime.writer.query = query
    before = await book.log()
    assert len(before[0]) == 1
    answer = await book.ok("command", **message)
    assert (answer["stored"], answer["command"]) == (True, 1)
    assert await book.log() == before

    book.runtime.writer.stop()
    await until(hass, lambda: not book.runtime.writer.is_alive())
    message = book.message("create_driver", name="B")
    assert await book.error("command", **message) == "no_writer"


async def test_nothing_in_logs_and_diagnostics(
    hass: HomeAssistant, hub: Any, book: Book, caplog: pytest.LogCaptureFixture,  # noqa: F811
) -> None:  # fmt: skip
    """T-SEC-05: SEC-07.4; texts come back unchanged, also as HTML or SQL."""
    caplog.set_level(logging.DEBUG, logger="custom_components.skoda_analytics")
    html = "<img src=x onerror=alert(1)>'; DROP TABLE driver; --"
    name = "Synthetic'; --<b>"
    driver = await book.driver(name)
    await book.do("assign", driver=driver, targets=await book.on("driver", 0))
    await book.do("note", note=html, targets=await book.on("note", 0))
    await book.do("marker", marker="software", at=START, note=html)
    assert (await book.rows())[0]["notes"] == [html]
    assert (await book.ok("drivers"))["drivers"][0]["name"] == name
    bad = book.message("note", note=html, targets="SECRET")
    assert (await book.call("command", **bad))["error"]["message"] == "Invalid value"
    bad = book.message("note", vehicle="SECRET", note=html, targets=_many(1))
    assert "SECRET" not in json.dumps(await book.call("command", **bad))
    with Failing(book.runtime, _refuse) as armed:
        message = book.message("create_driver", name="Private")
        assert await book.error("command", **message) == "failed"
    assert armed.fired
    await publish(book.runtime, [])
    diagnostics = await async_get_config_entry_diagnostics(hass, hub)
    assert diagnostics["entries"] == {
        "orphaned": 2, "superseded": 0, "mixed": 0, "unused": 0,
    }  # fmt: skip
    logs = "\n".join(
        r.getMessage() for r in caplog.records if "skoda_analytics" in r.name
    )
    assert "Storing an entry failed: OperationalError" in logs
    states = json.dumps([s.as_dict() for s in hass.states.async_all()], default=str)
    user = (await hass.auth.async_get_users())[-1].id
    for text in (logs, states, json.dumps(diagnostics, default=str)):
        for private in ("onerror", "Synthetic'", "Private", driver, user):
            assert private not in text


def _refuse(sql: str, *_args: Any) -> None:
    raise sqlite3.OperationalError(f"Private {sql}")


# --------------------------------------------------------- sensors (T-ANA-09)


async def test_sensors(
    hass: HomeAssistant, book: Book, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ANA-09: ANA-11.1 to 11.4: right after a command, never 0 for unknown."""
    registry = er.async_get(hass)
    keys = {
        k: registry.async_get_entity_id("sensor", DOMAIN, f"{A}_{k}")
        for k in (
            "assigned_distance", "assigned_distance_month", "assigned_distance_year",
            "trips_without_driver",
        )
    }  # fmt: skip
    off = {k for k, e in keys.items() if registry.async_get(e).disabled_by}
    assert off == {"assigned_distance_month", "assigned_distance_year"}

    async def shows(share: str, open_trips: str) -> None:
        want = [share, open_trips]
        ids = [keys["assigned_distance"], keys["trips_without_driver"]]
        await until(hass, lambda: [hass.states.get(e).state for e in ids] == want)
        assert all("driver" not in hass.states.get(e).attributes for e in ids)

    await shows("unknown", "unknown")
    driver = await book.driver("Synthetic driver")
    runs = book.runtime.evaluator.published_run
    await book.do("assign", driver=driver, targets=await book.on("driver", 1))
    await shows("22.2", "1")  # 20 of 90 km since then
    known = hass.states.get(
        registry.async_get_entity_id("sensor", DOMAIN, f"{A}_known_distance")
    )
    await book.do("assign", driver=driver, targets=await book.on("driver", 0))
    await shows("30.0", "1")
    done = await book.do("assign", driver=driver, targets=await book.on("driver", 3))
    await shows("70.0", "0")
    await book.do("undo", concerns=done["command"])
    await shows("30.0", "1")
    assert book.runtime.evaluator.published_run == runs
    after = hass.states.get(known.entity_id)
    assert (after.state, after.attributes) == (known.state, known.attributes)


# -------------------------------------------------------- ten years (T-TRP-08)


async def test_ten_years(book: Book) -> None:
    """T-TRP-08: D-73: three assigned trips a day; fold and page below 1 s."""
    days = 3650
    trips = [
        trip(us(2025, 4, 1) - (days * 3 - i) * 8 * HOUR, 7) for i in range(days * 3)
    ]
    await publish(book.runtime, trips)
    driver = await book.driver("Synthetic driver")

    def assign(db: Any, _session: int) -> None:
        db.conn.execute(
            "INSERT INTO correction SELECT 10 + segment_id, 'c' || segment_id,"
            " 'assign', vehicle_id, ?, NULL, 'u', 0, '', '{}' FROM segment",
            (driver,),
        )
        db.conn.execute(
            "INSERT INTO correction_target SELECT 10 + segment_id, 0, 'row', unit,"
            " odo_start, odo_end, NULL, start_hi, end_hi FROM segment"
        )

    await book.runtime.async_transaction(assign)
    began = time.perf_counter()
    rows = await book.rows()
    assert time.perf_counter() - began < 1
    assert len(rows) > 90 and {r["driver"] for r in rows} == {driver}
    began = time.perf_counter()
    await book.do("assign", driver=None, targets=[target(rows[5], "driver")])
    assert (await book.rows())[5]["driver"] is None
    assert time.perf_counter() - began < 1.5


# ------------------------------------------- through the real evaluation


async def test_entries_after_real_runs(tmp_path: Path) -> None:
    """T-LOG-01, T-LOG-21: LOG-22.2 to 22.6, 20.4, DBS-10.2.

    History imported later divides what was one section and begins the chain
    anew; a rebuild follows. No kilometre changes its driver.
    """
    story = Story(4 * 24 * 60, step=10).drive(60, 78).drive(600, 76)
    story.down(1500, 2000)
    story.drive(1600, 74, 20, 20).drive(1750, 72, 10, 20).drive(2500, 70)
    db = data_set(tmp_path / "o.db")
    rt = _Runtime(db)
    observations = story.observations()
    store(db.conn, observations)
    await _run(rt)
    books = Logbooks()
    rows = books.get(db, CAR).rows
    start = rows[0].lo
    assert [r.hi - start for r in rows] == [20, 40, 70, 90]
    db.begin()
    for i, row in enumerate(rows):
        db.conn.execute(
            "INSERT INTO correction VALUES (?, ?, 'assign', ?, ?, NULL, 'u', 0, '',"
            " '{}')",
            (i + 1, f"c{i}", CAR, "ABAB"[i]),
        )
        t = row.target()
        db.conn.execute(
            "INSERT INTO correction_target VALUES (?, 0, 'row', ?, ?, ?, NULL, ?, ?)",
            (i + 1, t.unit, t.lo, t.hi, t.at_lo, t.at_hi),
        )
    db.commit()

    def by_km() -> dict[int, str | None]:
        return {
            km: r.driver
            for r in books.get(db, CAR).rows
            for km in range(int(r.lo - start), int(r.hi - start))
        }

    def log() -> list[Any]:
        tables = ("correction", "correction_target", "driver")
        return [db.conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables]

    truth, stored = by_km(), log()
    assert [truth[km] for km in (0, 20, 40, 70)] == list("ABAB")

    db.begin()
    db.conn.execute(
        "INSERT INTO import_run (run_id, kind, session_no, started_at, finished_at,"
        " status, tz) VALUES (1, 'ha_history', 1, 0, 0, 'done', 'UTC')"
    )
    (mileage,) = db.conn.execute(
        "SELECT binding_id FROM binding WHERE role = 'sensor.mileage'"
    ).fetchone()
    db.conn.executemany(
        "INSERT INTO imported_state (run_id, binding_id, kind, at, state, value_num,"
        " own_coverage) VALUES (1, ?, 'changed', ?, ?, ?, 0)",
        [
            (mileage, minute * MIN, f"{start + km:g}", start + km)
            for minute, km in (
                (-900, -30), (-600, -10), (-300, 0),
                *((m, 40) for m in range(1500, 1610, 10)), (1610, 50), (1620, 60),
                (1760, 65), (1770, 70),
            )
        ],
    )  # fmt: skip
    db.commit()
    await rt.async_transaction(lambda d, _s: invalidate_imports(d))
    await _run(rt)
    for _ in range(2):
        rows = [r for r in books.get(db, CAR).rows if r.lo >= start]
        assert [r.hi - start for r in rows] == [20, 40, 60, 70, 90]
        assert [r.driver for r in rows] == list("ABAAB")
        assert [r.wider_entry for r in rows] == [False, False, True, True, False]
        assert {km: d for km, d in by_km().items() if km >= 0} == truth
        assert not books.get(db, CAR).orphaned
        assert log() == stored
        await rt.async_transaction(lambda d, _s: invalidate(d))
        assert await _run(rt) is None  # a rebuild
    db.close()


# ------------------------------------------------ into the energy balance


async def test_entries_change_the_energy(
    hass: HomeAssistant, book: Book, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ENE-29: ENE-40.4, 40.7, 41.1, 41.3, LOG-28.2, 28.4: from command to answer.

    T-ENE-28: ENE-39.9: other markers change no value.
    """
    runtime = book.runtime
    monkeypatch.setattr(runtime, "capacity", lambda _vehicle: 60.0)
    options = MappingProxyType({CONF_WALLBOX: {"wallbox_status": "x"}})
    object.__setattr__(runtime.entry, "options", options)  # without a reload
    end = CHARGED + 2 * HOUR
    points = {"q0": [CHARGED - MIN, 40], "q1": [CHARGED, 40], "end": [end, end]}
    evidence = json.dumps({"energy": points | {"park": {}}})
    await publish(runtime, TRIPS, [charge(CHARGED, end, evidence=evidence)])
    evidence = json.dumps({"energy": {"counter": [500.0, 526.0]}})
    await add_sessions(runtime, session(CHARGED, evidence=evidence))
    await runtime.async_transaction(_same_bindings)
    runtime.evaluator.async_capacity_changed()
    await until(hass, lambda: runtime.energy is not None)

    async def after(kind: str, **fields: Any) -> tuple[dict[str, Any], float]:
        """Energy of the charge and unassigned wallbox energy after a command."""
        old = runtime.energy.revision
        await book.do(kind, **fields)
        await until(hass, lambda: runtime.energy.revision > old)
        return await shown()

    async def shown() -> tuple[dict[str, Any], float]:
        assert runtime.energy.error is None
        found = (await items())["charge"]["energy"]
        return found, runtime.energy.hub.unassigned.value

    async def items() -> dict[str, dict[str, Any]]:
        days = (await book.ok("charge_entries", **MARCH, sessions=True))["days"]
        found = {r["type"]: r for d in days for r in d["rows"]}
        return {"session": found["charge"]["session"]} | found

    async def link(to: str) -> tuple[dict[str, Any], float]:
        rows = await items()
        more = {"charge": target(rows["charge"], "link")} if to == "charge" else {}
        targets = [target(rows["session"], "link")]
        return await after("link", targets=targets, to=to, **more)

    async def receipt(kwh: float | None) -> tuple[dict[str, Any], float]:
        targets = [target((await items())["charge"], "receipt")]
        return await after("receipt", targets=targets, kwh=kwh)

    async def unused() -> list[str]:
        listed = (await book.ok("corrections", vehicle=A))["attention"]["unused"]
        return [c["reason"] for c in listed]

    plain, free = await shown()
    assert (plain["source"], plain["receipt"], free) == ("soc", None, 26.0)
    assert plain["lo"] < 24 < plain["hi"]  # 40 % of 60 kWh
    found, free = await link("charge")
    assert (found["source"], free) == ("soc+wallbox", 0)
    found, free = await link("other")
    assert (found, free) == (plain, 26.0)

    found, _ = await receipt(24.5)  # at most 98 % of 24.6 kWh
    assert (found["source"], found["receipt"]) == ("soc+receipt", "used")
    assert found["lo"] == plain["lo"] and round(found["hi"], 1) == 24.1
    assert await unused() == []
    found, _ = await receipt(100.0)
    assert (found["source"], found["receipt"]) == ("soc", "conflict")
    assert (found["lo"], found["hi"]) == (plain["lo"], plain["hi"])
    assert await unused() == ["conflict"]
    assert (await receipt(None))[0] == plain

    # Only what changes an energy computes it again.
    await after("marker", marker="tyres_winter", at=START)
    known = await shown(), await book.ok("model", vehicle=A)
    for kind in ("software", "workshop"):
        now = await after("marker", marker=kind, at=START)
        model = await book.ok("model", vehicle=A)
        assert (now, model | {"revision": 0}) == (known[0], known[1] | {"revision": 0})
    revision = runtime.energy.revision
    await book.do("note", note="x", targets=await book.on("note", 0))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert runtime.energy.revision == revision
