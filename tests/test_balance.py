"""Energy balance over published rows (T-ENE-01, 02, 05 to 08, 12, 16, 20 to 29).

All data is synthetic. `Log` writes the rows a run would publish; times are
minutes after `T0`, energies kWh, the capacity 77 kWh.
"""

from __future__ import annotations

import asyncio
import json
import random
import sqlite3
from dataclasses import replace
from math import ceil
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics import drag
from custom_components.skoda_analytics.balance import compute
from custom_components.skoda_analytics.balance_chain import Builder
from custom_components.skoda_analytics.balance_rows import (
    TABLES,
    BalanceParams,
    ChargeRow,
    Rows,
    SegmentRow,
    SessionRow,
    async_read_rows,
    session_energy,
)
from custom_components.skoda_analytics.consumption import Consumption
from custom_components.skoda_analytics.energy_model import (
    Doubts,
    EnergyEntries,
    Part,
    Quantity,
    VehicleEntries,
)
from custom_components.skoda_analytics.segments import CONTAINS_STOPS, MINUTE

from . import synthetic_consumption as synthetic

TZ = ZoneInfo("Europe/Berlin")
C = 77.0
P = C / 100  # kWh of one point
T0 = 1_772_323_200_000_000  # 2026-03-01 00:00 UTC
DAY = 24 * 60
EVER = 2**62


def us(minute: float | None) -> int | None:
    return None if minute is None else T0 + round(minute * MINUTE)


def point(at: float, value: float | None) -> list | None:
    return None if value is None else [us(at), value]


def gap(lo: float, hi: float, *rest: Any) -> list:
    return [us(lo), us(hi), *(rest or (False, False, 50, 50))]


class Log:
    """Rows of one published run."""

    def __init__(self) -> None:
        self.rows = Rows(1, 4)
        self.odo = 1000.0

    def trip(
        self,
        start: float,
        end: float,
        km: float,
        soc: float | None,
        parked: float | None,
        kind: str = "soc",
        report: float | None = None,
        cls: str = "candidate_trip",
        source: str = "own",
        unit: str = "km",
        chain: str = "s:1",
        flags: int = 0,
        temp: float | None = None,
        start_lo: float | None = None,
        state: str = "consolidated",
        **energy: Any,
    ) -> int:
        """A trip; `soc` at the departure, `parked` 10 min after the end."""
        row = SegmentRow(
            len(self.rows.segments) + 1, "v", cls, source, unit, chain, self.odo,
            self.odo + km, us(start if start_lo is None else start_lo), us(start),
            us(end), us(end), flags, us(start), us(end), state,
            {
                "departure": {"kind": kind, "soc": point(start, soc),
                              "report": point(start, report)},
                "parked": point(end + 10, parked), "temp": point(start, temp),
                "park": {},
            } | energy,
        )  # fmt: skip
        self.odo += km
        self.rows.segments.append(row)
        return row.segment_id

    def charge(
        self,
        start: float,
        end: float | None,
        q0: float | None,
        q1: float | None,
        soc_end: float | None,
        first: float | None = None,
        kind: str = "reported",
        gain: int | None = None,
        peak: float | None = 11.0,
        type_: str | None = "ac",
        session: int | None = None,
        start_lo: float | None = -1.0,
        stops: int | None = None,
        end_lo: float | None = None,
        **energy: Any,
    ) -> int:
        """A charge; its first SoC comes `first` minutes after the start."""
        lo = start if start_lo == -1.0 else start_lo
        row = ChargeRow(
            len(self.rows.charges) + 1, "v", kind, type_, session, us(lo), us(start),
            us(end if end_lo is None else end_lo), us(end), soc_end, gain, stops, peak,
            {
                "q0": point(start - 1, q0), "q1": point(start + (first or 0), q1),
                "end": [us(end), us(end)], "park": {},
            } | energy,
        )  # fmt: skip
        self.rows.charges.append(row)
        return row.charge_id

    def session(
        self,
        start: float,
        end: float | None,
        energy: dict,
        link: str = "linked",
        after: str | None = None,
    ) -> int:
        row = SessionRow(
            len(self.rows.sessions) + 1, link, us(start), us(start), us(end), us(end),
            f"s:{len(self.rows.sessions) + 1}", energy, after,
        )  # fmt: skip
        self.rows.sessions.append(row)
        return row.session_id

    def result(self, **params: Any):
        return compute(self.rows, {"v": C}, TZ, p=BalanceParams(**params))

    def vehicle(self, **params: Any):
        return self.result(**params).vehicles["v"]

    def entered(
        self,
        receipts: dict[int, float] | None = None,
        links: dict[int, int | None] | None = None,
        tyres: tuple[tuple[float, bool], ...] = (),
    ):
        """The result with what a person has entered; tyres by minute."""
        mine = VehicleEntries(tuple((us(t), w) for t, w in tyres), receipts or {})
        entries = EnergyEntries({"v": mine}, links or {})
        return compute(self.rows, {"v": C}, TZ, entries=entries)


def rng(e, digits: int = 2) -> tuple:
    return tuple(None if x is None else round(x, digits) for x in (e.lo, e.hi))


def near(value: float, digits: float = 0.005):
    return pytest.approx(value, abs=digits)


# ------------------------------------------------------------ T-ENE-01


def bands(node) -> tuple:
    return tuple(
        None
        if m is None
        else tuple(round(x, 3) for x in (m.anchor.lo, m.anchor.hi, m.anchor.shown))
        for m in (node.begin, node.end)
    )


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({}, ((49.5, 50.5, 50), (44.5, 47.5, 47))),
        # Only "range" has a report that counts.
        ({"report": 51}, ((49.5, 50.5, 50), (44.5, 47.5, 47))),
        # A change of the range alone: 51 still valid at the report.
        ({"kind": "range", "report": 51}, ((49.5, 51.5, 50), (44.5, 47.5, 47))),
        ({"kind": "range", "report": 49}, ((48.5, 49.5, 49.5), (44.5, 47.5, 47))),
        ({"kind": "none"}, ((47.5, 50.5, 50), (44.5, 47.5, 47))),
        ({"kind": "app"}, ((49.5, 50.5, 50), (44.5, 47.5, 47))),
        ({"soc": 100, "parked": 1}, ((99.5, 100, 100), (0, 1.5, 1))),
        ({"soc": 0, "parked": 0}, ((0, 0.5, 0), (0, 0.5, 0))),
        ({"soc": None, "parked": None}, (None, None)),
    ],
)
def test_trip_anchors(args: dict, expected: tuple) -> None:
    """T-ENE-01: ENE-23.1, 23.2, 23.3, 23.7 and 23.8 as numbers.

    A quarantined value is never stored as evidence, so it is no anchor.
    """
    log = Log()
    log.trip(0, 20, 10, **({"soc": 50, "parked": 47} | args))
    node = Builder(C, {}, (), BalanceParams()).segment(log.rows.segments[0])
    assert bands(node) == expected


def _start_band(before_end: float | None, **charge: Any) -> tuple:
    log = Log()
    builder = Builder(C, {}, (), BalanceParams())
    before = None
    if before_end is not None:
        log.trip(before_end - 20, before_end, 10, 60, None)
        before = builder.segment(log.rows.segments[0])
    log.charge(**({"start": 100, "end": 200, "soc_end": 90} | charge))
    node = builder.charge(log.rows.charges[0])
    builder.charge_start(node, before)
    flagged = "start_unsettled" in node.flags
    assert before is None or flagged == ("start_unsettled" in before.flags)
    return bands(node)[0], flagged


# 11 kW for 6 min are 1.1 kWh or 1.429 points, 200 kW for 1.5 min 6.494.
@pytest.mark.parametrize(
    ("before_end", "charge", "expected"),
    [
        (None, {"q0": 50, "q1": 50, "first": 0}, ((49.5, 50.5, 50), False)),
        (None, {"q0": 50, "q1": 51, "first": 6}, ((49.071, 50.5, 50), False)),
        (None, {"q0": 51, "q1": 50, "first": 6}, ((48.071, 50.5, 50), False)),
        # The floor of 11 kW counts, a higher report wins.
        (None, {"q0": 50, "q1": 51, "first": 6, "peak": 3.0},
         ((49.071, 50.5, 50), False)),
        (None, {"q0": 50, "q1": 52, "first": 6, "peak": 22.0},
         ((48.643, 50.5, 50), False)),
        (None, {"q0": 50, "q1": 55, "first": 1.5, "type_": "dc", "peak": None},
         ((48.006, 50.5, 50), False)),
        (None, {"q0": 50, "q1": 50, "start_lo": None}, ((0, 50.5, 50), False)),
        (None, {"q0": None, "q1": 50}, (None, False)),
        (None, {"q0": 50, "q1": None}, (None, False)),
        # First SoC 9, 10 and 11 min after the end of the trip.
        (91, {"q0": 50, "q1": 50}, ((44.5, 50.5, 50), True)),
        (90, {"q0": 50, "q1": 50}, ((49.5, 50.5, 50), False)),
        (89, {"q0": 50, "q1": 50}, ((49.5, 50.5, 50), False)),
        # q2 after 12 min of 11 kW: 2.857 points below 48.
        (99, {"q0": 50, "q1": 50, "q2": [us(112), 48]},
         ((44.643, 48.5, 45.143), True)),
        (99, {"q0": 50, "q1": 50, "q2": [us(112), 48], "peak": None},
         ((44.643, 48.5, 48.5), True)),
        (99, {"q0": 50, "q1": 50, "q2": [us(100.75), 48], "type_": "dc"},
         ((44.5, 48.5, 48.5), True)),
    ],
)  # fmt: skip
def test_charge_start(before_end, charge: dict, expected: tuple) -> None:
    """T-ENE-01: ENE-23.4, 23.5 and 23.10 as numbers."""
    assert _start_band(before_end, **charge) == expected


@pytest.mark.parametrize(
    ("charge", "expected", "reason", "near_full"),
    [
        ({}, (79.5, 80.5, 80), None, False),
        ({"end": 200, "end_": [170, 200]}, (79.5, 80.5, 80), None, False),
        # 31 min without an observation, the last SoC 6 min before the end.
        ({"end_": [169, 200], "last": [us(194), 80]}, (79.5, 81.929, 80),
         "end_open", False),
        ({"end_": [169, 200]}, (79.5, 100, 80), "end_open", False),
        ({"end_": [200, None], "end": None}, (79.5, 100, 80), "end_open", False),
        # The wallbox gave a narrower end; that of the vehicle decides.
        ({"end_": [169, 200], "link": 200}, (79.5, 100, 80), "end_open", False),
        ({"end_": None, "end_lo": 169}, (79.5, 100, 80), "end_open", False),
        ({"soc_end": 97}, (96.5, 97.5, 97), None, False),
        ({"soc_end": 98}, (95.5, 98.5, 98), None, True),
        ({"soc_end": 100}, (97.5, 100, 100), None, True),
        ({"limit": 81}, (79.5, 80.5, 80), None, False),
        ({"limit": 80}, (79.5, 80.5, 80), None, True),
    ],
)  # fmt: skip
def test_charge_end(charge: dict, expected, reason, near_full: bool) -> None:
    """T-ENE-01: ENE-23.6 and 23.9 as numbers."""
    args = {"start": 100, "end": 200, "q0": 50, "q1": 50, "soc_end": 80} | charge
    raw, link = args.pop("end_", [100, 100]), args.pop("link", None)
    if raw is not None and raw != [100, 100]:
        args["end_lo"] = link or raw[0]
    log = Log()
    log.charge(**args)
    if raw is None:
        del log.rows.charges[0].energy["end"]
    else:
        log.rows.charges[0].energy["end"] = [us(x) for x in raw]
    node = Builder(C, {}, (), BalanceParams()).charge(log.rows.charges[0])
    assert (bands(node)[1], node.no_value) == (expected, reason)
    assert ("near_full" in node.flags) is near_full


@pytest.mark.parametrize(
    ("leaves", "end", "expected", "reason"),
    [
        # The poll after the charge already shows a higher mileage: up to 5 min
        # with 11 kW after the last SoC, 1.19 points.
        (205, [200, 205], (79.5, 81.69, 80), "end_open"),
        (205 + 1 / 60, [200, 205], (79.5, 81.69, 80), "end_open"),
        (205 + 2 / 60, [200, 205], (79.5, 80.5, 80), None),
        # Without a time between the two nothing can have changed.
        (200, [200, 200], (79.5, 80.5, 80), None),
    ],
)
def test_charge_end_before_a_departure(leaves, end, expected, reason) -> None:
    """T-ENE-01: ENE-23.6: nobody saw the SoC at the end of the charge."""
    log = Log()
    log.charge(100, end[1], 50, 50, 80, end_lo=end[0], last=[us(200), 80])
    log.rows.charges[0].energy["end"] = [us(x) for x in end]
    log.trip(leaves, leaves + 20, 20, None, 70)
    (charge,) = log.vehicle().solved.charges
    assert (bands(charge)[1], charge.no_value) == (expected, reason)


@pytest.mark.parametrize(
    ("end", "leaves", "expected"),
    [
        (109, 300, (74.5, 80.5, 80)),
        (110, 300, (79.5, 80.5, 80)),  # 10 min after the arrival
        # Leaving at once does not make it narrower again.
        (109, 109, (74.5, 81.69, 80)),
    ],
)
def test_charge_end_soon_after_a_trip(end, leaves, expected) -> None:
    """T-ENE-01: ENE-23.5, 23.6: the display is not settled at the end either."""
    log = Log()
    log.trip(60, 100, 40, 80, None)
    log.charge(101, end, 70, 70, 80, end_lo=end - 5, last=[us(end - 5), 80])
    log.rows.charges[0].energy["end"] = [us(end - 5), us(end)]
    log.trip(leaves, leaves + 20, 20, None, 70)
    assert bands(log.vehicle().solved.charges[0])[1] == expected


@pytest.mark.parametrize("missing", ["q0", "q1", None])
def test_short_charge_after_a_trip(missing: str | None) -> None:
    """T-ENE-01: ENE-23.6: the end is unsettled also without a charging start."""
    log = Log()
    log.trip(0, 100, 40, 80, None)
    args = {"q0": 55, "q1": 55} | ({missing: None} if missing else {})
    log.charge(101, 106, soc_end=56, **args)
    log.trip(300, 320, 20, 53, 50)
    v = log.vehicle()
    assert v.conflicts == 0 and bands(v.solved.charges[0])[1] == (50.5, 56.5, 56)
    assert all("start_unsettled" in x.flags for x in (v.trips[1], v.charges[1]))
    assert "start_unsettled" not in v.trips[2].flags


def test_second_charge_right_after_a_trip() -> None:
    """T-ENE-01: ENE-23.5: the end of the trip counts, not the charge between."""
    for start, unsettled in ((109, True), (110, False)):
        log = Log()
        log.trip(0, 100, 10, 80, None)
        log.charge(101, 104, 79, 79, 79)
        log.charge(start, 200, 79, 79, 90, q2=[us(111), 76])
        log.trip(400, 420, 20, 90, 86)
        v = log.vehicle()
        assert ("start_unsettled" in v.charges[2].flags) is unsettled
        # q2 shows that it began lower than displayed.
        assert bands(v.solved.charges[1])[0][1] == (76.5 if unsettled else 79.5)


def test_near_full_marks_both_neighbours() -> None:
    """T-ENE-01: ENE-23.9: the charge and the trip after it, no other one."""
    log = Log()
    log.trip(0, 20, 20, 60, 55)
    log.charge(100, 200, 55, 55, 99, gain=44)
    log.trip(300, 320, 20, 98, 94)
    log.trip(400, 420, 20, 94, 90)
    log.charge(500, 600, 90, 90, 97, gain=7)
    log.trip(700, 720, 20, 97, 93)
    v = log.vehicle()
    flags = [t.flags for t in (*v.trips.values(), *v.charges.values())]
    assert ["near_full" in f for f in flags] == [False, True, False, False, True, False]


def test_missing_outer_anchors() -> None:
    """T-ENE-01: ENE-23.3, 26.2: without an anchor only 0 and 100 % bound."""
    log = Log()
    log.trip(0, 20, 60, None, 90)
    log.trip(100, 120, 60, 5, None)
    first, last = log.vehicle().trips.values()
    assert (first.reason, last.reason) == ("no_anchor", "no_anchor")
    assert rng(first) == (0, near(12.5 * P, 0.01))
    assert rng(last) == (0, near(5.5 * P, 0.01))
    assert first.value is None and last.value is None


def test_limits() -> None:
    """T-ENE-01: ENE-24.1 to 24.6 as numbers in kWh."""
    log = Log()
    log.trip(0, 60, 10, 50, 47)
    log.trip(100, 160, 10, 47, 44, cls="combined_segment",
             trip={"climate": [[us(100), us(106)]]})  # fmt: skip
    log.trip(200, 260, 10, 44, 41, cls="unallocated")
    log.trip(300, 360, 10, 41, 38, unit="mi")
    log.trip(400, 460, 10, 38, 35, cls="combined_segment", start_lo=None)
    log.rows.segments[4] = log.rows.segments[4]._replace(start_lo=None)
    builder = Builder(C, {}, (), BalanceParams())
    nodes = [builder.segment(s) for s in log.rows.segments]
    limits = [tuple(round(x * P, 3) for x in n.limits) for n in nodes]
    assert limits[:4] == [
        (0, 9.0), (0, 9.72), (0, 9.0), (0, 12.656)
    ]  # fmt: skip
    assert limits[4] == (0, float("inf"))
    assert nodes[2].kind == "unexplained"

    def park(begin: float, end: float, watch: dict | None, rise: float = 0) -> tuple:
        log = Log()
        log.trip(begin - 60, begin, 10, 50, 47)
        log.trip(end, end + 60, 10, 47 + rise, 44)
        if watch is None:
            del log.rows.segments[0].energy["park"]
        else:
            log.rows.segments[0].energy["park"] = watch
        a, b = (builder.segment(s) for s in log.rows.segments)
        item, *flags = builder.parking(a, b)
        assert flags == [False, False]
        return round(item.lo * P, 4), round(item.hi * P, 4)

    assert park(100, 160, {}) == (0, 0.02)
    assert park(100, 160, {"climate": [[us(100), us(106)], [us(110), us(116)]]}) == (
        0, 1.42
    )  # fmt: skip
    blind = [[us(100), us(131)], [us(135), us(170)]]
    assert park(100, 160, {"blind": blind}) == (0, 3.02)  # once, not twice
    assert park(100, 160, None) == (0, 3.02)
    assert park(100, 90, {}) == (0, 0)  # the charge began before the last report
    assert park(100, 160, {}, rise=1) == (-0.77, 0.02)
    assert park(100, 160, {}, rise=2) == (-1.54, 0.02)
    assert park(100, 160, {}, rise=3) == (0, 0.02)


