"""Energy chain: ranges, point values and conflicts (T-ENE-09, 17, 19, 29).

All data is synthetic.
"""

from __future__ import annotations

import itertools
import random

import pytest

from custom_components.skoda_analytics.energy import (
    CHARGE,
    INF,
    PARKING,
    TRIP,
    Anchor,
    Item,
    distribute,
    solve,
)

C = 77.0
KWH = C / 100  # one point in kWh


def shown(q: float, below: float = 0.0) -> Anchor:
    return Anchor(q - 0.5 - below, q + 0.5, q)


def trip(km: float, start: float = 0.0) -> Item:
    """A trip with the limits of ENE-24.1."""
    return Item(TRIP, -0.1 * km / KWH, (0.6 * km + 3) / KWH, km + start)


PARK = Item(PARKING, 0.0, 0.1, 0.001)


def kwh(solution_part):
    return [
        None if v is None else round(v * KWH, 3) if isinstance(v, float)
        else tuple(round(x * KWH, 3) for x in v)
        for it in solution_part
        for v in it
    ]  # fmt: skip


def test_example_of_ene_14() -> None:
    """T-ENE-09: ENE-26.1, 26.2 and 27.2 on the example of ENE-05 and ENE-14."""
    km = (1.5, 2.5, 2.0, 4.0)
    ends = Anchor(80, 80, 80), Anchor(78, 78, 78)
    anchors = [ends[0], shown(80), shown(79), shown(79), ends[1]]
    free = [[Item(TRIP, 0.0, INF, d)] for d in km]
    b3 = [[Item(TRIP, 0.0, INF, 0.12 * d + 0.15)] for d in km]
    plain = solve(anchors, free)
    assert kwh(plain.ranges) == [(0, 0.385), (0, 1.155), (0, 0.77), (0.385, 1.155)]
    assert kwh(plain.values) == [0.231, 0.385, 0.308, 0.616]
    assert kwh(solve(anchors, b3).values) == [0.282, 0.385, 0.334, 0.539]
    limited = solve(anchors, [[trip(d)] for d in km])
    assert kwh(limited.ranges) == [
        (-0.15, 0.385), (0, 1.305), (-0.2, 0.77), (0.385, 1.155)
    ]  # fmt: skip
    assert kwh(limited.values) == [0.231, 0.385, 0.308, 0.616]


def test_ranges_equal_an_enumeration() -> None:
    """T-ENE-17: ENE-26.3 and 29.1 against all solutions of integer chains."""
    rnd = random.Random(1)
    solved = unsolvable = 0
    for _ in range(400):
        n = rnd.randint(1, 4)
        anchors = []
        for _ in range(n + 1):
            lo = rnd.randint(0, 5)
            anchors.append(Anchor(lo, lo + rnd.randint(0, 2), lo))
        items = [
            [
                Item(TRIP, lo := rnd.randint(-1, 1), lo + rnd.randint(0, 2), 1)
                for _ in range(rnd.randint(1, 2))
            ]
            for _ in range(n)
        ]
        flat = [i for it in items for i in it]
        found = [[INF, -INF] for _ in flat]
        for u in itertools.product(*(range(int(i.lo), int(i.hi) + 1) for i in flat)):
            left = iter(u)
            drops = [sum(next(left) for _ in it) for it in items]
            for x in range(int(anchors[0].lo), int(anchors[0].hi) + 1):
                at = [x, *(x - s for s in itertools.accumulate(drops))]
                if all(b.lo <= v <= b.hi for b, v in zip(anchors, at, strict=True)):
                    for f, v in zip(found, u, strict=True):
                        f[0], f[1] = min(f[0], v), max(f[1], v)
                    break
        got = solve(anchors, items)
        if found[0][0] == INF:
            unsolvable += 1
            assert got.conflicts
        else:
            solved += 1
            assert not got.conflicts
            assert [list(r) for it in got.ranges for r in it] == found
    assert solved > 50 and unsolvable > 50


