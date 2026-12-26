"""Start distance and estimate (T-ENE-20, T-ENE-21: the parts decided here).

All data is synthetic.
"""

from __future__ import annotations

import random
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics.start_distance import (
    Basis,
    QualifiedRun,
    StartDistances,
    StartParams,
    fit,
    rate,
)

BERLIN = ZoneInfo("Europe/Berlin")
P = 0.77  # kWh per point
MINUTE = 60_000_000
DAY = 24 * 60 * MINUTE


def us(*local: int) -> int:
    return int(datetime(*local, tzinfo=BERLIN).timestamp()) * 1_000_000


def slow_fit(basis: list[Basis]) -> list[float]:
    """The minimum of ENE-33.3 by descending one unknown at a time."""

    def cost(a: float, g: float, b: float) -> float:
        total = ((a - 0.2) / 0.05) ** 2 + ((g - 0.02) / 0.01) ** 2
        total += ((b - 0.2) / 0.05) ** 2
        for one in basis:
            cold = max(0, 15 - (10 if one.temperature is None else one.temperature))
            v = (0.4 * P) ** 2 + 0.05 * (0.2 + 0.2 * one.distance_km)
            rest = one.energy_kwh - one.starts * (a + g * cold) - b * one.distance_km
            total += rest**2 / v
        return total

    x = [0.0, 0.0, 0.0]
    for _ in range(20_000):
        before = list(x)
        for i in range(3):
            low, mid, high = (
                cost(*[value + step * (j == i) for j, value in enumerate(x)])
                for step in (-1, 0, 1)
            )
            x[i] -= (high - low) / (2 * (high - 2 * mid + low))  # exact for a parabola
        if max(abs(p - q) for p, q in zip(x, before, strict=True)) < 1e-11:
            break
    return x


def random_basis(n: int, seed: int) -> list[Basis]:
    rnd = random.Random(seed)
    return [
        Basis(
            0,
            d := rnd.uniform(1, 60),
            rnd.uniform(0.1, 0.3) * d + rnd.uniform(0, 1),
            rnd.choice([None, rnd.uniform(-15, 30)]),
            rnd.choice([1, 1, 2]),
        )
        for _ in range(n)
    ]


@pytest.mark.parametrize("n", [0, 1, 2, 40])
def test_fit_is_the_minimum(n: int) -> None:
    """ENE-33.3 against an iterative minimum; ENE-33.4: none gives the start."""
    basis = random_basis(n, n)
    got = fit(basis, P)
    assert got == pytest.approx(slow_fit(basis), abs=1e-6)
    if not basis:
        assert got == pytest.approx((0.2, 0.02, 0.2))


def test_rate_not_positive() -> None:
    """ENE-33.4: with b not positive all start values apply, just above not."""

    def basis(e: float) -> list[Basis]:
        return [Basis(0, 50.0, e, 5.0)] * 20 + [Basis(0, 2.0, 1.0, 5.0)] * 20

    # b is linear in the energy of the long trips: find the one with b = 0.
    at_0, at_1 = slow_fit(basis(0.0))[2], slow_fit(basis(1.0))[2]
    zero = -at_0 / (at_1 - at_0)
    assert fit(basis(zero - 0.01), P) == (0.2, 0.02, 0.2)
    a, _, b = fit(basis(zero + 0.01), P)
    assert 0 < b < 0.001
    assert a != pytest.approx(0.2)
    # Exactly 0: a prior of 0 and trips without distance leave b there.
    flat = [Basis(0, 0.0, 1.0, 5.0)]
    assert fit(flat, P, StartParams(rate_prior=0.0)) == (0.2, 0.02, 0.0)


@pytest.mark.parametrize(
    ("energy", "temperature", "starts", "km"),
    [  # without a basis: km = starts * (energy + 0.02 * cold) / 0.2
        (0.2, 16.0, 1, 1.0),
        (0.2, 15.0, 1, 1.0),
        (0.2, 14.0, 1, 1.1),
        (0.2, -10.0, 1, 3.5),
        (0.2, None, 1, 1.5),  # 10 °C
        (0.2, 0.0, 2, 5.0),  # an imported journey with stops
        (0.98, 15.0, 1, 4.9),
        (1.0, 15.0, 1, 5.0),
        (1.02, 15.0, 1, 5.0),
        (0.98, 15.0, 2, 9.8),
        (1.02, 15.0, 2, 10.0),
        (-0.1, 15.0, 1, 0.0),
    ],
)
def test_start_distance(
    energy: float, temperature: float | None, starts: int, km: float
) -> None:
    """ENE-33.1: cold share, two starts and the cut; ENE-33.5: no temperature."""
    distances = StartDistances([], P, BERLIN, StartParams(start_energy=energy))
    assert distances.km(us(2026, 7, 2), temperature, starts) == pytest.approx(km)


