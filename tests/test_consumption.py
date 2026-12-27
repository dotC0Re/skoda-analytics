"""Learned consumption (T-ENE-21, 23, 24, 28: the parts decided here).

All data is synthetic; the simulated vehicle is in `synthetic_consumption.py`.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics.consumption import (
    Consumption,
    ConsumptionParams,
    Drive,
    Interval,
    Section,
    winter_tyres,
)

from .synthetic_consumption import DAY, T0, at, drive, markers, sections

TZ = ZoneInfo("Europe/Berlin")
P = 0.77  # kWh per point
PRIOR = ((0.15, 0.10), (0.02, 0.02), (0.2, 0.05), (0.0, 0.02))  # a, g, b, d
START = (0.15, 0.02, 0.2)


def us(*local: int) -> int:
    return int(datetime(*local, tzinfo=TZ).timestamp()) * 1_000_000


JULY = us(2026, 7, 1)  # 30 June 22:00 UTC


def abg(model: Any) -> tuple[float, float, float]:
    return model.start.value, model.cold.value, model.base.value


def errors(model: Any) -> tuple[float, float, float]:
    return tuple(x.uncertainty for x in (model.start, model.cold, model.base))


# ------------------------------------------------------------------- fit


def invert(m: list[list[float]]) -> list[list[float]]:
    """Any regular matrix, with a search for the largest pivot."""
    n = len(m)
    rows = [[*map(float, r), *(float(i == j) for j in range(n))]
            for i, r in enumerate(m)]  # fmt: skip
    for i in range(n):
        k = max(range(i, n), key=lambda k: abs(rows[k][i]))
        rows[i], rows[k] = rows[k], rows[i]
        rows[i] = [x / rows[i][i] for x in rows[i]]
        for k in range(n):
            if k != i:
                rows[k] = [x - rows[k][i] * y for x, y in zip(rows[k], rows[i],
                                                              strict=True)]  # fmt: skip
    return [r[n:] for r in rows]


def direct(
    data: list[Section],
    free: tuple[int, ...] = (0, 1, 2),
    every: tuple[int, ...] = (0, 1, 2),
) -> tuple:
    """ENE-35.3 with one large matrix V for all readings and no shortcut.

    `every` are the coefficients that take part, `free` those not set to 0.
    The last uncertainty is that of b + d.
    """
    lines, drops, v = [], [], []
    size = sum(len(s.intervals) for s in data)
    for s in data:
        for k, i in enumerate(s.intervals):
            cold = [max(0, 15 - (10 if d.temperature is None else d.temperature))
                    for d in i.drives]  # fmt: skip
            lines.append((
                sum(d.starts for d in i.drives),
                sum(d.starts * c for d, c in zip(i.drives, cold, strict=True)),
                sum(d.distance_km for d in i.drives),
                sum(d.distance_km for d in i.drives if d.winter),
            ))  # fmt: skip
            drops.append(i.drop_kwh)
            row, n = [0.0] * size, len(v)
            use = sum((0.15 * 0.2 * d.distance_km) ** 2 for d in i.drives)
            row[n] = (0.4 * P) ** 2 + use
            if k:
                row[n - 1] = v[n - 1][n] = -((0.4 * P) ** 2) / 2
            v.append(row)
    w = invert(v)

    def solve(s2: float, free: tuple[int, ...]) -> tuple[list, list, float]:
        m = [[sum(lines[p][i] * w[p][q] * lines[q][j] for p in range(size)
                  for q in range(size)) / s2 + (i == j) / PRIOR[i][1] ** 2
              for j in free] for i in free]  # fmt: skip
        r = [sum(lines[p][i] * w[p][q] * drops[q] for p in range(size)
                 for q in range(size)) / s2 + PRIOR[i][0] / PRIOR[i][1] ** 2
             for i in free]  # fmt: skip
        inverse = invert(m)
        c, e = [0.0] * 4, [0.0] * 5
        for k, i in enumerate(free):
            c[i] = sum(x * y for x, y in zip(inverse[k], r, strict=True))
            e[i] = inverse[k][k] ** 0.5
        e[4] = sum(inverse[p][q] for p, i in enumerate(free) if i > 1
                   for q, j in enumerate(free) if j > 1) ** 0.5  # fmt: skip
        rest = [y - sum(x * z for x, z in zip(line, c, strict=True))
                for line, y in zip(lines, drops, strict=True)]  # fmt: skip
        total = sum(rest[p] * w[p][q] * rest[q]
                    for p in range(size) for q in range(size))  # fmt: skip
        return c, e, total

    total = solve(1.0, every)[2]
    s2 = max(1.0, total / (size - len(every))) if size > len(every) else 1.0
    return solve(s2, free)[0], solve(s2, every)[1], s2**0.5


def made(
    n: int, seed: int, a: float, g: float, scatter: float,
    winter: float = 0.0, d: float = 0.0, b: float = 0.18,
) -> list[Section]:  # fmt: skip
    """Sections of up to five intervals, some with two trips or two starts.

    `winter` is the share of the trips on winter tyres, which need `d` more.
    """
    r, tyres, data = random.Random(seed), random.Random(seed), []
    while n:
        size = min(n, r.randint(1, 5))
        intervals = []
        for _ in range(size):
            drives = tuple(
                Drive(r.uniform(1, 60), r.choice([None, r.uniform(-15, 30)]),
                      r.choice([1, 1, 2]), tyres.random() < winter)
                for _ in range(r.choice([1, 1, 2]))
            )  # fmt: skip
            use = sum(
                x.starts * (a + g * max(0, 15 - (x.temperature or 10)))
                + (b + d * x.winter) * x.distance_km * r.gauss(1, scatter)
                for x in drives
            )
            intervals.append(Interval(use + r.gauss(0, 0.3), drives))
        data.append(Section(JULY - DAY, JULY - DAY, tuple(intervals)))
        n -= size
    return data


@pytest.mark.parametrize(
    ("n", "seed", "a", "g", "scatter", "free"),
    [
        (0, 3, 0.1, 0.02, 0.1, (0, 1, 2)),
        (1, 3, 0.1, 0.02, 0.1, (0, 1, 2)),
        (3, 3, 0.1, 0.02, 1.5, (0, 1, 2)),  # n - 3 = 0: no scatter yet
        (4, 3, 0.1, 0.02, 1.5, (0, 1, 2)),
        (15, 3, 0.3, 0.02, 0.02, (0, 1, 2)),
        (18, 3, 0.1, 0.02, 0.5, (0, 1, 2)),
        (19, 3, -0.5, -0.05, 0.1, (0, 2)),  # only g below 0
        (19, 7, -0.3, -0.01, 0.5, (0, 2)),  # the same with a scatter above 1
        (19, 5, -0.5, -0.05, 0.1, (2,)),  # a only once g is 0
        (19, 0, -0.7, 0.12, 0.02, (1, 2)),  # only a
        (19, 22, -0.7, 0.05, 0.02, (2,)),  # g only once a is 0
    ],
)
def test_fit_against_the_full_matrix(
    n: int, seed: int, a: float, g: float, scatter: float, free: tuple[int, ...]
) -> None:
    """ENE-35.1, 35.3, 35.4: the closed form, the scatter and values below 0."""
    data = made(n, seed, a, g, scatter)
    model = Consumption(data, P, TZ)
    if not n:
        assert abg(model.model(JULY)) == pytest.approx(START)
        assert errors(model.model(JULY)) == pytest.approx([s for _, s in PRIOR[:3]])
        return
    values, uncertain, s = direct(data, free)
    got = model.model(JULY)
    assert got.intervals == n
    assert abg(got) == pytest.approx(values[:3], abs=1e-9)
    assert [x > 0 for x in abg(got)] == [i in free for i in range(3)]
    assert errors(got) == pytest.approx(uncertain[:3], abs=1e-9)
    assert model._of(JULY).scatter == pytest.approx(s)
    assert s == 1 if n <= 3 else s > 1.2 or scatter < 0.5


def one(
    drop: float, km: float = 20.0, t: float | None = 20.0, end: int = JULY - DAY,
    n: int = 1, start: int | None = None,
) -> Section:  # fmt: skip
    """A section of `n` equal intervals."""
    begin = end - DAY if start is None else start
    return Section(begin, end, (Interval(drop, (Drive(km, t),)),) * n)


def test_energy_per_km_not_positive() -> None:
    """ENE-35.7, ENE-33.4: all start values apply, just above 0 not."""

    def fitted(drop: float) -> Any:
        data = [one(drop, 200.0, n=1, end=JULY - DAY - i) for i in range(30)]
        return Consumption(data, P, TZ).model(JULY)

    # b is linear in the drop as long as the scatter is not above 1.
    assert abg(fitted(0.0))[2] > 0
    low = abg(fitted(-3.0))
    assert low == START and errors(fitted(-3.0)) == (0.10, 0.02, 0.05)
    assert not fitted(-3.0).base.learned and fitted(-3.0).intervals == 30
    lo, hi = -3.0, 0.0
    for _ in range(50):
        middle = (lo + hi) / 2
        lo, hi = (middle, hi) if abg(fitted(middle)) == START else (lo, middle)
    assert 0 < abg(fitted(hi))[2] < 1e-6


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
    model = Consumption([], P, TZ, ConsumptionParams(start_energy=energy))
    # Below 0 only as a start value: the fit itself allows no such a.
    model._fits[JULY] = model._of(JULY)._replace(values=(energy, 0.02, 0.2, 0.0))
    got = model.start_km(JULY, Drive(7.0, temperature, starts))
    assert got == pytest.approx(km)


# ----------------------------------------------------------------- basis


@pytest.mark.parametrize(
    ("end", "used"),
    [
        (JULY - 365 * DAY - 1, False),
        (JULY - 365 * DAY, True),
        (JULY - 365 * DAY + 1, True),
        (JULY - 1, True),
        (JULY, False),
        (JULY + 1, False),
    ],
)
def test_window_of_the_basis(end: int, used: bool) -> None:
    """ENE-35.5: closed before the month begins, at most 365 days before."""
    model = Consumption([one(7.0, end=end)], P, TZ)
    assert model.model(us(2026, 7, 20)).intervals == used
    assert (abg(model.model(JULY)) != pytest.approx(START)) is used


def test_months_in_local_time() -> None:
    """ENE-35.5, 35.7: every month its own; later trips change no past one."""
    february = one(7.0, end=us(2026, 2, 28, 23, 50))
    march = one(1.5, 3.0, end=us(2026, 3, 15))
    before, after = us(2026, 2, 28, 23, 55), us(2026, 3, 1, 0, 30)  # 28.2. in UTC
    first = Consumption([february], P, TZ)
    both = Consumption([march, february], P, TZ)
    trip = Drive(10.0, 10.0)
    assert first.start_km(before, trip) == both.start_km(before, trip) == 1.25
    assert first.start_km(after, trip) == both.start_km(after, trip) != 1.25
    assert both.start_km(us(2026, 4, 1), trip) != both.start_km(after, trip)
    # One model per month from the first section on, up to the running one.
    assert [m.month for m in both.history(us(2026, 4, 1))] == [
        us(2026, 2, 1), us(2026, 3, 1), us(2026, 4, 1)
    ]  # fmt: skip
    assert [m.intervals for m in both.history(us(2026, 4, 1))] == [0, 1, 2]
    assert len(both.history(us(2026, 3, 31, 23, 59))) == 2
    assert len(both.history(february.end)) == 1
    assert both.history(us(2026, 2, 28)) == () == Consumption([], P, TZ).history(after)


@pytest.mark.parametrize(("known", "n"), [(19, 24), (20, 20), (21, 21)])
def test_unknown_temperatures(known: int, n: int) -> None:
    """ENE-35.5: left out once 20 intervals have one; until then g is open."""
    r = random.Random(1)
    data = [one(0.05 + 0.4 * (t < 5) + 3.6 + r.gauss(0, 0.05), 20.0, t, JULY - i - 1)
            for i in range(known) if (t := i % 2 * 20.0) is not None]  # fmt: skip
    data += [one(4.5, t=None, end=JULY - DAY - i) for i in range(5)]
    model = Consumption(data, P, TZ, ConsumptionParams(start_cold_spread=0.05))
    assert model.model(JULY).intervals == n
    assert model.model(JULY).cold.learned is (known >= 20)
    if known < 20:
        return
    # Between two others it also ends the shared rounding, like 35.2.
    r = random.Random(2)
    row = [Interval(3.6 + r.gauss(0, 0.4), (Drive(20.0, 5.0),)) for _ in range(known)]
    gap = Interval(9.0, (Drive(20.0, 5.0), Drive(20.0, None)))
    end = JULY - 1
    split = [Section(0, end, tuple(x)) for x in (row[:9], row[9:])]
    whole = [Section(0, end, (*row[:9], gap, *row[9:]))]
    want = Consumption(split, P, TZ).model(JULY)
    assert Consumption(whole, P, TZ).model(JULY) == want
    joined = Consumption([Section(0, end, tuple(row))], P, TZ).model(JULY)
    assert abg(joined) != pytest.approx(abg(want), abs=1e-6)


@pytest.mark.parametrize("n", [19, 20, 21])
@pytest.mark.parametrize("off", [-1e-6, 0, 1e-6])
def test_states(n: int, off: float, monkeypatch: pytest.MonkeyPatch) -> None:
    """ENE-35.6, 37.1: from 20 intervals on and up to the limits, included."""
    root = math.sqrt(2)
    limits = (0.10 / root, 0.02 / root, 0.05 * 0.18)
    monkeypatch.setattr(
        Consumption,
        "_fit",
        lambda *_: ([0.1, 0.03, 0.18, 0.0], [*(x + off for x in limits), 1.0], 1.0),
    )
    model = Consumption([one(4.0, n=n)], P, TZ)
    got = model.model(JULY)
    learned = n >= 20 and off <= 0
    assert [x.learned for x in (got.start, got.cold, got.base)] == [learned] * 3
    assert abg(got) == (0.1, 0.03, 0.18)  # delivered in both cases
    # 2 · (0.1 + 0.03 · 5) + 0.18 · 30
    expected = model.expected(JULY, Drive(30.0, 10.0, 2))
    assert expected == (pytest.approx(5.9) if learned else None)


@pytest.mark.parametrize("known", [0, 1, 2])
def test_each_state_alone(known: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """ENE-35.6, 37.1: only the state of b decides about the usual energy."""
    spreads = [0.01 if i == known else 0.1 for i in range(4)]
    values = [0.1, 0.03, 0.2, 0.0]
    monkeypatch.setattr(Consumption, "_fit", lambda *_: (values, spreads, 1))
    model = Consumption([one(4.0, n=20)], P, TZ)
    got = model.model(JULY)
    states = [x.learned for x in (got.start, got.cold, got.base)]
    assert states == [i == known for i in range(3)]
    assert (model.expected(JULY, Drive(10.0, 20.0)) is not None) is (known == 2)


# ----------------------------------------------------- usual consumption


def held(monkeypatch: pytest.MonkeyPatch, uncertain: int | None = None) -> None:
    """The fit gives a = 0.1, g = 0.03 and b = 0.18, all or all but one learned."""
    errors = [1.0 if i == uncertain else 0.001 for i in range(4)]
    values = [0.1, 0.03, 0.18, 0.0]
    monkeypatch.setattr(Consumption, "_fit", lambda *_: (values, errors, 1))


def driven(*temperatures: float | None, n: int = 20) -> Section:
    """`n` intervals; the trips of the first one have these temperatures."""
    warm = Interval(4.0, (Drive(20.0, 12.0),))
    first = Interval(4.0, tuple(Drive(9.0, t) for t in temperatures))
    return Section(JULY - 2 * DAY, JULY - DAY, (first, *[warm] * (n - 1)))


def temperatures(model: Consumption, at: int = JULY) -> list[float]:
    """Those of the points, the same for every distance."""
    curves = [[t for t, _ in u.points] for u in model.usual(at)]
    assert all(c == curves[0] for c in curves)
    return curves[0] if curves else []


@pytest.mark.parametrize(
    ("coldest", "warmest", "points"),
    [  # the other trips have 12 °C
        (-10, 20, [-10, -5, 0, 5, 10, 15, 20]),
        (-9.9, 19.9, [-5, 0, 5, 10, 15]),
        (-10.1, 20.1, [-10, -5, 0, 5, 10, 15, 20]),
        (5, 12, [5, 10]),  # never as warm as 15 °C
        (5.1, 12, []),  # one point is no line
        (10, 15, [10, 15]),
        (10.1, 30, []),  # none below 15 °C
    ],
)
def test_usual_consumption(
    coldest: float, warmest: float, points: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-LOG-18: LOG-17.4 to 17.6: that of one trip, only as cold as driven."""
    held(monkeypatch)
    # The mean of the section would be neither of the two.
    model = Consumption([driven(coldest, warmest)], P, TZ)
    assert temperatures(model) == points
    for u in model.usual(JULY):
        for t, use in u.points:
            expected = model.expected(JULY, Drive(u.distance, t))
            assert use == pytest.approx(100 * expected / u.distance)
    if points == [5, 10]:  # 0.1 + 0.03 · 10 or · 5, and 18 per 100 km
        assert [
            (u.distance, [use for _, use in u.points]) for u in model.usual(JULY)
        ] == [
            (5, pytest.approx([26, 23])),
            (10, pytest.approx([22, 20.5])),
            (30, pytest.approx([18 + 4 / 3, 18 + 2.5 / 3])),
        ]


