"""A simulated vehicle whose true consumption is known (T-ENE-23, 24, 28).

Everything is invented (GRD-06). Seasons with weather, trips of 1 to 200 km, a
scatter per trip, a SoC in whole percent that is shown completely only during
the parking, and charges some time after the arrival, before it is empty.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from random import Random

from custom_components.skoda_analytics.consumption import Drive, Interval, Section

POINT = 0.77  # kWh
T0 = 1_772_323_200_000_000  # 2026-03-01 00:00 UTC
HOUR = 3_600_000_000
DAY = 24 * HOUR


@dataclass(frozen=True)
class Trip:
    """One trip; hours after `T0`. `charged` is the SoC after a charge."""

    start: float
    end: float
    km: int
    temperature: float
    departure: int  # displayed SoC
    parked: int  # displayed soon after the arrival, up to a point too high
    settled: int  # displayed later in the parking
    charged: int | None = None
    winter: bool = False  # tyres


def drive(
    seed: int,
    days: int,
    a: float = 0.05,
    g: float = 0.03,
    b: float = 0.18,
    rate: float = 2.0,
    scatter: float = 0.15,
    changes: tuple[tuple[int, float], ...] = (),
    cold_share: float = 0.0,
    winters: tuple[tuple[int, int], ...] = (),
    tyre: float = 1.0,
) -> list[Trip]:
    """The trips of some days.

    `rate` is the number of trips per day; `changes` are days from which on the
    energy per km has another factor;
    `cold_share` is its growth per °C below 15 °C, which no model knows;
    `winters` are the days from and until which it has winter tyres, with
    `tyre` as their factor.
    """
    r = Random(seed)
    trips: list[Trip] = []
    hours, level, weather, last = 8.0, 80 + r.random(), 0.0, 0
    while hours < days * 24:
        day = int(hours // 24)
        for _ in range(day - last):
            weather = 0.8 * weather + r.gauss(0, 1.8)
        last = day
        season = 10 - 9 * math.cos(2 * math.pi * (day + 44) / 365)  # from 1 March
        cold = max(0.0, 15 - season - weather)
        km = min(200, max(1, round(r.lognormvariate(2.5, 1.0))))
        factor = next((f for at, f in reversed(changes) if day >= at), 1.0)
        winter = any(a <= day < z for a, z in winters)
        factor *= tyre if winter else 1.0
        per_km = b * factor * (1 + cold_share * cold) * max(0.5, r.gauss(1, scatter))
        used = (a + g * cold + per_km * km) / POINT
        before, level = level, level - used
        shown = round(level)
        late = min(round(before), shown + r.choice((0, 1)))
        charged = None
        if level < 35:
            level = 80 + r.random()
            charged = round(level)
        end = hours + km / 80
        trips.append(
            Trip(hours, end, km, season + weather, round(before), late, shown, charged,
                 winter)
        )  # fmt: skip
        hours += 4 + r.expovariate(1 / (24 / rate - 4))
    return trips


def at(hours: float) -> int:
    return T0 + round(hours * HOUR)


def markers(winters: tuple[tuple[int, int], ...]) -> tuple[tuple[int, bool], ...]:
    """The tyre markers that `drive` needs for these winters."""
    return tuple((at(24 * d), k == 0) for days in winters for k, d in enumerate(days))


def sections(
    trips: list[Trip], known: float = -math.inf, tyres: bool = True
) -> list[Section]:
    """The sections between the charges; temperatures from the hour `known` on.

    Without `tyres` nobody has entered a change of tyres.
    """
    result: list[Section] = []
    intervals: list[Interval] = []
    for t in trips:
        if not intervals:
            first = t.start
        temperature = t.temperature if t.start >= known else None
        drop = (t.departure - t.settled) * POINT
        one = Drive(t.km, temperature, 1, tyres and t.winter)
        intervals.append(Interval(drop, (one,)))
        if t.charged is not None:
            result.append(Section(at(first), at(t.end + 0.5), tuple(intervals)))
            intervals = []
    return result
