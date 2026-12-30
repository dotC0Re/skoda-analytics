"""Inject single faults into the pure modules and run their tests (T-QAS-04).

One fault at a time, in a temporary copy, never in the working tree: a
comparison at its limit (`<` to `<=`, `==` to `!=`, `in` to `not in`), a sign
(`+` and `-`, `-x` to `+x`), `min` and `max`, `and`, `or`, `not`, or a number.
The tests are `tests/test_<module>.py` or those that `TESTS` names; a fault is
found if they fail or exceed the time limit. Exit code 1 if a fault is not found
and not listed in `EXCEPTIONS` with the reason why it changes no result, or if a
listed one does not exist any more.

From Windows, in the repository root, with the test environment that
`scripts/check.ps1` has built:

    docker run --rm -v "${PWD}:/src:ro" -v skoda-analytics-venv:/venv -w /src
        python:3.14 /venv/bin/python scripts/fault_sample.py --all energy

(one line). Without `--all` a sample of `--sample` faults is drawn with
`--seed`; without module names all pure modules are taken.
"""

from __future__ import annotations

import argparse
import ast
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from queue import Queue

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = Path("custom_components", "skoda_analytics")
PURE = (
    "units", "energy", "segments", "charging", "periods", "spans", "comparison",
    "validation", "estimate", "consumption", "energy_evidence", "drag",
    "balance_rows", "balance_chain", "balance_solve", "balance", "corrections",
)  # fmt: skip
# Modules that are parts of one and share its tests.
TESTS = {f"balance_{part}": "balance" for part in ("rows", "chain", "solve")}
MEMORY = 4 * 1024**3  # per test run, so that a runaway fault cannot take all

