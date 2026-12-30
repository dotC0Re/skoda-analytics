"""The commands `statistics` and `statistics_parts` over the API (STA-12).

T-STA-05 and the parts of T-STA-01 and T-STA-07 that need the database. The
figures themselves are tested in `test_comparison.py`. All rows, names and
energies are invented (GRD-06).
"""

from __future__ import annotations

import asyncio
import json
import threading
from random import Random
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.skoda_analytics import api, spans, statistics
from custom_components.skoda_analytics.comparison import COMPARED, DISTANCES, FIGURES
from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.energy_model import (
    ENERGY_VERSION,
    ChargeEnergy,
    EnergyResult,
    Part,
    PeriodEnergy,
    Quantity,
)
from custom_components.skoda_analytics.periods import local_date

from .synthetic_energy import FakeVehicle
from .test_api import (  # noqa: F401 - fixtures
    DAY,
    HOUR,
    TZ,
    A,
    Client,
    charge,
    client,
    hub,
    publish,
    trip,
    us,
)
from .test_logbook import Book, target

MAY = {"vehicle": A, "kind": "month", "date": "2026-05-14"}
LOST = {"class": "unallocated"}
KINDS = ("week", "month", "quarter", "season", "year", "all", "range")


def quantity(value: float) -> Quantity:
    return Quantity(value, value - 1, value + 1)


def energy(run: int, vehicles: dict[str, FakeVehicle]) -> EnergyResult:
    return EnergyResult(run, 1, vehicles, algorithm_version=7)