def test_weights() -> None:
    """T-ENE-05: ENE-27.2: standing 2 W per 0.2 kWh/km, no start for a gap."""
    log = Log()
    for end in (5, 7):  # at least 1 m
        log.trip(0, 0, 1, 50, 50)
        log.trip(end, end, 1, 50, 50)
        nodes = [Builder(C, {}, (), BalanceParams()).segment(x)
                 for x in log.rows.segments[-2:]]  # fmt: skip
        item, *_ = Builder(C, {}, (), BalanceParams()).parking(*nodes)
        assert item.weight == pytest.approx(max(0.001, end / 6000))
    # Ten days are 2.4 km beside two trips of 10 + 0.75 km: 6 points over 23.9.
    log = Log()
    log.trip(0, 20, 10, 50, 48)
    log.trip(10 * DAY + 20, 10 * DAY + 40, 10, 47, 44)
    log.rows.segments[1].energy["temp"] = log.rows.segments[0].energy["temp"] = [0, 20]
    got = [t.value for t in log.vehicle().trips.values()]
    assert got == [near(6 * 10.75 / 23.9 * P, 0.001)] * 2
    # An unexplained distance has no start: 10.75 to 10.
    log = Log()
    log.trip(0, 20, 10, 50, 47, temp=20.0)
    log.trip(30, 50, 10, 47, 44, cls="unallocated")
    a, b = log.vehicle().trips.values()
    assert a.value / b.value == pytest.approx(1.075, rel=1e-3)


def test_rows_are_read_in_pages() -> None:
    """T-ENE-16: ANA-08.5, QAS-03: every row once, whatever the page size."""
    log = _pair(q=60)
    log.trip(400, 420, 20, 56, 52)
    log.charge(100, 200, 47, 47, 60, gain=13)
    for start in (100, 500):
        log.session(start, start + 50, {"peak": 11.0}, after=f"s:{start}")
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE meta (key, value)")
    conn.execute("INSERT INTO meta VALUES ('eval_published_run', '1')")
    for name, _type, table, key, columns in TABLES:
        conn.execute(f"CREATE TABLE {table} ({columns.replace(key, key + ' INTEGER')})")
        for row in getattr(log.rows, name):
            values = row._asdict()
            evidence = {"other": 1, "energy": values.pop("energy")}
            if "after" in values:
                evidence["after"] = values.pop("after")
            conn.execute(
                f"INSERT INTO {table} VALUES ({', '.join('?' * len(values))}, ?)",  # noqa: S608
                (*values.values(), json.dumps(evidence)),
            )
    pages: list[int] = []

    async def query(read: Any) -> Any:
        result = read(SimpleNamespace(conn=conn))
        if isinstance(result, list):
            pages.append(len(result))
        return result

    for size in (1, 2, 3, 100):
        runtime = SimpleNamespace(
            async_query=query, params=SimpleNamespace(eval_page_rows=size)
        )
        assert asyncio.run(async_read_rows(runtime, 4)) == log.rows  # type: ignore[arg-type]
        assert max(pages) <= size
        pages.clear()
    conn.execute("UPDATE segment SET evidence = '{}'")  # an older algorithm
    rows = asyncio.run(async_read_rows(runtime, 4))  # type: ignore[arg-type]
    assert [s.energy for s in rows.segments] == [{}] * 3


# ------------------------------------------------------------ T-ENE-06


def _ene_10(q0=76, q1=76, wallbox: bool = True, high: float = 12.4, **charge) -> Log:
    log = Log()
    log.trip(0, 20, 20, 80, 76 if q0 else None)
    session = None
    if wallbox:
        session = log.session(30, 100, {"reset": True, "high": [us(100), high],
                                        "peak": 11.0})  # fmt: skip
    log.charge(30, 100, q0, q1, 90, gain=14 if q0 else None, session=session, **charge)
    log.trip(100, 130, 30, 90, 84)
    log.trip(130, 140, 5, 84, None)
    return log


def test_across_a_charge() -> None:
    """T-ENE-06: ENE-24.4, 26.5, 28.1, 28.7, 28.8 on the example of ENE-10."""
    v = _ene_10().vehicle()
    assert [rng(v.trips[i]) for i in (1, 2)] == [(2.31, 3.85), (3.85, 5.39)]
    assert rng(v.charges[1]) == (10.01, 11.55)
    assert v.charges[1].value == near(10.78) and v.charges[1].source == "soc+wallbox"
    assert v.charges[1].wallbox == (12.4, 12.4)
    assert v.charges[1].efficiency == (near(10.01 / 12.4), near(11.55 / 12.4))
    assert v.trips[1].value == near(3.08)

    v = _ene_10(None, None).vehicle()
    assert [rng(v.trips[i]) for i in (1, 2)] == [(1.45, 5.22), (3.85, 5.39)]
    assert rng(v.charges[1]) == (9.92, 12.15)
    assert (v.charges[1].value, v.charges[1].source) == (None, "wallbox")
    a = v.trips[1]
    assert (a.value, a.reason, a.flags) == (None, "charge_bridged", ("charge_bridged",))
    assert v.trips[2].value == near(4.62)
    assert v.period(0, EVER, True).charges_without_energy == 1

    # Without a reported power the wallbox energy has no upper bound.
    log = _ene_10(None, None)
    log.rows.sessions[0].energy["peak"] = None
    v = log.vehicle()
    assert (rng(v.trips[1]), rng(v.charges[1])) == ((1.45, None), (9.92, None))
    assert v.total().wallbox == (12.4, None)

    v = _ene_10(None, None, wallbox=False).vehicle()
    assert rng(v.trips[1]) == (0, None) and v.trips[1].value is None
    assert (rng(v.charges[1]), v.charges[1].source) == ((None, None), None)
    assert v.charges[1].reason == "no_anchor"
    assert rng(v.trips[2]) == (3.85, 5.39)


def test_unknown_charge_takes_nothing() -> None:
    """T-ENE-06: ENE-24.4, 26.5, 32.1: a charge never lowers the display."""
    log = Log()
    log.trip(0, 40, 60, 80, 66)
    log.trip(100, 140, 60, 66, 52)
    log.trip(200, 240, 20, 52, None)
    log.charge(250, 260, None, None, None)
    log.rows.segments[2].energy["park"] = {
        "gaps": [gap(270, 330, False, False, 40, 40)]
    }
    log.trip(400, 420, 60, 40, 28)
    v = log.vehicle()
    t = v.trips[3]
    # At least 51.5 - 40.5, less two parkings of 10 and 140 min at 20 W.
    assert rng(t) == (near(11 * P - 0.05, 0.001), None)
    assert (t.reason, t.estimate) == ("charge_bridged", t.lo)  # cut to the range
    assert t.flags == ("assumed_uncharged", "charge_bridged")
    assert v.charges[1].flags == ("charge_bridged",)


def test_charge_inside_a_trip() -> None:
    """T-ENE-06: ENE-24.4, 26.5, 29.4: no place of its own, no point value."""

    def day(start: float, session: bool = False, **charge: Any):
        log = Log()
        log.trip(0, 100, 100, 80, 70)
        log.rows.segments[0] = log.rows.segments[0]._replace(
            first_increase_at=us(5), last_increase_at=us(100)
        )
        s = None
        if session:
            s = log.session(start, start + 20, {"reset": True, "high": [us(70), 10.0],
                                                "peak": 11.0})  # fmt: skip
        args = {"q0": 65, "q1": 65, "soc_end": 78, "gain": 13} | charge
        ends = args.pop("ends", {})
        log.charge(start, start + 20, session=s, **args)
        log.rows.charges[0].energy.update(ends)
        log.trip(200, 220, 20, 70, 66)
        v = log.vehicle()
        return v, v.trips[1], v.charges[1]

    v, t, c = day(50)
    # When the vehicle arrived is unknown, so the start is 5 points lower (23.4).
    assert rng(c) == (near(12 * P), near(19 * P))
    assert rng(t) == (near((9 + 12) * P), near((11 + 19) * P))
    assert (c.value, c.reason, c.source) == (None, "charge_bridged", "soc")
    assert t.reason == "charge_bridged" and v.trips[2].value is not None
    # 9.24 kWh in 20 min is also more than the assumed power.
    assert (t.flags, c.flags) == (
        ("charge_bridged", "start_unsettled"),
        ("charge_bridged", "start_unsettled", "power_conflict"),
    )
    # Nothing reported the SoC at the end, 5 min after the last one: 1.19 points.
    ends = {"last": [us(65), 78], "end": [us(65), us(70)]}
    assert rng(day(50, ends=ends)[2]) == (near(12 * P), near(19 * P + 11 / 12))
    # Only the wallbox: 0.80 to 0.98 of 10 to 10 kWh (the last report at the end).
    _, t, c = day(50, True, q0=None)
    assert (rng(c), c.source) == ((8.0, 9.8), "wallbox")
    assert rng(t) == (near(9 * P + 8.0), near(11 * P + 9.8))
    _, t, c = day(50, soc_end=None)
    assert (rng(c), c.source, t.hi) == ((None, None), None, None)
    assert t.lo == near(9 * P)
    _, t, c = day(50, kind="hidden", gain=9, q0=None, soc_end=None)
    assert (rng(c), c.reason) == ((near(8 * P), None), "charging_possible")
    assert (t.reason, rng(t)) == ("charging_possible", (near(17 * P), None))
    # Before the poll of the first increase it comes before the trip, from
    # 10 min before the last one on after it.
    assert "charge_bridged" not in day(4.9)[2].flags
    assert "charge_bridged" in day(5 - 1 / 60)[2].flags
    assert "charge_bridged" in day(90)[2].flags
    assert "charge_bridged" not in day(90.1)[2].flags


def test_wallbox_of_a_charge_inside_a_trip() -> None:
    """T-ENE-06: ENE-28.1, 29.4: it narrows the range or is dropped."""

    def day(energy: float, q0: float | None = 65, **entered: Any):
        log = Log()
        log.trip(0, 100, 100, 80, 70)
        log.rows.segments[0] = log.rows.segments[0]._replace(
            first_increase_at=us(5), last_increase_at=us(100)
        )
        s = log.session(50, 70, {"reset": True, "high": [us(70), energy],
                                 "peak": 11.0})  # fmt: skip
        log.charge(50, 70, q0, 65, 78, gain=13, session=s)
        return log.entered(**entered).vehicles["v"].charges[1]

    # 12 to 19 points by the SoC, 0.80 to 0.98 of the wallbox energy.
    assert rng(day(12.0)) == (9.6, 11.76)
    assert rng(day(18.0)) == (14.4, near(19 * P))
    assert day(18.0).source == "soc+wallbox"
    assert rng(day(9.24 / 0.98)) == (near(9.24), near(9.24))  # they touch
    apart = day(9.24 / 0.98 - 0.01)
    assert rng(apart) == (near(12 * P), near(19 * P))
    assert "source_conflict" in apart.flags and apart.source == "soc"
    # Without a SoC of its own nothing contradicts it, not even a trip that
    # cannot have used so much; with a wrong receipt neither (ENE-40.4).
    for receipts in ({}, {1: 200.0}):
        alone = day(90.0, None, receipts=receipts)
        assert (rng(alone), alone.source) == ((72.0, 88.2), "wallbox")
        assert ("source_conflict" in alone.flags) is bool(receipts)


def test_parking_after_a_charge_inside_a_trip() -> None:
    """T-ENE-07: ENE-24.2, 25.3: its evidence is stored with the charge."""

    def day(observed: bool = True, **park: Any):
        log = Log()
        log.trip(0, 100, 100, 80, 70)
        log.rows.segments[0] = log.rows.segments[0]._replace(
            first_increase_at=us(5), last_increase_at=us(100)
        )
        log.charge(50, 70, 65, 65, 78, gain=13)
        log.rows.charges[0].energy["park"] = park if observed else None
        log.trip(200, 220, 20, 64, 60)
        return log.vehicle()

    # 70 and 64 % differ by 3 points more than the late display explains.
    assert day().conflicts == 1
    assert day(climate=[[us(80), us(100)]]).conflicts == 1  # while driving
    assert day(observed=False).conflicts == 0  # climate control unknown
    v = day(climate=[[us(100), us(120)]])
    assert v.conflicts == 0 and v.trips[2].value is not None
    # A gap that ends with the trip belongs to the trip alone.
    gaps = [gap(80, 100, True, False, 74, 70), gap(130, 170, True, False, 70, 64)]
    v = day(climate=[[us(100), us(120)]], gaps=gaps)
    assert v.conflicts == 0 and v.solved.gaps == ((us(130), us(170)),)


def test_order_of_the_segments() -> None:
    """T-ENE-07: ENE-25.6, 24.6: by the odometer, app ranges in between."""
    log = Log()
    log.trip(0, 20, 20, 80, 76)
    log.odo += 30  # filled by the app, whose journey lasted from 10 to 90
    log.trip(100, 120, 20, 70, 66)
    log.odo = 1020.0
    log.trip(10, 90, 30, 76, 70, kind="app", source="myskoda", chain="myskoda")
    log.odo = 5.0  # a new odometer
    log.trip(200, 220, 20, 66, 62, chain="s:2")
    log.odo = 1.0
    log.trip(300, 320, 10, 62, 60, chain="s:3", unit="mi")
    log.odo = 12.0  # an app range on the same new odometer: 7.5 miles are 12 km
    log.trip(330, 340, 5, 60, 59, kind="app", source="myskoda", chain="myskoda")
    log.odo = 0.5
    log.trip(-100, -50, 5, 81, 80, kind="app", source="myskoda", chain="myskoda")
    v = log.vehicle()
    assert [n.row.segment_id for n in v.solved.order] == [7, 1, 3, 2, 4, 5, 6]
    assert v.conflicts == 0
    assert sum(t.value for t in v.trips.values()) == near(22 * P, 0.03)


def test_wallbox_against_soc() -> None:
    """T-ENE-06: ENE-29.4 and 28.9: the trips keep their values."""
    v = _ene_10(high=20.0).vehicle()  # at least 16 kWh against 11.55
    c = v.charges[1]
    assert (rng(c), c.source, c.wallbox) == ((10.01, 11.55), "soc", (20, 20))
    assert "source_conflict" in c.flags and v.source_conflicts == 1
    assert [rng(v.trips[i]) for i in (1, 2)] == [(2.31, 3.85), (3.85, 5.39)]
    assert v.conflicts == 0

    def chain(n: int):
        log = Log()
        log.trip(0, 20, 20, 69, 65)
        for k in range(n):
            t, q = 30 + 100 * k, 65 + 10 * k
            s = log.session(t, t + 60, {"reset": True, "high": [us(t + 60), 10.3],
                                        "peak": 11.0})  # fmt: skip
            log.charge(t, t + 60, q, q, q + 10, gain=10, session=s)
        log.trip(100 * n, 100 * n + 30, 30, 65 + 10 * n, 59 + 10 * n)
        v = log.vehicle()
        assert rng(v.trips[2]) == (3.85, 6.93) or n  # upper bound of the park
        flagged = [i for i, c in v.charges.items() if "source_conflict" in c.flags]
        assert v.conflicts == 0 and all(t.value for t in v.trips.values())
        return flagged

    assert (chain(1), chain(2), chain(3)) == ([], [1, 2], [1, 2])
    # The power: 10.01 kWh in 45, 46 and 44 min at 11 kW and 20 %.
    for minutes, flagged in ((45.5, False), (45.6, False), (45.0, True)):
        log = Log()
        log.charge(30, 30 + minutes, 76, 76, 90, gain=14)
        assert ("power_conflict" in log.vehicle().charges[1].flags) is flagged


# ------------------------------------------------------------ T-ENE-02, 05


def test_example_with_parkings() -> None:
    """T-ENE-02: ENE-05 through rows; ENE-27.3, 27.4, 30.2, 30.3, 30.5, 30.6."""
    log = Log()
    for i, (km, q0, q1) in enumerate(
        [(1.5, 80, 80), (2.5, 80, 79), (2.0, 79, 79), (4.0, 79, 78)]
    ):
        log.trip(60 * i, 60 * i + 20, km, q0, q1)
    log.trip(300, 310, 1, 78, 78, cls="unallocated")
    v = log.vehicle()
    trips = [v.trips[i] for i in range(1, 6)]
    assert {t.method for t in trips} == {"allocated"}
    assert all(t.lo <= t.value <= t.hi for t in trips)
    total = v.total()
    assert total.driving.value == near(sum(t.value for t in trips[:4]), 1e-9)
    assert total.driving.lo < total.driving.value < total.driving.hi
    # The series is far narrower than the sum of the single ranges.
    single = sum(t.hi - t.lo for t in trips[:4])
    assert total.driving.hi - total.driving.lo < single / 1.5
    assert total.coverage == near(10 / 11, 1e-9)
    assert total.unexplained == trips[4].value
    assert total.consumption.value is None  # 10 km are too few


def test_series_of_trips() -> None:
    """T-ENE-02: ENE-24.1, 26.4, 30.1, 30.3 with a downhill trip and a boundary."""
    log = Log()
    log.trip(0, 20, 12, 80, 77)
    log.trip(60, 80, 15, 77, 78)  # downhill
    log.trip(100, 120, 5, 78, 78, cls="unallocated")
    log.trip(DAY + 60, DAY + 80, 20, 78, 73)
    log.trip(DAY + 100, DAY + 120, 8, 73, 71)
    v = log.vehicle()
    # A display that rises never makes the energy of a trip negative.
    assert v.trips[2].value >= 0 == v.trips[2].lo and v.trips[1].value > 0
    first = v.period(us(0), us(DAY), True)
    second = v.period(us(DAY), us(2 * DAY), True)
    total = v.total()
    assert first.driving.value + second.driving.value == near(total.driving.value, 1e-9)
    # From 77.5, as nothing was charged since, to 71 - 2.5 or + 0.5; the parking
    # takes up to 7 Wh.
    assert rng(second.driving, 3) == (near(6 * P - 0.007, 1e-3), near(9 * P, 1e-3))
    # The unexplained distance lies between: its limits widen the total.
    assert total.driving.hi - total.driving.lo > 4 * P
    assert first.coverage == near(27 / 32, 1e-9)
    # Consumption is pooled, not the mean of the trips.
    assert total.consumption.value == near(100 * total.driving.value / 55, 1e-9)
    means = [v.trips[i].consumption for i in (1, 2, 4, 5)]
    assert abs(sum(means) / 4 - total.consumption.value) > 0.5