# Faults that change no result: module -> source line -> change -> reason.
# The line is the text without indentation, the change as the output shows it.
_EPS = "a difference only at the rounding tolerance of the arithmetic"
_SPEED = "it only decides how many rows are looked at"
_SAME = "both sides are equal where the two conditions differ"
_HELD = "the set already holds both ends of the part"
_CHARGES = "the poll at that moment says that the wallbox charges"
_CHARGE = "no charge is distributed, so its weight counts nowhere"
_SKIP = "it only saves the way through a run without a trip of the period"
_FACTOR = "every factor there gives the same values of the items"
_UNREAD = "no code reads this field"
_SLICE = "a wider slice; the nearest start is one of the two anyway"
_MOVES = "the loop of _bounds moves on to the period of the instant"
_FAR = "it only has to lie beyond any time"
_ASSERT = "it only states what every caller guarantees"
_EMPTY = "a part without duration is dropped afterwards"
_DIGITS = "less than any sensor resolves"
_VERSION = "raised on purpose, together with the mapping"
_GIVEN = "every caller whose result depends on it passes it"
_JUMP = "without a change to both sides the size of the jump decides"
_PASSED = "every column is passed (evidence.read_trips_page)"
_ZERO = "exactly 0 gives the same result either way"
_SPARE = "one column more, which is never read"
_FIRST = "the first interval shares no rounding, so its factor is 0"
_AGAIN = "the month is entered a second time, with the same result"
_BEGIN = "set before it is read, because both sums start at 0"
_UNUSED = "only the errors of the full fit are read"
_ORDER = "only own before ha_history matters here"
_USER = "read by balance.py only; test_balance.py has its limits"
EXCEPTIONS: dict[str, dict[str, dict[str, str]]] = {
    "corrections": {
        "_WIDTH: Final = 50.0": {
            "_WIDTH: Final = 50.0 -> _WIDTH: Final = 100.0": _SPEED
        },
        "return ((unit, i) for i in range(first, last + 1))": {
            "last + 1 -> last + 2": _SPEED
        },
        "if lo > at:": {"lo > at -> lo >= at": _SAME},
        "return max(0, -_overlap(t.at_lo, t.at_hi, *r.time)),"
        " abs(r.start[1] - t.at_lo)": {
            "max(0, -_overlap(t.at_lo, t.at_hi, *r.time))"
            " -> max(1, -_overlap(t.at_lo, t.at_hi, *r.time))": (
                "a distance of 1 µs between two times"
            )
        },
    },
    "energy": {
        "EPS: Final = 1e-6": {"EPS: Final = 1e-06 -> EPS: Final = 2e-06": _EPS},
        "_BIG: Final = 1e7  # stands for a missing limit in the point values": {
            "_BIG: Final = 10000000.0 -> _BIG: Final = 20000000.0": (
                "it only has to lie far beyond any energy"
            )
        },
        "if out[0][0] > out[0][1] + EPS:": {
            "out[0][0] > out[0][1] + EPS -> out[0][0] >= out[0][1] + EPS": _EPS
        },
        "weight: float = 0.0": {
            "weight: float = 0.0 -> weight: float = 1.0": (
                "only a charge goes without it, and no charge is distributed"
            )
        },
        "if left > right + EPS:": {"left > right + EPS -> left >= right + EPS": _EPS},
        "out.append((left, right) if left <= right else (right, right))": {
            "left <= right -> left < right": _SAME
        },
        "while left > first and not _moves(intervals[left]):": {
            "left > first -> left >= first": "max(left, first) follows"
        },
        "while right < n - 1 and not _moves(intervals[right]):": {
            "right < n - 1 -> right <= n - 1": (
                "one step past the last interval, which min() and the loop cut off"
            )
        },
        "if lo <= hi + EPS:": {"lo <= hi + EPS -> lo < hi + EPS": _EPS},
        "found = _forward(anchors[start : bad + 1], _steps(wide), 0, bad - start)": {
            "bad + 1 -> bad + 2": "the pass stops before that anchor"
        },
        "fixed = {first, last} | {a for a in ends if first < a < last}": {
            "first < a < last -> first <= a < last": _HELD,
            "first < a < last -> first < a <= last": _HELD,
        },
        "now = (0.0, 0.0)": {
            "(0.0, 0.0) -> (1.0, 0.0)": "never read before it is assigned",
            "(0.0, 0.0) -> (0.0, 1.0)": "never read before it is assigned",
        },
        "curve: _Curve = [(0.0, start)]": {
            "(0.0, start) -> (1.0, start)": "one point: the curve is constant"
        },
        "if x >= curve[0][1]:": {"x >= curve[0][1] -> x > curve[0][1]": _FACTOR},
        "if q <= x <= p:": {
            "q <= x <= p -> q < x <= p": _FACTOR,
            "q <= x <= p -> q <= x < p": _FACTOR,
        },
    },
    "drag": {
        "_EPS: Final = 1e-9  # rounding of the arithmetic, for limits that include"
        " a value": {"_EPS: Final = 1e-09 -> _EPS: Final = 2e-09": _EPS},
        "base_min_distance: float = 50.0  # PAR-120, km": {
            "base_min_distance: float = 50.0 -> base_min_distance: float = 100.0": _USER
        },
        "base_range_max: float = 5.0  # PAR-125, kWh/100 km": {
            "base_range_max: float = 5.0 -> base_range_max: float = 10.0": _USER
        },
        "series, time, way = [], 0.0, 0.0": {
            "([], 0.0, 0.0) -> ([], 1.0, 0.0)": _DIGITS
        },
        "if not read or read < p.read_share * km - _EPS:": {
            "read < p.read_share * km - _EPS -> read <= p.read_share * km - _EPS": _EPS
        },
    },
    "estimate": {
        "_EPS: Final = 1e-9  # rounding of the arithmetic, for limits that include"
        " a value": {"_EPS: Final = 1e-09 -> _EPS: Final = 2e-09": _EPS},
        "gap = min(abs(start - at) for start in starts[max(i - 1, 0) : i + 1])": {
            "i - 1 -> i - 2": _SLICE,
            "i + 1 -> i + 2": _SLICE,
        },
        "if distance >= params.estimate_distance - _EPS:": {
            "distance >= params.estimate_distance - _EPS"
            " -> distance > params.estimate_distance - _EPS": _EPS
        },
    },
    "consumption": {
        "_EPS: Final = 1e-9  # rounding of the arithmetic, for limits that include"
        " a value": {"_EPS: Final = 1e-09 -> _EPS: Final = 2e-09": _EPS},
        "before, divisor = [0.0] * size, 1.0": {
            "[0.0] -> [1.0]": _FIRST,
            "([0.0] * size, 1.0) -> ([0.0] * size, 2.0)": _FIRST,
        },
        "errors = [0.0] * 4": {"[0.0] -> [1.0]": _UNUSED},
        "errors[3] = math.sqrt(sum(sum(row[-2:]) for row in inverse[-2:]))": {
            "-2 -> +2": _UNUSED
        },
        "scatter = max(1.0, math.sqrt(max(rest, 0.0) / (n - len(every))))": {
            "max(rest, 0.0) -> max(rest, 1.0)": "the scatter is at least 1 anyway"
        },
        "if values[1] < 0:": {"values[1] < 0 -> values[1] <= 0": _ZERO},
        "if values[0] < 0:": {"values[0] < 0 -> values[0] <= 0": _ZERO},
        "free = (1, *per_km) if values[1] > 0 else per_km": {
            "values[1] > 0 -> values[1] >= 0": (
                "in practice a g set to 0 becomes negative again without a"
            ),
            "values[1] -> values[2]": (
                "in practice a g set to 0 becomes negative again without a"
            ),
        },
        "if min(values[2], values[2] + values[3]) <= 0:": {
            "min(values[2], values[2] + values[3]) <= 0"
            " -> min(values[2], values[2] + values[3]) < 0": (
                "a fitted value is never exactly 0"
            )
        },
        "i = bisect_right(months, at, key=lambda m: m[0])": {"m[0] -> m[1]": _AGAIN},
        "if change.detected >= month:": {
            "change.detected >= month -> change.detected > month": (
                "the model of the month a section ends in exists before its change"
            )
        },
        "return Coefficient(value, error, enough and error <= limit)": {
            "error <= limit -> error < limit": _EPS
        },
        "km[1] > km[0],": {
            "km[1] > km[0] -> km[1] >= km[0]": "the rule leaves equal distances open"
        },
        "begins = [0, 0]": {
            "[0, 0] -> [1, 0]": _BEGIN,
            "[0, 0] -> [0, 1]": _BEGIN,
        },
    },
    "periods": {
        "self.allocated += 1": {
            "self.allocated += 1 -> self.allocated += 2": "only above 0 counts"
        },
        "granularity, _first_day(granularity, first - timedelta(days=1)), tz,"
        " cur[0] - 1": {
            "first - timedelta(days=1) -> first + timedelta(days=1)": _MOVES,
            "days=1 -> days=2": _MOVES,
            "cur[0] - 1 -> cur[0] - 2": "any instant of the previous period serves",
        },
        "for _ in range(4):": {"range(4) -> range(5)": "a break ends the loop"},
        "first = _first_day(granularity, first - timedelta(days=1))": {
            "days=1 -> days=2": _MOVES
        },
        "elif at_us >= end:": {
            "at_us >= end -> at_us > end": "the next midnight has the next date"
        },
    },
    "validation": {
        "START_TIME_FLAGS: Final = 1 | 2": {"1 | 2 -> 1 | 3": "both are 3"},
        "driving_min: int = 0": {
            "driving_min: int = 0 -> driving_min: int = 1": _PASSED
        },
        "public_soc_gain: int = 0": {
            "public_soc_gain: int = 0 -> public_soc_gain: int = 1": _PASSED
        },
        "while i >= 0 and self._max_hi[i] > lo:": {
            "self._max_hi[i] > lo -> self._max_hi[i] >= lo": (
                "a section that ends there overlaps by nothing"
            )
        },
        "if union and sp.lo <= union[-1][1]:": {
            "sp.lo <= union[-1][1] -> sp.lo < union[-1][1]": (
                "two touching ranges leave the same gaps"
            )
        },
        "if t.distance_km <= 0 or t.odo_end_km <= t.odo_start_km:": {
            "t.odo_end_km <= t.odo_start_km -> t.odo_end_km < t.odo_start_km": (
                "an empty range adds no piece"
            )
        },
        "for a, b in covered[max(bisect_right(starts, cur) - 1, 0) :]:": {
            "bisect_right(starts, cur) - 1 -> bisect_right(starts, cur) - 2": (
                "an earlier range changes nothing"
            )
        },
        "if a >= end:": {"a >= end -> a > end": "the same piece follows the loop"},
        "if ov <= 0:": {"ov <= 0 -> ov < 0": "an overlap of 0 is half of no range"},
        "if lo is not None and app + MINUTE + p.clock_offset <= lo:": {
            "app + MINUTE + p.clock_offset <= lo"
            " -> app + MINUTE + p.clock_offset < lo": "both branches give 0 there"
        },
        "return round(part / whole, 3) if whole else 0.0": {
            "round(part / whole, 3) if whole else 0.0"
            " -> round(part / whole, 3) if whole else 1.0": "no caller passes 0"
        },
    },
    "comparison": {
        "or trip.distance * per_km < DRAG.base_min_distance - EPS": {
            "trip.distance * per_km < DRAG.base_min_distance - EPS"
            " -> trip.distance * per_km <= DRAG.base_min_distance - EPS": _EPS
        },
        "EPS: Final = 1e-9": {"EPS: Final = 1e-09 -> EPS: Final = 2e-09": _EPS},
        "while i < len(self.trips) and self._later[i] < end:": {
            "self._later[i] < end -> self._later[i] <= end": _SPEED
        },
        "km: float = 0.0": {
            "km: float = 0.0 -> km: float = 1.0": (
                "it is read only for a consumption, which has its distance"
            )
        },
        "return LENGTHS[sum(km >= limit - EPS for limit in LENGTH_LIMITS)]": {
            "km >= limit - EPS -> km > limit - EPS": _EPS
        },
        "assert distance.lo is not None and distance.hi is not None": {
            "distance.lo is not None and distance.hi is not None"
            " -> distance.lo is not None or distance.hi is not None": _ASSERT
        },
        "parked is not None and parked < SUM_COVERAGE - EPS": {
            "parked < SUM_COVERAGE - EPS -> parked <= SUM_COVERAGE - EPS": _EPS
        },
        "lo is not None and hi is not None and (lo > EPS or hi < -EPS)"
        " and not unsure,": {
            "lo > EPS -> lo >= EPS": _EPS,
            "hi < -EPS -> hi <= -EPS": _EPS,
        },
        "if off > BOUNDARY_SHARE * distance.value + EPS:": {
            "off > BOUNDARY_SHARE * distance.value + EPS"
            " -> off >= BOUNDARY_SHARE * distance.value + EPS": _EPS
        },
        "if rest > BOUNDARY_SHARE * period.total() + EPS:": {
            "rest > BOUNDARY_SHARE * period.total() + EPS"
            " -> rest >= BOUNDARY_SHARE * period.total() + EPS": _EPS
        },
        "if least and figure.share is not None and figure.share < least - EPS:": {
            "figure.share < least - EPS -> figure.share <= least - EPS": _EPS
        },
        "all(x <= BOUNDARY_SHARE + EPS for x in shares)": {
            "x <= BOUNDARY_SHARE + EPS -> x < BOUNDARY_SHARE + EPS": _EPS
        },
        "or all(x >= 1 - BOUNDARY_SHARE - EPS for x in shares)": {
            "x >= 1 - BOUNDARY_SHARE - EPS -> x > 1 - BOUNDARY_SHARE - EPS": _EPS
        },
        "if until is not None and until < own[1]:": {
            "until < own[1] -> until <= own[1]": (
                "the last instant of a period belongs to that of its counterpart"
            )
        },
        "assert current.value is not None and earlier.value is not None": {
            "current.value is not None and earlier.value is not None"
            " -> current.value is not None or earlier.value is not None": _ASSERT
        },
    },
    "balance_rows": {
        "if meter < lo - p.meter_tolerance - EPS:": {
            "meter < lo - p.meter_tolerance - EPS"
            " -> meter <= lo - p.meter_tolerance - EPS": _EPS
        },
        "elif hi is not None and meter > hi + p.meter_tolerance + EPS:": {
            "meter > hi + p.meter_tolerance + EPS"
            " -> meter >= hi + p.meter_tolerance + EPS": _EPS
        },
    },
    "balance_chain": {
        "OPEN_ANCHOR: Final = Anchor(0.0, 100.0, 50.0)": {
            "Anchor(0.0, 100.0, 50.0) -> Anchor(0.0, 100.0, 100.0)": (
                "no run begins or ends at a missing anchor"
            )
        },
        "CHARGE, row, row.start_lo, row.start_hi, row.end_lo, row.end_hi, 0.0": {
            "Node(CHARGE, row, row.start_lo, row.start_hi, row.end_lo, row.end_hi,"
            " 0.0) -> Node(CHARGE, row, row.start_lo, row.start_hi, row.end_lo,"
            " row.end_hi, 1.0)": _CHARGE
        },
        "item = Item(CHARGE, *limits, 0.0, c.wallbox, c.receipt)": {
            "Item(CHARGE, *limits, 0.0, c.wallbox, c.receipt)"
            " -> Item(CHARGE, *limits, 1.0, c.wallbox, c.receipt)": _CHARGE
        },
        "if both[0] <= both[1] + EPS:": {
            "both[0] <= both[1] + EPS -> both[0] < both[1] + EPS": _EPS
        },
    },
    "balance_solve": {
        "if drop < self._p.point_min_drop - EPS:": {
            "drop < self._p.point_min_drop - EPS"
            " -> drop <= self._p.point_min_drop - EPS": _EPS
        },
        "run.reach = [r for r in solution.reach[a : z + 1] if r is not None]": {
            "z + 1 -> z + 2": "nothing reads beyond the end of the run"
        },
        "p.plausible_band[0] - EPS <= use <= p.plausible_band[1] + EPS": {
            f"p.plausible_band[0] - EPS <= use <= p.plausible_band[1] + EPS"
            f" -> p.plausible_band[0] - EPS {a} use {b} p.plausible_band[1] + EPS": _EPS
            for a, b in (("<", "<="), ("<=", "<"))
        },
        "if lo * self._point > limit + EPS:": {
            "lo * self._point > limit + EPS -> lo * self._point >= limit + EPS": _EPS
        },
        "or n.km < p.trip_min_distance - EPS": {
            "n.km < p.trip_min_distance - EPS"
            " -> n.km <= p.trip_min_distance - EPS": _EPS
        },
        "first = 0  # begin of the section": {
            "first = 0 -> first = 1": "set with the first interval of a section"
        },
        "if drop + self._point < lo - EPS or drop - self._point > hi + EPS:": {
            "drop + self._point < lo - EPS -> drop + self._point <= lo - EPS": _EPS,
            "lo - EPS -> lo + EPS": _EPS,
            "drop - self._point > hi + EPS -> drop - self._point >= hi + EPS": _EPS,
            "hi + EPS -> hi - EPS": _EPS,
        },
    },
    "balance": {
        "or n.km < p.base_min_distance - EPS": {
            "n.km < p.base_min_distance - EPS"
            " -> n.km <= p.base_min_distance - EPS": _EPS
        },
        "return None if v is None or v.value < p.base_min_speed - EPS else v": {
            "v.value < p.base_min_speed - EPS"
            " -> v.value <= p.base_min_speed - EPS": _EPS
        },
        "if found is None or max(found.down, found.up) > (": {
            "max(found.down, found.up) > drag.PARAMS.base_range_max + EPS"
            " -> max(found.down, found.up) >= drag.PARAMS.base_range_max + EPS": _EPS
        },
        "return drop >= self._p.point_min_drop - EPS": {
            "drop >= self._p.point_min_drop - EPS"
            " -> drop > self._p.point_min_drop - EPS": _EPS
        },
        "if km < self._p.period_min_distance - EPS:": {
            "km < self._p.period_min_distance - EPS"
            " -> km <= self._p.period_min_distance - EPS": _EPS
        },
        "assert park.value is not None and park.range is not None": {
            "park.value is not None and park.range is not None"
            " -> park.value is not None or park.range is not None": _ASSERT
        },
        "if value is not None and km >= self._p.period_min_distance - EPS:": {
            "km >= self._p.period_min_distance - EPS"
            " -> km > self._p.period_min_distance - EPS": _EPS
        },
        "if shown < p.efficiency_min_gain - EPS:": {
            "shown < p.efficiency_min_gain - EPS"
            " -> shown <= p.efficiency_min_gain - EPS": _EPS
        },
        "low > eta_hi + EPS or (high is not None and high < eta_lo - EPS),": {
            "low > eta_hi + EPS -> low >= eta_hi + EPS": _EPS,
            "high < eta_lo - EPS -> high <= eta_lo - EPS": _EPS,
        },
    },
    "segments": {
        "_RANK: Final = {OWN: 0, HA_HISTORY: 1, MYSKODA: 2}": {
            "{OWN: 0, HA_HISTORY: 1, MYSKODA: 2}"
            " -> {OWN: 0, HA_HISTORY: 2, MYSKODA: 2}": _ORDER,
            "{OWN: 0, HA_HISTORY: 1, MYSKODA: 2}"
            " -> {OWN: 0, HA_HISTORY: 1, MYSKODA: 3}": _ORDER,
        },
        "elif r.value < level:": {
            "r.value < level -> r.value <= level": (
                "an equal value is taken by the branch before"
            )
        },
        "gaps.append(hi - at)": {
            "hi - at -> hi + at": "not reached: the reading at hi ends the coverage"
        },
        "return self.cov[k - 1][1] if k > 0 else None": {
            "k > 0 -> k >= 0": "an increase has an earlier reading, so k is above 0"
        },
        "nxt = groups[k + 1][0].new if k + 1 < len(groups) else None": {
            "k + 1 -> k - 1": "only whether a next group exists is used"
        },
        "longest = max(gaps, default=0)": {
            "default=0 -> default=1": "without a gap any small number serves"
        },
        "first.prev.source, first.new.source, key=lambda s: _RANK.get(s, 3)": {
            "_RANK.get(s, 3) -> _RANK.get(s, 4)": "the readings have no third source"
        },
        "if a.source == OWN and b.source == OWN:": {
            "a.source == OWN and b.source == OWN"
            " -> a.source == OWN or b.source == OWN": (
                "a mixed pair has no common session: not continuous either way"
            )
        },
        "return [(max(a, lo), min(b, hi)) for a, b in pieces if a <= hi and b >= lo]": {
            "b >= lo -> b > lo": "such a piece has no length",
            "a <= hi -> a < hi": "no length, and the same gap follows",
        },
        "if change.at > prev_at and self._proof(prev_at, None, until=change.at):": {
            "change.at > prev_at -> change.at >= prev_at": (
                "no parking is proven at the instant of the increase"
            )
        },
    },
    "charging": {
        "_FAR_FUTURE: Final = 2**62": {
            "2 ** 62 -> 3 ** 62": _FAR,
            "2 ** 62 -> 2 ** 63": _FAR,
        },
        "CHARGING_STATE_MAPPING_VERSION: Final = 1": {
            "CHARGING_STATE_MAPPING_VERSION: Final = 1"
            " -> CHARGING_STATE_MAPPING_VERSION: Final = 2": _VERSION
        },
        "WALLBOX_STATUS_MAPPING_VERSION: Final = 1": {
            "WALLBOX_STATUS_MAPPING_VERSION: Final = 1"
            " -> WALLBOX_STATUS_MAPPING_VERSION: Final = 2": _VERSION
        },
        "CHARGING = 4": {"CHARGING = 4 -> CHARGING = 5": "only the order counts"},
        "session: int = 0": {"session: int = 0 -> session: int = 1": _GIVEN},
        "flags: int = 0": {"flags: int = 0 -> flags: int = 1": _GIVEN},
        "and (b.t - a.t <= p.obs_max_interval or (a.changes and b.changes))": {
            "a.changes and b.changes -> a.changes or b.changes": (
                "all polls of a list are of one kind"
            )
        },
        "if i < len(valid) and (limit is None or valid[i].t <= limit):": {
            "valid[i].t <= limit -> valid[i].t < limit": (
                "`soc_at` gives the value of that moment as well"
            )
        },
        "d1 * d2 < 0": {
            "d1 * d2 < 0 -> d1 * d2 <= 0": _JUMP,
            "d1 * d2 < 0 -> d1 * d2 < 1": _JUMP,
        },
        "x.act == Activity.DISCONNECTED and before.end_lo < x.t < sess.start_hi"
        "  # type: ignore[operator]": {
            "before.end_lo < x.t < sess.start_hi"
            " -> before.end_lo <= x.t < sess.start_hi": _CHARGES,
            "before.end_lo < x.t < sess.start_hi"
            " -> before.end_lo < x.t <= sess.start_hi": _CHARGES,
        },
        "key=lambda s: (s.vehicle_id, s.start_hi or s.start_lo or 0, s.evidence_key)": {
            "s.start_hi or s.start_lo or 0 -> s.start_hi or s.start_lo or 1": (
                "every segment has a start"
            )
        },
        'findings.sort(key=lambda f: (f.kind, f.vehicle_id or "", f.at_lo or 0))': {
            "f.at_lo or 0 -> f.at_lo and 0": "they are found in the order of time",
            "f.at_lo or 0 -> f.at_lo or 1": "every finding has a time",
        },
    },
    "energy_evidence": {
        "FAR: Final = 2**62": {"2 ** 62 -> 3 ** 62": _FAR, "2 ** 62 -> 2 ** 63": _FAR},
        "assert lo is not None and hi is not None": {
            "lo is not None and hi is not None -> lo is not None or hi is not None": (
                _ASSERT
            )
        },
        "assert c.start_hi is not None and c.end_lo is not None": {
            "c.start_hi is not None and c.end_lo is not None"
            " -> c.start_hi is not None or c.end_lo is not None": _ASSERT
        },
        "elif tail is not None and cutoff is not None:": {
            "tail is not None and cutoff is not None"
            " -> tail is not None or cutoff is not None": "both or none is passed"
        },
        "known: int = -FAR  # climate: the first state other than `off`": {
            "-FAR -> +FAR": "only climate control uses it and always passes it"
        },
        "while i < len(pieces) and pieces[i].lo < hi:": {
            "pieces[i].lo < hi -> pieces[i].lo <= hi": _EMPTY
        },
        'climate = [(a, min(b, seam)) for a, b in stored["climate"] if a < seam]': {
            "a < seam -> a <= seam": _EMPTY
        },
        "_Piece(a, b) for a, b in pairwise(times) if b - a > self.p.charge_gap_max": {
            "b - a > self.p.charge_gap_max -> b - a >= self.p.charge_gap_max": (
                "`watch` drops a part of exactly this length"
            )
        },
        "settled = crossing.hi < cutoff": {
            "crossing.hi < cutoff -> crossing.hi <= cutoff": (
                "the run before saw a day beyond the cutoff, so it decided the same"
            )
        },
        "if x.t >= since:": {
            "x.t >= since -> x.t > since": "any known state serves as the seam"
        },
        "items.append((tail.order, tail.order[0], tail.start, None, None, None))": {
            "tail.order[0] -> tail.order[1]": "nothing recomputed comes before it"
        },
        "and (c.vehicle_bounds or (None, c.start_hi))[1] < first_at"
        "  # type: ignore[operator]": {
            "(c.vehicle_bounds or (None, c.start_hi))[1] < first_at"
            " -> (c.vehicle_bounds or (None, c.start_hi))[1] <= first_at": (
                "no poll lies exactly 1 s before another"
            )
        },
        "return (start_hi, 1, 0.0, evidence_key)": {
            "(start_hi, 1, 0.0, evidence_key) -> (start_hi, 2, 0.0, evidence_key)": (
                "still after a trip"
            ),
            "(start_hi, 1, 0.0, evidence_key) -> (start_hi, 1, 1.0, evidence_key)": (
                "two charges do not begin at the same time"
            ),
        },
        "lo = max(seg.start_lo or -FAR, seg.start_hi - WINDOW_MARGIN) if app"
        " else None": {"-FAR -> +FAR": "an imported trip always has the bound"},
        "rest = parked(valid, seg, own[i + 1 : i + 2], near, cp)": {
            "i + 2 -> i + 3": "the trip after the next one is no earlier limit"
        },
        "items.sort(key=lambda x: x[0])": {
            "x[0] -> x[1]": "a trip or charge ends before the next one begins"
        },
        "return round(s.peak * max(s.end - s.high[0], 0) / HOUR_US, 6)": {
            "max(s.end - s.high[0], 0) -> max(s.end - s.high[0], 1)": _DIGITS,
            "round(s.peak * max(s.end - s.high[0], 0) / HOUR_US, 6)"
            " -> round(s.peak * max(s.end - s.high[0], 0) / HOUR_US, 7)": _DIGITS,
        },
    },
}