@pytest.fixture
def ready(hub: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """A hub whose vehicle has a capacity."""
    monkeypatch.setattr(hub.runtime_data, "capacity", lambda _vehicle: 61.234)
    return hub.runtime_data


async def test_equal_to_the_overview(ready: Any, client: Client) -> None:  # noqa: F811
    """T-STA-01: STA-07.1, 07.2, 07.7, 12.1: the same figures for the same period."""
    r = Random(5)
    trips, charges = [], []
    at = us(2025, 11, 20)
    while at < us(2026, 6, 10):
        cls = r.choice(["candidate_trip"] * 4 + ["combined_segment", "unallocated"])
        trips.append(trip(at, r.randrange(1, 900) / 10, **{"class": cls},
                          source=r.choice(["own", "own", "myskoda"])))  # fmt: skip
        if r.random() < 0.3:
            site = r.choice(["wallbox", "elsewhere", "unknown"])
            charges.append(charge(at + 2 * HOUR, at + 4 * HOUR, site=site))
        at += r.randrange(6 * HOUR, 6 * DAY)
    run = await publish(ready, trips, charges)
    sums = {
        us(2026, m, 1): PeriodEnergy(
            quantity(100 * m), quantity(50 + m), quantity(20 + m), 3.5, 0.5,
            (40, 42 if m % 2 else None), 0.8, m, None, (), (),
            quantity(m), 0.75, (),
        )
        for m in range(1, 7)
    }  # fmt: skip
    ready.energy = energy(run, {A: FakeVehicle(periods=sums)})
    asked = [("month", f"2026-0{m}-15") for m in range(1, 7)]
    asked += [("year", "2026-05-15"), ("year", "2025-05-15"), ("month", "2025-03-01")]
    asked += [("week", f"2026-04-{d:02}") for d in range(1, 30, 7)]
    for kind, day in asked:
        view = await client.ok("overview", vehicle=A, granularity=kind, date=day)
        answer = await client.ok("statistics", vehicle=A, kind=kind, date=day)
        old, new = view["current"], answer["figures"]
        assert answer["revision"] == view["revision"]
        assert answer["versions"] == {"evaluation": 7, "energy": ENERGY_VERSION}
        assert list(new) == list(FIGURES) == list(statistics.BASIS)
        assert new["distance"]["value"] == old["known_distance"]
        assert new["unexplained_distance"]["value"] == old["unexplained_distance"]
        count = [new[n]["value"] for n in ("trips", "combined")]
        assert (None if None in count else sum(count)) == old["detected_sections"]
        for ours, theirs in (
            ("driving", "driving"), ("driving_consumption", "consumption"),
            ("charged", "charging"), ("standby", "standby"),
        ):  # fmt: skip
            found = {k: new[ours][k] for k in ("value", "lo", "hi")}
            assert found == old["energy"][theirs], (kind, day, ours)
        assert new["estimated"]["value"] == old["energy"]["estimated"]
        box = {k: new["wallbox"][k] for k in ("lo", "hi")}
        assert box == old["energy"]["wallbox"]
        assert new["charged"]["without"] == old["energy"]["charges_without_energy"]
        if old["known_distance"]:
            share = old["imported_distance"] / old["known_distance"]
            assert answer["period"]["myskoda"] == pytest.approx(share, abs=1e-3)
        # Independent of the overview: the charges by their place.
        start, end = answer["period"]["start"], answer["period"]["end"]
        inside = [c["site"] for c in charges if start <= c["start_hi"] < end]
        sites = ("wallbox", "elsewhere", "unknown")
        if inside:
            assert answer["charges"] == {s: inside.count(s) for s in sites}
    assert {n: statistics.BASIS[n] for n in ("used", "wallbox", "estimated")} == {
        "used": "balance", "wallbox": "metered", "estimated": "estimated"
    }  # fmt: skip


async def test_an_answer(ready: Any, client: Client) -> None:  # noqa: F811
    """T-STA-05: STA-12.1, 12.2, 12.6: figures, earlier years and parts."""
    trips = [
        trip(us(year, 5, day, 8), km)
        for year, day, km in ((2023, 1, 9), (2024, 5, 100), (2025, 5, 200),
                              (2026, 5, 300), (2026, 20, 60), (2026, 6, 0.2))
    ]  # fmt: skip
    boxed = charge(us(2026, 5, 6), us(2026, 5, 6, 4))
    trips = [trip(us(2023, 4, 1), 7), *sorted(trips, key=lambda t: t["start_hi"])]
    run = await publish(ready, trips, [boxed])
    fake = FakeVehicle(charges={1: ChargeEnergy(wallbox=(30, 31))})
    for year, kwh, km in ((2024, 20, 100), (2025, 50, 200), (2026, 90, 360.2)):
        use = Quantity(*(100 * (kwh + d) / km for d in (0, -1, 1)))
        fake.taken[us(year, 5, 1)] = Part(quantity(kwh), use, km, km)
        fake.periods[us(year, 5, 1)] = PeriodEnergy(wallbox=(30, 31))
    ready.energy = energy(run, {A: fake})
    answer = await client.ok("statistics", **MAY)
    period = answer["period"]
    assert period["kind"] == "month" and period["state"] == "complete"
    assert (period["first"], period["last"]) == ("2026-05-01", "2026-05-31")
    assert (period["start"], period["end"]) == (us(2026, 5, 1), us(2026, 6, 1))
    assert period["compared_until"] == period["end"]  # there are later records
    assert (answer["unit"], answer["filter"]) == ("km", None)
    assert list(answer["comparisons"]) == list(COMPARED)
    distance = answer["comparisons"]["distance"]
    assert distance["current"]["value"] == 360.2
    assert distance["previous"] == distance["years"][0]
    assert (distance["previous"]["year"], distance["previous"]["value"]) == (2025, 200)
    assert distance["mean"]["years"] == [2025, 2024, 2023]
    assert distance["mean"]["value"] == 103
    assert distance["to_previous"] == {
        "value": 160.2, "relative": 0.801, "lo": 160.2, "hi": 160.2, "certain": True
    }  # fmt: skip
    use = answer["comparisons"]["total_consumption"]
    assert use["mean"]["value"] == pytest.approx(100 * 70 / 300, abs=1e-3)
    assert use["mean"]["years"] == [2025, 2024]
    assert [y["obstacle"] for y in use["years"][:3]] == [None, None, "no_value"]
    assert answer["comparisons"]["trips"]["to_previous"]["certain"] is False
    assert answer["comparisons"]["wallbox"]["current"]["obstacle"] is None
    assert [len(c["years"]) for c in answer["comparisons"].values()] == [10] * 11

    parts = await client.ok("statistics_parts", **MAY, parts="day", figure="distance")
    assert parts["period"] == {k: period[k] for k in parts["period"]}
    assert (parts["figure"], parts["basis"]) == ("distance", "observed")
    values = {p["first"]: p["figure"]["value"] for p in parts["parts"]}
    assert len(values) == 31 and values["2026-05-05"] == 300
    assert sum(v or 0 for v in values.values()) == 360.2
    assert values["2026-05-07"] is None  # nothing was heard on that day
    fifth = parts["parts"][4]
    assert fifth["previous"]["value"] == 200 and fifth["mean"]["years"] == [2025, 2024]
    # A single day of a month as a range.
    day = {"kind": "range", "date": "2026-05-05", "to": "2026-05-05"}
    single = await client.ok("statistics", **MAY | day)
    assert single["comparisons"]["distance"]["to_previous"]["value"] == 100

    # Energy of another run: none, everything else stays (STA-12.4, 12.6).
    ready.energy = energy(run - 1, {A: fake})
    other = await client.ok("statistics", **MAY)
    assert other["energy_state"] == "unavailable"
    assert other["versions"] == {"evaluation": None, "energy": None}
    for name in FIGURES:
        old, new = answer["figures"][name], other["figures"][name]
        if name in DISTANCES:
            assert old == new
        else:
            assert (new["value"], new["reason"]) == (None, "unavailable")
    doubts = ("assumed_uncharged", "charge_possible", "charge_assumed_absent")
    assert [answer["period"][k] for k in doubts] == [0, False, False]
    assert [other["period"][k] for k in doubts] == [None, None, None]
    kept = [other["comparisons"][n]["to_previous"] for n in ("distance", "trips")]
    assert None not in kept


async def test_every_period_and_its_parts(ready: Any, client: Client) -> None:  # noqa: F811
    """T-STA-05: STA-12.3, 06.3: only what exists; the parts add up."""
    now = now_us()
    days = (900, 420, 370, 200, 40, 3, 0)
    trips = [trip(now - d * DAY - HOUR, 10 + i) for i, d in enumerate(days)]
    await publish(ready, trips)
    today = local_date(now, TZ)
    base = {"vehicle": A, "date": today.isoformat()}
    for kind in KINDS:
        last = {"to": today.isoformat()} if kind == "range" else {}
        whole = await client.ok("statistics", **base, **last, kind=kind)
        assert whole["period"]["state"] == "running"
        assert (whole["comparisons"] is None) is (kind == "all")
        for parts in ("day", "week", "month", "quarter", "season", "year", "all"):
            args = base | last | {"kind": kind, "parts": parts, "figure": "distance"}
            if parts not in spans.PARTS[kind]:
                error = await client.error("statistics_parts", **args)
                assert error == "invalid_format", (kind, parts)
                continue
            found = (await client.ok("statistics_parts", **args))["parts"]
            starts = [p["start"] for p in found]
            assert starts[0] == whole["period"]["start"]
            assert [p["end"] for p in found] == [*starts[1:], whole["period"]["end"]]
            total = sum((p["figure"] or {}).get("value") or 0 for p in found)
            assert total == whole["figures"]["distance"]["value"]
            for p in found:
                future = p["start"] > now
                assert (p["state"] == "future") is future
                assert (p["figure"] is None) >= future
                assert future <= (p["current"]["value"] is None)
    everything = await client.ok("statistics", **base, kind="all")
    first = local_date(now - 900 * DAY, TZ).year
    assert everything["period"]["first"] == f"{first}-01-01"


async def test_neighbours(ready: Any, client: Client) -> None:  # noqa: F811
    """T-LOG-30: LOG-38.1: nothing before the first record, nothing after today."""
    now = now_us()
    today = local_date(now, TZ)
    for first, earlier in (
        (us(2026, 5, 1), None),  # the first record begins with the period
        (us(2026, 5, 1) + 1, None),
        (us(2026, 5, 1) - 1, "2026-04-01"),
    ):
        await publish(ready, [trip(first, 5, start_lo=first), trip(us(2026, 5, 5), 8)])
        period = (await client.ok("statistics", **MAY))["period"]
        assert (period["earlier"], period["later"]) == (earlier, "2026-06-01"), first
    await publish(ready, [trip(now - 800 * DAY, 5)])
    for kind in KINDS:
        args = {"kind": kind, "date": today.isoformat()}
        args |= {"to": today.isoformat()} if kind == "range" else {}
        period = (await client.ok("statistics", vehicle=A, **args))["period"]
        assert period["later"] is None
        assert (period["earlier"] is None) is (kind in ("all", "range")), kind
        if kind == "year":  # the last finished one leads back here
            back = await client.ok("statistics", vehicle=A, kind=kind,
                                   date=f"{today.year - 1}-07-01")  # fmt: skip
            assert back["period"]["later"] == period["first"]


async def test_refused_requests(ready: Any, client: Client) -> None:  # noqa: F811
    """T-STA-05: STA-12.3, 11.1: fixed codes, one filter at a time."""
    parts = MAY | {"parts": "day", "figure": "distance"}
    for name, bad, code in (
        ("statistics", {"kind": "day"}, "invalid_format"),
        ("statistics", {"kind": "SECRET"}, "invalid_format"),
        ("statistics", {"date": "SECRET"}, "invalid_format"),
        ("statistics", {"kind": "range"}, "invalid_format"),
        ("statistics", {"to": "2026-05-15"}, "invalid_format"),
        ("statistics", {"kind": "range", "to": "2026-05-13"}, "invalid_format"),
        ("statistics", {"driver": "x", "length": "long"}, "invalid_format"),
        ("statistics", {"length": "combined"}, "invalid_format"),
        ("statistics", {"driver": "SECRET"}, "not_found"),
        ("statistics", {"vehicle": "x"}, "not_found"),
        ("statistics_parts", {"figure": "SECRET"}, "invalid_format"),
        ("statistics_parts", {"figure": "estimated"}, "invalid_format"),
        ("statistics_parts", {"figure": "used", "length": "long"}, "invalid_format"),
    ):
        args = (parts if name == "statistics_parts" else MAY) | bad
        answer = await client.call(name, **args)
        assert answer["error"]["code"] == code, bad
        assert "SECRET" not in json.dumps(answer)
    for good in ({"length": "long"}, {"driver": "open"}):
        assert (await client.ok("statistics", **MAY | good))["filter"] == good
        await client.ok("statistics_parts", **parts | good)


async def test_drivers(ready: Any, client: Client) -> None:  # noqa: F811
    """T-STA-07: STA-11.1 to 11.4, 11.6, 11.8, 06.5: rows as the logbook has them."""
    start = us(2026, 5, 2, 8)
    run = await publish(
        ready,
        [
            trip(us(2025, 1, 1), 1000),
            trip(start, 40),
            trip(start + DAY, 30),
            trip(start + 2 * DAY, 20),
            trip(start + 3 * DAY, 10),  # stays open
            trip(us(2026, 6, 1, 8), 50, **LOST, start_lo=start + 4 * DAY),
        ],
    )
    ready.energy = energy(run, {A: FakeVehicle()})
    book = Book(client.ws, ready)
    month = {"date": "2026-05-14"}
    anna, ben = await book.driver("Anna Secret"), await book.driver("Ben Secret")

    async def rows() -> list[dict[str, Any]]:
        return await book.rows(**month, hidden=True)

    whole = [await client.ok("statistics", **MAY)]
    assert [g["driver"] for g in whole[0]["groups"]["drivers"]["groups"]] == ["open"]
    first, second, third, _ = await rows()
    odo = 2000
    await book.do("assign", targets=[target(first, "driver")], driver=anna)
    await book.do("assign", targets=[target(third, "driver")], driver=ben)
    await book.do("split", targets=[target(second, "split")], at=odo + 45)
    first, one, two, third, _ = await rows()
    await book.do("assign", targets=[target(one, "driver")], driver=anna)
    await book.do("assign", targets=[target(two, "driver")], driver=ben)
    await book.do("hide", targets=[target(third, "hidden")])
    # A trip by hand in May for a segment that is counted in June.
    june = (await book.rows(date="2026-06-14"))[0]
    begin = start + 10 * DAY
    await book.do("manual_trip", targets=[target(june, "manual")], lo=odo + 100,
                  hi=odo + 135, start=begin, end=begin + HOUR)  # fmt: skip

    may = await client.ok("statistics", **MAY)
    # Names stand only in the list of the drivers (LOG-38.1).
    assert [d["name"] for d in may["drivers"]] == ["Anna Secret", "Ben Secret"]
    assert may["drivers"] == (await client.ok("drivers"))["drivers"]
    assert "Secret" not in json.dumps(may | {"drivers": None})
    assert may["unassigned"] is None
    found = {g["driver"]: g for g in may["groups"]["drivers"]["groups"]}
    assert {d: (g["distance"], g["trips"]) for d, g in found.items()} == {
        anna: (45, 2), ben: (45, 2), "open": (10, 1)
    }  # fmt: skip
    # The whole trip alone has energy; a hidden one counts like any other.
    assert [found[d]["driving"]["value"] for d in (anna, ben, "open")] == [1, 1, 1]
    assert may["groups"]["drivers"]["rest"] == 0
    assert may["figures"]["distance"]["value"] == 100
    june = await client.ok("statistics", **MAY | {"date": "2026-06-14"})
    drivers = june["groups"]["drivers"]
    assert [(g["driver"], g["distance"]) for g in drivers["groups"]] == [("open", 35)]
    assert drivers["rest"] == 15 and june["figures"]["trips"]["value"] == 0
    assert drivers["groups"][0]["driving"]["value"] is None
    lengths = june["groups"]["lengths"]
    assert lengths["rest"] == 50
    assert [g["length"] for g in lengths["groups"]] == [
        "short", "middle", "long", "combined"
    ]  # fmt: skip

    one = await client.ok("statistics", **MAY, driver=anna)
    assert one["filter"] == {"driver": anna} and one["groups"] is None
    assert one["figures"]["distance"]["value"] == 45
    assert one["figures"]["used"]["reason"] == "filtered"
    assert list(one["comparisons"]) == [
        "distance", "trips", "driving", "driving_consumption", "converted_consumption"
    ]  # fmt: skip
    # 10 of 100 km are open.
    assert one["comparisons"]["distance"]["current"]["obstacle"] == "unassigned"
    assert may["revision"] != whole[0]["revision"]
    # What no filter can assign: 10 km without a driver in May, in June 15 km
    # that stay unexplained, and all 50 km for a length.
    for asked, day, expected in (
        ({"driver": anna}, "2026-05-14", 10),
        ({"driver": "open"}, "2026-05-14", 0),
        ({"length": "middle"}, "2026-05-14", 0),
        ({"driver": anna}, "2026-06-14", 50),
        ({"driver": "open"}, "2026-06-14", 15),
        ({"length": "middle"}, "2026-06-14", 50),
    ):
        answer = await client.ok("statistics", **MAY | {"date": day} | asked)
        assert answer["unassigned"] == expected, (asked, day)


async def test_one_state_and_no_delay(
    hass: HomeAssistant, ready: Any, client: Client, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:  # fmt: skip
    """T-STA-05: STA-12.4, 12.5: one read job, computed outside of the writer.

    A new run in the middle of an answer changes nothing in it.
    """
    run = await publish(ready, [trip(us(2026, 5, 2, 8), 40)])
    fake = FakeVehicle()
    ready.energy = energy(run, {A: fake})
    before = await client.ok("statistics", **MAY)
    reading, changed = asyncio.Event(), threading.Event()
    compute = statistics.statistics

    def slow(*args: Any) -> Any:
        hass.loop.call_soon_threadsafe(reading.set)
        assert changed.wait(5)
        return compute(*args)

    monkeypatch.setattr(statistics, "statistics", slow)
    jobs = []
    query = ready.async_query

    async def counted(*args: Any, **kwargs: Any) -> Any:
        jobs.append(args[0].__qualname__)
        return await query(*args, **kwargs)

    monkeypatch.setattr(ready, "async_query", counted)
    hub_ = hass.data[api._HUB]
    answer = hass.async_create_task(api.COMMANDS["statistics"][0](hass, hub_, MAY))
    async with asyncio.timeout(5):
        await reading.wait()
    assert sum(name.startswith("Hub.read") for name in jobs) == 1
    # The writer thread is free: it publishes in the meantime.
    newer = await publish(ready, [trip(us(2026, 5, 3, 8), 70)])
    ready.energy = energy(newer, {A: FakeVehicle()})
    changed.set()
    assert await answer == before
    assert (await client.ok("statistics", **MAY))["figures"]["distance"]["value"] == 70
    writer = ready.writer
    assert fake.calls and all(thread is not writer for _, thread in fake.calls)
    assert all(thread is not threading.main_thread() for _, thread in fake.calls)


async def test_silent_evaluation(ready: Any, client: Client) -> None:  # noqa: F811
    """T-STA-05: STA-12.4: records that no run has seen are not compared.

    The odometer value of the start of the test is newer than everything.
    """
    await publish(ready, [trip(us(2025, 5, 5), 9), trip(us(2026, 5, 5), 8)])
    seen = us(2026, 5, 20)

    def stop(db: Any, _session: int) -> None:
        db.conn.execute("UPDATE eval_run SET as_of = ?", (seen,))

    ends = [(await client.ok("statistics", **MAY))["period"]["compared_until"]]
    await ready.async_transaction(stop)
    ends.append((await client.ok("statistics", **MAY))["period"]["compared_until"])
    assert ends == [us(2026, 6, 1), seen + 1]


async def test_other_units(ready: Any, client: Client) -> None:  # noqa: F811
    """T-STA-01: STA-09.2: only the newest unit counts, the others are named."""
    old = [trip(us(2025, 4, 5), 9), trip(us(2025, 5, 5), 10, unit="mi")]
    await publish(ready, [*old, trip(us(2026, 5, 5), 50), trip(us(2026, 6, 5), 1)])
    answer = await client.ok("statistics", **MAY)
    before = answer["comparisons"]["distance"]["previous"]
    assert answer["unit"] == "km"
    assert (before["value"], before["obstacle"]) == (None, "other_unit")
