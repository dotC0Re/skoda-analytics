"""Estimate of a trip from the runs around it (T-ENE-20: the part decided here).

All data is synthetic.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics.estimate import QualifiedRun, rate

BERLIN = ZoneInfo("Europe/Berlin")
DAY = 24 * 60 * 60_000_000


def us(*local: int) -> int:
    return int(datetime(*local, tzinfo=BERLIN).timestamp()) * 1_000_000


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