def test_point_values_are_the_minimum() -> None:
    """T-ENE-17: ENE-27.1 and 27.2; no feasible exchange lowers the cost."""
    rnd = random.Random(3)
    tried = 0
    for _ in range(250):
        n = rnd.randint(2, 6)
        anchors = []
        for a in range(n + 1):
            m, h = rnd.uniform(0, 5) - a * 0.4, rnd.uniform(0.2, 2)
            anchors.append(Anchor(m - h, m + h * rnd.choice((0.2, 1)), m))
        items = [
            [
                Item(TRIP, lo := rnd.uniform(-1, 0.5), lo + rnd.uniform(0.1, 4),
                     rnd.choice((0.02, 0.5, 2, 10)))
                for _ in range(rnd.choice((1, 1, 2)))
            ]
            for _ in range(n)
        ]  # fmt: skip
        got = solve(anchors, items)
        if got.conflicts:
            continue
        u = [v for it in got.values for v in it]
        flat = [i for it in items for i in it]
        for v, r in zip(u, (r for it in got.ranges for r in it), strict=True):
            assert r[0] - 1e-6 <= v <= r[1] + 1e-6

        def cost(u, flat=flat):
            return sum(v * v / i.weight for v, i in zip(u, flat, strict=True))

        # The first end is the energy nearest to the display from which the
        # rest can be reached; the inner anchors follow from the values.
        x0 = min(max(anchors[0].shown, got.reach[0][1][0]), got.reach[0][1][1])
        end = x0 - sum(u)

        def feasible(v, x0=x0, end=end, anchors=anchors, items=items, flat=flat):
            if any(
                not i.lo - 1e-9 <= y <= i.hi + 1e-9
                for y, i in zip(v, flat, strict=True)
            ):
                return False
            left, x, inner = iter(v), x0, []
            for it in items:
                x -= sum(next(left) for _ in it)
                inner.append(x)
            return abs(x - end) < 1e-6 and all(
                b.lo - 1e-6 <= y <= b.hi + 1e-6
                for b, y in zip(anchors[1:], inner, strict=True)
            )

        assert feasible(u)
        for _ in range(60):
            step = 10 ** rnd.uniform(-4, -1)
            d = [rnd.gauss(0, 1) if rnd.random() < 0.6 else 0.0 for _ in u]
            d[rnd.randrange(len(d))] -= sum(d)
            v = [a + step * b for a, b in zip(u, d, strict=True)]
            if feasible(v):
                tried += 1
                assert cost(v) >= cost(u) - 1e-6
    assert tried > 1000


def test_ends_are_fixed_in_time_order() -> None:
    """ENE-27.1: nearest to the display, compatible with the ends before."""
    charge = Item(CHARGE, -3.0, -2.0)
    anchors = [shown(50), shown(50), Anchor(51.5, 54, 53.9)]
    got = solve(anchors, [[PARK], [charge]])
    assert got.values[1] == [pytest.approx(-3.0)]  # 53.9 is out of reach from 50
    assert sum(got.values[0]) == pytest.approx(0.0)
    # The factor changes only where a band holds.
    assert distribute(10, [(8.5, 9)], [[(0, 9, 1)], [(0, 9, 3)]], 6) == [[1], [3]]
    assert distribute(10, [(7, 8)], [[(0, 9, 1)], [(0, 9, 3)]], 6) == [[2], [2]]
    assert distribute(10, [], [[(0, 0.5, 1), (0, 9, 3)]], 6) == [
        pytest.approx([0.5, 3.5])
    ]
    # An item without weight takes nothing that its limits do not force.
    assert distribute(10, [], [[(0, 9, 0), (0, 9, 3)]], 6) == [pytest.approx([0, 4])]
    # ENE-27.1: compatible means reachable from the whole range in between.
    anchors = [Anchor(10, 10, 10), Anchor(0, 20, 8), Anchor(0, 20, 5)]
    got = solve(anchors, [[Item(TRIP, 0, 2, 1)], [Item(TRIP, 0, 3, 1)]])
    assert got.values == [[pytest.approx(2)], [pytest.approx(3)]]


def _day(wrong: int | None = None) -> tuple[list[Anchor], list[list[Item]]]:
    """Two runs around a charge; `wrong` shifts one display by 25 points."""
    level = [80, 78, 78, 75, 75, 71, 71, 90, 90, 86, 86, 85, 85, 80, 80, 78]
    items = [trip(8), PARK, trip(11), PARK, trip(15), PARK, Item(CHARGE, -INF, INF),
             PARK, trip(15), PARK, trip(5), PARK, trip(18), PARK, trip(8)]  # fmt: skip
    if wrong is not None:
        level[wrong] += 25 if level[wrong] < 74 else -25
    return [shown(q) for q in level], [[i] for i in items]