def test_range_of_a_series() -> None:
    """T-ENE-02: ENE-30.1, 30.3: others in the same interval are subtracted."""
    log = Log()
    log.trip(0, 20, 20, 80, None)
    log.trip(DAY, DAY + 20, 10, None, 70)
    log.trip(DAY + 100, DAY + 120, 5, 70, 69, cls="unallocated")
    log.trip(DAY + 200, DAY + 220, 10, 69, 66)
    v = log.vehicle()
    standing = 0.02 * (DAY - 20) / 60  # between the first two trips
    # From 80 ± 0.5 to 70 ± 0.5, as the next trip starts at 70; the other trip
    # takes 0 to 9 kWh.
    day = v.period(us(0), us(DAY), True)
    assert rng(day.driving) == (
        near(max(0, 9 * P - 9 - standing), 0.01), near(11 * P, 0.01)
    )  # fmt: skip
    # The bounds of a period: from its first to before its last instant.
    for start, end, km in ((0, 1, 20), (1, DAY, 0), (-1, 0, 0), (1, DAY + 0.1, 10)):
        day = v.period(us(start), us(end), True)
        assert day.coverage == (1 if km else None)
        assert (day.driving.hi != 0) == bool(km)


def test_series_across_a_rise() -> None:
    """T-ENE-02: ENE-24.2, 30.3: what the display gains while parked was driven."""
    log = Log()
    log.trip(0, 20, 20, 80, 77)
    log.trip(100, 120, 20, 78, 74)
    # 80 ± 0.5 to 74 - 2.5 or + 0.5, and one point more
    assert rng(log.vehicle().total().driving) == (
        near(5 * P, 1e-3), near(10 * P, 1e-3)
    )  # fmt: skip


def test_two_series_in_a_run() -> None:
    """T-ENE-02: ENE-30.3: a trip outside of the period splits the series."""
    log = Log()
    log.trip(0, 20, 20, 80, 76)
    log.trip(2 * DAY, 2 * DAY + 20, 20, 76, 72)
    log.trip(100, 120, 20, 72, 68)
    log.rows.segments[1] = log.rows.segments[1]._replace(
        first_increase_at=us(50), last_increase_at=us(60)
    )
    v = log.vehicle()
    day = v.period(us(0), us(DAY), True)
    # 80 ± 0.5 to 76 ± 0.5 (the start of the next trip), then 72 ± 0.5 to 68,
    # 2.5 less or 0.5 more.
    assert rng(day.driving) == (near((3 + 3) * P, 0.01), near((5 + 7) * P, 0.01))


def test_series_after_an_uncertain_departure() -> None:
    """T-ENE-02: ENE-30.3: what the day before leaves bounds the series."""
    log = Log()
    log.trip(0, 20, 20, 74, 70)
    # At the departure 60 or up to 70, but standing takes at most 1 point.
    log.trip(DAY, DAY + 20, 20, 60, 62, kind="range", report=70)
    log.trip(DAY + 100, DAY + 120, 20, 62, 55)
    day = log.vehicle().period(us(DAY), us(2 * DAY), True)
    standing = 0.02 * (DAY - 20) / 60
    assert day.driving.lo == near((67.5 - 55.5) * P - standing, 0.03)


@pytest.mark.parametrize(
    ("km", "drop", "value", "shown", "use"),
    [
        (19.9, 4, True, True, False),
        (20.0, 4, True, True, True),
        (20.1, 4, True, True, True),
        (30.0, 1, True, False, False),
        (30.0, 2, True, True, True),
        (30.0, 3, True, True, True),
    ],
)
def test_limits_of_a_period(km, drop, value, shown, use) -> None:
    """T-ENE-02: ENE-27.3, 27.4, 30.5, 30.8 for a run with one trip."""
    log = Log()
    log.trip(0, 20, km, 60, 60 - drop)
    log.trip(100, 120, 40, 60 - drop, 50 - drop)
    log.rows.segments[0].energy["park"] = {"gaps": [gap(30, 90, True, False, 50, 50)]}
    v = log.vehicle()
    t, day = v.trips[1], v.period(us(0), us(50), True)
    assert (t.value is not None, t.consumption is not None) == (shown, shown)
    assert (day.driving.value is not None, day.consumption.value is not None) == (
        shown, use
    )  # fmt: skip
    assert day.driving.lo is not None and day.driving.hi is not None
    assert day.reason == t.reason == (None if shown else "below_resolution")
    assert t.method == ("window" if shown else None)
    assert day.coverage == 1


def test_period_without_value() -> None:
    """T-ENE-02: ENE-30.6, 30.7: 0 and "no value" are different."""
    log = Log()
    log.trip(0, 20, 10, 60, 57)
    log.trip(2 * DAY, 2 * DAY + 20, 10, 57, 54, cls="unallocated")
    log.trip(4 * DAY, 4 * DAY + 20, 10, 54, 51)
    log.rows.segments[1].energy["park"] = {
        "gaps": [gap(3 * DAY + 60, 3 * DAY + 120, None, None, 54, 55)]
    }
    v = log.vehicle()

    def day(n: int, evidence: bool = True):
        e = v.period(us(n * DAY), us((n + 1) * DAY), evidence)
        return e.driving.value, e.charging.value, e.coverage, e.unexplained

    assert day(1) == (0.0, 0.0, None, 0.0)
    assert day(1, False) == (None, 0.0, None, None)
    value, charging, coverage, unexplained = day(2)
    assert (value, charging, coverage) == (None, 0.0, 0.0) and unexplained > 0
    assert day(3)[:2] == (0.0, None)  # a charge is possible
    assert day(-1, False) == (None, None, None, None)
    assert v.period(us(DAY), us(2 * DAY), True).consumption.value is None

    def none_or_zero(start: float, end: float, evidence: bool = False):
        e = v.period(us(start), us(end), evidence)
        return e.charging.value, e.charging.lo, e.charging.hi

    # From the first trip on it is known that nothing was charged.
    assert none_or_zero(0, DAY) == (0, 0, 0)
    assert none_or_zero(-1, DAY) == (None, None, None)
    # The possible charge lies between these minutes.
    lo, hi = 3 * DAY + 60, 3 * DAY + 120
    assert none_or_zero(lo - 9, lo) == none_or_zero(hi, hi + 9) == (0, 0, 0)
    assert none_or_zero(lo - 9, lo + 1)[0] is none_or_zero(hi - 1, hi + 9)[0] is None
    # Also after the newest trip, if the SoC has risen by a single point.
    for soc, value in ((51, 0), (52, None)):
        log.rows.segments[2].energy["park"] = {
            "gaps": [gap(4 * DAY + 60, 4 * DAY + 120, None, None, 51, soc)]
        }
        v = log.vehicle()
        assert none_or_zero(4 * DAY + 60, 4 * DAY + 120)[0] == value


def test_bounds_of_a_period() -> None:
    """T-ENE-02: ENE-30.1, 30.4, 30.8: from its first instant to before its end."""
    log = _pair(q=60)
    log.charge(100, 200, 47, 47, 60, gain=13)
    log.trip(DAY, DAY + 20, 10, 56, 53)
    log.rows.charges[0].energy["limit"] = 60
    v = log.vehicle()
    assert v.charges[1].flags == ("near_full",)
    assert "near_full" in v.trips[2].flags
    for start, end, trips, charge in (
        (0, 100, 1, False),
        (0, 100.1, 1, True),
        (100, 300, 0, True),
        (100.1, 300, 0, False),
        (100.1, 300.1, 1, False),
        (300, DAY, 1, False),
        (0, DAY + 1, 3, True),
    ):
        e = v.period(us(start), us(end), False)
        assert (e.charging.value or 0) == (near(13 * P) if charge else 0)
        km = [20, 20, 10][:trips] if start == 0 else [20][:trips]
        assert (e.coverage or 0) == bool(km)
        # A sum names only what makes it uncertain.
        assert e.charging_flags == () and set(e.flags) <= {"provisional"}


class Sim:
    """A vehicle with a known energy per trip; the display rounds."""

    def __init__(self, seed: int, floor: bool = False) -> None:
        self.rnd = random.Random(seed)
        self.log = Log()
        self.x = 80.0  # true energy in points
        self.t = 0.0
        self.floor = floor
        self.true: list[float] = []

    def show(self, x: float | None = None) -> int:
        x = self.x if x is None else x
        return int(x) if self.floor else int(x + 0.5)

    def drive(self, km: float, kwh: float, parked: bool = True, **kw: Any) -> int:
        q = self.show()
        self.x -= kwh / P
        self.true.append(kwh)
        end = self.t + km * 1.5
        i = self.log.trip(self.t, end, km, q, self.show() if parked else None, **kw)
        self.t = end + 60
        return i

    def charge(self, to: float, late: float | None = None, loss: float = 1.0) -> int:
        """AC with 11 kW; `late`: at once, the display `late` points too high."""
        begin = self.t if late is None else self.t - 58  # 2 min after parking
        minutes = (to - self.x) * P / (11 * loss) * 60
        extra: dict[str, Any] = {}
        q0 = self.show()
        if late is not None:
            q0 = self.show(self.x + late)
            q2 = self.show(self.x + 8 / minutes * (to - self.x))
            extra["q2"] = [us(begin + 8), q2]  # exactly `soc_lag` after the trip
        self.x = to
        i = self.log.charge(
            begin, begin + minutes, q0, q0, self.show(), gain=self.show() - q0, **extra
        )
        self.t = begin + minutes + 60
        return i


@pytest.mark.parametrize(
    ("late", "loss", "tolerance"),
    [(False, 1.0, 0.03), (True, 1.0, 0.03), (True, 0.95, 0.08)],
)
def test_short_trips_with_a_charge_each(late, loss, tolerance) -> None:
    """T-ENE-02: ENE-23.5, 27.3, 30.2, 30.8: no bias by rounding.

    The power that the battery does not get until q2 counts as consumption:
    here 5 % of 11 kW for 8 min, 7 % of a trip.
    """
    used = true = km = 0.0
    hidden = 0
    for seed in range(14):
        sim = Sim(seed)
        sim.x = 30.0
        for _ in range(30):
            sim.drive(5, sim.rnd.uniform(0.7, 1.3), parked=not late)
            shown = float(sim.rnd.randint(0, 3)) if late else None
            sim.charge(sim.x + sim.rnd.uniform(2, 4), shown, loss)
        v = sim.log.vehicle()
        total = v.total()
        assert v.conflicts == 0 and total.coverage == 1
        assert ("start_unsettled" in total.flags) is late
        used, true, km = used + total.driving.value, true + sum(sim.true), km + 150
        below = [t for t in v.trips.values() if t.reason == "below_resolution"]
        assert all(t.value is None for t in below)
        hidden += len(below)
    assert used / km == pytest.approx(true / km, rel=tolerance) and hidden > 50


def test_day_of_a_short_trip() -> None:
    """T-ENE-02: ENE-30.8: alone no value, inside a long run one."""
    log = Log()
    log.charge(-200, -100, 50, 50, 80, gain=30)
    log.trip(0, 5, 3, 80, 80)
    log.charge(100, 200, 80, 80, 90, gain=10)
    day = log.vehicle().period(us(0), us(DAY), True)
    assert (day.driving.value, day.reason) == (None, "below_resolution")
    assert day.driving.hi > 0
    log = Log()
    for i in range(4):
        log.trip(i * DAY, i * DAY + 60, 65.7, 90 - 14 * i, 76 - 14 * i)
    log.trip(4 * DAY, 4 * DAY + 5, 3, 34, 34)
    day = log.vehicle().period(us(4 * DAY), us(5 * DAY), True)
    assert day.driving.value > 0 and day.reason is None


def test_values_follow_the_newest_anchors() -> None:
    """T-ENE-05: ENE-27.1, 27.2, ANA-08.5: the balance closes at every step."""
    log = Log()
    log.trip(0, 10, 4, 80, 80)
    log.trip(60, 70, 3, 80, None)  # no report at all
    log.trip(2 * DAY, 2 * DAY + 20, 9, 80, 77)
    values = []
    for step in range(3):
        if step == 1:
            log.trip(2 * DAY + 60, 2 * DAY + 80, 12, 77, 74)
        if step == 2:  # DC: the first SoC comes 5 min after the start
            log.charge(2 * DAY + 120, 2 * DAY + 150, 74, 80, 95, first=5,
                       type_="dc", peak=120.0, gain=21)  # fmt: skip
        v = log.vehicle()
        shown = [t.value for t in v.trips.values()]
        values.append(shown)
        used = sum(shown) / P
        assert 80 - log.rows.segments[-1].energy["parked"][1] == near(used, 0.05)
        assert all(x > 0 for x in shown)
        # Two days of standing take almost nothing (2 W, at least 1 m).
        assert v.total().driving.value == near(sum(shown), 1e-9)
    assert values[0] != values[1][:3]
    # A chain with known ends: weights of distance + start distance.
    log = Log()
    log.trip(0, 10, 3, 80, 79)
    log.trip(60, 70, 7, 79, 77)
    for start_km, expected in ((0.0, (0.693, 1.617)), (1.0, (0.77, 1.54))):
        got = _fixed_start(log, start_km)
        assert [t.value for t in got.trips.values()] == [
            near(x, 0.002) for x in expected
        ]


def _fixed_start(log: Log, km: float):
    """The balance with the same start distance for every trip."""
    from custom_components.skoda_analytics import balance_solve

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(balance_solve.Consumption, "start_km", lambda *_args: km)
        return log.vehicle()


# ------------------------------------------------------------ T-ENE-07


def _pair(q: float = 47, **kw: Any) -> Log:
    log = Log()
    log.trip(0, 20, 20, 50, 47, **kw)
    log.trip(300, 320, 20, q, q - 4)
    return log


@pytest.mark.parametrize(
    ("gaps", "assumed", "possible"),
    [
        ([], False, False),
        ([gap(40, 80, False, False, 47, 47)], True, False),
        ([gap(40, 80, False, False, 47, 46)], True, False),
        ([gap(40, 80, None, None, 47, 47)], True, False),  # an app trip
        ([gap(40, 80, False, False, 47, 48)], False, True),
        ([gap(40, 80, True, False, 47, 47)], False, True),
        ([gap(40, 80, False, True, 47, 47)], False, True),
        ([gap(40, 80, False, False, None, 47)], False, True),
        ([gap(40, 80, False, False, 47, None)], False, True),
        ([gap(40, 80, False, False, 47, 47), gap(90, 99, True, False, 47, 47)],
         True, True),
    ],
)  # fmt: skip
def test_exclusion_of_charging(gaps, assumed: bool, possible: bool) -> None:
    """T-ENE-07: ENE-25.1 to 25.3, 25.6, in a parking and in a trip."""
    log = _pair()
    log.rows.segments[0].energy["park"] = {"gaps": gaps}
    v = log.vehicle()
    assert all(t.value is not None and t.reason is None for t in v.trips.values())
    # A possible charge ends the run: each trip then has its own.
    assert {t.method for t in v.trips.values()} == {
        "window" if possible else "allocated"
    }
    # With a possible charge the parking belongs to no run any more.
    flagged = ["assumed_uncharged" in t.flags for t in v.trips.values()]
    assert flagged == [assumed and not possible] * 2
    total = v.total()
    assert ("assumed_uncharged" in total.flags) is (assumed and not possible)
    assert v.assumed_share == (1 if assumed and not possible else 0)
    assert total.charging.value == (None if possible else 0)

    log = _pair()
    log.rows.segments[0].energy["trip"] = {"gaps": gaps}
    first, second = log.vehicle().trips.values()
    assert second.value is not None
    if possible:
        assert (first.value, first.reason) == (None, "charging_possible")
        assert (first.lo is not None, first.hi) == (True, None)
    else:
        assert first.value is not None
        assert ("assumed_uncharged" in first.flags) is assumed


def test_hidden_charge() -> None:
    """T-ENE-07: ENE-25.4 and 28.5 (candidate)."""
    log = _pair(q=57)
    log.charge(250, 250, None, None, None, kind="hidden", gain=10, start_lo=30.0)
    log.session(100, 200, {"reset": True, "high": [us(200), 9.0], "peak": 11.0},
                link="none")  # fmt: skip
    r = log.result()
    v = r.vehicles["v"]
    c = v.charges[1]
    assert (rng(c), c.value, c.reason) == (
        (near(9 * P), None),
        None,
        "charging_possible",
    )
    assert c.flags == ("wallbox_candidate",) and c.wallbox is None
    assert [t.value for t in v.trips.values()] == [near(3 * P, 0.05), near(4 * P, 0.05)]
    assert v.total().charging.value is None
    assert v.total().charges_without_energy == 1
    assert r.hub.unassigned == type(r.hub.unassigned)(9.0, 9.0, 9.0)


@pytest.mark.parametrize(
    ("gain", "stops", "own", "lo", "hi", "reason", "charges"),
    [
        (30, None, None, 22.33, 23.87, "charge_bridged", 1),
        (1, 1, None, 0, 1.54, "charge_bridged", 1),
        (30, 2, None, 21.56, 24.64, "charge_bridged", 1),
        (None, 1, None, None, None, "charging_possible", 1),
        (30, 1, 30, None, None, None, 0),
        (30, 1, 29, None, None, None, 0),
        (30, None, 28, None, None, "charging_possible", 0),
        (30, 2, 28, None, None, None, 0),
    ],
)
def test_public_charge(gain, stops, own, lo, hi, reason, charges) -> None:
    """T-ENE-07: ENE-25.5: a charge that two sources report counts once."""
    log = Log()
    if own is None:
        log.trip(0, 300, 200, 80, 70, kind="app", source="myskoda", chain="myskoda")
    else:
        log.trip(0, 100, 100, 80, 60)
        log.charge(110, 140, 60, 60, 60 + own, gain=own, type_="dc", peak=120.0)
        log.trip(150, 300, 100, 60 + own, 70)
    log.charge(300, 300, None, None, None, kind="imported_public", gain=gain,
               stops=stops, start_lo=0.0, peak=None)  # fmt: skip
    v = log.vehicle()
    public = v.charges[max(v.charges)]
    assert rng(public) == ((None, None) if lo is None else (near(lo), near(hi)))
    assert {t.reason for t in v.trips.values()} == {reason}
    # Without the own charge: 40 points and the gain, or no upper bound.
    if reason == "charge_bridged":
        assert rng(v.trips[1]) == (near(10 * P + lo - 0.77), near(10 * P + hi + 2.31))
    left = v.total().charges_without_energy
    for start, end, inside in ((300, 301, 1), (299, 300, 0), (300.1, 400, 0)):
        day = v.period(us(start), us(end), True)
        assert day.charges_without_energy == inside * charges
    assert left == charges and (own is None or v.total().charging.value is not None)