SWAPPED = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.And: ast.Or,
    ast.Or: ast.And,
    ast.USub: ast.UAdd,
}


@dataclass(frozen=True)
class Fault:
    module: str
    line: int
    column: int
    text: str  # the source line
    change: str
    source: str  # the whole module with this fault

    @property
    def reason(self) -> str | None:
        return EXCEPTIONS.get(self.module, {}).get(self.text, {}).get(self.change)


def _variants(node: ast.AST) -> Iterator[tuple[str, object]]:
    """The single faults of one node as (field, new value)."""
    match node:
        case ast.Compare(ops=ops):
            for i, op in enumerate(ops):
                yield "ops", [*ops[:i], SWAPPED[type(op)](), *ops[i + 1 :]]
        case (
            ast.BinOp(op=ast.Add() | ast.Sub())
            | ast.AugAssign(op=ast.Add() | ast.Sub())
        ):
            yield "op", SWAPPED[type(node.op)]()
        case ast.BoolOp() | ast.UnaryOp(op=ast.USub()):
            yield "op", SWAPPED[type(node.op)]()
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            yield "operand", ast.UnaryOp(ast.Not(), operand)
        case ast.Name(id="min" | "max" as name):
            yield "id", "max" if name == "min" else "min"
        case ast.Constant(value=int() | float() as x) if not isinstance(x, bool):
            yield "value", x + 1 if isinstance(x, int) else 2 * x or 1.0


