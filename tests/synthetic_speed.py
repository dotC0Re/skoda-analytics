"""Trips with a known speed at any moment, and what the integration sees of them.

Everything is invented (GRD-06). A trip is a list of speeds in km/h, one for
every 10 s. The vehicle uploads its whole kilometres every few minutes, and
Home Assistant polls what was uploaded last every 5 minutes.
"""

from __future__ import annotations

from bisect import bisect_right
from itertools import accumulate
from random import Random

MIN = 60_000_000
STEP = 10  # seconds
KINDS = ("motorway", "mixed", "country")
UPLOADS = (4, 7, 10)  # minutes
_TOWN = ((0, 20, 35, 50, 50), (3, 12))
_ROAD = ((60, 75, 90, 95), (6, 40))
_FAST = ((100, 115, 125, 130, 130, 80), (12, 90))


def drive(r: Random, kind: str, km: float, stop: bool) -> list[float]:
    """Speeds of a trip with town at both ends, with or without a stop."""
    speeds: list[float] = []
    way = speed = 0.0
    while way < km:
        phase = {"motorway": _FAST, "country": _ROAD}.get(kind) or r.choice(
            (_FAST, _ROAD, _ROAD, _TOWN)
        )
        aim, steps = _TOWN if min(way, km - way) < 3 else phase
        aimed = r.choice(aim)
        for _ in range(r.randint(*steps)):
            speed = max(0.0, speed + 0.5 * (aimed - speed) + r.gauss(0, 2))
            speeds.append(speed)
            way += speed * STEP / 3600
            if way >= km:
                break
    if stop:  # 5 to 28 minutes
        at = r.randrange(len(speeds) // 4, 3 * len(speeds) // 4)
        speeds[at:at] = [0.0] * r.randrange(30, 170)
    return speeds


def counting(speeds: list[float]) -> float:
    """The true speed that counts for drag."""
    return (sum(v**3 for v in speeds) / sum(speeds)) ** 0.5


def seen(r: Random, speeds: list[float], upload: float) -> tuple[list, float]:
    """The readings of every increase, and the distance of the trip in km."""
    begin = r.random()
    way = list(accumulate((v * STEP / 3600 for v in speeds), initial=begin))
    end, at = len(speeds) * STEP, r.uniform(0, upload * 60)
    uploads = []
    while at < end:
        uploads.append(at)
        at += max(60.0, r.gauss(upload * 60, upload * 9))
    uploads.append(end + r.uniform(0, 60))
    readings, last = [], int(begin)
    poll = r.uniform(0, 300)
    while poll < end + 700:
        if i := bisect_right(uploads, poll):
            km = int(way[min(int(uploads[i - 1] // STEP), len(speeds))])
            if km > last:
                readings.append([int(poll * 1_000_000), float(km)])
                last = km
        poll += 300
    return readings, float(last - int(begin))