@pytest.mark.parametrize(
    ("after", "stops", "reason"),
    [
        (55, None, "charge_bridged"),
        (71, None, "charge_bridged"),
        (72, None, "charging_possible"),
        (72, 2, "charge_bridged"),
        (73, 2, "charging_possible"),
    ],
)
def test_public_charge_explains_the_rise(after, stops, reason) -> None:
    """T-ENE-07: ENE-25.3, 25.5: a trip that ends with a higher SoC than it
    began, up to the reported 30 points and one per stop."""
    log = Log()
    log.trip(0, 300, 200, 40, after, kind="app", source="myskoda", chain="myskoda",
             trip={"gaps": [[us(0), us(300), None, None, 40, after]]})  # fmt: skip
    assert log.vehicle().trips[1].reason == "charging_possible"
    log.charge(300, 300, None, None, None, kind="imported_public", gain=30,
               stops=stops, start_lo=0.0, peak=None)  # fmt: skip
    trip = log.vehicle().trips[1]
    assert trip.reason == reason and trip.value is None
    assert (trip.hi is None) == (reason == "charging_possible")


def test_two_public_stops_one_recorded() -> None:
    """T-ENE-07: ENE-25.5: a recorded stop does not hide the other one."""
    log = Log()
    log.trip(0, 100, 100, 80, 60)
    log.charge(110, 140, 60, 60, 75, gain=15, type_="dc", peak=120.0)
    log.trip(150, 300, 100, 75, 70)
    log.charge(300, 300, None, None, None, kind="imported_public", gain=35, stops=2,
               start_lo=0.0, peak=None)  # fmt: skip
    v = log.vehicle()
    assert {t.reason for t in v.trips.values()} == {"charging_possible"}
    assert v.charges[1].value == near(15 * P)
    # A trip whose earliest end is not known changes nothing.
    log.rows.segments[0] = log.rows.segments[0]._replace(end_lo=None)
    again = log.vehicle()
    assert {t.reason for t in again.trips.values()} == {"charging_possible"}
    assert again.charges[1] == v.charges[1]


def test_what_an_imported_charge_overlaps() -> None:
    """T-ENE-07: ENE-25.5: from its start to 1 min before its end."""

    def day(start: float, end: float, gain: int | None = 30, public: int = 30):
        log = Log()
        log.trip(0, 100, 100, 80, 70)
        log.trip(200, 300, 100, 70, 60)
        log.charge(start, end, None, None, None, gain=gain)
        log.charge(150, 150, None, None, None, kind="imported_public", gain=public,
                   start_lo=100.0, peak=None)  # fmt: skip
        nodes = [n for n in log.vehicle().solved.charges]
        assert len(nodes) == 1
        return log.vehicle().total().charges_without_energy

    # The charge itself, and the imported one if it is another.
    assert (day(110, 140), day(100, 100.1), day(99, 100)) == (1, 1, 2)
    assert (day(148.9, 160), day(149, 160)) == (1, 2)
    # An own charge without a gain does not replace a public one.
    log = Log()
    log.trip(0, 100, 100, 80, 60)
    log.charge(110, 140, 60, None, None)
    log.trip(150, 300, 100, 61, 50)
    log.charge(300, 300, None, None, None, kind="imported_public", gain=2,
               start_lo=0.0, peak=None)  # fmt: skip
    assert {t.reason for t in log.vehicle().trips.values()} == {"charging_possible"}

    # A trip that only touches it does not count: then it lies in the other.
    for before, after, reason in (
        (100, 200, "charge_bridged"),
        (100.1, 200, "charging_possible"),
        (100, 199.9, "charging_possible"),
    ):
        log = Log()
        log.trip(0, before, 100, 80, 70)
        log.trip(110, 190, 100, 70, 60)
        log.trip(after, 300, 100, 60, 50)
        log.charge(200, 200, None, None, None, kind="imported_public", gain=30,
                   start_lo=100.0, peak=None)  # fmt: skip
        assert log.vehicle().trips[2].reason == reason


@pytest.mark.parametrize(
    ("start", "end", "candidate"),
    [
        (250, 260, True),
        (250.1, 260, False),
        (10, 30, True),
        (10, 29.9, False),
        (10, None, True),
        (251, None, False),
    ],
)
def test_wallbox_candidate(start, end, candidate: bool) -> None:
    """T-ENE-07: ENE-28.5: a session that touches the time of a hidden charge."""
    log = _pair(q=57)
    log.charge(250, 250, None, None, None, kind="hidden", gain=10, start_lo=30.0)
    log.session(start, end, {}, link="none")
    flags = log.vehicle().charges[1].flags
    assert flags == (("wallbox_candidate",) if candidate else ())


def test_assumed_share() -> None:
    """T-ENE-07: ENE-25.3: of the distance of trips with a value."""
    log = _pair()
    log.rows.segments[0].energy["park"] = {"gaps": [gap(40, 80, False, False, 47, 47)]}
    log.trip(330, 340, 10, 43, 42, cls="unallocated")
    log.trip(400, 420, 10, 42, None)
    assert log.vehicle().assumed_share == 1


def test_odometer_chain() -> None:
    """T-ENE-07: ENE-25.6: a new chain ends the run, an app range does not."""
    for chain, source, method in (
        ("s:1", "own", "allocated"),
        ("s:9", "own", "window"),
        ("myskoda", "myskoda", "allocated"),
    ):
        log = _pair()
        log.rows.segments[1] = log.rows.segments[1]._replace(chain=chain, source=source)
        assert {t.method for t in log.vehicle().trips.values()} == {method}


def test_outage_while_charging() -> None:
    """T-ENE-07: ENE-23.6, 25.3: an open end gives no point value."""
    log = _pair(q=60)
    log.charge(60, 340, 47, 47, 60, gain=13, end_lo=100.0)
    log.rows.segments[1] = log.rows.segments[1]._replace(
        start_lo=us(400), start_hi=us(400), end_lo=us(420), end_hi=us(420),
        first_increase_at=us(400), last_increase_at=us(420),
    )  # fmt: skip
    log.rows.charges[0].energy.update(
        end=[us(100), us(340)], last=[us(100), 55],
        park={"gaps": [gap(100, 340, True, False, 55, 60)]},
    )  # fmt: skip
    v = log.vehicle()
    c = v.charges[1]
    assert (c.value, c.reason) == (None, "end_open")
    # The departure at 60 bounds it: 14 points and the parking since minute 100.
    assert rng(c, 3) == (near(12 * P, 0.001), near(14 * P + 0.1, 0.001))
    assert all(t.value is not None for t in v.trips.values())
    assert v.total().charging.value is None


# ------------------------------------------------------------ T-ENE-08


@pytest.mark.parametrize(
    ("energy", "end", "expected", "conflict"),
    [
        # 11 kW for 6 min after the first report of the highest value: 1.1 kWh.
        ({"reset": True, "high": 10.0}, 106, (10, 11.1), False),
        ({"reset": True, "high": 10.0, "first": 4.0}, 106, (10, 11.1), False),
        ({"first": 4.0, "missing": 0.5, "high": 10.0}, 106, (5.5, 7.1), False),
        ({"first": 9.8, "missing": 0.5, "high": 10.0}, 106, (0, 1.3), False),
        ({"first": 4.0, "missing": None, "high": 10.0}, 106, (0, 7.1), False),
        ({"missing": 0.5, "high": 10.0}, 106, None, False),
        ({"reset": True, "high": 10.0, "peak": None}, 106, (10, None), False),
        ({"reset": True, "high": 10.0}, None, (10, None), False),
        # The total counter: inside, at the tolerance and beyond it.
        ({"reset": True, "high": 10.0, "counter": [100, 111.2]}, 106,
         (10, 11.1), False),
        ({"reset": True, "high": 10.0, "counter": [100, 111.21]}, 106,
         (10, 11.21), True),
        ({"reset": True, "high": 10.0, "counter": [100, 109.9]}, 106,
         (10, 11.1), False),
        ({"reset": True, "high": 10.0, "counter": [100, 109.89]}, 106,
         (9.89, 11.1), True),
        ({"reset": True, "high": 10.0, "counter": [100, None]}, 106,
         (10, 11.1), False),
        ({"reset": True, "high": 10.0, "counter": [100, 1]}, 106, (10, 11.1), False),
        ({"counter": [100, 107]}, 106, (7, 7), False),
        ({"counter": [100, 100]}, 106, (0, 0), False),
        ({}, 106, None, False),
    ],
)  # fmt: skip
def test_wallbox_energy(energy: dict, end, expected, conflict: bool) -> None:
    """T-ENE-08: ENE-28.2 to 28.4 as numbers."""
    e = {"peak": 11.0} | energy
    for key, at in (("first", -5), ("high", 100)):
        if key in e:
            e[key] = [us(at), e[key]]
    log = Log()
    log.session(0, end, e)
    got = session_energy(log.rows.sessions[0], BalanceParams())
    assert got.conflict is conflict
    if expected is None:
        assert got.energy is None
    else:
        assert got.energy == tuple(None if x is None else near(x) for x in expected)


def test_energy_without_a_vehicle() -> None:
    """T-ENE-08: ENE-28.5, 28.6 and 28.8."""

    def day(link: str = "linked", counters: Any = ()):
        log = _pair(q=60)
        counters = counters or ([100, 110], [110.4, 120.3], [120.4, 130.3])
        for k, counter in enumerate(counters):
            log.session(
                60 + 100 * k, 90 + 100 * k,
                {"reset": True, "high": [us(90 + 100 * k), 9.9], "peak": 11.0,
                 "counter": counter}, link if k == 0 else "ambiguous",
            )  # fmt: skip
        log.charge(60, 90, 47, 47, 60, gain=13,
                   session=1 if link == "linked" else None)  # fmt: skip
        r = log.result()
        return r.hub, r.vehicles["v"]

    hub, v = day()
    assert hub.unassigned.value == near(2 * 9.9) and hub.outside == near(0.5)
    assert v.charges[1].wallbox == (near(9.9), near(9.9))
    assert v.total().wallbox == (near(9.9), near(9.9))
    hub, v = day("none")
    assert hub.unassigned.value == near(3 * 9.9)
    assert v.charges[1].wallbox is None and v.total().wallbox is None
    assert v.charges[1].value == near(13 * P)  # W never stands in for L
    hub, _ = day(counters=([100, 110], [109, 120], [None, 130], [131, None]))
    assert hub.outside == near(1.0)  # a decrease counts as 0
    # A session without energy: at least the others, never 0 for unknown.
    log = _pair()
    for energy in ({"reset": True, "high": [us(90), 9.9], "peak": 11.0}, {}):
        log.session(60, 90, energy, "none")
        hub = log.result().hub
    assert hub.unassigned == Quantity(near(9.9), near(9.9), None)
    log.rows.sessions.pop(0)
    assert log.result().hub.unassigned == Quantity(None, None, None)
    # The same for the sum of the assigned ones, in any order.
    for known, total in (
        ((True, False), (near(9.9), None)), ((False, True), (near(9.9), None)),
        ((False, False), None), ((True, True), (near(19.8), near(20.2))),
    ):  # fmt: skip
        log = _pair()
        for start, has in zip((100, 300), known, strict=True):
            energy = {"reset": True, "high": [us(start + 60), 9.9], "peak": 11.0,
                      "counter": [0, 10.1]}  # fmt: skip
            s = log.session(start, start + 60, energy if has else {})
            log.charge(start, start + 60, 50, 50, 60, gain=10, session=s)
        assert log.vehicle().total().wallbox == total
    hub, _ = day(counters=([100, None], [109, 120]))
    assert hub.outside is None
    log = _pair()
    result = compute(log.rows, {"v": C}, TZ)
    assert (rng(result.hub.unassigned), result.hub.outside) == ((0, 0), None)
    assert result.revision == 0
    assert compute(log.rows, {"v": C}, TZ, wallbox=False).hub is None
    assert compute(log.rows, {}, TZ).vehicles == {}


def test_efficiency_and_meter_conflict() -> None:
    """T-ENE-08: ENE-28.4 and 28.7: from the SoC range, from 10 points on."""
    for gain in (9, 10, 11):
        log = Log()
        s = log.session(0, 60, {"reset": True, "high": [us(60), 0.92 * gain],
                                "peak": 11.0,
                                "counter": [0, 0.92 * gain + 0.2]})  # fmt: skip
        log.charge(0, 60, 50, 50, 50 + gain, gain=gain, session=s)
        c = log.vehicle().charges[1]
        assert "meter_conflict" in c.flags
        w = (near(0.92 * gain), near(0.92 * gain + 0.2))
        assert c.wallbox == w
        expected = ((gain - 1) * P / (0.92 * gain + 0.2), (gain + 1) * P / 0.92 / gain)
        assert c.efficiency == (
            None if gain < 10 else tuple(near(x, 1e-6) for x in expected)
        )


def test_efficiency_is_at_most_1() -> None:
    """T-ENE-08: ENE-28.7: 14 points are 13 to 15 between the bands."""
    for high, expected in (
        (15 * P + 0.01, (13 * P / (15 * P + 0.01), 15 * P / (15 * P + 0.01))),
        (15 * P - 0.01, (13 * P / (15 * P - 0.01), 1)),
        (13 * P, (1, 1)),
        (13 * P - 0.01, None),  # more in the battery than was drawn
    ):
        found = _ene_10(high=high).vehicle().charges[1].efficiency
        assert found == (expected and tuple(near(x, 1e-9) for x in expected)), high


# ------------------------------------------------------------ T-ENE-22


def test_standby_energy() -> None:
    """T-ENE-22: ENE-34.1 to 34.3, 27.2: with the trips it is what the display lost."""
    log = Log()
    log.trip(0, 20, 10, 50, 48)
    log.trip(3 * DAY - 40, 3 * DAY - 20, 10, 42, 40)
    log.charge(3 * DAY + 60, 3 * DAY + 90, 40, 40, 60, gain=20)
    log.rows.segments[0].energy["park"] = {
        "climate": [[us(DAY + 100), us(DAY + 130)]],
        "blind": [[us(2 * DAY + 100), us(2 * DAY + 200)]],
    }
    v = log.vehicle()
    total = v.total()
    first, second = v.solved.parks
    assert total.standby.value + total.driving.value == near(10 * P, 1e-9)
    assert total.standby.value == near((first.value + second.value) * P, 1e-9)
    assert total.standby.lo <= total.standby.value <= total.standby.hi
    assert (total.standby_coverage, total.standby_flags) == (1, ())
    # A parking over several days counts in each by the energy possible there.
    days = [v.period(us(i * DAY), us((i + 1) * DAY), True) for i in range(4)]
    assert sum(d.standby.value for d in days) == near(total.standby.value, 1e-9)
    possible = 0.02 * (3 * 24 - 1) + 3.5 + 3
    assert days[1].standby.value == near(first.value * P * 3.98 / possible, 1e-9)
    assert days[2].standby.value > 5 * days[0].standby.value > 0
    # At most 20 W, 7 kW with climate control and 3 kWh unseen, on its own day.
    use = 0.02 * 24
    assert [d.standby.hi for d in days[:2]] == [
        near(0.02 * (24 - 1 / 3)),
        near(use + 3.5),
    ]
    assert days[2].standby.hi == near(use + 3 + 0.02 / 3 - 0.02 * 40 / 60)
    assert [d.standby.lo for d in days[:3]] == [0, 0, 0]
    assert days[3].standby.hi == near(0.02, 1e-9)  # one hour
    # A part that only touches the unobserved time has none of it.
    for lo, hi in ((2 * DAY, 2 * DAY + 100), (2 * DAY + 200, 2 * DAY + 300)):
        part = v.period(us(lo), us(hi), True)
        assert part.standby.hi == near(0.02 * 100 / 60, 1e-9)
    # Nothing ended or began there, or it still lasts.
    empty = v.period(us(5 * DAY), us(6 * DAY), True)
    assert (empty.standby, empty.standby_coverage) == (Quantity(), None)


def test_standby_until_the_first_increase() -> None:
    """T-ENE-22: ENE-24.2, 34.2: climate control on after the departure report."""

    def days(off: float, first: float = DAY + 20) -> list:
        log = Log()
        log.trip(DAY - 200, DAY - 180, 10, 60, 58)
        log.trip(DAY - 10, DAY + 40, 10, 55, 53, kind="none")
        log.rows.segments[1] = log.rows.segments[1]._replace(
            first_increase_at=us(first)
        )
        on = [[us(DAY - 20), us(off)]]
        log.rows.segments[0].energy["park"] = {"climate": on}
        v = log.vehicle()
        assert v.conflicts == 0
        return [v.period(us(i * DAY), us((i + 1) * DAY), True).standby for i in (0, 1)]

    # Half of the 40 min of climate control lie after midnight.
    before, after = days(DAY + 20)
    assert after.hi == near(0.02 / 3 + 7 / 3, 1e-6)
    assert after.value == near(
        before.value * after.hi / (after.hi + 0.02 * 160 / 60), 0.01
    )
    assert after.lo <= after.value <= after.hi
    # Off with the report or up to 1 s before: it can still explain the change.
    for off, longer in ((DAY - 10, True), (DAY - 10 - 1 / 60, False)):
        before, after = days(off)
        assert (after != Quantity()) is longer and before.value > 0, off


def test_time_of_a_parking() -> None:
    """T-ENE-22: ENE-23.10, 34.5: a hidden charge, and an unknown begin."""
    log = Log()
    log.trip(0, 20, 10, 60, 58)
    log.trip(100, 120, 10, 58, 56)
    log.charge(800, 800, None, None, None, kind="hidden", gain=10, start_lo=200)
    log.rows.charges[0] = log.rows.charges[0]._replace(end_lo=us(200))
    log.trip(1000, 1020, 10, 66, 64)
    log.trip(1200, 1220, 10, 64, 62)
    # 80 and 180 min with a value, 680 and 200 without; none counts twice.
    assert log.vehicle().total().standby_coverage == near(260 / 1140, 1e-6)
    log = Log()
    log.trip(DAY - 60, DAY - 40, 5, 60, 58)
    log.rows.segments[0] = log.rows.segments[0]._replace(end_lo=None)
    log.trip(DAY + 600, DAY + 620, 10, 40, 38)
    day = log.vehicle().period(us(DAY), us(2 * DAY), True).standby
    assert day.lo <= day.value <= day.hi and day.value > 10 * P