def _nodes(node: ast.AST) -> Iterator[tuple[ast.AST, ast.AST]]:
    """All (node, parent) pairs except those of annotations."""
    for name, value in ast.iter_fields(node):
        if name in ("annotation", "returns"):
            continue
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST):
                yield child, node
                yield from _nodes(child)


def faults(module: str) -> list[Fault]:
    source = (ROOT / PACKAGE / f"{module}.py").read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)
    out = []
    for node, parent in _nodes(tree):
        # A number or a name says little without what surrounds it.
        shown = parent if isinstance(node, ast.Constant | ast.Name) else node
        for name, value in _variants(node):
            old, before = getattr(node, name), ast.unparse(shown)
            setattr(node, name, value)
            change = f"{before} -> {ast.unparse(shown)}"
            text = lines[node.lineno - 1].strip()
            mutant = ast.unparse(tree)
            setattr(node, name, old)
            at = node.lineno, node.col_offset
            out.append(Fault(module, *at, text, change, mutant))
    return sorted(out, key=lambda f: (f.line, f.column))


def _tests(module: str) -> str:
    return TESTS.get(module, module)


class Copy:
    """A temporary copy of the integration and its tests."""

    def __init__(self, path: Path) -> None:
        self.path = path
        skip = shutil.ignore_patterns("__pycache__")
        for name in ("custom_components", "tests"):
            shutil.copytree(ROOT / name, path / name, ignore=skip)
        shutil.copy(ROOT / "pyproject.toml", path)
        self.init = (path / PACKAGE / "__init__.py").read_text(encoding="utf-8")

    def run(
        self, module: str, source: str, light: bool, limit: float | None
    ) -> subprocess.CompletedProcess[str]:
        """Run the tests of a module against `source`.

        `light` leaves out Home Assistant: an empty package, no conftest and
        no pytest plugins.
        """
        target = self.path / PACKAGE / f"{module}.py"
        original = target.read_text(encoding="utf-8")
        target.write_text(source, encoding="utf-8")
        init = self.path / PACKAGE / "__init__.py"
        init.write_text("" if light else self.init, encoding="utf-8")
        env = os.environ | {"PYTHONDONTWRITEBYTECODE": "1"}
        command = [sys.executable, "-m", "pytest", f"tests/test_{_tests(module)}.py"]
        command += ["-x", "-q", "-p", "no:cacheprovider"]
        if light:
            env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
            command.append("--noconftest")
        try:
            return subprocess.run(
                command,
                cwd=self.path,
                env=env,
                capture_output=True,
                text=True,
                timeout=limit,
            )
        finally:
            target.write_text(original, encoding="utf-8")