@pytest.mark.parametrize(
    ("wrong", "unknown"),
    [
        (4, (2, 4)),  # at a departure inside a run: trips before and after
        (3, (0, 4)),  # after parking
        (6, (4, 6)),  # start of the charge
        (7, (6, 8)),  # end of the charge
        (13, (10, 14)),  # the neighbour is the last trip, behind a parking
        (15, (12, 14)),  # the last display
        (0, (0, 2)),  # the first display
    ],
)
def test_wrong_display(wrong: int, unknown: tuple[int, int]) -> None:
    """T-ENE-19: ENE-29.1 to 29.3, 29.5: one wrong value stays local."""
    # Charges are limited by their anchors alone.
    right, (anchors, items) = solve(*_day()), _day(wrong)
    got = solve(anchors, items)
    assert not right.conflicts and got.conflicts == 1
    lo, hi = min(got.conflict), max(got.conflict)
    assert (lo, hi) == unknown
    for a in range(len(items)):
        if lo <= a <= hi:
            assert got.values[a] == [None] and got.ranges[a] == [None]
    kept = [a for a in range(len(items)) if not lo <= a <= hi]
    alone = [
        solve(anchors[:lo + 1], items[:lo]) if lo else None,
        solve(anchors[hi + 1:], items[hi + 1:]) if hi < len(items) - 1 else None,
    ]  # fmt: skip
    values = [v for s in alone if s for v in s.values]
    assert [got.values[a] for a in kept] == values
    ranges = [r for s in alone if s for r in s.ranges]
    assert [got.ranges[a] for a in kept] == ranges
    # Only the anchors of solved intervals are reached.
    assert [r is not None for r in got.reach] == [
        a in kept or a - 1 in kept for a in range(len(anchors))
    ]


def test_shortest_series() -> None:
    """ENE-29.1, 29.2: two intervals without a solution and one neighbour."""
    anchors = [Anchor(q, q, q) for q in (20, 18, 16, 16, 9)]
    anchors[3] = Anchor(0, 20, 16)  # each of the last two fits on its own
    got = solve(anchors, [[Item(TRIP, 0, 2, 1)] for _ in range(4)])
    assert got.conflicts == 1 and got.conflict == {1, 2, 3}
    assert got.values[0] == [pytest.approx(2)]


def test_an_anchor_that_contradicts_itself() -> None:
    """ENE-23.5, 29.1: crossed bounds at the first anchor are a conflict."""
    anchors = [Anchor(50.5, 49.5, 50), shown(50), shown(49), shown(48)]
    got = solve(anchors, [[trip(3)] for _ in range(3)])
    assert got.conflicts == 1 and got.conflict == {0, 1}
    assert got.values[2] != [None]


def test_wallbox_that_contradicts() -> None:
    """ENE-29.4: the wallbox loses its narrowing before a trip gets unknown."""

    def day(boxes, lead=False):
        anchors, items = [shown(65)], []
        if lead:  # a trip before, so that the conflict does not start the chain
            anchors.insert(0, shown(68))
            items.append([trip(10)])
        for k, box in enumerate(boxes):
            q = 65 + 10 * k
            if k:
                items.append([PARK])
                anchors.append(shown(q))
            items.append([Item(CHARGE, -11.0, -9.0, 0.0, box)])
            anchors.append(shown(q + 10))
        items.append([trip(10)])
        anchors.append(shown(65 + 10 * len(boxes) - 3))
        return solve(anchors, items)

    fits, none = (-13.1, -10.7), (-8.9, -5.0)
    assert not day([fits]).source_conflict
    single, pair = day([none]), day([fits, fits])
    assert single.source_conflict == {(0, 0)}  # no intersection at all
    # Each fits on its own, two in a row exceed the display (21 points).
    assert pair.source_conflict == {(0, 0), (2, 0)}
    for got in (single, pair):
        assert got.values[-1] == [pytest.approx(3.0)]
        assert got.ranges[0] == [(pytest.approx(-11), pytest.approx(-9))]
    assert day([fits, fits], lead=True).source_conflict == {(1, 0), (3, 0)}
    # Ranges that only touch still intersect.
    for low, flagged in ((-9.001, False), (-9.0, False), (-8.999, True)):
        assert bool(day([(low, -5.0)]).source_conflict) is flagged
    # A conflict that the wallbox does not explain flags nothing.
    wrong = solve([shown(65), shown(95)], [[Item(CHARGE, -11, -9, 0.0, fits)]])
    assert wrong.conflicts == 1 and not wrong.source_conflict
    # Conflicts are treated from the oldest on: the third keeps its narrowing.
    three = day([fits, fits, fits])
    assert three.source_conflict == {(0, 0), (2, 0)}
    assert three.ranges[4] == [(pytest.approx(-11), pytest.approx(-10.7))]
    for got in (single, pair, three):
        assert not got.conflicts and not got.conflict
        assert all(v is not None for it in got.values for v in it)