def test_standby_between_two_charges() -> None:
    """T-ENE-22: ENE-34.2, 34.3: bounds of a whole parking and of its parts."""

    def days(change: float, *periods: tuple, **park: Any) -> list:
        log = Log()
        log.charge(0, 60, 50, 50, 80, gain=30)
        log.charge(DAY + 60, DAY + 120, 80 + change, 80 + change, 95, gain=15)
        log.rows.charges[0].energy["park"] = park
        v = log.vehicle()
        return [v.period(us(a), us(b), True).standby for a, b in periods]

    whole, first, second = (60, DAY + 60), (0, DAY), (DAY, 2 * DAY)
    on = [[us(DAY - 60), us(DAY)]]  # climate control in the first day
    a, b, c = days(-5, whole, first, second, climate=on)
    assert rng(a) == (near(4 * P), near(6 * P))
    assert rng(b) == (0, near(6 * P)) and rng(c) == (0, 0.02)
    assert a.value == near(b.value + c.value, 1e-9) and c.value < b.value / 100
    # The display rose: nothing was gained.
    assert [rng(x) for x in days(2, whole, first, second)] == [(0, 0)] * 3
    # A stop without duration counts once, and what only touches it not at all.
    log = Log()
    log.trip(DAY - 60, DAY, 10, 80, None)
    log.trip(DAY, DAY + 60, 10, 80, 75)
    log.trip(DAY + 70, DAY + 90, 10, 75, 70)
    v = log.vehicle()
    assert v.period(us(DAY), us(DAY + 60), True).standby.value == 0
    for lo, hi in ((0, DAY), (DAY + 1, DAY + 60), (DAY + 70, 2 * DAY)):
        assert v.period(us(lo), us(hi), True).standby == Quantity(), lo


def test_standby_without_a_value() -> None:
    """T-ENE-22: ENE-34.4, 34.5: unknown instead of 0, and what is left out."""

    def day(*drops: float, gaps: Any = (), between: int = 600, end: float = EVER):
        log, soc = Log(), 90.0
        for i, drop in enumerate(drops):
            log.trip(i * between, i * between + 20, 10, soc, soc - drop)
            soc -= drop
        log.charge(len(drops) * between, len(drops) * between + 60, soc, soc,
                   soc + 5, gain=5)  # fmt: skip
        log.rows.segments[0].energy["park"] = {"gaps": list(gaps)}
        return log.vehicle().period(0, end, True)

    # 30.8: a display that hardly moved says nothing.
    for drops, shown in (((1, 0), False), ((1, 1), True), ((1, 2), True)):
        total = day(*drops)
        assert (total.standby.value is not None) is shown, drops
        assert total.standby.hi > 0 and total.standby_coverage == 1
    # A possible charge in the first of two parkings of 580 min.
    total = day(5, 5, gaps=[gap(30, 590, True, False, 85, 80)])
    assert total.standby_coverage == near(0.5) and total.standby.value > 0
    assert total.standby_flags == ()
    total = day(5, gaps=[gap(30, 590, True, False, 85, 80)])
    assert (total.standby, total.standby_coverage) == (Quantity(), 0)
    total = day(5, 5, gaps=[gap(30, 590, False, False, 85, 85)])
    assert total.standby_flags == ("assumed_uncharged",)
    # The start of the charge right after the arrival is not settled.
    assert day(5, 5).standby_flags == ()
    assert day(5, 5, between=25).standby_flags == ("start_unsettled",)
    early = day(5, 5, between=25, end=us(26))  # the parking before that trip
    assert early.standby.value is not None and early.standby_flags == ()
    # A conflict in the first of two: 20 points while parked.
    log = Log()
    log.trip(0, 20, 10, 90, 88)
    log.trip(600, 620, 10, 68, 66)
    log.trip(1200, 1220, 10, 66, 64)
    total = log.vehicle().total()
    assert total.standby.hi < 1 and total.standby_coverage == near(0.5)
    # The newest values can still change.
    log = _pair()
    assert log.vehicle().total().standby_flags == ("provisional",)


# ------------------------------------------------------------ T-ENE-12, 16


@pytest.mark.parametrize(
    ("km", "points", "flagged"),
    [
        (4.9, 6, None),
        (5.0, 2, False),  # 30.8
        (5.1, 2, False),
        (77.0, 8, False),  # exactly 8
        (77.1, 8, True),
        (19.25, 10, False),  # exactly 40
        (19.2, 10, True),
    ],
)
def test_consumption_of_a_trip(km: float, points: int, flagged) -> None:
    """T-ENE-12: ENE-27.5 and 27.6: the flag changes no value."""
    log = Log()
    log.trip(0, 60, km, 50, 50 - points)
    t = log.vehicle().trips[1]
    assert t.value == near(points * P, 1e-6)
    if flagged is None:
        assert t.consumption is None and "implausible" not in t.flags
    else:
        assert t.consumption == near(100 * points * P / km, 1e-6)
        assert ("implausible" in t.flags) is flagged


def test_late_display() -> None:
    """T-ENE-16: ENE-23.3, 23.11, 24.3: the energy belongs to the trip."""
    # Four points: only climate control in the parking can explain the last one.
    for fall in range(5):
        for climate in (False, True):
            log = Log()
            log.trip(0, 30, 20, 50, 46)
            v = log.vehicle()
            assert v.trips[1].flags == ("provisional",)
            assert v.total().flags == ("provisional",)
            log.trip(150, 170, 20, 46 - fall, 42 - fall)
            if climate:
                log.rows.segments[0].energy["park"] = {"climate": [[us(100), us(130)]]}
            v = log.vehicle()
            conflict = fall == 4 and not climate
            assert v.conflicts == conflict
            if conflict:
                assert {t.reason for t in v.trips.values()} == {"conflict"}
                assert rng(v.trips[1]) == (None, None)
                continue
            assert "provisional" in v.trips[2].flags
            assert sum(t.value for t in v.trips.values()) == near(
                (8 + min(fall, 3)) * P, 0.03
            )
    log.charge(200, 300, 42 - fall, 42 - fall, 80, gain=30)
    assert log.vehicle().trips[2].flags == ()
    # The newest trip has no parked SoC yet.
    log = _pair()
    del log.rows.segments[1].energy["parked"]
    first, second = log.vehicle().trips.values()
    assert first.value is not None and first.flags == ()
    assert (second.value, second.reason, second.flags) == (
        None, "no_anchor", ("provisional",)
    )  # fmt: skip


# ------------------------------------------------------------ T-ENE-17, 20, 21


@pytest.mark.parametrize("floor", [False, True])
def test_true_energy_inside_the_range(floor: bool) -> None:
    """T-ENE-01, T-ENE-17: ENE-26.3 for a simulated vehicle."""
    sim = Sim(11, floor)
    charged = []
    for _ in range(300):
        km = sim.rnd.choice((2.0, 6.0, 15.0, 40.0))
        sim.drive(km, km * sim.rnd.uniform(0.12, 0.28) + 0.3, sim.rnd.random() < 0.8)
        if sim.x < 40 or (sim.x < 85 and sim.rnd.random() < 0.2):
            before = sim.x
            late = sim.rnd.choice((None, 0.0, 1.0, 2.0))
            if late is not None:
                sim.log.rows.segments[-1].energy["parked"] = None
            to = min(sim.x + sim.rnd.uniform(5, 50), 99)
            charged.append((sim.charge(to, late), to - before))
    v = sim.log.vehicle()
    assert v.conflicts == 0
    for i, true in enumerate(sim.true, 1):
        assert v.trips[i].lo - 1e-6 <= true <= v.trips[i].hi + 1e-6
    for i, gained in charged:
        assert v.charges[i].lo - 1e-6 <= gained * P <= v.charges[i].hi + 1e-6
    total = v.total()
    assert total.driving.lo <= sum(sim.true) <= total.driving.hi


def _estimates(seed: int = 2):
    sim = Sim(seed)
    for _ in range(250):
        km = sim.rnd.choice((3.0, 4.0, 25.0, 40.0))
        sim.drive(km, 0.2 * km + 0.3)
        if sim.x < 80:
            sim.charge(sim.x + sim.rnd.uniform(3, 12))
    return sim


def test_estimates() -> None:
    """T-ENE-20: ENE-32.1, 32.3, 32.4: beside the values, never in them."""
    sim = _estimates()
    v = sim.log.vehicle()
    errors, shown = [], []
    for i, true in enumerate(sim.true, 1):
        t, row = v.trips[i], sim.log.rows.segments[i - 1]
        assert (t.estimate is None) == (t.value is not None)
        if t.estimate is None:
            continue
        assert (t.method, t.reason) == ("estimate", "below_resolution")
        assert t.lo <= t.estimate <= t.hi and "implausible" not in t.flags
        assert t.consumption is None
        errors.append(abs(t.estimate - true))
        drop = row.energy["departure"]["soc"][1] - row.energy["parked"][1]
        shown.append(abs(drop * P - true))
    assert len(errors) > 20
    assert sum(errors) < 0.6 * sum(shown)
    total = v.total()
    assert total.estimated is None  # every trip is qualified
    # Without estimates everything else is the same.
    from custom_components.skoda_analytics import balance

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(balance, "rate", lambda *_a: None)
        bare = sim.log.vehicle()
    assert bare.total() == total
    assert [t.value for t in bare.trips.values()] == [t.value for t in v.trips.values()]


def test_estimate_without_a_value_of_its_own() -> None:
    """T-ENE-20: ENE-32.1, 32.4 across a charge, a conflict and in a period."""
    log = Log()
    log.trip(0, 60, 60, 90, 74)
    log.trip(100, 160, 60, 74, 58)
    log.trip(200, 215, 10, 58, None)
    log.charge(230, 300, None, None, 80, gain=None)
    log.trip(400, 460, 60, 80, 64)
    v = log.vehicle()
    t = v.trips[3]
    assert (t.reason, t.value) == ("charge_bridged", None)
    assert t.estimate == near(32 * P / 122.5 * 11.25) and t.method == "estimate"
    total = v.total()
    assert total.estimated == t.estimate
    assert total.driving.value == near(48 * P, 0.02)
    # 30.8: a period whose display does not fall shows the estimate instead.
    day = v.period(us(200), us(300), True)
    assert (day.driving.value, day.estimated) == (None, t.estimate)
    assert day.reason == "charge_bridged"


def test_start_distance_in_the_balance() -> None:
    """T-ENE-21: ENE-33.1, 33.5, 35.7: weights only, sums stay."""
    log = Log()
    log.trip(0, 5, 3, 60, 59, temp=20.0)
    log.trip(60, 100, 30, 59, 51, temp=20.0)
    v = log.vehicle()
    # a = 0.15 kWh, b = 0.2 kWh/km: 0.75 km of start distance.
    assert v.trips[1].value == near(9 * P * 3.75 / 34.5, 0.01)
    total = v.total().driving.value
    assert total == near(_fixed_start(log, 0).total().driving.value, 0.001)
    # -10 °C: 0.65 kWh or 3.25 km; without a temperature 10 °C: 1.25 km.
    for temp, km in ((-10.0, 3.25), (None, 1.25)):
        for row in log.rows.segments:
            row.energy["temp"] = point(0, temp)
        v = log.vehicle()
        assert v.trips[1].value == near(9 * P * (3 + km) / (33 + 2 * km), 0.01)
        assert v.total().driving.value == near(total, 0.001)
    # A journey of the export with stops counts as two starts, an own one not.
    for source, starts in (("myskoda", 1.5), ("own", 0.75)):
        for row in log.rows.segments:
            row.energy["temp"] = point(0, 20.0)
        log.rows.segments[0] = log.rows.segments[0]._replace(
            flags=CONTAINS_STOPS, source=source
        )
        v = log.vehicle()
        assert v.trips[1].value == near(9 * P * (3 + starts) / (33.75 + starts), 0.01)


# ------------------------------------------------------------ T-ENE-23 to 27


def _week() -> Log:
    """Three trips, a charge and one more; the display settles late.

    Between the departures lie 3, 4 and 5 points, the last up to the charge.
    """
    log = Log()
    log.trip(0, 20, 10, 80, 78, temp=5.0)
    log.trip(100, 120, 14, 77, 74)
    log.trip(200, 220, 18, 73, 69)
    log.charge(300, 400, 68, 68, 90, gain=22)
    log.trip(500, 520, 10, 90, 88)
    return log


def _sections(log: Log) -> list[list[tuple]]:
    """(points, distances) of each interval; the times are minutes."""
    return [
        [(round(i.drop_kwh / P, 1), *(d.distance_km for d in i.drives))
         for i in s.intervals]
        for s in log.vehicle().solved.model._sections
    ]  # fmt: skip


def _change(index: int, **energy: Any) -> Any:
    """A trip of `_week` with other evidence."""

    def change(log: Log) -> None:
        log.rows.segments[index].energy.update(energy)

    return change


def _replace(table: str, index: int, **fields: Any) -> Any:
    def change(log: Log) -> None:
        rows = getattr(log.rows, table)
        rows[index] = rows[index]._replace(**fields)

    return change


def _charge(**energy: Any) -> Any:
    return lambda log: log.rows.charges[0].energy.update(energy)


def _soc(*departures: float) -> Any:
    """Other SoC at the departures and, 2 points below, while parked."""

    def change(log: Log) -> None:
        for row, soc in zip(log.rows.segments, departures, strict=False):
            row.energy["departure"]["soc"][1] = soc
            row.energy["parked"][1] = soc - 2

    return change


A, B, D = (3.0, 10.0), (4.0, 14.0), (5.0, 18.0)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda _log: None, [[A, B, D]]),
        # A trip without a reading of its own shares the interval.
        (_change(1, departure={}), [[(7.0, 10.0, 14.0), D]]),
        (_change(1, departure={}, parked=None), [[(7.0, 10.0, 14.0), D]]),
        # Before a charge without a start the parked SoC, after it its end.
        (_charge(q0=None), [[A, B, (4.0, 18.0)]]),
        (lambda log: [_change(2, parked=None)(log), _charge(q0=None)(log)], [[A, B]]),
        # Left out: the section before it ends, one after it begins.
        (_change(0, park={"gaps": [gap(30, 90, True, True, 78, 77)]}), [[B, D]]),
        (_change(1, trip={"gaps": [gap(105, 115, True, True, 77, 74)]}), [[A], [D]]),
        # The parked SoC after it is no reading.
        (
            lambda log: [
                _change(1, trip={"gaps": [gap(105, 115, True, True, 77, 74)]})(log),
                _change(2, departure={})(log),
            ],
            [[A]],
        ),
        (_change(1, park={"gaps": [gap(130, 190)]}), [[A, B, D]]),  # 25.2
        (_replace("segments", 1, cls="unallocated"), [[A], [D]]),
        (_replace("segments", 1, cls="combined_segment"), [[A], [D]]),
        (_change(1, park={"climate": [[us(130), us(140)]]}), [[A], [D]]),
        (  # also in the second parking of an interval
            lambda log: [
                _change(1, departure={})(log),
                _change(1, park={"climate": [[us(130), us(140)]]})(log),
            ],
            [[D]],
        ),
        (_change(1, park={"blind": [[us(130), us(190)]]}), [[A, B, D]]),
        (_soc(97, 94, 90), [[A, B]]),  # the third then uses 22 points
        (_soc(98, 95, 91), [[B]]),
        (_change(0, parked=[us(30), 60]), [[D]]),  # a conflict with both beside it
        (_replace("segments", 2, chain="s:2"), [[A, (3.0, 14.0)], [D]]),
    ],
)
def test_sections(change: Any, expected: list) -> None:
    """T-ENE-23: ENE-35.2: which intervals the model learns from."""
    log = _week()
    change(log)
    assert _sections(log) == expected


def test_sections_in_detail() -> None:
    """T-ENE-23: ENE-35.2: times, standby, unsettled and open readings."""
    log = _week()
    (section,) = log.vehicle().solved.model._sections
    # From the first departure to the charging start; the newest trip waits.
    assert (section.start, section.end) == (us(0), us(300))
    hours = [(100 - 20) / 60, (200 - 120) / 60, (300 - 220) / 60]
    for i, points, h in zip(section.intervals, (3, 4, 5), hours, strict=True):
        assert i.drop_kwh == pytest.approx(points * P - 0.002 * h)
    assert [d.temperature for i in section.intervals for d in i.drives] == [
        5.0, None, None
    ]  # fmt: skip
    # The times are those of the start and of the charging end, whenever read.
    log = _week()
    for row in log.rows.segments:
        row.energy["departure"]["soc"][0] -= 3 * MINUTE
    log.rows.segments[3].energy["departure"] = {}
    log.trip(600, 620, 10, 87, 85)
    log.charge(800, 900, 84, 84, 90, gain=6)
    before, after = log.vehicle().solved.model._sections
    assert (before.start, before.end) == (us(0), us(300))
    assert (after.start, after.end) == (us(400), us(800))
    # A possible charge before trips without a reading: closed by the newest.
    log = Log()
    log.trip(0, 20, 10, 80, 78)
    log.trip(100, 120, 14, 77, 74)
    log.trip(200, 220, 18, 74, None)
    log.trip(300, 320, 18, 74, None)
    log.rows.segments[1].energy["park"] = {"gaps": [gap(130, 190, True, True, 74, 70)]}
    for row in log.rows.segments[2:]:
        row.energy["departure"] = {}
    (section,) = log.vehicle().solved.model._sections
    assert (section.start, section.end) == (us(0), us(300))
    # The charge begins before the display has settled.
    log = _week()
    log.rows.segments[2] = log.rows.segments[2]._replace(end_lo=us(292), end_hi=us(292))
    assert _sections(log) == [[A, B]]
    # That says nothing about its end, and an open end nothing about its start.
    for energy, before in ({}, [A, B]), ({"end": [us(400), us(431)]}, [A, B, D]):
        log = _week()
        if not energy:
            log.rows.segments[2] = log.rows.segments[2]._replace(
                end_lo=us(292), end_hi=us(292)
            )
        log.rows.charges[0].energy.update(energy)
        log.rows.segments[3].energy["departure"] = {}
        log.trip(600, 620, 10, 87, 85)
        log.trip(700, 720, 10, 84, 82)
        log.charge(800, 900, 81, 81, 90, gain=9)
        late = [(3.0, 10.0)] * (2 if energy else 3)
        assert _sections(log) == [before, late]
    # The next trip has no departure SoC: the charging end stands for it.
    log = _week()
    log.trip(600, 620, 10, 87, 85)
    log.trip(700, 720, 10, 84, 82)
    log.charge(800, 900, 81, 81, 90, gain=9)
    late = [(3.0, 10.0), (3.0, 10.0), (3.0, 10.0)]
    assert _sections(log)[1] == late
    log.rows.segments[3].energy["departure"] = {}
    assert _sections(log)[1] == late
    log.rows.charges[0].energy["end"] = [us(400), us(431)]  # open
    assert _sections(log)[1] == late[1:]
    # An imported journey with stops.
    log = _week()
    _replace("segments", 1, source="myskoda", flags=CONTAINS_STOPS)(log)
    (section,) = log.vehicle().solved.model._sections
    assert [d.starts for i in section.intervals for d in i.drives] == [1, 2, 1]