MONTH = us(2026, 7, 1)  # 30 June 22:00 UTC


@pytest.mark.parametrize(
    ("end", "used"),
    [
        (MONTH - 181 * DAY, False),
        (MONTH - 180 * DAY - MINUTE, False),
        (MONTH - 180 * DAY, True),
        (MONTH - 180 * DAY + MINUTE, True),
        (MONTH - MINUTE, True),
        (MONTH, False),
        (MONTH + MINUTE, False),  # the first minute of the month itself
    ],
)
def test_window_of_the_basis(end: int, used: bool) -> None:
    """ENE-33.2: ended before the month begins, at most 180 days before."""
    at = us(2026, 7, 20)
    with_it = StartDistances([Basis(end, 20.0, 7.0, 10.0)], P, BERLIN).km(at, 10.0)
    without = StartDistances([], P, BERLIN).km(at, 10.0)
    assert (abs(with_it - without) > 0.01) is used


@pytest.mark.parametrize(
    ("distance", "drop", "used"),
    [  # the band of 8 to 40 kWh/100 km, one point of 0.8 kWh
        (9.99, 0.0, True),
        (10.0, 0.0, True),
        (10.01, 0.0, False),
        (9.99, 4.8, False),
        (10.0, 4.8, True),
        (10.01, 4.8, True),
    ],
)
def test_plausible_band_of_the_basis(distance: float, drop: float, used: bool) -> None:
    """ENE-33.2: out only if the drop ± 1 point lies entirely outside."""
    at = us(2026, 7, 20)
    basis = [Basis(MONTH - DAY, distance, drop, 10.0)]
    with_it = StartDistances(basis, 0.8, BERLIN).km(at, 10.0)
    without = StartDistances([], 0.8, BERLIN).km(at, 10.0)
    assert (abs(with_it - without) > 0.01) is used


def test_months_in_local_time() -> None:
    """ENE-33.1, 33.2: each month its own fit; later trips change no past one."""
    february = Basis(us(2026, 2, 28, 23, 50), 20.0, 7.0, 10.0)
    march = Basis(us(2026, 3, 15), 3.0, 1.5, 10.0)
    before, after = us(2026, 2, 28, 23, 55), us(2026, 3, 1, 0, 30)  # 28.2. in UTC
    one = StartDistances([february], P, BERLIN)
    both = StartDistances([march, february], P, BERLIN)
    default = StartDistances([], P, BERLIN).km(before, 10.0)
    assert one.km(before, 10.0) == both.km(before, 10.0) == default
    assert abs(one.km(after, 10.0) - default) > 0.01
    assert both.km(after, 10.0) == one.km(after, 10.0)
    april = both.km(us(2026, 4, 1), 10.0)
    assert abs(april - both.km(after, 10.0)) > 0.01


