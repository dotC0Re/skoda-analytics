"""Known energy through the whole path: polls, evaluation, rows, balance.

T-ENE-17 for what no single module shows: a vehicle that leaves soon after a
charge, charges at a stop, is climate controlled while parked, and a recording
with interruptions. Everything is invented (GRD-06).
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics.balance import compute
from custom_components.skoda_analytics.balance_rows import (
    BalanceParams,
    async_read_rows,
)
from custom_components.skoda_analytics.comparison import (
    Charge,
    Compared,
    Entry,
    Period,
    Selection,
    Source,
    Trip,
    groups,
    plan,
)
from custom_components.skoda_analytics.energy_model import (
    Doubts,
    Part,
    PeriodEnergy,
    Quantity,
)
from custom_components.skoda_analytics.evaluation import ALGORITHM_VERSION
from custom_components.skoda_analytics.periods import to_us
from custom_components.skoda_analytics.spans import span_of

from .synthetic_polls import CAR, MIN, WALLBOX, Story, data_set, store
from .test_bounded import _run, _Runtime

CAPACITY = 77.0
POINT = CAPACITY / 100
HOUR = 60 * MIN
SETTLED = 9.9  # minutes until the display has settled (PAR-52 less a poll)


class World:
    """Days with the true energy of every trip and charge.

    The display shows up to 3 points too much after a trip, of which up to 2
    stay after 10 min. Charging and driving end at any second.
    """

    def __init__(
        self,
        seed: int,
        days: int = 6,
        often: float = 0.45,
        use: Callable[[int, float], float] = lambda _n, _at: 1.0,
    ) -> None:
        """`often` is how likely a charge is before the battery is low.

        `use` is a factor for the energy of a trip, by its number and minute.
        """
        self.use = use
        self.r = r = Random(seed)
        self.t, self.soc, self.late, self.km = 0.0, r.uniform(60, 90), 0.0, 1000.0
        self.points = [(0.0, self.soc, 0.0, self.km)]
        # (start, end, kWh): trips with their distance, charges with power, box, W
        self.trips: list[tuple] = []
        self.charges: list[tuple] = []
        self.climate: list[tuple] = []
        end = days * 1440
        self.move(r.uniform(60, 300))
        while self.t < end - 1500:
            self.trip(r.choice([3, 5, 8, 15, 30, 60]))
            if r.random() < min(0.2, often):  # a stop to charge
                self.charge(r.uniform(8, 22))
                self.trip(r.choice([5, 10, 20]), prompt=False)
            if self.soc < 30 or (r.random() < often and self.soc < 88):
                if r.random() < 0.5:
                    self.move(r.uniform(0.3, 8))
                else:
                    self.park(r.uniform(12, 600))
                self.charge()
                if r.random() < 0.4:  # leaves soon
                    self.move(r.uniform(1, 9))
                    continue
            weeks = days > 6 and r.random() < 0.03
            self.park(r.uniform(3, 12) * 1440 if weeks else r.uniform(40, 1200))
        self.end = max(end, int(self.t) + 10)
        self.move(self.end - self.t)

    def move(self, minutes: float, points: float = 0.0, km: float = 0.0) -> None:
        self.t += minutes
        self.soc += points
        self.km += km
        self.points.append((self.t, self.soc, self.late, self.km))

    def show(self, late: float) -> None:
        self.late = late
        self.move(0)

    def trip(self, km: int, prompt: bool = True) -> None:
        r = self.r
        if self.soc - km * 0.3 / POINT < 7:
            km = 3
        if prompt:  # the departure is a report, so it falls on a poll
            self.move(-self.t % 5)
        self.show(0.0)
        start, energy = self.t, r.uniform(0.12, 0.28) * km + r.uniform(0, 0.5)
        energy *= self.use(len(self.trips), start)
        self.late = min(r.uniform(0, 3), energy / POINT)
        self.move(km * r.uniform(0.8, 1.6), -energy / POINT, km)
        self.trips.append((start, self.t, energy, self.km - km, self.km))

    def park(self, minutes: float) -> None:
        r = self.r
        left = min(self.late, r.uniform(0, 1.95))
        self.move(SETTLED)
        self.show(left)
        minutes -= SETTLED
        if r.random() < 0.3 and minutes > 30:
            self.move(r.uniform(1, minutes - 25))
            start, length = self.t, r.uniform(5, 20)  # at least one poll sees it
            self.move(length, -r.uniform(1, 6.5) * length / 60 / POINT)
            self.climate.append((start, self.t))
            minutes = 5
        self.move(minutes, -r.uniform(0, 0.018) * minutes / 60 / POINT)

    def charge(self, minutes: float | None = None) -> None:
        r = self.r
        fast = minutes is None and r.random() < 0.2
        power = r.uniform(50, 140) if fast else r.choice([3.6, 7.2, 11])
        rate = power * r.uniform(0.9, 1.0) / 60 / POINT  # points per minute
        unsettled = max(0.0, self.trips[-1][1] + SETTLED - self.t)
        if minutes is None:
            minutes = r.uniform(1.5, 95 - self.soc) / rate
        minutes = max(minutes, 21 if unsettled else 6)
        minutes = min(minutes, (97 - self.soc) / rate)
        start = self.t
        self.move(min(unsettled, minutes), rate * min(unsettled, minutes))
        self.show(0.0)
        self.move(max(0.0, minutes - unsettled), rate * max(0.0, minutes - unsettled))
        energy = rate * minutes * POINT
        drawn = energy / r.uniform(0.82, 0.97) if not fast else None
        if r.random() < 0.2:
            drawn = None  # elsewhere
        self.charges.append((start, self.t, energy, power, fast, drawn))

    def level(self, minute: float) -> float:
        """The true SoC; between two points it changes evenly."""
        i = bisect_right(self.points, minute + 1e-6, key=lambda p: p[0])
        (a, x, *_), (b, y, *_) = (*self.points, self.points[-1])[i - 1 : i + 1]
        return x + (y - x) * max(minute - a, 0) / (b - a) if b > a else x

    def at(self, minute: float) -> tuple[float, float]:
        """The shown SoC and the mileage."""
        i = min(
            bisect_right(self.points, minute, key=lambda p: p[0]), len(self.points) - 1
        )
        (a, *before), (b, *after) = self.points[i - 1], self.points[i]
        part = (minute - a) / (b - a) if b > a else 0.0
        soc, late, km = (x + (y - x) * part for x, y in zip(before, after, strict=True))
        return float(int(soc + late + 0.5)), float(int(km + 1e-9))

    def story(self, outages: bool) -> Story:
        """What the vehicle and the wallbox report."""
        r, story, reach = self.r, Story(self.end, **WALLBOX), 320.0
        departures = [t[0] for t in self.trips]
        for t in range(0, self.end + 1, 5):
            soc, km = self.at(t)
            if any(t - 5 < d <= t for d in departures) and r.random() < 0.8:
                reach -= 1
            now = next((c for c in self.charges if c[0] <= t < c[1]), None)
            warm = any(a <= t < b for a, b in self.climate)
            story.at(
                t, soc=soc, km=km, range=reach,
                state="charging" if now else "connect_cable",
                power=now[3] if now else 0.0, cable="on" if now else "off",
                type="dc" if now and now[4] else "ac",
                climate="heating" if warm else "off",
            )  # fmt: skip
        for start, end, _, power, _, drawn in self.charges:
            if drawn is None:
                continue
            story.at(start, box="charging", box_power=power, box_energy=0.0)
            step = r.uniform(5, 6)
            for i in range(1, int((end - start) / step) + 1):
                story.at(start + i * step, box_energy=drawn * i * step / (end - start))
            story.at(end, box="completed", box_power=0.0)
            story.at(end + 0.4, box="disconnected")
        for t in range(37, self.end, 60):
            total = sum(
                w * min(1, max(0, (t - a) / (b - a)))
                for a, b, *_, w in self.charges
                if w is not None
            )
            story.at(t, meter=500 + round(total, 3))
        for _ in range(r.randint(1, 4) if outages else 0):
            start = r.randrange(200, self.end - 600, 5)
            story.down(start, start + r.choice([10, 20, 25, 35, 60, 240]))
        return story


def _part(vehicle, park, start: int, end: int):
    """The standby energy that this parking alone has in [start, end)."""
    return Quantity(*(x * POINT for x in vehicle._rest(park, start, end)))


async def evaluated(path: Path, story: Story, **params: float):
    """The published rows and the energy of what was reported."""
    db = data_set(path / "observations.db")
    runtime = _Runtime(db)
    store(db.conn, story.observations())
    await _run(runtime)
    rows = await async_read_rows(runtime, ALGORITHM_VERSION)
    db.close()
    p = BalanceParams(**params)
    return rows, compute(rows, {CAR: CAPACITY}, ZoneInfo("Europe/Berlin"), p=p)


@pytest.mark.parametrize("outages", [False, True])
@pytest.mark.parametrize("seed", range(12))
async def test_true_energy(tmp_path: Path, seed: int, outages: bool) -> None:
    """T-ENE-17: ENE-23, 24, 26.3, 28, 29 and 34 for simulated weeks."""
    world = World(seed)
    rows, result = await evaluated(tmp_path, world.story(outages))
    vehicle = result.vehicles[CAR]
    wrong, checked = [], 0

    def inside(e, energy: float) -> bool:
        return (e.lo is None or e.lo <= energy + 1e-6) and (
            e.hi is None or energy <= e.hi + 1e-6
        )

    def meet(row, charge: tuple) -> bool:
        start, end = charge[0] * MIN, charge[1] * MIN
        return start <= row.end_hi and end >= (row.start_lo or 0)

    for row in rows.segments:
        energy = vehicle.trips[row.segment_id]
        parts = [t for t in world.trips if t[3] < row.odo_end and t[4] > row.odo_start]
        whole = parts[0][3] >= row.odo_start and parts[-1][4] <= row.odo_end
        # An outage can hide a charge that a trip used up again (ENE-25.2).
        if whole and "assumed_uncharged" not in energy.flags:
            checked += 1
            if not inside(energy, sum(t[2] for t in parts)):
                wrong.append((parts, energy))
    for row in rows.charges:
        # An outage can split a charge or join two.
        same = [c for c in world.charges if meet(row, c)]
        found = [r for r in rows.charges if any(meet(r, c) for c in same)]
        if len(same) == len(found) == 1:
            checked += 1
            if not inside(vehicle.charges[row.charge_id], same[0][2]):
                wrong.append((same, vehicle.charges[row.charge_id]))
    used = standing = 0.0
    events = sorted([t[:2] for t in world.trips] + [c[:2] for c in world.charges])
    for park in vehicle.solved.parks:
        # The true parking whose ends the polls saw up to 16 min later.
        same = [
            (a, b)
            for (_, a), (b, _) in zip(events, events[1:], strict=False)
            if abs(a - park.start / MIN) < 16 and abs(b - park.end / MIN) < 16
        ]
        clear = len(same) == 1 and "assumed_uncharged" not in park.flags
        if park.range is None:
            continue
        if clear:
            energy = (world.level(same[0][0]) - world.level(same[0][1])) * POINT
            checked += 1
            lo, hi = (x * POINT for x in park.range)
            if not lo - 1e-6 <= energy <= hi + 1e-6:
                wrong.append((same, energy, park))
            if park.value is not None:
                used, standing = used + park.value * POINT, standing + energy
        # Cut at any hour, both parts and their values lie inside their ranges.
        for at in range(park.start // HOUR + 1, math.ceil(park.end / HOUR)):
            if park.value is None:
                break
            cuts = [(0, at * HOUR), (at * HOUR, 2**62)]
            parts = [_part(vehicle, park, *cut) for cut in cuts]
            assert sum(p.value for p in parts) == pytest.approx(park.value * POINT)
            for n, part in enumerate(parts):
                true = [part.value]
                if clear:
                    a, b = same[0]
                    lo, hi = (max(a, at * 60), b) if n else (a, min(b, at * 60))
                    lost = world.level(lo) - world.level(max(lo, hi))
                    true.append(lost * POINT)
                if not all(part.lo - 1e-6 <= x <= part.hi + 1e-6 for x in true):
                    wrong.append((park, at, n, true, part))
    assert (wrong, vehicle.conflicts) == ([], 0)
    total = vehicle.total().standby
    assert total.lo <= standing <= total.hi and 0 < used <= total.value + 1e-6
    # An outage can hide a charge from the wallbox alone.
    assert outages or vehicle.source_conflicts == 0
    assert checked > len(world.trips) / 2


DAY = 24 * HOUR


def _true(world: World, rows, vehicle, start: int, end: int) -> float | None:
    """What the battery really lost over the items of a period with a value.

    A trip counts where the evaluation counts it, a parking by its time. None
    if a charge is only assumed absent, or if an outage has moved the ends.
    """
    lost = 0.0
    for r in rows.segments:
        energy = vehicle.trips[r.segment_id]
        if not start <= r.start_hi < end or energy.value is None:
            continue
        parts = [t for t in world.trips if t[3] < r.odo_end and t[4] > r.odo_start]
        whole = parts[0][3] >= r.odo_start and parts[-1][4] <= r.odo_end
        if not whole or "assumed_uncharged" in energy.flags:
            return None
        lost += sum(t[2] for t in parts)
        lost += sum(  # a short stop belongs to the trip
            (world.level(a[1]) - world.level(b[0])) * POINT
            for a, b in zip(parts, parts[1:], strict=False)
        )
    events = sorted([t[:2] for t in world.trips] + [c[:2] for c in world.charges])
    for park in vehicle.solved.parks:
        if park.start >= end or park.end <= start or park.value is None:
            continue
        same = [
            (a, b)
            for (_, a), (b, _) in zip(events, events[1:], strict=False)
            if abs(a - park.start / MIN) < 16 and abs(b - park.end / MIN) < 16
        ]
        if len(same) != 1 or "assumed_uncharged" in park.flags:
            return None
        a, b = max(same[0][0], start / MIN), min(same[0][1], end / MIN)
        lost += (world.level(a) - world.level(max(a, b))) * POINT
    return lost


@pytest.mark.parametrize("outages", [False, True])
@pytest.mark.parametrize(("seed", "often"), [(4, 0.45), (2, 0.02)])
async def test_energy_taken_from_the_battery(
    tmp_path: Path, seed: int, often: float, outages: bool
) -> None:
    """T-STA-06: STA-08.1, 08.2, 08.4, 08.5 for two simulated months."""
    world = World(seed, 61, often)
    story = world.story(outages)
    if outages:  # driving that nobody saw for more than a day
        first = next(int(t[0]) // 5 * 5 for t in world.trips if t[0] > 30 * 1440)
        story.down(first - 20, first + 1700)
    # Values below the resolution are looked at as well.
    rows, result = await evaluated(tmp_path, story, point_min_drop=-100.0)
    vehicle = result.vehicles[CAR]
    r = Random(seed)
    periods = [(d * DAY, (d + 1) * DAY) for d in range(61)]
    periods += [(w * 7 * DAY, (w + 1) * 7 * DAY) for w in range(8)]
    months = [(0, 30 * DAY), (30 * DAY, 60 * DAY)]
    periods += months + [
        tuple(sorted(r.randrange(61 * DAY) for _ in range(2))) for _ in range(200)
    ]
    wrong, checked = [], 0
    sums_of = [0.0, 0.0]  # shown and true, over the weeks
    for start, end in periods:
        part, sums = vehicle.used(start, end), vehicle.period(start, end, True)
        energy = part.energy
        shown = (sums.driving.value, sums.unexplained, sums.standby.value)
        assert (energy.value or 0.0) == pytest.approx(sum(x or 0.0 for x in shown))
        if energy.value is not None:
            assert energy.lo - 1e-9 <= energy.value <= energy.hi + 1e-9
        assert part.known == pytest.approx(
            sum(s.odo_end - s.odo_start for s in rows.segments
                if start <= s.start_hi < end)
        )  # fmt: skip
        true = _true(world, rows, vehicle, start, end)
        if true is None or energy.value is None:
            continue
        checked += 1
        if not energy.lo - 1e-6 <= true <= energy.hi + 1e-6:
            wrong.append((start / DAY, end / DAY, true, part))
        if end - start == 7 * DAY:
            sums_of = [sums_of[0] + energy.value, sums_of[1] + true]
        if part.km >= 20:
            assert part.consumption.value == pytest.approx(100 * energy.value / part.km)
    assert not wrong
    assert checked > len(periods) * (0.2 if outages else 0.5)
    # Days add up to weeks and to everything, whatever lies across midnight.
    for start, end in [*months, (0, 61 * DAY)]:
        days = [vehicle.used(d, d + DAY).energy.value or 0.0
                for d in range(start, end, DAY)]  # fmt: skip
        assert sum(days) == pytest.approx(vehicle.used(start, end).energy.value)
    assert sum(1 for s in rows.segments if s.cls == "unallocated") == outages
    if not outages:
        assert sums_of[0] == pytest.approx(sums_of[1], rel=0.05)
        assert vehicle.doubts(0, 2**62) == Doubts()
    else:
        assert vehicle.doubts(0, 2**62).assumed_km > 0


# ------------------------------------------------ comparison of years (T-STA-02)

UTC_ZONE = ZoneInfo("UTC")


@dataclass
class Years:
    """Simulated vehicles as the first weeks of the years from 1970 on."""

    parts: list[tuple[World, object, object]]  # world, rows, energy

    def __getattr__(self, name: str):
        """`used`, `period` and `doubts` of the year they are asked for."""

        def ask(start: int, end: int, *more):
            i, a, b = self.place(start, end)
            if i < 0:
                none = {"used": Part, "period": PeriodEnergy, "doubts": Doubts}
                return none[name]()
            return getattr(self.parts[i][2], name)(a, b, *more)

        return ask

    def place(self, start: int, end: int) -> tuple[int, int, int]:
        i = datetime.fromtimestamp(start / 1e6, UTC).year - 1970
        return i, start - self.first(i), end - self.first(i)

    @staticmethod
    def first(i: int) -> int:
        return to_us(datetime(1970 + i, 1, 1, tzinfo=UTC))

    def source(self) -> Source:
        trips, charges = [], []
        for i, (_, rows, _) in enumerate(self.parts):
            at = self.first(i)
            for r in rows.segments:
                lo, end = (
                    None if x is None else x + at for x in (r.start_lo, r.end_lo)
                )
                km = r.odo_end - r.odo_start
                trips.append(Trip(0, r.cls, "own", km, lo, r.start_hi + at, end))
            for c in rows.charges:
                charges.append(Charge(c.charge_id, "elsewhere", c.start_hi + at))
        newest = self.first(len(self.parts))
        return Source("km", trips, [], charges, [], [], 0, newest, self)

    def true(self, name: str, period: Period) -> float | None:
        i, start, end = self.place(period.start, period.end)
        world, rows, vehicle = self.parts[i]
        if name == "charged":
            return sum(c[2] for c in world.charges if start <= c[0] * MIN < end)
        energy = _true(world, rows, vehicle, start, end)
        if energy is None or name == "used":
            return energy
        return 100 * energy / period.used.km


@pytest.mark.parametrize("outages", [False, True])
async def test_differences_between_years(tmp_path: Path, outages: bool) -> None:
    """T-STA-02: STA-10.7, 10.8: a certain difference is a true one.

    The second and the third year are driven alike, the fourth with 40 % more.
    """
    parts = []
    for i, more in enumerate((1.0, 1.0, 1.0, 1.4)):
        world = World(20 + i, 61, 0.02, use=lambda _n, _at, more=more: more)
        path = tmp_path / str(i)
        path.mkdir()
        rows, result = await evaluated(path, world.story(outages))
        parts.append((world, rows, result.vehicles[CAR]))
    years = Years(parts)
    source = years.source()
    wrong, checked, months, certain = [], 0, 0, 0
    for year in (1971, 1972, 1973):
        spans = [span_of("month", date(year, m, 5)) for m in (1, 2)]
        spans += [
            span_of("week", date.fromisocalendar(year, w, 1)) for w in range(2, 8)
        ]
        for span in spans:
            of = Compared(source, plan(span, source.newest, source.newest, UTC_ZONE),
                          Selection())  # fmt: skip
            for name in ("used", "total_consumption", "charged"):
                d = of[name].to_previous
                if d is None or not d.certain:
                    continue
                now, before = (
                    years.true(name, p) for p in (of.current, of.earlier[0][1])
                )
                if now is None or before is None:
                    continue
                checked += 1
                if (now - before) * d.value <= 0:
                    wrong.append((name, span, now, before, d))
            if span.kind == "month" and year == 1973:
                months += 1
                use = of["total_consumption"].to_previous
                certain += use is not None and use.certain and use.value > 0
    assert not wrong and checked >= 10
    assert outages or certain >= months / 3


@pytest.mark.parametrize("every", ["trip", "day", "week"])
async def test_two_drivers(tmp_path: Path, every: str) -> None:
    """T-STA-07: STA-11.5: the true energy of each driver lies in the range."""

    def who(n: int, at: float) -> int:
        return int({"trip": n, "day": at // 1440, "week": at // 10080}[every]) % 2

    world = World(31, 61, 0.02, use=lambda n, at: 1.25 if who(n, at) else 1.0)
    rows, result = await evaluated(tmp_path, world.story(False))
    vehicle = result.vehicles[CAR]
    names, true, entries, trips = ("anna", "ben"), [0.0, 0.0], [], []
    for r in rows.segments:
        inside = [
            (who(n, t[0]), t[2])
            for n, t in enumerate(world.trips)
            if t[3] < r.odo_end and t[4] > r.odo_start
        ]
        drivers, km = {w for w, _ in inside}, r.odo_end - r.odo_start
        trips.append(Trip(r.segment_id, r.cls, "own", km, r.start_lo, r.start_hi,
                          r.end_lo))  # fmt: skip
        name = names[drivers.pop()] if len(drivers) == 1 else "open"
        entries.append(Entry(r.segment_id, km, name, True))
        if name != "open" and vehicle.trips[r.segment_id].value is not None:
            true[inside[0][0]] += sum(kwh for _, kwh in inside)
    source = Source("km", trips, entries, [], [], [], 0, 61 * DAY, vehicle)
    found, rest = groups(Period(source, 0, 61 * DAY), "driver")
    assert rest == 0
    by = {g.value: g for g in found}
    for name, energy in zip(names, true, strict=True):
        g = by[name].driving
        assert g.lo <= energy <= g.hi
    assert by["ben"].consumption.value > by["anna"].consumption.value
