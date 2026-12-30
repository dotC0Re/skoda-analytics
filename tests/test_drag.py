"""Speed for drag and consumption at the base speed (T-ENE-30, T-ENE-31).

Everything is invented (GRD-06); the known truth comes from `synthetic_speed`.
"""

from __future__ import annotations

from itertools import accumulate, product
from random import Random
from statistics import fmean

import pytest

from custom_components.skoda_analytics.drag import (
    DragParams,
    Speed,
    convert,
    speed_of,
)

from .synthetic_speed import KINDS, MIN, UPLOADS, counting, drive, seen


def near(value: float, off: float = 1e-6):
    return pytest.approx(value, abs=off)


def readings(*steps: tuple[float, float]) -> list[list[float]]:
    """Mileage readings that are (minutes, distance) apart."""
    times = accumulate((round(t * MIN) for t, _ in steps), initial=7 * MIN)
    ways = accumulate((d for _, d in steps), initial=1000.0)
    return [list(x) for x in zip(times, ways, strict=True)]


US = 1 / MIN  # a µs in minutes


@pytest.mark.parametrize(
    ("steps", "km", "speed"),
    [
        # Two parts of 10 min with 60 and 120 km/h: by distance, not by time.
        ([(5, 5), (5, 5), (10, 20)], 30, ((10 * 60**2 + 20 * 120**2) / 30) ** 0.5),
        ([], 50, None),  # no reading, and only one
        ([(0, 0)], 50, None),
        # Two reports in the same poll are one.
        ([(10, 10), (0, 10), (10, 20)], 40, (((10 * 60**2) + 30 * 180**2) / 40) ** 0.5),
        # PAR-121: a longer step contains a stop.
        ([(10, 20), (12.5, 5), (10, 20)], 45,
         ((40 * 120**2 + 5 * 24**2) / 45) ** 0.5),
        ([(10, 20), (12.5 + US, 5), (10, 20)], 45, 120),
        # PAR-122: too short alone, so it is joined with the next one.
        ([(9.5, 9.5), (9.5, 19)], 28.5, (54000 / 5) ** 0.5),
        ([(9.5 - US, 9.5), (9.5, 19)], 28.5, 90),
        # The rest at the end joins the part before; without one it is left out.
        ([(10, 10), (5, 20)], 30, 120),
        ([(5, 20)], 30, None),
        ([(5, 18), (13, 1), (10, 20)], 39, 120),
        ([(10, 20), (13, 1), (5, 10)], 31, 120),
        # Never across a step that was left out.
        ([(5, 20), (13, 1), (5, 20), (13, 1), (10, 30)], 60, 180),
        # PAR-123: half of the distance, with what lies before the first reading.
        ([(10, 20)], 40, 120),
        ([(10, 20)], 40.001, None),
    ],
)  # fmt: skip
def test_speed_by_hand(steps: list, km: float, speed: float | None) -> None:
    """T-ENE-30: ENE-42.2 to 42.5 and the limits of their parameters."""
    found = speed_of(readings(*steps), km, 1.0)
    assert (found and found.value) == (speed and near(speed, 1e-4))


def test_limits_of_the_speed() -> None:
    """T-ENE-30: ENE-42.6, and miles are converted first."""
    steps = [(10, 20)] * 5
    assert speed_of(readings(*steps), 100, 1.0) == near((120, 111, 131))
    assert speed_of(readings(*steps), 200, 1.0) == near((120, 113.5, 128))
    assert speed_of(readings(*steps), 160.9344, 1.609344) == near(
        (193.12128, 193.12128 - 4 - 500 / 160.9344, 193.12128 + 5 + 600 / 160.9344)
    )
    slow = speed_of(readings((10, 1)), 2, 1.0)
    assert slow == near((6, 0, 311))


def test_speed_of_simulated_trips() -> None:
    """T-ENE-30: ENE-42 against the known truth, for each distance."""
    r = Random(6)
    for km in (50, 70, 100, 200):
        for stop, least in ((False, 0.80), (True, 0.65)):
            off, plain, inside, left_out = [], [], [], 0
            for kind in KINDS * 25:
                for upload in UPLOADS:
                    speeds = drive(r, kind, km, stop)
                    points, way = seen(r, speeds, upload)
                    true, v = counting(speeds), speed_of(points, way, 1.0)
                    if v is None:
                        left_out += 1
                        continue
                    off.append(v.value - true)
                    plain.append(fmean(speeds) - true)
                    inside.append(v.lo <= true <= v.hi)
            assert left_out <= 0.15 * 225, (km, stop)
            assert fmean(inside) >= least, (km, stop, fmean(inside))
            if not stop:
                assert abs(fmean(off)) <= 3, (km, fmean(off))
            # The average speed of the trip is far worse.
            assert abs(fmean(off)) < abs(fmean(plain)) / 1.5, (km, stop)


# --------------------------------------------------------------- conversion