def test_missing_limits() -> None:
    """ENE-23.10, 26.4: an open limit stays open and disturbs nothing else."""
    open_charge = Item(CHARGE, -INF, 0.0)
    anchors = [shown(80), shown(90), shown(84)]
    got = solve(anchors, [[trip(20), open_charge], [trip(30)]])
    assert got.ranges[0][0] == (pytest.approx(-2 / KWH), pytest.approx(15 / KWH))
    assert got.ranges[0][1] == pytest.approx((-11 - 15 / KWH, -9 + 2 / KWH))
    assert got.values[0] == [None, None]
    assert got.ranges[1] == [(pytest.approx(5), pytest.approx(7))]
    assert got.values[1] == [pytest.approx(6)]


def test_receipt_that_contradicts() -> None:
    """T-ENE-29: ENE-40.3, 40.4: receipts are left out before the wallbox."""
    fits, none, exact = (-13.1, -10.7), (-8.9, -5.0), (-10.5, -9.5)

    def day(*sources: tuple) -> tuple:
        """Charges of 9 to 11 points in a row by (wallbox, receipt)."""
        anchors, items = [shown(65)], []
        for k, (wallbox, receipt) in enumerate(sources):
            if k:
                items.append([PARK])
                anchors.append(shown(65 + 10 * k))
            items.append([Item(CHARGE, -11.0, -9.0, 0.0, wallbox, receipt)])
            anchors.append(shown(75 + 10 * k))
        got = solve(anchors, items)
        assert not got.conflicts
        letters = [
            "".join(sorted(s[0] for s in got.left_out.get((2 * k, 0), ())))
            for k in range(len(sources))
        ]
        return letters, [got.limits[2 * k][0] for k in range(len(sources))]

    for sources, left_out, limits in (
        # One charge: the intersection of all that is left.
        ([(fits, (-10.9, -5.0))], [""], [(-10.9, -10.7)]),
        ([(None, exact)], [""], [exact]),
        ([(None, none)], ["r"], [(-11, -9)]),
        ([(fits, none)], ["r"], [(-11, -10.7)]),
        ([(fits, exact)], ["r"], [(-11, -10.7)]),  # only against each other
        ([(none, exact)], ["w"], [exact]),
        ([(none, none)], ["rw"], [(-11, -9)]),
        # Two in a row exceed the display if both have at least 10.7 points.
        ([(fits, None), (None, fits)], ["", "r"], [(-11, -10.7), (-11, -9)]),
        ([(None, fits), (None, fits)], ["r", "r"], [(-11, -9)] * 2),
        # Without a receipt that contradicts nothing it is still the wallbox.
        ([(fits, (-20, 0)), (fits, None)], ["w", "w"], [(-11, -9)] * 2),
        # A receipt that only the wrong wallbox contradicted counts again.
        ([(fits, exact), (fits, None)], ["w", "w"], [exact, (-11, -9)]),
        ([(fits, fits), (fits, fits)], ["rw", "rw"], [(-11, -9)] * 2),
    ):
        got = day(*sources)
        assert got == (left_out, [pytest.approx(x) for x in limits]), sources
    # What nothing solves is a conflict, and then nothing was left out for it.
    wrong = solve([shown(65), shown(95)], [[Item(CHARGE, -11, -9, 0.0, fits, exact)]])
    assert wrong.conflicts == 1 and wrong.left_out == {(0, 0): {"receipt"}}


def test_receipts_of_two_series() -> None:
    """T-ENE-29: ENE-40.4: what the first one has left out stays out."""
    fits = (-13.1, -10.7)
    anchors, items = [shown(65)], []
    # The second is in both series; the third has a wrong wallbox.
    for k, sources in enumerate(((None, fits), (None, fits), (fits, None))):
        items += [[Item(CHARGE, -11.0, -9.0, 0.0, *sources)], [PARK]]
        anchors += [shown(75 + 10 * k)] * 2
    got = solve(anchors, items)
    assert got.left_out == {(0, 0): {"receipt"}, (2, 0): {"receipt"}}
    assert got.limits[4] == [(-11, pytest.approx(-10.7))]