def baseline(copy: Copy, module: str) -> tuple[bool, float]:
    """Whether the tests pass without Home Assistant, and the time limit."""
    source = (ROOT / PACKAGE / f"{module}.py").read_text(encoding="utf-8")
    source = ast.unparse(ast.parse(source))  # as the faults are written
    for light in (True, False):
        start = time.monotonic()
        result = copy.run(module, source, light, None)
        if result.returncode == 0:
            return light, max(60.0, 10 * (time.monotonic() - start))
    sys.exit(f"{module}: the tests fail without a fault\n{result.stdout}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("modules", nargs="*", help="module names")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="every fault")
    group.add_argument("--sample", type=int, default=100, metavar="N")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--timeout", type=float, help="seconds per fault")
    args = parser.parse_args()
    modules = args.modules or PURE
    for module in modules:
        for path in (
            PACKAGE / f"{module}.py",
            Path("tests", f"test_{_tests(module)}.py"),
        ):
            if not (ROOT / path).is_file():
                parser.error(f"{path.as_posix()} is missing")
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))

    every = [fault for module in modules for fault in faults(module)]
    chosen = every
    if not args.all and args.sample < len(every):
        picked = random.Random(args.seed).sample(range(len(every)), args.sample)
        chosen = [every[i] for i in sorted(picked)]
    print(f"{len(chosen)} of {len(every)} faults in {', '.join(modules)}", flush=True)

    with tempfile.TemporaryDirectory() as tmp:
        copies: Queue[Copy] = Queue()
        for job in range(max(1, args.jobs)):
            copies.put(Copy(Path(tmp, str(job))))
        first = copies.get()
        how = {m: baseline(first, m) for m in dict.fromkeys(f.module for f in chosen)}
        copies.put(first)

        def check(fault: Fault) -> str:
            light, limit = how[fault.module]
            copy = copies.get()
            try:
                result = copy.run(
                    fault.module, fault.source, light, args.timeout or limit
                )
            except subprocess.TimeoutExpired:
                return "found (time limit)"
            finally:
                copies.put(copy)
            if result.returncode:
                return "found"
            return "listed" if fault.reason else "NOT FOUND"

        results = []
        with ThreadPoolExecutor(max(1, args.jobs)) as pool:
            for fault, result in zip(chosen, pool.map(check, chosen), strict=True):
                results.append(result)
                where = f"{(PACKAGE / fault.module).as_posix()}.py:{fault.line}"
                print(f"{result:<18} {where}  {fault.change}", flush=True)

    missed = [f for f, r in zip(chosen, results, strict=True) if r == "NOT FOUND"]
    for fault in missed:
        print(f"\nNOT FOUND {fault.module}:{fault.line}\n  line   {fault.text}")
        print(f"  change {fault.change}")
    present = {(f.module, f.text, f.change) for f in every}
    stale = [
        (module, text, change)
        for module in modules
        for text, changes in EXCEPTIONS.get(module, {}).items()
        for change in changes
        if (module, text, change) not in present
    ]
    for module, text, change in stale:
        print(f"\nStale exception in {module}: {text!r} {change!r}")
    print()
    for module in modules:
        got = [r for f, r in zip(chosen, results, strict=True) if f.module == module]
        found = sum(r.startswith("found") for r in got)
        print(
            f"{module}: {len(got)} faults, {found} found,"
            f" {got.count('listed')} listed, {got.count('NOT FOUND')} not found"
        )
    return 1 if missed or stale else 0


if __name__ == "__main__":
    sys.exit(main())