@pytest.mark.parametrize(
    ("km", "points", "used"),
    [  # the band of 8 to 40 kWh/100 km, one point of 0.77 kWh more or less
        (9.6, 0, True),
        (9.7, 0, False),
        (9.7, 6, True),
        (9.6, 6, False),
    ],
)
def test_plausible_band_of_an_interval(km: float, points: int, used: bool) -> None:
    """T-ENE-23: ENE-35.2: out only if the drop ± 1 point lies outside."""
    log = Log()
    log.trip(0, 20, km, 50, 50 - points)
    log.charge(21, 100, 50 - points, 50 - points, 80, gain=30)
    log.rows.segments[0].energy["parked"][0] = us(20.5)
    log.rows.charges[0].energy["q1"][0] = us(35)
    assert bool(_sections(log)) is used


def _simulated(seed: int, days: int, **kind: Any) -> tuple[Log, list]:
    """The rows of the simulated vehicle, its parked SoC up to a point late."""
    log, trips = Log(), synthetic.drive(seed, days, **kind)
    for t in trips:
        start, end = t.start * 60, t.end * 60
        log.trip(start, end, t.km, t.departure, t.parked, temp=t.temperature)
        if t.charged is not None:
            log.charge(end + 30, end + 90, t.settled, t.settled, t.charged,
                       gain=t.charged - t.settled, peak=60.0)  # fmt: skip
    return log, trips


def test_model_from_rows() -> None:
    """T-ENE-23, T-LOG-18: ENE-35.2, LOG-17.3, 17.4: parking belongs to the interval.

    Without it b would be about 3 % too low, because the display is late.
    """
    now = synthetic.at(366 * 24)
    ratios, curves = [], []
    for seed in range(12):
        log, trips = _simulated(seed, 365)
        v = log.vehicle()
        model = v.solved.model
        want = synthetic.sections(trips)
        assert [len(s.intervals) for s in model._sections] == [
            len(s.intervals) for s in want
        ] or v.conflicts
        got = v.learned(now)
        assert got.current.base.learned and got.history[-1] == got.current
        ratios.append(got.current.base.value / 0.18)
        assert not got.temperature_missing
        curves += [dict(u.points)[5.0] for u in got.usual if u.distance == 10]
    assert sum(ratios) / len(ratios) == pytest.approx(1, abs=0.01)
    # 10 km at 5 °C: 1.8 kWh, 0.05 for the start and 10 times 0.03 for the cold
    assert len(curves) > 6 and sum(curves) / len(curves) == near(21.5, 0.5)
    # A second vehicle has a model of its own.
    other, _ = _simulated(20, 200, b=0.25)
    rows = log.rows
    rows.segments += [
        s._replace(segment_id=s.segment_id + 10_000, vehicle_id="w")
        for s in other.rows.segments
    ]
    rows.charges += [
        c._replace(charge_id=c.charge_id + 10_000, vehicle_id="w")
        for c in other.rows.charges
    ]
    both = compute(rows, {"v": C, "w": C}, TZ).vehicles
    assert both["v"].learned(now) == got
    assert both["w"].learned(now).current.base.value == near(0.25, 0.02)
    # Without temperatures nothing is known about the cold.
    for s in rows.segments:
        s.energy["temp"] = None
    bare = compute(rows, {"v": C}, TZ).vehicles["v"].learned(now)
    assert bare.temperature_missing and bare.usual == ()


def test_a_change_moves_no_energy() -> None:
    """T-ENE-24: ENE-36.6, 35.7: reported, later removed by more rows."""
    # A vehicle with a single report; 3 and 7 have a second one (section 1).
    log, _ = _simulated(4, 600, changes=((400, 1.3),))
    v = log.vehicle()
    now = synthetic.at(601 * 24)
    learned = v.learned(now)
    assert [c.more for c in learned.changes] == [True] and learned.examined
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("custom_components.skoda_analytics.balance_solve.Consumption._examine",
                      lambda _self: None)  # fmt: skip
        bare = log.vehicle()
    assert bare.learned(now).changes == ()
    # Between trips and parkings a little moves, in the sum of a run nothing.
    assert v.total().driving.value == near(bare.total().driving.value, 0.2)
    for a, b in zip(v.solved.runs, bare.solved.runs, strict=True):
        assert sum(n.value for n in a.nodes if n) == near(
            sum(n.value for n in b.nodes if n), 0.05
        )
    # Without the trips since the change there is none.
    log.rows.segments[:] = [
        s for s in log.rows.segments if s.start_hi < synthetic.at(9600)
    ]
    log.rows.charges[:] = [
        c for c in log.rows.charges if c.start_hi < synthetic.at(9600)
    ]
    assert log.vehicle().learned(now).changes == ()


def test_usual_consumption_of_a_trip() -> None:
    """T-ENE-25: ENE-37.1, 37.2: beside the value, never in its place."""
    log, trips = _simulated(1, 120)
    last = trips[-1]
    t = last.end * 60 + 100
    if last.charged is None:
        log.charge(t, t + 60, last.settled, last.settled, 80, gain=10, peak=60.0)
    soc = 80 if last.charged is None else last.charged
    log.trip(t + 100, t + 109, 3, soc, soc, temp=5.0)  # below the resolution
    log.charge(t + 200, t + 300, soc, soc, soc + 9, gain=9)
    log.trip(t + 400, t + 500, 50, soc + 9, None, temp=5.0)  # running
    log.rows.segments[-2] = log.rows.segments[-2]._replace(
        source="myskoda", flags=CONTAINS_STOPS
    )
    v = log.vehicle()
    *_, short, running = v.trips.values()
    now = v.learned(us(t)).current
    a = now.start.value + 10 * now.cold.value
    assert short.value is None and short.method == "estimate"
    assert short.expected == pytest.approx(2 * a + 3 * now.base.value)
    assert running.value is None
    assert running.expected == pytest.approx(a + 50 * now.base.value)
    # Unknown while the model of the month is `uncertain`.
    first = v.trips[1]
    assert first.value is not None and first.expected is None
    for cls in ("unallocated", "combined_segment"):
        _replace("segments", -1, cls=cls)(log)
        assert list(log.vehicle().trips.values())[-1].expected is None
    _replace("segments", -1, cls="candidate_trip")(log)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("custom_components.skoda_analytics.balance_solve.Consumption.expected",
                      lambda *_: None)  # fmt: skip
        bare = log.vehicle()
    assert bare.total() == v.total()
    for x, y in zip(v.trips.values(), bare.trips.values(), strict=True):
        assert (x.value, x.estimate, x.lo, x.hi) == (y.value, y.estimate, y.lo, y.hi)


def _charges(n: int, gain: int = 40, eta: float = 0.9, real: float = C) -> Log:
    """Charges at the wallbox by a true capacity and efficiency."""
    log = Log()
    for i in range(n):
        start = i * DAY
        drawn = gain * real / 100 / eta
        session = log.session(
            start, start + 300,
            {"reset": True, "first": point(start, 0.0), "missing": 0.0,
             "high": point(start + 290, drawn - 0.1), "peak": 1.2,
             "counter": [None, None]},
        )  # fmt: skip
        log.charge(start, start + 300, 40, 40, 40 + gain, gain=gain, session=session)
        log.trip(start + 400, start + 460, gain * 4, 40 + gain, 40)
    return log


NOW = us(20 * DAY)


@pytest.mark.parametrize(
    ("n", "gain", "count"),
    [(4, 40, 4), (5, 40, 5), (5, 29, 0), (5, 30, 5), (5, 31, 5)],
)
def test_charging_efficiency(n: int, gain: int, count: int) -> None:
    """T-ENE-26: ENE-38.1 to 38.3: from 5 charges and 30 points on."""
    got = _charges(n, gain).vehicle().learned(NOW).charging
    assert got.charges == count
    q = got.efficiency
    if count < 5:
        assert (q.value, q.lo, q.hi, got.wallbox_full) == (None,) * 4
        assert not got.capacity_doubtful
        return
    assert q.value == near(0.9, 0.0005) and q.lo < 0.9 < q.hi
    # One point more or less on each side of the SoC, 0.2 kWh at the wallbox.
    drawn = gain * P / 0.9
    assert q.lo == near((gain - 1) * P / (drawn + 0.1), 0.002)
    assert q.hi == near((gain + 1) * P / (drawn - 0.1), 0.002)
    assert got.wallbox_full == near(C / 0.9, 0.3)


@pytest.mark.parametrize(
    ("real", "doubtful"),
    [  # the entered capacity is 77 kWh
        (C, False),
        (C / 1.08, False),
        (C / 1.15, True),
        (C / 1.5, True),
        (C * 1.5, True),
    ],
)
def test_wrong_capacity(real: float, doubtful: bool) -> None:
    """T-ENE-26: ENE-38.3 to 38.5: it shifts the efficiency, nothing else."""
    log = _charges(6, real=real)
    v = log.vehicle()
    got = v.learned(NOW).charging
    assert got.charges == 6  # although every one can have a conflict
    assert ("source_conflict" in v.charges[1].flags) is not (C / 1.1 < real <= C)
    assert got.efficiency.value == near(min(0.9 * C / real, 1), 0.005)
    assert got.efficiency.lo <= got.efficiency.value <= got.efficiency.hi <= 1
    assert got.wallbox_full == near(real / 0.9, 0.4)
    assert got.capacity_doubtful is doubtful
    # 38.4: the whole range outside, its limits included in PAR-64.
    lo, hi = got.efficiency.lo, got.efficiency.hi
    for eta, out in (
        ((0.1, lo), False),
        ((0.1, lo - 1e-3), True),
        ((hi, 9.0), False),
        ((hi + 1e-3, 9.0), True),
    ):
        again = log.vehicle(eta_ac=eta).learned(NOW).charging
        assert again.capacity_doubtful is out
        assert again.efficiency == got.efficiency  # 38.5


@pytest.mark.parametrize(
    "change",
    [
        _replace("charges", 0, session_id=None),
        _replace("sessions", 0, energy={}),
        lambda log: log.rows.sessions[0].energy.update(peak=None),  # no upper bound
        lambda log: log.rows.sessions[0].energy.update(counter=[0.0, 90.0]),
        lambda log: log.rows.charges[0].energy.update(q0=None),
        lambda log: log.rows.charges[0].energy.update(end=[us(300), us(331)]),
        _replace("charges", 0, soc_end=None),
    ],
)
def test_charges_that_do_not_count(change: Any) -> None:
    """T-ENE-26: ENE-38.1: every reason that leaves a charge out."""
    log = _charges(6)
    change(log)
    assert log.vehicle().learned(NOW).charging.charges == 5


def test_charges_by_time_and_place() -> None:
    """T-ENE-26: ENE-38.1: at most a year old; not beside or inside a trip."""
    log = _charges(6)
    v = log.vehicle()
    end = us(300)
    year = 365 * DAY * MINUTE
    assert v.learned(end + year).charging.charges == 6
    assert v.learned(end + year + 1).charging.charges == 5
    # The trip before ends 5 min before the second charge: not settled.
    log.rows.segments[0] = log.rows.segments[0]._replace(
        end_lo=us(DAY - 5), end_hi=us(DAY - 5)
    )
    log.rows.segments[0].energy["parked"] = None
    assert log.vehicle().learned(NOW).charging.charges == 5
    # Inside a trip.
    log = _charges(6)
    log.rows.segments[0] = log.rows.segments[0]._replace(
        end_lo=us(DAY + 500), end_hi=us(DAY + 500), last_increase_at=us(DAY + 500)
    )
    v = log.vehicle()
    assert "charge_bridged" in v.charges[2].flags
    assert v.learned(NOW).charging.charges == 5


# ------------------------------------------------------------ T-ENE-28, 29


def _parts(v: Any) -> tuple:
    """Everything a vehicle answers."""
    return v.trips, v.charges, v.total(), v.learned(NOW), v.conflicts


def test_without_entries() -> None:
    """T-ENE-28, 29: ENE-39.3: the values of 0.3.3, to the last bit."""
    log = _ene_10()
    bare = log.vehicle()
    assert [t.value for t in bare.trips.values()] == [3.079758450317619, 4.62, None]
    assert bare.total().standby.value == 0.00024154968237785295
    # Unknown charges and sessions change nothing.
    for entries in ({}, {"receipts": {9: 5.0}, "links": {9: 1, 1: 9}}):
        result = log.entered(**entries)
        assert _parts(result.vehicles["v"]) == _parts(bare)
        assert result.hub == log.result().hub