def fixed(v: float, down: float = 0.0, up: float = 0.0) -> Speed:
    return Speed(v, v - down, v + up)


def test_conversion_by_hand() -> None:
    """T-ENE-31: ENE-43.2 to 43.4: the example, and below, at and above 110."""
    example = convert((18.0, 17.0, 19.5), [(100, fixed(85, 9, 11))])
    assert example == near((22.875, 2.665, 2.547), 5e-4)
    # Half the distance with half the energy is the same consumption.
    assert convert((9.0, 8.5, 9.75), [(50, fixed(85, 9, 11))]) == near(example)
    for v, value, off in ((100, 22.1, 0.63), (110, 20, 0), (120, 17.7, 0.69)):
        found = convert((20.0, 20.0, 20.0), [(100, fixed(v))])
        assert found == near((value, off, off)), v
    # A higher speed than thought lowers the value, so `hi` belongs to `down`.
    found = convert((20.0, 20.0, 20.0), [(100, fixed(110, 10, 0))])
    assert found == near((20, 0, 2.1))
    found = convert((20.0, 20.0, 20.0), [(100, fixed(110, 0, 10))])
    assert found == near((20, 2.3, 0))
    # Nothing is left: such an energy does not belong to this speed.
    assert convert((10.3, 10, 11), [(100, fixed(150))]) is None
    assert convert((10.5, 10, 11), [(100, fixed(150))]).value == near(0.1)
    assert convert((0.0, 0.0, 0.0), [(100, fixed(110))]) is None  # exactly 0


def test_conversion_of_several_trips() -> None:
    """T-ENE-31: ENE-44.1, 44.2: weighted by distance; no error disappears."""
    trips = [(60, fixed(90, 10, 10)), (180, fixed(130, 10, 10))]
    alone = [
        convert((use * km / 100,) * 3, [(km, v)])
        for use, (km, v) in zip((16, 24), trips, strict=True)
    ]
    both = convert((9.6 + 43.2, 9.6 + 43.2 - 1.2, 9.6 + 43.2 + 2.4), trips)
    mean = (60 * alone[0].value + 180 * alone[1].value) / 240
    assert both.value == near(mean) and mean != near(fmean(x.value for x in alone))
    speed_down = (60 * 1.9 + 180 * 2.7) / 240
    speed_up = (60 * 1.7 + 180 * 2.5) / 240
    # The errors of k have different signs, as 90 and 130 lie on both sides.
    rate = 3 * abs(60 * (1.21 - 0.81) + 180 * (1.21 - 1.69)) / 240
    assert both.down == near((0.5**2 + speed_down**2 + rate**2) ** 0.5)
    assert both.up == near((1.0**2 + speed_up**2 + rate**2) ** 0.5)
    # Twenty equal trips are not more certain than one.
    one = convert((18.0, 17.0, 19.5), [(100, fixed(85, 9, 11))])
    many = convert((360.0, 340.0, 390.0), [(100, fixed(85, 9, 11))] * 20)
    assert many == near(one)


BASE = 8.0  # kWh/100 km without drag


def slope(points: list[tuple[float, float]]) -> float:
    x, y = (fmean(column) for column in zip(*points, strict=True))
    return sum((a - x) * (b - y) for a, b in points) / sum(
        (a - x) ** 2 for a, _ in points
    )


def test_true_consumption_at_the_base_speed() -> None:
    """T-ENE-31: ENE-43, ENE-44 for vehicles with the k assumed and with others.

    Sums are 20 trips of one kind with one upload interval, so the errors of
    their speeds have the same sign.
    """
    inside, sums, driven, converted = [], [], [], []
    for k in (7.0, 10.0, 13.0):
        r, truth = Random(int(k)), BASE + k * 1.21
        for km, kind, upload in product((50, 100, 200), KINDS, UPLOADS * 3):
            trips, total, limits = [], 0.0, [0.0, 0.0]
            for n in range(20):
                speeds = drive(r, kind, km, stop=n % 10 < 3)
                points, way = seen(r, speeds, upload)
                v, true = speed_of(points, way, 1.0), counting(speeds) ** 2 / 1e4
                if v is None or v.value < DragParams().base_min_speed:
                    continue
                use = BASE + k * true + r.uniform(-1, 1)
                kwh = [x * way / 100 for x in (use, use - 1, use + 1)]
                one = convert(tuple(kwh), [(way, v)])
                inside.append(one.value - one.down <= truth <= one.value + one.up)
                trips.append((way, v))
                total += kwh[0]
                limits = [a + b for a, b in zip(limits, kwh[1:], strict=True)]
                if k == DragParams().drag_rate:
                    driven.append((true, use))
                    converted.append((true, one.value))
            if len(trips) > 10:
                many = convert((total, *limits), trips)
                sums.append(many.value - many.down <= truth <= many.value + many.up)
    assert len(sums) > 200
    assert fmean(inside) >= 0.80 and fmean(sums) >= 0.95
    assert abs(slope(converted)) <= slope(driven) / 4