def test_usual_consumption_of_the_basis(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-LOG-18: LOG-17.5, 17.6: other trips do not count, nor an uncertain model."""
    held(monkeypatch)
    basis = driven(5, 20)
    others = [
        one(4.0, t=-20.0, end=JULY - 365 * DAY - 1),  # too old
        one(4.0, t=-20.0, end=JULY),  # not closed before the month
        driven(-20, None),  # left out for its other trip
    ]
    assert temperatures(Consumption([basis, *others], P, TZ)) == [5, 10, 15, 20]
    old = one(4.0, t=-20.0, end=JULY - 365 * DAY)
    assert temperatures(Consumption([basis, old], P, TZ))[0] == -20
    for i in range(3):
        held(monkeypatch, uncertain=i)
        assert Consumption([basis], P, TZ).usual(JULY) == (), i
    assert Consumption([], P, TZ).usual(JULY) == ()


@pytest.mark.parametrize(
    ("known", "unknown", "missing"),
    [(0, 19, False), (0, 20, True), (19, 0, False), (19, 1, True), (20, 9, False)],
)
def test_temperature_missing(known: int, unknown: int, missing: bool) -> None:
    """T-LOG-18: LOG-17.3: only if there are enough intervals without one."""
    data = [one(4.0, t=9.0, end=JULY - i - 1) for i in range(known)]
    data += [one(4.0, t=None, end=JULY - DAY - i) for i in range(unknown)]
    model = Consumption(data, P, TZ)
    assert model.temperature_missing(JULY) is missing
    assert not model.temperature_missing(JULY - DAY * 60)  # an earlier month


# ---------------------------------------------------------------- change


@pytest.fixture
def fixed(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The fit gives b = 0.2 alone, with a scatter that a test may change.

    A section of 20 km then has the standard error `sigma()`.
    """
    scatter = [1.0]
    monkeypatch.setattr(
        Consumption,
        "_fit",
        lambda *_: ([0.0, 0.0, 0.2, 0.0], [0.01, 0.001, 0.004, 1.0], scatter[0]),
    )
    return scatter


SIGMA = math.hypot(0.4 * P, 0.15 * 0.2 * 20)


def past(n: int = 20, t: float | None = 20.0) -> list[Section]:
    """A basis in June with one interval per section, without a deviation."""
    return [one(4.0, t=t, end=JULY - 1 - i, start=JULY - DAY) for i in range(n)]


def later(*z: float, t: float | None = 20.0) -> list[Section]:
    """One section a day from 1 July on, with these deviations."""
    return [
        one(4.0 + x * SIGMA, t=t, end=JULY + (i + 1) * DAY, start=JULY + i * DAY)
        for i, x in enumerate(z)
    ]


@pytest.mark.parametrize(
    ("z", "scatter", "found"),
    [  # each adds |z| - 0.5; found is (more, begin, detected) in days
        ((5.5, 5.49), 1.0, None),
        ((5.5, 5.5), 1.0, None),  # exactly 10
        ((5.5, 5.51), 1.0, (True, 0, 2)),
        ((-5.5, -5.51), 1.0, (False, 0, 2)),
        ((8.25, 8.25), 1.5, None),  # 5.5 each by a scatter of 1.5
        ((8.27, 8.27), 1.5, (True, 0, 2)),
        ((0.5, 0.5, 11.0), 1.0, (True, 2, 3)),  # still 0 before the third
        ((3.0, -3.0, 6.0, 6.0), 1.0, (True, 2, 4)),  # back to 0 in between
        ((3.0, 0.0, 6.0, 3.5), 1.0, (True, 0, 4)),
        ((3.0, -2.0, 6.0, 5.4), 1.0, (True, 0, 4)),  # 2.5, 0, 5.5, 10.4
    ],
)
def test_sums(fixed: list, z: tuple, scatter: float, found: tuple | None) -> None:
    """ENE-36.1, 36.2: both sums, the slack, the limit and the begin."""
    fixed[0] = scatter
    model = Consumption([*later(*z), *past()], P, TZ)
    got = [(c.more, (c.begin - JULY) / DAY, (c.detected - JULY) / DAY)
           for c in model.changes(us(2026, 8, 1))]  # fmt: skip
    if z == (3.0, -2.0, 6.0, 5.4):  # the sum fell to 0, so it begins anew
        found = (True, 2, 4)
    assert got == ([] if found is None else [found])


def test_the_limit_itself(fixed: list) -> None:
    """ENE-36.2: a sum at the limit is no change; here both are exactly 0."""
    params = ConsumptionParams(change_slack=0.0, change_limit=0.0)
    model = Consumption([*past(), *later(0.0)], P, TZ, params)
    assert model.examined and model.changes(us(2026, 8, 1)) == ()


@pytest.mark.parametrize(
    ("basis", "t", "examined"),
    [
        (past(19), 20.0, False),
        (past(20), 20.0, True),
        (past(), None, False),
        (past(), 15.0, True),
        (past(), 14.9, False),  # the basis is warm
        ([*past(15), *past(5, 10.0)], 9.0, True),
        ([*past(15), *past(5, 10.0)], 8.9, False),  # more than 1 °C colder
        ([*past(16), *past(4, 10.0)], 9.0, False),
        ([*past(35), *past(4, 10.0), *past(1, None)], 9.0, False),
    ],
)
def test_not_examined(fixed: list, basis: list, t: float, examined: bool) -> None:
    """ENE-36.3: too few intervals, no temperature, cold never seen before."""
    model = Consumption([*basis, *later(11.0, t=t)], P, TZ)
    assert model.examined is examined
    assert len(model.changes(us(2026, 8, 1))) == examined
    # The sums stay as they are, and the last section decides `examined`.
    model = Consumption(
        [*basis, *later(6.0, 9.0, 6.0)[::2], *later(0.0, 9.0, t=t)[1:]], P, TZ
    )
    # A report ends the examination until there is a new basis.
    assert model.examined is (len(basis) >= 20 and not examined)
    if len(basis) >= 20:
        begin, detected = [(c.begin, c.detected) for c in
                           model.changes(us(2026, 8, 1))][0]  # fmt: skip
        assert (begin, detected) == (JULY, JULY + (2 if examined else 3) * DAY)


def test_temperature_of_a_section() -> None:
    """ENE-36.3: the mean by distance, unknown if one trip has none."""
    drives = Drive(30.0, 10.0), Drive(10.0, 2.0)
    section = Section(0, 1, (Interval(1.0, drives[:1]), Interval(1.0, drives[1:])))
    assert section.temperature == 8.0
    unknown = Interval(1.0, (Drive(5.0, None),))
    assert Section(0, 1, (*section.intervals, unknown)).temperature is None


@pytest.mark.parametrize("since", [19, 20])
def test_after_a_change(
    fixed: list, since: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENE-35.5, 36.4, 36.5: one report, a new basis from its begin on."""
    august, september = us(2026, 8, 1), us(2026, 9, 1)
    data = [*past(20), *later(*[11.0] * since)]
    data.append(one(4.0, end=august + DAY))
    model = Consumption(data, P, TZ)
    assert len(model.changes(september)) == 1
    # July keeps its basis; August has the new one only with 20 intervals.
    assert [model.model(m).intervals for m in (JULY, august)] == [
        20, 20 if since == 20 else 39
    ]  # fmt: skip
    assert model.model(september).intervals == since + 1
    assert model.examined is (since == 20)
    # The size: from the first model on the sections since the begin.
    months = {august: 0.22, september: 0.24}
    real = Consumption._of

    def of(self: Consumption, month: int) -> Any:
        fit = real(self, month)
        base = replace(fit.model.base, value=months.get(month, 0.2))
        return fit._replace(model=replace(fit.model, base=base))

    monkeypatch.setattr(Consumption, "_of", of)
    (known,) = model.changes(september)
    ratio = 1.1 if since == 20 else 1.2
    assert known.size == pytest.approx(ratio - 1)
    share = 0.004 / (0.2 * ratio), 0.004 / 0.2
    assert known.uncertainty == pytest.approx(ratio * math.hypot(*share))
    (young,) = model.changes(september - 1 if since == 19 else august - 1)
    assert (young.size, young.uncertainty) == (None, None)


def test_basis_after_two_changes(fixed: list) -> None:
    """ENE-35.5, 36.2, 36.4: the second one counts once it has a basis."""
    august, september = us(2026, 8, 1), us(2026, 9, 1)

    def after(n: int, *z: float) -> Consumption:
        second = [
            one(4.0 + x * SIGMA, end=august + (i + 1) * DAY, start=august + i * DAY)
            for i, x in enumerate(z)
        ]
        return Consumption([*past(), *later(*[11.0] * n), *second], P, TZ)

    # Both sums begin anew: 10 is no change, 10.1 is one, more and less.
    for z, begins in ((10.5, []), (-10.5, []), (10.6, [0]), (-10.6, [0])):
        found = after(25, z).changes(september)[1:]
        assert [(c.begin - august) // DAY for c in found] == begins, z
        assert all(c.more is (z > 0) for c in found)
    for n, used in ((19, 25 + 19), (20, 20)):
        model = after(25, *[-11.0] * n)
        assert [c.more for c in model.changes(september)] == [True, False]
        assert model.model(august).intervals == 25
        assert model.model(september).intervals == used  # not the 20 of June


def test_usual_consumption_after_a_change(fixed: list) -> None:
    """T-LOG-18: LOG-17.5: a trip before the change is not in the basis."""
    data = [*past(10, t=-20.0), *past(10), *later(*[11.0] * 20)]
    data += [one(4.0, t=t, end=JULY + 25 * DAY, start=JULY + 24 * DAY) for t in (5, 25)]
    model = Consumption(data, P, TZ)
    assert temperatures(model)[0] == -20
    assert temperatures(model, us(2026, 8, 1)) == [5, 10, 15, 20, 25]


def test_change_detected_as_the_month_begins(fixed: list) -> None:
    """ENE-35.5: the new basis is for months that begin after the detection."""
    august = us(2026, 8, 1)
    many = [one(4.0 + 0.3 * SIGMA, end=JULY + i + 1, start=JULY + i) for i in range(20)]
    for off, used in ((-1, 21), (0, 40)):
        last = one(4.0 + 11 * SIGMA, end=august + off, start=JULY)
        model = Consumption([*past(), *many, last], P, TZ)
        (change,) = model.changes(august)
        assert (change.begin, change.detected) == (JULY, august + off)
        assert model.model(august).intervals == used


def test_size_without_a_model_at_the_begin(fixed: list) -> None:
    """ENE-36.5: with fewer than 20 intervals at the begin it stays unknown."""
    may = [one(4.0, end=us(2026, 5, 20) + i) for i in range(12)]
    june = [one(4.0 + x * SIGMA, end=us(2026, 6, 20) + i * DAY) for i, x in
            enumerate([0.0] * 8)]  # fmt: skip
    # Unexamined sections before: the sum begins with the first examined one.
    data = [*may, *june, *later(*[11.0] * 20)]
    data[20] = replace(data[20], start=us(2026, 6, 30))
    (change,) = Consumption(data, P, TZ).changes(us(2026, 9, 1))
    assert (change.begin, change.size) == (us(2026, 6, 30), None)


# -------------------------------------------------------------- simulated


@pytest.mark.parametrize(
    ("days", "a", "g", "known"),
    [
        (90, 0.05, 0.03, 0),
        (90, 0.2, 0.015, 0),
        (365, 0.05, 0.03, 0),
        (365, 0.2, 0.015, 0),
        (365, 0.0, 0.0, 0),
        (730, 0.05, 0.03, 365),  # temperatures only in the second year
    ],
)
def test_simulated_fit(days: int, a: float, g: float, known: int) -> None:
    """T-ENE-23: ENE-35.3, 35.4: the truth lies within the uncertainty."""
    share = [0, 0, 0]
    square = [0.0, 0.0, 0.0]
    vehicles = 60
    for seed in range(vehicles):
        data = sections(drive(seed, days, a, g), known * 24.0)
        model = Consumption(data, P, TZ, ConsumptionParams(model_window=900 * DAY))
        got = model.model(at((days + 31) * 24))
        for i, (x, e, true) in enumerate(
            zip(abg(got), errors(got), (a, g, 0.18), strict=True)
        ):
            share[i] += abs(x - true) <= 2 * e
            square[i] += ((x - true) / e) ** 2 / vehicles
        assert got.base.learned
        assert got.cold.learned or days == 90
    assert min(share) >= 0.9 * vehicles, share
    # Held at 0, a and g are closer to a truth of 0 than their uncertainty says.
    spread = [math.sqrt(x) for x in square]
    assert max(spread) <= 1.2 and min(spread if a else spread[2:]) >= 0.7, spread


def test_simulated_without_temperatures() -> None:
    """T-ENE-23: ENE-35.5: always unknown: b is found, g stays `uncertain`."""
    for seed in range(10):
        model = Consumption(sections(drive(seed, 365), math.inf), P, TZ)
        got = model.model(at(366 * 24))
        assert got.base.learned and not got.cold.learned
        assert got.base.value == pytest.approx(0.18, abs=0.015)
        assert not model.examined


VEHICLES = 60


@pytest.mark.parametrize(
    ("kind", "most", "least", "soon"),
    [  # vehicles with a report, at most and at least, and within 90 days
        ({}, 0.05, 0, 0),
        ({"scatter": 0.25}, 0.05, 0, 0),
        ({"cold_share": 0.005}, 0.05, 0, 0),
        ({"changes": ((400, 1.15),)}, 1, 0.9, 0.9),
        ({"changes": ((400, 0.85),)}, 1, 0.9, 0.9),
        ({"changes": ((400, 1.08),)}, 1, 0.65, 0),
        ({"changes": ((400, 1.15),), "rate": 1.0}, 1, 0.85, 0),
        ({"changes": ((400, 0.85),), "rate": 1.0}, 1, 0.85, 0),
    ],
)
def test_simulated_change(
    kind: dict[str, Any], most: float, least: float, soon: float
) -> None:
    """T-ENE-24: ENE-36.1 to 36.5 on vehicles over two years."""
    changed = kind.get("changes")
    first, sizes, extra = [], [], 0
    for seed in range(VEHICLES):
        model = Consumption(sections(drive(seed, 730, **kind)), P, TZ)
        found = model.changes(at(730 * 24))
        extra += len(found) > (1 if changed else 0)
        if not changed or not found:
            continue
        factor = changed[0][1]
        assert found[0].more is (factor > 1)
        assert found[0].detected >= at(400 * 24)
        first.append(found[0])
        if found[0].size is not None:
            error = abs(found[0].size - (factor - 1))
            sizes.append(error <= 2 * found[0].uncertainty)
    assert extra <= 0.05 * VEHICLES  # no false and no repeated report
    if not changed:
        return
    assert least * VEHICLES <= len(first) <= most * VEHICLES
    days = [(c.detected - T0) / DAY - 400 for c in first]
    assert sum(d <= 90 for d in days) >= soon * VEHICLES
    begins = [abs((c.begin - T0) / DAY - 400) for c in first]
    assert sum(d <= 30 for d in begins) > 0.6 * len(first)
    assert sum(sizes) >= 0.8 * len(sizes) > 0.7 * len(first)


def test_simulated_second_change() -> None:
    """T-ENE-24: ENE-36.4: both are reported, in the right order."""
    right = 0
    for seed in range(20):
        data = drive(seed, 730, changes=((250, 1.15), (500, 1.0)))
        found = Consumption(sections(data), P, TZ).changes(at(730 * 24))
        right += [c.more for c in found] == [True, False]
    assert right >= 18


# ----------------------------------------------------------------- tyres


@pytest.mark.parametrize(
    ("tyres", "winter"),
    [  # one letter for each of 9, 10, 11, 19, 20 and 21
        ((), "------"),
        (((10, True), (20, False)), "-www--"),
        (((10, False), (20, True)), "w---ww"),  # before the first: the other kind
        (((10, True), (20, True)), "-wwwww"),  # the same kind twice
    ],
)
def test_tyres_at_a_time(tyres: tuple, winter: str) -> None:
    """T-ENE-28: ENE-39.2: exactly at the marker already the new ones."""
    got = [winter_tyres(tyres, at) for at in (9, 10, 11, 19, 20, 21)]
    assert "".join("-w"[w] for w in got) == winter


def test_without_a_marker() -> None:
    """T-ENE-28: ENE-39.3: the numbers of 0.3.3, to the last bit."""
    r = random.Random(7)
    data = [
        Section(JULY - (13 - i) * DAY, JULY - (12 - i) * DAY, tuple(
            Interval(r.uniform(2, 8), (Drive(r.uniform(9, 40), r.uniform(-9, 25)),))
            for _ in range(3)
        ))
        for i in range(12)
    ]  # fmt: skip
    model = Consumption(data, P, TZ)
    got = model.model(JULY)
    assert got.start.value == 0.18911356438174162
    assert got.cold.value == 0.0201015687764804
    assert got.base.value == 0.20603885449790799
    assert got.start.uncertainty == 0.09910283855458457
    assert got.cold.uncertainty == 0.018172072464263007
    assert got.base.uncertainty == 0.019158145186313875
    assert model.start_km(JULY, Drive(7.0, 3.0)) == 2.088598243997109
    assert model.tyre_share(JULY, Drive(7.0, 3.0)) == 1


@pytest.mark.parametrize(
    ("n", "seed", "truth", "free"),
    [  # a, g, scatter, share of winter tyres, d, b
        (4, 1, (0.1, 0.02, 0.5, 0.5, 0.01, 0.18), (0, 1, 2, 3)),  # n - 4 = 0
        (5, 0, (0.1, 0.02, 1.5, 0.5, 0.01, 0.18), (0, 1, 2, 3)),
        (19, 0, (0.1, 0.02, 0.1, 0.5, -0.03, 0.18), (0, 1, 2, 3)),  # d below 0
        (19, 12, (-0.5, -0.05, 0.1, 0.5, 0.02, 0.18), (0, 2, 3)),  # g first
        (19, 0, (-0.7, 0.12, 0.02, 0.5, 0.02, 0.18), (1, 2, 3)),
        (19, 0, (-0.5, -0.05, 0.1, 0.5, 0.02, 0.18), (2, 3)),
        (19, 5, (0.1, 0.02, 0.1, 0.5, -0.05, 0.01), (0, 1, 2)),  # b + d below 0
        (19, 13, (0.1, 0.02, 0.1, 0.5, 0.2, -0.05), (0, 1, 2)),  # b below 0
        (19, 0, (0.1, 0.02, 0.1, 0.0, 0.02, 0.18), (0, 1, 2)),  # one kind only
        (19, 0, (0.1, 0.02, 0.1, 1.0, 0.02, 0.18), (0, 1, 2)),
    ],
)
def test_fit_with_tyres(n: int, seed: int, truth: tuple, free: tuple) -> None:
    """T-ENE-28: ENE-39.4, 39.5: d, when it is left out, and both kinds."""
    data = made(n, seed, *truth)
    values, uncertain, s = direct(data, free, (0, 1, 2, 3) if 3 in free else free)
    fit = Consumption(data, P, TZ)._of(JULY)
    assert fit.values == pytest.approx(values, abs=1e-9)
    assert [x != 0 for x in fit.values] == [i in free for i in range(4)]
    assert fit.scatter == pytest.approx(s)
    summer, winter = fit.per_km(False), fit.per_km(True)
    assert (summer.value, winter.value) == pytest.approx(
        (values[2], values[2] + values[3])
    )
    if 3 in free:
        both = uncertain[2], uncertain[4]
    else:  # that of the kind driven, the other one 0.02 kWh/km worse
        both = uncertain[2], math.hypot(uncertain[2], 0.02)
        if truth[3] == 1:
            both = both[::-1]
    assert (summer.uncertainty, winter.uncertainty) == pytest.approx(both, abs=1e-9)


def test_start_values_with_tyres() -> None:
    """T-ENE-28: ENE-39.5, 35.7: without a basis, or with b below 0 at last."""
    kinds = [Drive(200.0, 20.0, 1, w) for w in (False, True)]
    low = [Section(0, JULY - 1, (Interval(-6.0, tuple(kinds)),) * 30)]
    for data in ([], low):
        fit = Consumption(data, P, TZ)._of(JULY)
        assert fit.values == pytest.approx((*START, 0.0))
        got = [(c.value, c.uncertainty) for c in map(fit.per_km, (False, True))]
        assert got == [(0.2, 0.05), (0.2, pytest.approx(math.hypot(0.05, 0.02)))]


def worn(
    monkeypatch: pytest.MonkeyPatch, summer: float, winter: float, d: float = 0.009
) -> None:
    """The fit gives a = 0.1, g = 0.03, b = 0.18 and d, with these errors."""
    fit = [0.1, 0.03, 0.18, d], [0.001, 0.001, summer, winter], 1.0
    monkeypatch.setattr(Consumption, "_fit", lambda *_: fit)


BOTH = Section(
    JULY - 2 * DAY, JULY - DAY,
    tuple(Interval(4.0, (Drive(20.0, t, 1, t < 10),)) for t in (0.0, 20.0) * 10),
)  # fmt: skip


@pytest.mark.parametrize(("summer", "winter"), [(0.001, 0.1), (0.1, 0.001)])
def test_the_tyres_of_a_trip(
    summer: float, winter: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ENE-28: ENE-39.6: value, state and weight are those of its tyres."""
    worn(monkeypatch, summer, winter)
    # Winter tyres since long: the time of the month decides nothing here.
    model = Consumption([BOTH], P, TZ, tyres=((T0, True),))
    old, new = Drive(30.0, 10.0), Drive(30.0, 10.0, 1, True)
    known = summer < winter
    assert model.expected(JULY, old) == (pytest.approx(5.65) if known else None)
    assert model.expected(JULY, new) == (None if known else pytest.approx(5.92))
    assert model.start_km(JULY, old) == model.start_km(JULY, new)
    assert model.start_km(JULY, new) == pytest.approx(0.25 / 0.18)
    assert model.tyre_share(JULY, old) == 1
    assert model.tyre_share(JULY, new) == pytest.approx(1.05)


def test_limit_of_the_state_with_tyres(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-ENE-28: ENE-39.6: at most 5 % of the value for the tyres themselves."""
    for off, learned in ((-1e-6, True), (0, True), (1e-6, False)):
        worn(monkeypatch, 1.0, 0.05 * 0.2 + off, d=0.02)
        fit = Consumption([BOTH], P, TZ)._of(JULY)
        assert fit.per_km(True).learned is learned


def test_the_tyres_of_a_month(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-ENE-28: ENE-39.7: those at its end, in the running month those of now."""
    worn(monkeypatch, 0.001, 0.002)
    august, september = us(2026, 8, 1), us(2026, 9, 1)
    now = us(2026, 9, 20)
    for change, expected in (  # June to September
        (august - 1, [0.18, 0.189, 0.189, 0.189]),
        (august, [0.18, 0.18, 0.189, 0.189]),
        (now, [0.18, 0.18, 0.18, 0.189]),
        (now + 1, [0.18, 0.18, 0.18, 0.18]),
    ):
        model = Consumption([BOTH], P, TZ, tyres=((change, True),))
        history = model.history(now)
        assert [m.base.value for m in history] == pytest.approx(expected), change
        assert model.model(now) == history[-1]
        assert model.model(now).base.uncertainty == (0.002 if change <= now else 0.001)
        assert model.model(change - 1).base.value == 0.18
        # 10 km at 20 °C: 1 kWh/100 km for the start, 18 or 18.9 for the way
        use = [dict(model.usual(at)[1].points)[20.0] for at in (change - 1, change)]
        assert use == pytest.approx([19, 19.9])
        assert history[1:3] == model.history(september + DAY)[1:3]
    # The curve is unknown while the tyres of now are.
    worn(monkeypatch, 0.001, 0.1)
    model = Consumption([BOTH], P, TZ, tyres=((now, True),))
    assert model.usual(now - 1) and model.usual(now) == ()


@pytest.mark.parametrize("marked", [False, True])
def test_tyres_are_no_change(marked: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """T-ENE-28: ENE-39.6, 39.8: judged by its own tyres; the basis goes on."""
    worn(monkeypatch, 0.001, 0.001, d=0.09)
    change = JULY + DAY
    trips = [
        Section(change + i * DAY, change + (i + 1) * DAY,
                (Interval(5.5, (Drive(20.0, 20.0, 1, marked),)),))
        for i in range(8)
    ]  # fmt: skip
    model = Consumption([BOTH, *trips], P, TZ, tyres=((change, True),) * marked)
    assert model.examined is marked
    assert len(model.changes(us(2026, 8, 1))) == (not marked)
    if marked:
        assert model.model(us(2026, 8, 1)).intervals == 28


@pytest.mark.parametrize(("km", "size"), [(19.0, 0.0), (21.0, 0.3)])
def test_size_with_tyres(km: float, size: float) -> None:
    """T-ENE-28: ENE-39.8: for the tyres that drove more in the new basis.

    Only the winter tyres need 30 % more here, which shows whose size it is.
    """

    def part(first: int, n: int, factor: float) -> list[Section]:
        return [
            Section(first + i * DAY, first + (i + 1) * DAY, tuple(
                Interval(0.2 * x * f, (Drive(x, 20.0, 1, w),))
                for x, f, w in ((400.0, 1.0, False), (20 * km, factor, True))
            ))
            for i in range(n)
        ]  # fmt: skip

    data = [*part(JULY - 20 * DAY, 20, 1.0), *part(JULY, 25, 1.3)]
    model = Consumption(data, P, TZ, tyres=((JULY - 20 * DAY, True),))
    (change,) = model.changes(us(2026, 8, 1))
    assert (change.more, change.begin) == (True, JULY)
    assert change.size == pytest.approx(size, abs=0.03)


WINTERS = ((245, 396), (610, 761))  # from November to March


def test_simulated_tyres() -> None:
    """T-ENE-28: ENE-39.4 to 39.6: 5 % more on winter tyres, each trip known.

    Compared is the expected energy of all trips of 30 days, from 60 days
    after the first change on.
    """
    error = [0.0, 0.0]
    states = []
    vehicles, start = 40, 245 + 60
    for seed in range(vehicles):
        trips = drive(seed, 640, winters=WINTERS, tyre=1.05)
        true = [t for t in trips if start <= t.start / 24 < start + 30]
        cold = [max(0.0, 15 - t.temperature) for t in true]
        energy = sum(0.05 + 0.03 * c + 0.189 * t.km
                     for t, c in zip(true, cold, strict=True))  # fmt: skip
        for k, tyres in enumerate((True, False)):
            model = Consumption(
                sections(trips, tyres=tyres), P, TZ,
                tyres=markers(WINTERS) if tyres else (),
            )  # fmt: skip
            when = at(start * 24)
            fit = model._of(model._month(when))
            got = sum(model._energy(fit, Drive(t.km, t.temperature, 1, tyres))
                      for t in true)  # fmt: skip
            error[k] += abs(got / energy - 1) / vehicles
            if tyres:
                second = model._of(model._month(at(640 * 24)))
                states.append((
                    model.model(at(244 * 24)).base.learned,
                    model.model(at(246 * 24)).base.learned,  # just changed
                    fit.model.start.learned and fit.model.cold.learned,
                    second.per_km(False).learned and second.per_km(True).learned,
                ))  # fmt: skip
    assert error[0] < 0.75 * error[1], error
    known = [sum(x) / vehicles for x in zip(*states, strict=True)]
    assert known[1] == 0 and min(known[0], *known[2:]) >= 0.9, known


@pytest.mark.parametrize(
    ("kind", "days", "ratio"),
    [
        ({"tyre": 1.05}, None, None),
        ({"tyre": 1.05, "cold_share": 0.005}, None, 0.25),
        ({"tyre": 1.05}, 230, None),  # 15 % more shortly before the change
        ({"tyre": 1.05}, 265, None),  # and after it
    ],
)
def test_simulated_change_with_tyres(
    kind: dict[str, Any], days: int | None, ratio: float | None
) -> None:
    """T-ENE-28: ENE-39.6, 39.8, 36.5: a change is found, tyres are none."""
    found, bare, sizes = 0, 0, []
    for seed in range(VEHICLES):
        change = () if days is None else ((days, 1.15),)
        trips = drive(seed, 730, winters=WINTERS, changes=change, **kind)
        model = Consumption(sections(trips), P, TZ, tyres=markers(WINTERS))
        changes = model.changes(at(730 * 24))
        found += bool(changes)
        if ratio:
            plain = Consumption(sections(trips, tyres=False), P, TZ)
            bare += bool(plain.changes(at(730 * 24)))
        if days and changes:
            assert changes[0].more
            if changes[0].size is not None:
                error = abs(changes[0].size - 0.15)
                sizes.append(error <= 2 * changes[0].uncertainty)
    if days:
        assert found >= 0.9 * VEHICLES, found
        assert sum(sizes) >= 0.8 * len(sizes) > 0.7 * found, (sum(sizes), len(sizes))
    elif ratio:
        assert bare > 0.25 * VEHICLES and found <= ratio * bare, (found, bare)
    else:
        assert found <= 0.05 * VEHICLES, found