def test_tyres_in_the_balance(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-ENE-28: ENE-39.2, 39.6: both kinds in one run, and in an estimate."""
    fit = [0.1, 0.0, 0.2, 0.05], [0.01, 0.001, 0.001, 0.001], 1.0
    monkeypatch.setattr(Consumption, "_fit", lambda *_: fit)
    log = Log()
    log.trip(0, 20, 20, 90, None)
    log.trip(60, 80, 20, None, None)
    log.trip(140, 160, 80, None, 58)
    log.charge(200, 260, None, None, 80, gain=22)
    log.trip(300, 320, 20, 80, None)  # without a value of its own
    for change, winter in (
        (60 - 1e-5, (0, 1, 1)), (60, (0, 1, 1)), (60 + 1e-5, (0, 0, 1)),
        (1000, (0, 0, 0)),
    ):  # fmt: skip
        v = log.entered(tyres=((change, True),)).vehicles["v"]
        # 0.25 kWh per km instead of 0.2, and 0.5 km for each start
        weights = [km * (1.25 if w else 1) + 0.5
                   for km, w in zip((20, 20, 80), winter, strict=True)]  # fmt: skip
        energy = sum(v.trips[i].value for i in (1, 2, 3))
        for i, weight in enumerate(weights, 1):
            assert v.trips[i].value == near(energy * weight / sum(weights), 0.003)
        last = 25.5 if change < 300 else 20.5
        estimate = energy / sum(weights) * last
        assert v.trips[4].estimate == near(estimate, 0.003)
    # An unexplained distance is no trip: its weight stays its distance.
    log.rows.segments[1] = log.rows.segments[1]._replace(cls="unallocated")
    v = log.entered(tyres=((0, True),)).vehicles["v"]
    assert v.trips[2].value / v.trips[1].value == near(20 / 25.5)


def test_tyres_of_the_rows() -> None:
    """T-ENE-28: ENE-39.4, 39.6, 39.7: the model of a vehicle by its rows."""
    winters = ((150, 301),)
    log, _ = _simulated(1, 300, winters=winters, tyre=1.1)
    marks = tuple((d * DAY, k == 0) for d, k in ((150, 0), (301, 1)))
    v = log.entered(tyres=marks).vehicles["v"]
    now = [v.learned(us(d * DAY)).current.base for d in (149, 299, 302)]
    assert [b.value for b in now] == [near(x, 0.01) for x in (0.18, 0.198, 0.18)]
    assert v.learned(us(299 * DAY)).changes == ()
    # A trip in each season, with the model of its own tyres.
    trips = [v.trips[i].expected for i in (len(v.trips) // 3, len(v.trips))]
    rows = [log.rows.segments[i] for i in (len(v.trips) // 3 - 1, -1)]
    for expected, row, b in zip(trips, rows, (0.18, 0.198), strict=True):
        cold = max(0, 15 - row.energy["temp"][1])
        way = expected - 0.05 - 0.03 * cold
        assert way / (row.odo_end - row.odo_start) == near(b, 0.02)


@pytest.mark.parametrize(
    ("type_", "kwh", "lo", "hi"),
    [  # 0.1 kWh less and more, then 0.80 to 0.98 or 0.90 to 1.00
        ("ac", 10.0, 7.92, 9.898),
        ("dc", 10.0, 8.91, 10.1),
        (None, 10.0, 7.92, 10.1),
        ("ac", 0.05, 0.0, 0.147),
        ("ac", 0.1, 0.0, 0.196),
        ("ac", 0.2, 0.08, 0.294),
    ],
)
def test_energy_of_a_receipt(type_, kwh: float, lo: float, hi: float) -> None:
    """T-ENE-29: ENE-40.2, 40.7 as numbers, for a charge without any SoC."""
    log = Log()
    log.charge(0, 60, None, None, None, type_=type_)
    c = log.entered({1: kwh}).vehicles["v"].charges[1]
    assert (c.lo, c.hi) == (near(lo, 1e-9), near(hi, 1e-9))
    assert (c.source, c.receipt, c.value) == ("receipt", "used", None)
    assert (c.wallbox, c.efficiency, c.flags) == (None, None, ())


def test_true_energy_of_receipts() -> None:
    """T-ENE-29: ENE-40.2, 40.3, 40.5: the truth stays inside, never wider."""
    narrower = 0
    for seed in range(12):
        sim = Sim(seed)
        true, receipts, hidden = {}, {}, []
        for k in range(12):
            for _ in range(2):
                sim.drive(sim.rnd.choice((8, 20)), sim.rnd.uniform(1.5, 5.5))
            before = sim.x
            i = sim.charge(min(95, sim.x + sim.rnd.uniform(5, 13)))
            true[i] = (sim.x - before) * P
            type_, eta = (("ac", (0.8, 0.98)), ("dc", (0.9, 1.0)), (None, (0.8, 1.0)))[
                k % 3
            ]
            receipts[i] = round(true[i] / sim.rnd.uniform(*eta), 1)
            row = sim.log.rows.charges[-1]._replace(charge_type=type_)
            if k % 4 == 1:  # nobody saw its start
                row.energy["q0"] = None
            if k % 4 == 3:  # nobody saw it at all
                hidden.append(i)
                row = row._replace(kind="hidden", start_lo=row.start_lo,
                                   start_hi=row.end_hi, end_lo=row.start_lo,
                                   soc_end=None, energy={"park": {}})  # fmt: skip
            sim.log.rows.charges[-1] = row
        bare = sim.log.vehicle()
        v = sim.log.entered(receipts).vehicles["v"]
        assert (bare.conflicts, v.conflicts, v.source_conflicts) == (0, 0, 0)
        for i, c in v.charges.items():
            assert c.receipt == "used" and c.source.endswith("receipt")
            assert c.lo - 1e-6 <= true[i] <= c.hi + 1e-6
            assert c.lo >= (bare.charges[i].lo or 0) - 1e-6
            assert c.hi <= (bare.charges[i].hi or INFINITE) + 1e-6
            narrower += c.hi - c.lo < (bare.charges[i].hi or INFINITE) - (
                bare.charges[i].lo or 0
            )
            if i in hidden:
                assert bare.charges[i].reason == "charging_possible"
                assert (c.value, c.reason) == (None, "no_anchor")
        for i, t in v.trips.items():
            old = bare.trips[i]
            assert t.lo - 1e-6 <= sim.true[i - 1] <= t.hi + 1e-6
            assert t.lo >= old.lo - 1e-6
            assert old.hi is None or t.hi <= old.hi + 1e-6
    assert narrower > 100


INFINITE = float("inf")


def _bare(v: Any) -> tuple:
    """The answers without the marks of a receipt that is not used."""
    charges = {
        i: replace(
            c, receipt=None, flags=tuple(f for f in c.flags if f != "source_conflict")
        )
        for i, c in v.charges.items()
    }
    return v.trips, charges, v.total(), v.conflicts


def test_a_refuted_receipt_has_no_effect() -> None:
    """T-ENE-29: ENE-40.4, 40.5: also in data that contradict themselves."""
    refuted = {"reported": 0, "hidden": 0}
    for seed in range(60):
        sim = Sim(seed)
        rnd, receipts = sim.rnd, {}
        for k in range(8):
            for _ in range(2):
                sim.drive(
                    rnd.choice((8, 20)), rnd.uniform(1.5, 5.5), rnd.random() < 0.7
                )
            gain = rnd.uniform(5, 13)
            i = sim.charge(min(95, sim.x + gain))
            rows = sim.log.rows
            if rnd.random() < 0.7:
                receipts[i] = rnd.choice((gain * P / 0.9, rnd.uniform(1, 60)))
            if rnd.random() < 0.4:
                high = rnd.choice((gain * P / 0.9, rnd.uniform(1, 30)))
                energy = {"reset": True, "high": [us(sim.t - 60), high], "peak": 11.0}
                n = sim.log.session(sim.t - 90, sim.t - 60, energy)
                rows.charges[-1] = rows.charges[-1]._replace(session_id=n)
            row = rows.charges[-1]
            if k % 3 == 1:
                rows.charges[-1] = row._replace(
                    kind="hidden", start_lo=row.start_lo, start_hi=row.end_hi,
                    end_lo=row.start_lo, soc_end=None, energy={"park": {}},
                )  # fmt: skip
            if rnd.random() < 0.3:  # nothing fits this SoC
                trip = rnd.choice(rows.segments)
                if trip.energy["parked"]:
                    trip.energy["parked"][1] += rnd.choice((-12, 12))
        v = sim.log.entered(receipts).vehicles["v"]
        used = {i: e for i, e in receipts.items() if v.charges[i].receipt == "used"}
        assert _bare(v) == _bare(sim.log.entered(used).vehicles["v"])
        for i in receipts.keys() - used.keys():
            refuted[sim.log.rows.charges[i - 1].kind] += 1
            assert "source_conflict" in v.charges[i].flags
    assert min(refuted.values()) > 20


@pytest.mark.parametrize(
    ("kwh", "high", "source", "receipt"),
    [  # 10.01 to 11.55 kWh by the SoC, a wallbox of 12.4 kWh fits
        (10.11, 12.4, "soc+wallbox", "conflict"),  # at most 10.006
        (10.12, 12.4, "soc+wallbox+receipt", "used"),
        (14.53, 12.4, "soc+wallbox+receipt", "used"),
        (14.54, 12.4, "soc+wallbox", "conflict"),  # at least 11.552
        (12.0, 20.0, "soc+receipt", "used"),  # the wallbox is wrong
        (30.0, 20.0, "soc", "conflict"),  # both are
        (12.0, None, "soc+receipt", "used"),
        (30.0, None, "soc", "conflict"),
    ],
)
def test_receipt_against_the_soc(kwh, high, source, receipt) -> None:
    """T-ENE-29: ENE-40.3, 40.4, 40.7: only what contradicts is left out."""
    log = _ene_10(high=high or 0, wallbox=high is not None)
    bare = log.vehicle()
    v = log.entered({1: kwh}).vehicles["v"]
    c = v.charges[1]
    assert (c.source, c.receipt) == (source, receipt)
    flagged = receipt == "conflict" or high == 20.0
    assert ("source_conflict" in c.flags) is flagged
    assert v.source_conflicts == flagged and v.conflicts == 0
    if receipt == "conflict":
        assert _bare(v) == _bare(bare)
    # Never the efficiency, and what the wallbox says stays visible.
    assert (c.efficiency, c.wallbox) == (
        bare.charges[1].efficiency, bare.charges[1].wallbox
    )  # fmt: skip
    # Without the receipt all is as before.
    assert _parts(log.vehicle()) == _parts(bare)


def test_receipt_of_a_neighbour() -> None:
    """T-ENE-29: ENE-40.4: it does not take the wallbox of another charge along."""
    log = Log()
    log.trip(0, 20, 20, 69, 65)
    for k in range(2):  # 10 points each, 9 to 11 by the SoC
        t, q = 30 + 100 * k, 65 + 10 * k
        s = None
        if k:
            s = log.session(t, t + 60, {"reset": True, "high": [us(t + 60), 10.3],
                                        "peak": 11.0})  # fmt: skip
        log.charge(t, t + 60, q, q, q + 10, gain=10, session=s)
    log.trip(200, 230, 30, 85, 79)
    bare = log.vehicle()
    v = log.entered({1: 10.4}).vehicles["v"]  # at least 8.24 kWh, like the other
    assert [(c.source, c.receipt, c.flags) for c in v.charges.values()] == [
        ("soc", "conflict", ("source_conflict",)), ("soc+wallbox", None, ())
    ]  # fmt: skip
    assert _bare(v) == _bare(bare)


def _journey(*stops: int | None, gain: int | None = 30, own: int = 0) -> Log:
    """An imported journey of 40 points and what it reports of its charges."""
    log = Log()
    if own:
        log.trip(0, 100, 100, 80, 60)
        log.charge(110, 140, 60, 60, 60 + own, gain=own, type_="dc", peak=120.0)
        log.trip(150, 300, 100, 60 + own, 70)
    else:
        log.trip(0, 300, 200, 80, 70, kind="app", source="myskoda", chain="myskoda",
                 trip={"gaps": [[us(0), us(300), None, None, 80, 95]]})  # fmt: skip
    for n in stops:
        log.charge(300, 300, None, None, None, kind="imported_public", gain=gain,
                   stops=n, start_lo=0.0, peak=None, type_="dc")  # fmt: skip
    return log


@pytest.mark.parametrize(
    ("log", "kwh", "status", "source", "lo", "hi"),
    [  # 29 to 31 points are 22.33 to 23.87 kWh, two stops 21.56 to 24.64
        (_journey(None), 23.0, "used", "soc+receipt", 22.33, 23.1),
        (_journey(2), 23.0, "used", "soc+receipt", 21.56, 23.1),
        (_journey(None), 30.0, "conflict", "soc", 22.33, 23.87),
        (_journey(1, gain=None), 23.0, "used", "receipt", 20.61, 23.1),
        (_journey(1, own=30), 23.0, "not_counted", None, None, None),
        (_journey(1, own=20), 23.0, "not_counted", None, None, None),
    ],
)
def test_receipt_of_a_journey(log: Log, kwh, status, source, lo, hi) -> None:
    """T-ENE-29: ENE-40.1, 40.3, 40.4, 40.6, 40.7 for an imported charge."""
    bare = log.vehicle()
    public = max(bare.charges)
    v = log.entered({public: kwh}).vehicles["v"]
    c = v.charges[public]
    assert (c.receipt, c.source, c.value) == (status, source, None)
    assert rng(c) == ((None, None) if lo is None else (near(lo), near(hi)))
    if status != "used":
        assert _bare(v) == _bare(bare)
        assert v.source_conflicts == (status == "conflict")
        return
    # 10 points and the charge; a driven journey takes the rest away.
    t = v.trips[1]
    assert (t.reason, v.conflicts) == ("charge_bridged", 0)
    assert rng(t) == (near(9 * P + lo - 0.01, 0.8), near(11 * P + hi, 1.6))
    assert t.lo >= bare.trips[1].lo and t.hi <= (bare.trips[1].hi or INFINITE)


def test_receipt_of_a_journey_in_parts() -> None:
    """T-ENE-29: ENE-40.3, 40.4: it narrows the charge, not trips it may lie in."""
    log = Log()
    log.trip(0, 100, 100, 80, 70)
    log.trip(110, 200, 100, 70, 60)
    log.charge(200, 200, None, None, None, kind="imported_public", gain=30,
               start_lo=0.0, peak=None, type_="dc")  # fmt: skip
    bare = log.vehicle()
    for kwh, status, hi in ((23.0, "used", 23.1), (30.0, "conflict", 23.87)):
        v = log.entered({1: kwh}).vehicles["v"]
        assert (v.charges[1].receipt, rng(v.charges[1])) == (status, (22.33, hi))
        assert v.trips == bare.trips
        assert {t.reason for t in v.trips.values()} == {"charging_possible"}
    # In a conflict of the trip it is not used, and the reported gain stays.
    log = _journey(None)
    log.rows.segments[0].energy["parked"][1] = 0
    log.rows.segments[0] = log.rows.segments[0]._replace(odo_end=1050.0)
    v = log.entered({1: 23.0}).vehicles["v"]
    assert v.conflicts == 1 and v.trips[1].reason == "conflict"
    assert (v.charges[1].receipt, rng(v.charges[1])) == ("conflict", (22.33, 23.87))
    # A receipt that the trip contradicts proves no unknown gain.
    log = _journey(1, gain=None)
    v = log.entered({1: 295.0}).vehicles["v"]
    assert _bare(v) == _bare(log.vehicle())
    assert v.charges[1].receipt == "conflict" and v.source_conflicts == 1


def _unseen(start: float = 100) -> Log:
    """Two trips and 10 points between them that nothing explains."""
    log = _pair(q=57)
    # The recording was interrupted from 60 to 250.
    log.rows.segments[0].energy["park"] = {
        "gaps": [[us(60), us(250), False, None, 47, 57]]
    }
    log.charge(250, 250, None, None, None, kind="hidden", gain=10, start_lo=30.0)
    log.session(start, start + 60, {"reset": True, "high": [us(start + 60), 9.0],
                                    "peak": 11.0}, link="none")  # fmt: skip
    return log


@pytest.mark.parametrize(
    ("receipts", "links", "source", "lo", "hi"),
    [  # at least 9 points, 6.93 kWh, by the gain; 9 kWh are 7.2 to 8.82
        ({1: 9.0}, {}, "soc+receipt", 7.12, 8.92),
        ({}, {1: 1}, "soc+wallbox", 7.2, 8.82),
        ({1: 9.0}, {1: 1}, "soc+wallbox+receipt", 7.2, 8.82),
        ({1: 40.0}, {1: 1}, "soc+wallbox", 7.2, 8.82),
        ({1: 40.0}, {}, "soc", 6.93, None),
        ({1: 6.0}, {}, "soc", 6.93, None),  # at most 5.978
        ({}, {1: None}, "soc", 6.93, None),
    ],
)
def test_proof_of_a_hidden_charge(receipts, links, source, lo, hi) -> None:
    """T-ENE-29: ENE-40.5, 41.1: a receipt or a link; if it contradicts, none."""
    log = _unseen()
    bare = log.vehicle()
    assert bare.charges[1].flags == ("wallbox_candidate",)
    v = log.entered(receipts, links).vehicles["v"]
    c = v.charges[1]
    assert c.source == source and c.lo >= lo - 0.005
    assert (c.hi is None) if hi is None else c.hi <= hi + 0.005
    proven = source != "soc"
    assert c.reason == ("no_anchor" if proven else "charging_possible")
    assert ("wallbox_candidate" in c.flags) is not bool(links)
    assert ("source_conflict" in c.flags) is (40.0 in receipts.values()
                                              or 6.0 in receipts.values())  # fmt: skip
    # The trips are its neighbours; without a parked SoC they share its interval.
    log.rows.segments[0].energy["parked"] = None
    trip = log.entered(receipts, links).vehicles["v"].trips[1]
    assert trip.reason == ("charge_bridged" if proven else "charging_possible")
    assert (trip.hi is None) is not proven
    assert log.vehicle().trips[1].reason == "charging_possible"
    if not proven and not links:
        assert _bare(v) == _bare(bare)


def test_a_refuted_link_of_a_hidden_charge() -> None:
    """T-ENE-29: ENE-40.5: the trips beside it are as without the link."""
    log = _unseen()
    log.rows.segments[0].energy["parked"] = None
    log.rows.sessions[0].energy["high"][1] = 2.0  # the gain is 6.93 kWh or more
    bare, v = log.vehicle(), log.entered({}, {1: 1}).vehicles["v"]
    assert (v.trips, v.conflicts) == (bare.trips, bare.conflicts)
    assert v.trips[1].reason == "charging_possible"
    assert (v.charges[1].source, v.charges[1].hi) == ("soc", None)
    assert "source_conflict" in v.charges[1].flags


def test_hidden_charge_inside_a_trip() -> None:
    """T-ENE-29: ENE-40.5: the trip keeps an upper bound."""
    log = Log()
    log.trip(0, 100, 100, 80, 70,
             trip={"gaps": [[us(20), us(60), None, None, 74, 84]]})  # fmt: skip
    log.rows.segments[0] = log.rows.segments[0]._replace(first_increase_at=us(5))
    log.charge(60, 60, None, None, None, kind="hidden", gain=10, start_lo=20.0)
    log.session(20, 60, {"reset": True, "high": [us(60), 9.0], "peak": 11.0}, "none")
    log.trip(200, 220, 20, 70, 66)
    bare = log.vehicle()
    assert bare.trips[1].reason == "charging_possible" and bare.trips[1].hi is None
    for receipts, links, source, lo, hi in (
        ({1: 9.0}, {}, "soc+receipt", 7.12, 8.918),
        ({}, {1: 1}, "soc+wallbox", 7.2, 8.82),
        ({1: 7.0}, {1: 1}, "soc+wallbox", 7.2, 8.82),
    ):
        v = log.entered(receipts, links).vehicles["v"]
        t, c = v.trips[1], v.charges[1]
        assert (c.source, c.reason) == (source, "charge_bridged")
        assert (c.lo, c.hi) == (near(lo), near(hi))
        assert (t.reason, rng(t)) == (
            "charge_bridged", (near(9 * P + lo), near(11 * P + hi))
        )  # fmt: skip
    assert _bare(log.entered({1: 95.0}).vehicles["v"]) == _bare(bare)


def _linked_day() -> Log:
    """Two charges of 13 points at home; only the first has a session."""
    log = Log()
    for k in range(2):
        t = 1000 * k
        log.trip(t, t + 20, 20, 60, 47)
        log.charge(t + 60, t + 130, 47, 47, 60, gain=13, session=None if k else 1)
    for t, high, link in ((60, 11.0, "linked"), (1060, 11.4, "ambiguous")):
        log.session(t, t + 70, {"reset": True, "high": [us(t + 70), high],
                                "peak": 11.0}, link)  # fmt: skip
    log.trip(2000, 2020, 20, 60, 56)
    return log


@pytest.mark.parametrize(
    ("links", "wallbox", "unassigned"),
    [  # kWh of the sessions of the two charges, and the rest
        ({}, (11.0, None), 11.4),
        ({2: 2}, (11.0, 11.4), 0.0),
        ({1: 1}, (11.0, None), 11.4),  # as it was
        ({1: None}, (None, None), 22.4),
        ({1: 2}, (None, 11.0), 11.4),  # away from its own charge
        ({2: 1}, (11.4, None), 11.0),  # the automatic one gives way
        ({1: 2, 2: 1}, (11.4, 11.0), 0.0),
        ({2: None}, (11.0, None), 11.4),
        ({2: 3}, (11.0, None), 11.4),  # an imported charge
        ({2: 9, 9: 2}, (11.0, None), 11.4),  # unknown ones
    ],
)
def test_links(links: dict, wallbox: tuple, unassigned: float) -> None:
    """T-ENE-29: ENE-41.1, 41.3: assigned and unassigned energy, efficiency."""
    log = _linked_day()
    log.charge(2020, 2020, None, None, None, kind="imported_public", gain=5,
               start_lo=2000.0, peak=None)  # fmt: skip
    before = _parts(log.vehicle()), log.result().hub
    result = log.entered(links=links)
    v = result.vehicles["v"]
    for i, kwh in enumerate(wallbox, 1):
        c = v.charges[i]
        assert c.wallbox == (None if kwh is None else (kwh, kwh))
        assert c.source == ("soc" if kwh is None else "soc+wallbox")
        assert (c.efficiency is None) is (kwh is None)
    total = sum(kwh or 0 for kwh in wallbox)
    assert v.total().wallbox == ((near(total), near(total)) if total else None)
    assert result.hub.unassigned == Quantity(*[near(unassigned)] * 3)
    assert v.charges[3].wallbox is None
    # The link of one vehicle leaves another one and the rows as they are.
    assert (_parts(log.vehicle()), log.result().hub) == before


@pytest.mark.parametrize(
    ("links", "on_cable", "unassigned", "outside"),
    [
        ({}, ((0.75, 0.75), None), 11.4, 2.0),
        ({3: None}, (None, None), 12.15, 1.25),  # another car, says a person
        ({1: None}, (None, None), 23.15, 1.25),  # so was the charge before
        ({1: 2}, (None, (0.75, 0.75)), 11.4, 2.0),
    ],
)
def test_power_on_the_cable(
    links: dict, on_cable: tuple, unassigned: float, outside: float
) -> None:
    """ENE-28.5, 28.6: heating after a charge is neither a charge nor without
    a vehicle; it counts as energy between the charges."""
    log = _linked_day()
    before = log.vehicle().charges[1]
    heat = {"first": [us(400), 11.0], "high": [us(410), 11.75], "peak": 2.0,
            "missing": 0.0, "counter": [100.0, 100.75]}  # fmt: skip
    log.session(400, 410, heat, "none", after="s:1")
    for i, counter in ((0, [80.0, 99.5]), (1, [101.5, 113.0])):
        log.rows.sessions[i].energy["counter"] = counter
    log.rows.sessions[0].energy["high"][1] = 19.5 - 8.5
    result = log.entered(links=links)
    charges = result.vehicles["v"].charges
    assert (charges[1].on_cable, charges[2].on_cable) == on_cable
    assert result.hub.unassigned.lo == near(unassigned)
    assert result.hub.outside == near(outside)
    if not links:  # the charge itself does not change
        assert rng(charges[1]) == rng(before)


def test_links_and_the_charging_efficiency() -> None:
    """T-ENE-29: ENE-41.3, 40.7: a link counts for it, a receipt never."""
    log = _charges(5)
    log.rows.charges[0] = log.rows.charges[0]._replace(session_id=None)
    log.rows.sessions[0] = log.rows.sessions[0]._replace(link="none")

    def efficiency(**entries: Any) -> Any:
        return log.entered(**entries).vehicles["v"].learned(NOW).charging

    assert efficiency().charges == 4 == efficiency(receipts={1: 34.0}).charges
    assert efficiency(links={1: 1}).charges == 5
    # A receipt that narrows the energy of every charge moves nothing.
    narrow = dict.fromkeys(range(1, 6), 32.0)
    assert efficiency(links={1: 1}, receipts=narrow) == efficiency(links={1: 1})


# ------------------------------------------------ T-STA-06, T-STA-07


def test_energy_taken_from_the_battery() -> None:
    """T-STA-06: STA-08.1 to 08.4: one run, whole and cut, by hand."""
    log = Log()
    log.trip(60, 100, 40, 80, 70)
    log.trip(DAY + 60, DAY + 100, 20, 68, 62, cls="unallocated")
    log.trip(2 * DAY + 60, 2 * DAY + 100, 40, 60, 50)
    log.charge(2 * DAY + 200, 2 * DAY + 300, 50, 50, 80)
    v = log.vehicle()
    total = v.used(-EVER, EVER)
    # From 80 to 50 points, whatever is distributed between them.
    assert total.energy.value == near(30 * P, 1e-9)
    assert rng(total.energy) == (round(29 * P, 2), round(31 * P, 2))
    assert (total.km, total.known, total.reason) == (100, 100, None)
    assert total.consumption.value == near(total.energy.value, 1e-9)  # 100 km
    assert rng(total.consumption) == rng(total.energy)
    # The same as driving, unexplained and standby energy together.
    sums = v.period(-EVER, EVER, True)
    assert total.energy.value == near(
        sums.driving.value + sums.unexplained + sums.standby.value, 1e-9
    )
    # Whole items at the outer anchors, the cut parking by its own limits.
    first = v.used(us(0), us(DAY)).energy
    trip, park = v.trips[1], v.solved.parks[0]
    possible = 0.02 * (DAY - 100) / 60
    assert first.lo == near(trip.lo + min(park.range[0], 0), 1e-9)
    assert first.hi == near(trip.hi + min(possible, park.range[1] * P), 1e-9)
    days = [v.used(us(i * DAY), us((i + 1) * DAY)) for i in range(3)]
    assert sum(d.energy.value for d in days) == near(total.energy.value, 1e-9)
    assert [d.km for d in days] == [40, 20, 40]
    # A day of only parking has energy, but no distance and no consumption.
    log = Log()
    log.trip(60, 100, 40, 80, 70)
    log.trip(2 * DAY + 60, 2 * DAY + 100, 40, 70, 60)
    rest = log.vehicle().used(us(DAY), us(2 * DAY))
    assert rest.energy.value > 0 and rest.energy.lo == 0
    assert (rest.km, rest.known, rest.consumption) == (0, 0, Quantity())


def test_ends_of_a_parking_and_of_a_period() -> None:
    """T-STA-06: STA-08.2: whole from its first to its last instant."""
    log = Log()
    log.trip(0, 60, 40, 80, 70)
    log.trip(DAY, DAY + 60, 40, 71, 60, kind="none")  # the display rises
    v = log.vehicle()
    park = v.solved.parks[0]
    assert park.range[0] < 0 < park.range[1]
    lo, hi = (x * P for x in park.range)
    whole = v.used(park.start, park.end).energy
    assert (whole.lo, whole.hi) == (near(lo, 1e-9), near(hi, 1e-9))
    # Up to its very ends one series with the trip beside it.
    for a, b, trip in (
        (park.start, EVER, v.trips[2]),
        (us(0), park.end, v.trips[1]),
    ):
        both = v.used(a, b).energy
        assert both.hi - both.lo < trip.hi - trip.lo + hi - lo - 0.1
    # A part of it: the bounds of 34.3, and those of a whole trip beside it.
    possible = 0.02 * (DAY - 61) / 60
    for a, b in ((park.start + MINUTE, park.end), (park.start, park.end - MINUTE)):
        part = v.used(a, b).energy
        assert (part.lo, part.hi) == (near(lo, 1e-9), near(min(hi, possible), 1e-9))
    trip = v.trips[1]
    first = v.used(us(0), park.end - MINUTE).energy
    assert first.lo == near(trip.lo + lo, 1e-9)


def test_flags_of_the_parts() -> None:
    """T-STA-06: STA-10.8 needs `assumed_uncharged` of trips and parkings."""
    log = Log()
    log.trip(0, 60, 40, 80, 70, park={"gaps": [gap(100, 200)]})
    log.trip(DAY, DAY + 60, 40, 69, 60)
    log.trip(DAY + 100, DAY + 160, 4, 60, 59)
    v = log.vehicle()
    flags = ("provisional", "assumed_uncharged")
    assert set(v.used(us(0), us(50)).flags) == set(flags)
    assert set(v.used(us(300), us(400)).flags) == set(flags)
    assert set(v.selected(0, EVER, {1}, True).flags) == set(flags)
    assert "implausible" not in v.used(0, EVER).flags
    log = Log()
    log.trip(0, 60, 10, 80, 74)  # 46 kWh/100 km
    v = log.vehicle()
    assert "implausible" in v.trips[1].flags
    for part in (v.used(0, EVER), v.selected(0, EVER, {1}, True)):
        assert "implausible" not in part.flags


@pytest.mark.parametrize(
    ("km", "drop", "reason", "consumption"),
    [
        (20, 1, "below_resolution", False),
        (20, 2, None, True),
        (19.9, 2, None, False),
        (20, 3, None, True),
    ],
)
def test_when_the_energy_taken_is_shown(km, drop, reason, consumption) -> None:
    """T-STA-06: STA-08.3, 08.4, also for chosen trips (STA-11.5)."""
    log = Log()
    log.trip(0, 30, km, 50, 50 - drop)
    v = log.vehicle()
    for part in (v.used(0, EVER), v.selected(0, EVER, {1}, True)):
        assert part.reason == reason
        assert (part.energy.value is None) is (reason is not None)
        assert (part.consumption.value is not None) is consumption
        assert part.energy.hi > 0 and part.km == near(km)


def test_energy_taken_without_a_value() -> None:
    """T-STA-06: STA-08.1, 07.4: a reason instead of 0."""
    log = Log()
    log.trip(0, 30, 20, 50, None)  # nothing after it
    log.trip(
        DAY,
        DAY + 30,
        30,
        48,
        44,
        trip={"gaps": [gap(DAY, DAY + 5, True, False, 50, 50)]},
    )
    v = log.vehicle()
    part = v.used(us(DAY), us(2 * DAY))
    assert (part.energy, part.reason) == (Quantity(), "charging_possible")
    assert (part.km, part.known) == (0, 30)
    assert v.used(us(3 * DAY), EVER) == Part()
    # A parking between two charges belongs to a run without a trip.
    log = Log()
    log.charge(0, 60, 50, 50, 80)
    log.charge(8 * DAY, 8 * DAY + 60, 77, 77, 90)
    v = log.vehicle()
    part = v.used(0, EVER)
    assert (part.energy.value, part.reason) == (near(3 * P), None)
    assert v.period(0, EVER, True).standby == part.energy
    # The energy of the charges themselves is not contained.
    assert v.used(us(8 * DAY + 1), EVER) == Part()


def test_energy_of_chosen_trips() -> None:
    """T-STA-07: STA-11.5: two drivers in one run and in two."""
    log = Log()
    a = log.trip(0, 30, 30, 80, 74)
    b = log.trip(120, 150, 30, 74, 66)
    c = log.trip(240, 270, 30, 66, 60)
    log.trip(300, 330, 10, 60, 58, cls="unallocated")
    log.charge(400, 500, 58, 58, 80)
    d = log.trip(DAY, DAY + 30, 30, 80, 70)
    v = log.vehicle()
    total = v.period(0, EVER, True).driving
    one, two = (v.selected(0, EVER, ids, True) for ids in ({a, c}, {b, d}))
    assert one.energy.value + two.energy.value == near(total.value, 1e-9)
    assert (one.km, one.known, two.km) == (60, 60, 60)
    for part, ids in ((one, (a, c)), (two, (b, d))):
        assert part.energy.lo == near(sum(v.trips[i].lo for i in ids), 0.5)
        assert part.energy.lo >= sum(v.trips[i].lo for i in ids) - 1e-9
        assert part.energy.hi <= sum(v.trips[i].hi for i in ids) + 1e-9
        assert part.energy.lo <= part.energy.value <= part.energy.hi
        assert part.consumption.value == near(100 * part.energy.value / 60, 1e-9)
    # All trips together have the range of the period.
    every = v.selected(0, EVER, {a, b, c, d}, True).energy
    assert (every.lo, every.hi) == (near(total.lo, 1e-9), near(total.hi, 1e-9))
    # Only trips of the period, and an unexplained distance has no driver.
    assert v.selected(us(0), us(DAY), {b, d}, True).known == 30
    rest = v.selected(0, EVER, {4}, True)
    assert (rest.energy, rest.km, rest.known) == (Quantity(), 0, 10)
    log = Log()
    unseen = {"gaps": [gap(0, 5, True, False, 50, 50)]}
    log.trip(0, 30, 30, 48, 44, trip=unseen)
    log.trip(DAY, DAY + 30, 30, 44, 40, trip=unseen, cls="unallocated")
    v = log.vehicle()
    assert v.selected(0, EVER, {1}, True).reason == "charging_possible"
    assert v.selected(0, EVER, {2}, True).reason is None
    # Nobody drove: 0 with an odometer value, otherwise nothing.
    assert v.selected(0, EVER, (), True).energy == Quantity(0, 0, 0)
    assert v.selected(0, EVER, (), False) == Part()


# ---------------------------------------------------- at one speed (ENE-43, 44)


def _way(start: float, km: float, speed: float, odo: float) -> list:
    """Readings every 10 min and at the end, at an even speed."""
    end, step = 60 * km / speed, speed / 6
    way = [[us(start + 10 * i), odo + step * i] for i in range(1, ceil(end / 10))]
    return [*way, [us(start + end), odo + km]]


def _long(log: Log, day: float, km: float = 120, speed: float = 90, drop: float = 25,
          **trip: Any) -> int:  # fmt: skip
    """A trip on a day of its own, after a charge to 80 %."""
    start = day * DAY
    left = log.rows.segments[-1].energy["parked"][1] if log.rows.segments else 60
    log.charge(start - 300, start - 200, left, left, 80)
    end = start + 60 * km / speed
    way = _way(start, km, speed, log.odo)
    return log.trip(start, end, km, 80, 80 - drop, **{"readings": way} | trip)


def test_which_trips_are_converted() -> None:
    """T-ENE-31: ENE-43.1, 43.5: every limit, and what never is."""

    def of(day: float = 1, **trip: Any) -> Any:
        log = Log()
        found = _long(log, day, **trip)
        v = log.vehicle()
        return v.trips[found].converted, v.converted(0, EVER, {found}).km

    found, km = of()
    assert (found.speed, km) == (near(90), 120)
    use = 25 * P / 1.2
    assert found.value == near(use + 10 * (1.21 - 0.81))
    assert found.lo < found.value < found.hi
    for change, converted in (
        ({"km": 50, "drop": 11}, True),
        ({"km": 49.9, "drop": 11}, False),
        ({"speed": 70}, True),
        ({"speed": 69.9}, False),
        ({"cls": "combined_segment"}, False),
        ({"cls": "unallocated"}, False),
        ({"source": "ha_history"}, True),
        ({"source": "myskoda"}, False),
        ({"state": "open"}, False),
        ({"state": "provisional"}, True),
        ({"readings": []}, False),
        ({"drop": 1}, False),  # below the resolution, though a value exists
        ({"km": 31, "speed": 60, "drop": 11, "unit": "mi"}, False),  # 49.9 km
        ({"km": 31.1, "speed": 60, "drop": 11, "unit": "mi"}, True),
        ({"flags": 1}, True),  # a failed poll alone excludes nothing (42.5)
    ):
        assert (of(**change)[1] > 0) is converted, change
    found, km = of(km=70, speed=60, unit="mi")  # miles and mph
    assert (found.speed, km) == (near(96.56064), near(112.65408))
    # Evidence of an earlier version has no readings.
    log = Log()
    _long(log, 1)
    del log.rows.segments[0].energy["readings"]
    assert log.vehicle().trips[1].converted is None
    # Without a shown value there is an estimate at most.
    unseen = {"gaps": [gap(DAY, DAY + 5, True, False, 80, 80)]}
    log = Log()
    _long(log, 1, trip=unseen)
    v = log.vehicle()
    assert (v.trips[1].value, v.trips[1].hi) == (None, None)
    assert v.trips[1].converted is None
    assert v.converted(0, EVER, {1}) == Part()


def test_a_wide_range_hides_only_the_single_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ENE-31: ENE-43.4, 43.5, 44.1, 44.4: such a trip still counts in the sum."""
    wide, limits = [], drag.PARAMS
    for speed in (90, 100, 110, 120, 130, 140):
        log = Log()
        _long(log, 1, 55, speed, 14)
        v = log.vehicle()
        part = v.converted(0, EVER, {1})
        use, one = part.consumption, v.trips[1].converted
        side = max(use.value - use.lo, use.hi - use.value)
        assert (one is None) is (side > 5), speed
        wide.append(one is None)
        if one:
            assert (one.value, one.lo, one.hi) == near(
                (use.value, use.lo, use.hi), 1e-9
            )
        assert part.km == 55 and part.reason is None
        assert part.energy.value == near(use.value * 0.55, 1e-9)
    assert wide[0] is False and wide[-1] is True
    # PAR-125 itself is allowed.
    for limit, hidden in ((side, False), (side - 1e-5, True)):
        monkeypatch.setattr(drag, "PARAMS", replace(limits, base_range_max=limit))
        assert (log.vehicle().trips[1].converted is None) is hidden
    monkeypatch.undo()
    # One side is enough, here the lower one of a fast trip.
    log = Log()
    _long(log, 1, 200, 163, 60)
    v = log.vehicle()
    use = v.converted(0, EVER, {1}).consumption
    assert use.hi - use.value < 5 < use.value - use.lo
    assert v.trips[1].converted is None
    # The lower bound stops at 0 (43.4).
    for drop, least in ((21, (0.1, 0.9)), (18, (0, 0))):
        log = Log()
        _long(log, 1, 200, 130, drop)
        v = log.vehicle()
        for use in (v.trips[1].converted, v.converted(0, EVER, {1}).consumption):
            assert least[0] <= use.lo <= least[1] and use.value > 0.5
    # An energy that cannot belong to the speed gives nothing at all.
    log = Log()
    _long(log, 1, 120, 170, 3)
    v = log.vehicle()
    assert v.trips[1].value and v.trips[1].converted is None
    assert v.converted(0, EVER, {1}) == Part()


def test_converted_trips_of_a_period() -> None:
    """T-ENE-31: ENE-44.1, 44.2, 43.6: chosen trips, their period and flags."""
    log = Log()
    a, b = _long(log, 1), _long(log, 3, 200, 130, 60)
    short = log.trip(3 * DAY + 500, 3 * DAY + 530, 20, 20, 15)
    v = log.vehicle()
    both = v.converted(0, EVER, {a, b, short})
    one, two = (v.converted(0, EVER, {i}) for i in (a, b))
    assert (both.km, one.km, two.km) == (320, 120, 200)
    assert both.energy.value == near(one.energy.value + two.energy.value, 1e-9)
    use = both.consumption
    assert use.lo < use.value < use.hi
    assert v.converted(us(2 * DAY), EVER, {a, b, short}) == two
    assert v.converted(0, us(2 * DAY), {a, b, short}) == one
    assert v.converted(0, EVER, {short}) == Part()
    # Nothing else depends on it.
    bare = Log()
    bare.rows = replace(log.rows, segments=[
        s._replace(energy={k: x for k, x in s.energy.items() if k != "readings"})
        for s in log.rows.segments
    ])  # fmt: skip
    w = bare.vehicle()
    assert v.total() == w.total() and v.used(0, EVER) == w.used(0, EVER)
    assert v.learned(us(4 * DAY)) == w.learned(us(4 * DAY))
    for i, t in v.trips.items():
        assert replace(t, converted=None) == w.trips[i]
    # What the energy rests on is named.
    log = Log()
    gaps = {"gaps": [gap(DAY, DAY + 40, False, False, 80, 70)]}
    _long(log, 1, trip=gaps)
    assert "assumed_uncharged" in log.vehicle().converted(0, EVER, {1}).flags
    assert "assumed_uncharged" not in one.flags


def test_doubts_about_charging() -> None:
    """T-STA-01: STA-07.5: what is assumed, and where a charge can be missing."""
    log = Log()
    log.trip(0, 30, 20, 80, 74, park={"gaps": [gap(100, 200)]})
    log.trip(300, 330, 30, 72, 66)
    log.charge(400, 500, 66, 66, 80)
    log.trip(
        DAY, DAY + 30, 40, 80, 70, park={"gaps": [gap(2000, 2100, True, False, 70, 70)]}
    )
    v = log.vehicle()
    assert v.doubts(-EVER, EVER) == Doubts(50, True, True)
    assert v.doubts(us(250), us(DAY)) == Doubts(30, False, False)
    for lo, hi, assumed in ((0, 100, False), (0, 101, True), (199, 210, True),
                            (200, 210, False)):  # fmt: skip
        assert v.doubts(us(lo), us(hi)).assumed is assumed, (lo, hi)
    for lo, hi, possible in ((1900, 2000, False), (1900, 2001, True),
                             (2099, 2200, True), (2100, 2200, False)):  # fmt: skip
        assert v.doubts(us(lo), us(hi)).possible is possible, (lo, hi)
    log = Log()  # a hidden charge that no gap explains
    log.trip(0, 40, 40, 80, 70)
    log.charge(500, 500, None, None, None, kind="hidden", gain=10, start_lo=120)
    log.trip(600, 640, 40, 80, 70)
    v = log.vehicle()
    assert v.doubts(us(500), us(501)) == Doubts(possible=True)
    assert v.doubts(us(501), us(600)) == Doubts()
