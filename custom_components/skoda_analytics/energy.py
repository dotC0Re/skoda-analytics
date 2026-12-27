"""Energy balance as a chain in time (ENE-26, ENE-27, ENE-29, ENE-40; D-51 to D-53).

Pure computation: no Home Assistant, no SQLite, no I/O. All energies are
percentage points of the SoC; the caller converts kWh with the capacity.

An `Anchor` limits the battery energy at one time to a band. Between two
neighbouring anchors lies an interval of one or more `Item`s: what a trip, a
parking or a charge takes from the battery (a charge is negative). Neighbours
only add up, so one forward and one backward pass give the exact ranges, and
the point values follow from one common factor per run.

Interpretations of `docs/spec-0.3.md` made here:

* ENE-29.2 works on whole intervals: if the nearest trip or charge shares its
  interval with other items, no anchor separates them, and all are unknown.
* ENE-29.4: only a charge with a range of its own from the SoC can lose its
  narrowing by the wallbox; a bridged charge known from the wallbox alone has
  nothing to fall back to.

and of `docs/spec-0.4.md`:

* ENE-40.4: what a contradiction of a series has left out stays out, also for
  a later series that shares an interval with it.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

INF: Final = float("inf")
# Rounding of the arithmetic, in points; far below everything that is shown.
EPS: Final = 1e-6
_BIG: Final = 1e7  # stands for a missing limit in the point values

TRIP: Final = "trip"
UNEXPLAINED: Final = "unexplained"
PARKING: Final = "parking"
CHARGE: Final = "charge"

WALLBOX: Final = "wallbox"
RECEIPT: Final = "receipt"

Band = tuple[float, float]
Sources = frozenset[str]
NO_SOURCE: Final[Sources] = frozenset()
# What is left out, one after the other, to remove a contradiction (ENE-40.4).
_DOUBTS: Final = (
    frozenset({RECEIPT}),
    frozenset({WALLBOX}),
    frozenset({RECEIPT, WALLBOX}),
)


@dataclass(frozen=True, slots=True)
class Anchor:
    """A time at which the battery energy lies in [lo, hi] (ENE-23)."""

    lo: float
    hi: float
    shown: float  # the displayed value, nearest point for a fixed end (27.1)


@dataclass(frozen=True, slots=True)
class Item:
    """What a trip, parking or charge takes from the battery (ENE-24).

    `weight` is the share in the distribution (27.2), 0 for a charge.
    `wallbox` and `receipt` are the ranges by the wallbox and by a receipt,
    which narrow [lo, hi] (28.1, 40.3).
    """

    kind: str
    lo: float
    hi: float
    weight: float = 0.0
    wallbox: Band | None = None
    receipt: Band | None = None


@dataclass(slots=True)
class Solution:
    """Ranges and point values per interval and item; None is "unknown".

    `reach` holds per anchor the energies reachable from the left and from
    the right, None inside a conflict (for the ranges of sums, 30.3).
    `runs` are the anchor pairs between which energy was distributed.
    `limits` are those that applied, `left_out` the sources of an item that
    did not take part in them (29.4, 40.4).
    """

    ranges: list[list[Band | None]]
    values: list[list[float | None]]
    reach: list[tuple[Band, Band] | None]
    runs: list[tuple[int, int]] = field(default_factory=list)
    conflict: set[int] = field(default_factory=set)  # intervals
    limits: list[list[Band]] = field(default_factory=list)
    left_out: dict[tuple[int, int], Sources] = field(default_factory=dict)
    conflicts: int = 0

    @property
    def source_conflict(self) -> set[tuple[int, int]]:
        """The items (interval, index) with a source that contradicts."""
        return set(self.left_out)


def _steps(limits: Sequence[Sequence[Band]]) -> list[Band]:
    return [(sum(lo for lo, _ in it), sum(hi for _, hi in it)) for it in limits]


def _forward(
    anchors: Sequence[Anchor], steps: Sequence[Band], first: int, last: int
) -> tuple[list[Band], int | None]:
    """Energies reachable from the left; the anchor without any, or None."""
    out = [(anchors[first].lo, anchors[first].hi)]
    if out[0][0] > out[0][1] + EPS:
        return out, first + 1  # rules that contradict each other (ENE-23.5)
    for a in range(first, last):
        (p, q), (lo, hi) = out[-1], steps[a]
        left, right = max(anchors[a + 1].lo, p - hi), min(anchors[a + 1].hi, q - lo)
        if left > right + EPS:
            return out, a + 1
        out.append((left, right) if left <= right else (right, right))
    return out, None


def _backward(
    anchors: Sequence[Anchor], steps: Sequence[Band], first: int, last: int
) -> list[Band]:
    out = [(anchors[last].lo, anchors[last].hi)]
    for a in range(last - 1, first - 1, -1):
        (p, q), (lo, hi) = out[-1], steps[a]
        left, right = max(anchors[a].lo, p + lo), min(anchors[a].hi, q + hi)
        out.append((left, right) if left <= right else (right, right))
    return out[::-1]


def solve(
    anchors: Sequence[Anchor],
    intervals: Sequence[Sequence[Item]],
    ends: Iterable[int] = (),
    values: bool = True,
) -> Solution:
    """Ranges (ENE-26), point values (ENE-27) and conflicts (ENE-29).

    `ends` are further anchors at which a run ends (25.6), besides those of
    the charges and of the chain itself. Without `values` only ranges and
    conflicts are computed; they do not depend on the weights.
    """
    n = len(intervals)
    out = Solution(
        [[None] * len(it) for it in intervals],
        [[None] * len(it) for it in intervals],
        [None] * (n + 1),
    )
    barred: dict[tuple[int, int], Sources] = {}  # by a conflict (29.4)
    out.limits, out.left_out = _limits(intervals, range(n), barred, NO_SOURCE)
    steps = _steps(out.limits)
    parts: list[tuple[int, int]] = []
    first = 0
    while first < n:
        _, bad = _forward(anchors, steps, first, n)
        if bad is None:
            parts.append((first, n))
            break
        start = bad - 1  # the shortest series without a solution (29.1)
        while _forward(anchors, steps, start, bad)[1] is None:
            start -= 1
        if _without_sources(anchors, intervals, steps, (start, bad), barred, out):
            continue
        out.conflicts += 1
        left, right = start - 1, bad
        while left > first and not _moves(intervals[left]):
            left -= 1
        while right < n - 1 and not _moves(intervals[right]):
            right += 1
        left = max(left, first)
        out.conflict.update(range(left, min(right, n - 1) + 1))
        if left > first:
            parts.append((first, left))
        first = right + 1
    for part in parts:
        _solve_part(anchors, intervals, steps, part, set(ends), values, out)
    return out


def _moves(interval: Sequence[Item]) -> bool:
    """Whether the interval holds a trip or a charge (29.2)."""
    return any(item.kind != PARKING for item in interval)


def narrow(item: Item, without: Sources = NO_SOURCE) -> tuple[Band, Sources]:
    """The limits of an item by all its sources, and those left out (40.3, 40.4)."""
    if item.wallbox is None and item.receipt is None:
        return (item.lo, item.hi), NO_SOURCE
    given = {
        name: band
        for name, band in ((WALLBOX, item.wallbox), (RECEIPT, item.receipt))
        if band is not None
    }
    for doubt in (NO_SOURCE, *_DOUBTS):
        used = [band for name, band in given.items() if name not in doubt | without]
        if not used:
            break
        lo = max(item.lo, *(band[0] for band in used))
        hi = min(item.hi, *(band[1] for band in used))
        if lo <= hi + EPS:
            return (lo, max(lo, hi)), (doubt | without) & given.keys()
    return (item.lo, item.hi), frozenset(given)


def _limits(
    intervals: Sequence[Sequence[Item]],
    part: range,
    barred: Mapping[tuple[int, int], Sources],
    doubt: Sources,
) -> tuple[list[list[Band]], dict[tuple[int, int], Sources]]:
    """The limits of the intervals in `part`, and the sources left out."""
    limits: list[list[Band]] = []
    left_out = {}
    for a in part:
        limits.append([])
        for i, item in enumerate(intervals[a]):
            band, without = narrow(item, barred.get((a, i), NO_SOURCE) | doubt)
            limits[-1].append(band)
            if without:
                left_out[a, i] = without
    return limits, left_out


def _without_sources(
    anchors: Sequence[Anchor],
    intervals: Sequence[Sequence[Item]],
    steps: list[Band],
    series: tuple[int, int],
    barred: dict[tuple[int, int], Sources],
    out: Solution,
) -> bool:
    """Leave out sources of the series if that removes the conflict (29.4, 40.4).

    One that only another source had contradicted counts again without it.
    """
    start, bad = series
    part = range(start, bad)
    for doubt in _DOUBTS:
        wide, left_out = _limits(intervals, part, barred, doubt)
        found = _forward(anchors[start : bad + 1], _steps(wide), 0, bad - start)
        if found[1] is not None:
            continue
        out.limits[start:bad] = wide
        steps[start:bad] = _steps(wide)
        for a in part:
            for i in range(len(intervals[a])):
                barred[a, i] = barred.get((a, i), NO_SOURCE) | doubt
                out.left_out.pop((a, i), None)
        out.left_out |= left_out
        return True
    return False


def _solve_part(
    anchors: Sequence[Anchor],
    intervals: Sequence[Sequence[Item]],
    steps: Sequence[Band],
    part: tuple[int, int],
    ends: set[int],
    values: bool,
    out: Solution,
) -> None:
    first, last = part
    limits = out.limits
    fwd, _ = _forward(anchors, steps, first, last)
    bwd = _backward(anchors, steps, first, last)
    for a in range(first, last + 1):
        out.reach[a] = (fwd[a - first], bwd[a - first])
    fixed = {first, last} | {a for a in ends if first < a < last}
    for a in range(first, last):
        lo = fwd[a - first][0] - bwd[a + 1 - first][1]
        hi = fwd[a - first][1] - bwd[a + 1 - first][0]
        for i, (u, v) in enumerate(limits[a]):
            others = steps[a][0] - u, steps[a][1] - v
            if len(limits[a]) == 1:  # no rounding, and no inf - inf
                others = 0.0, 0.0
            elif INF in (abs(steps[a][0]), abs(steps[a][1])):
                rest = _steps([[x for j, x in enumerate(limits[a]) if j != i]])
                others = rest[0]
            left, right = max(u, lo - others[1]), min(v, hi - others[0])
            out.ranges[a][i] = (left, max(left, right))
        if any(item.kind == CHARGE for item in intervals[a]):
            fixed |= {a, a + 1}
    if not values:
        return
    at = _fix_ends(anchors, steps, bwd, part, fixed)
    order = sorted(fixed)
    for a, z in zip(order, order[1:], strict=False):
        if any(item.kind == CHARGE for item in intervals[a]):
            if len(intervals[a]) == 1:
                out.values[a][0] = at[a] - at[z]
            continue
        out.runs.append((a, z))
        weighted = [
            [(*limits[k][i], item.weight) for i, item in enumerate(intervals[k])]
            for k in range(a, z)
        ]
        bands = [(anchors[k].lo, anchors[k].hi) for k in range(a + 1, z)]
        out.values[a:z] = distribute(at[a], bands, weighted, at[z])


def _fix_ends(
    anchors: Sequence[Anchor],
    steps: Sequence[Band],
    bwd: Sequence[Band],
    part: tuple[int, int],
    fixed: set[int],
) -> dict[int, float]:
    """Fix the ends in time order, nearest to the displayed value (27.1)."""
    first, last = part
    at: dict[int, float] = {}
    now = (0.0, 0.0)
    for a in range(first, last + 1):
        lo, hi = bwd[a - first]
        if a > first:
            lo = max(lo, now[0] - steps[a - 1][1])
            hi = min(hi, now[1] - steps[a - 1][0])
        if a in fixed:
            at[a] = lo = hi = min(max(anchors[a].shown, lo), hi)
        now = (lo, hi)
    return at


# -- point values: minimum of the sum of u^2 / w (27.2) --------------------

_Curve = list[tuple[float, float]]


def _at(curve: _Curve, k: float) -> float:
    i = bisect_right(curve, (k, INF))
    if i == 0:
        return curve[0][1]
    if i == len(curve):
        return curve[-1][1]
    (a, p), (b, q) = curve[i - 1], curve[i]
    return p + (q - p) * (k - a) / (b - a)


def distribute(
    start: float,
    bands: Sequence[Band],
    items: Sequence[Sequence[tuple[float, float, float]]],
    end: float,
) -> list[list[float]]:
    """Values of the items (lo, hi, weight) of a run between fixed ends.

    Every item takes clip(weight * k, lo, hi) with a common factor k, which
    changes only at an anchor whose band holds. The energy at an anchor is a
    falling piecewise linear function of the factor behind it: `curves`
    carries it to the right, clipped to each band; the values follow from the
    right end backwards. `bands` are those of the inner anchors.
    """
    curve: _Curve = [(0.0, start)]
    curves: list[_Curve] = []
    for a, interval in enumerate(items):
        corners = {
            c / w
            for lo, hi, w in interval
            if w > 0
            for c in (max(lo, -_BIG), min(hi, _BIG))
        }
        factors = sorted({k for k, _ in curve} | corners)
        after = [(k, _at(curve, k) - _take(interval, k)) for k in factors]
        curves.append(after)
        if a < len(bands):
            curve = _clip(after, *bands[a])
    out: list[list[float]] = []
    x = end
    for after, interval in zip(reversed(curves), reversed(items), strict=True):
        k = _factor(after, x)
        values = [min(max(w * k, lo), hi) for lo, hi, w in interval]
        out.append(values)
        x += sum(values)
    return out[::-1]


def _take(interval: Sequence[tuple[float, float, float]], k: float) -> float:
    return sum(min(max(w * k, lo), hi) for lo, hi, w in interval)


def _clip(curve: _Curve, lo: float, hi: float) -> _Curve:
    out: _Curve = []
    for i, (k, x) in enumerate(curve):
        if i:
            j, y = curve[i - 1]
            for c in (hi, lo):  # the curve falls: it meets the upper limit first
                if (y - c) * (x - c) < 0:
                    out.append((j + (k - j) * (y - c) / (y - x), c))
        out.append((k, min(max(x, lo), hi)))
    return out


def _factor(curve: _Curve, x: float) -> float:
    if x >= curve[0][1]:
        return curve[0][0]
    for (a, p), (b, q) in zip(curve, curve[1:], strict=False):
        if q <= x <= p:
            return a if p == q else a + (b - a) * (p - x) / (p - q)
    return curve[-1][0]