@pytest.mark.parametrize("a", [0.0, 0.2, 0.6])
def test_simulated_vehicle(a: float) -> None:
    """ENE-33.1, 33.3 and 32.1, 32.2 on trips with a known a, g and b.

    The fit finds them. With a basis of displayed drops in whole points, the
    energy of a run comes closer to the trips under 5 km than by distance alone,
    and the estimate of (distance + start distance) · c closer than the drop.
    """
    g, b = 0.02, 0.17
    rnd = random.Random(7)

    def trip() -> tuple[float, float, float]:
        d, t = rnd.choice([rnd.uniform(1, 5), rnd.uniform(5, 40)]), rnd.uniform(-10, 25)
        return d, t, a + g * max(0, 15 - t) + b * d

    exact = []
    for _ in range(3000):
        d, t, e = trip()
        twice = rnd.random() < 0.3
        exact.append(Basis(0, d, e + (e - b * d) * twice, t, 1 + twice))
    got = fit(exact, P)
    assert got[0] == pytest.approx(a, abs=0.03)
    assert got[1] == pytest.approx(g, abs=0.002)
    assert got[2] == pytest.approx(b, abs=0.002)

    month = us(2026, 7, 1)
    level, basis = 1000.0, []
    for i in range(600):
        d, t, e = trip()
        drop = (round(level / P) - round((level - e) / P)) * P
        basis.append(Basis(month - (600 - i) * DAY // 5, d, drop, t))
        level -= e
    distances = StartDistances(basis, P, BERLIN)
    plain, weighted, shown, runs, short = [], [], [], [], []
    for n in range(100):
        trips = [trip() for _ in range(6)]
        weights = [d + distances.km(month, t) for d, t, _ in trips]
        energy = sum(e for *_, e in trips)
        km = sum(d for d, *_ in trips)
        runs.append(QualifiedRun((month + n * DAY // 4,), km, sum(weights), energy))
        for (d, _, e), w in zip(trips, weights, strict=True):
            if d >= 5:
                continue
            plain.append(abs(energy * d / km - e))
            weighted.append(abs(energy * w / sum(weights) - e))
            drop = (round(level / P) - round((level - e) / P)) * P
            shown.append(abs(drop - e))
            short.append((n, w, e))
            level -= e
    estimated = [abs(w * rate(month + n * DAY // 4, n, runs) - e) for n, w, e in short]
    assert sum(estimated) < 0.8 * sum(shown)
    if a:
        assert sum(weighted) < 0.9 * sum(plain)


def run(days: list[float], km: float = 100.0, energy: float = 25.0) -> QualifiedRun:
    """A run with trips `days` after the trip in question, 1.25 weighted per km."""
    return QualifiedRun(tuple(int(d * DAY) for d in days), km, 1.25 * km, energy)


AFTER = 1e-9  # in days: 86 µs, just above


@pytest.mark.parametrize(
    ("runs", "c"),
    [
        ([], None),
        ([run([-1], 99)], None),
        ([run([-1])], 0.2),
        ([run([-1], 101, 50)], 50 / 126.25),
        # 99.99999999999999 as floats
        ([run([-1], 40.4), run([-2], 46.8), run([-3], 12.8)], 75 / 125),
        ([run([1])], 0.2),  # later ones alone count as well
        # run by run as a whole from the nearest on, until 100 km
        (
            [run([-3], 500, 600), run([2], 90, 30), run([-1], 60, 14)],
            44 / 187.5,
        ),
        ([run([-30])], 0.2),
        ([run([-30 - AFTER])], None),
        ([run([30])], 0.2),
        ([run([30 + AFTER])], None),
        ([run([-45, -30])], 0.2),  # a run over several days: its nearest trip
        ([run([30, 45])], 0.2),
        ([run([-45, 45])], None),  # around the window, without a trip in it
        ([run([-12, -2]), run([-5], energy=50)], 0.2),
        ([run([-40, 1]), run([-2], energy=50)], 0.2),
        ([run([-1, 40]), run([-2], energy=50)], 0.2),
        ([run([-50, 1, 60]), run([-2], energy=50)], 0.2),
        ([run([2], energy=50), run([-2])], 0.2),  # equally far: the earlier
        ([run([-2]), run([2], energy=50)], 0.2),
    ],
)
def test_neighbours(runs: list[QualifiedRun], c: float | None) -> None:
    """ENE-32.2: which runs make up c."""
    at = us(2026, 7, 1)
    moved = [
        QualifiedRun(
            tuple(at + s for s in r.starts), r.distance_km, r.weighted_km, r.energy_kwh
        )
        for r in runs
    ]
    assert rate(at, None, moved) == (None if c is None else pytest.approx(c))


def test_own_run_is_left_out() -> None:
    """ENE-32.2: c comes from the qualified trips of other runs."""
    runs = [run([0], energy=50), run([-3])]
    assert rate(0, 0, runs) == pytest.approx(0.2)
    assert rate(0, None, runs) == pytest.approx(0.4)
    assert rate(0, 1, [run([0])]) == pytest.approx(0.2)
    assert rate(0, 0, [run([0])]) is None
