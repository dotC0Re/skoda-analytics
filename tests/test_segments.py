"""Odometer chain, quarantine and movement sections: T-TRP-01, T-TRP-04 (odometer).

All data is synthetic: a simulated vehicle polled every 301 s.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

import pytest

from custom_components.skoda_analytics.segments import (
    CANDIDATE_TRIP,
    COMBINED_SEGMENT,
    CONFLICT,
    CONSOLIDATED,
    COVERAGE_GAP,
    DEPARTURE_REPORT,
    FIRST_POLL,
    HA_HISTORY,
    HOUR,
    MINUTE,
    ODOMETER_JUMP,
    ODOMETER_REGRESSION,
    OPEN,
    PROVISIONAL,
    QUARANTINED,
    RECONSTRUCTED,
    RESOLVED,
    UNALLOCATED,
    Change,
    Interval,
    Reading,
    Result,
    evaluate,
)

POLL = 301_000_000
T0 = 1_780_000_000_000_000


@dataclass
class Car:
    """A simulated vehicle; every poll appends one mileage reading."""

    odo: float = 1000.0
    at: int = T0
    session: int = 1
    unit: str = "km"
    source: str = "own"
    readings: list[Reading] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)

    def poll(self, n: int = 1, km: float = 0, value: float | None = None) -> Car:
        for _ in range(n):
            self.at += POLL
            self.odo += km
            reading_value = self.odo if value is None else value
            self.readings.append(
                Reading(
                    self.at,
                    reading_value,
                    self.unit,
                    f"{'s' if self.source == 'own' else 'i'}:{len(self.readings)}",
                    self.source,
                    self.session if self.source == "own" else None,
                )
            )
        return self

    def drive(self, polls: int, km: float = 2) -> Car:
        return self.poll(polls, km)

    def park(self, polls: int) -> Car:
        return self.poll(polls)

    def missing(self, duration: int) -> Car:
        """A coverage gap: no reading for `duration`, then a new session."""
        self.at += duration
        self.session += 1
        return self

    def unavailable(self) -> Car:
        self.at += POLL
        self.readings.append(
            Reading(self.at, None, self.unit, f"s:{len(self.readings)}")
        )
        return self

    def departure(self) -> Car:
        self.changes.append(Change(self.at + POLL // 2, f"s:r{len(self.changes)}"))
        return self

    def run(self, parking: tuple[Interval, ...] = (), now: int | None = None) -> Result:
        result = evaluate(
            "vehicle-synthetic-a",
            self.readings,
            self.changes,
            parking,
            now=self.at + HOUR if now is None else now,
        )
        _assert_chain(result)
        return result


def _assert_chain(result: Result) -> None:
    """Every increase in exactly one segment; known = assigned + unexplained."""
    for unit, known in result.known_distance.items():
        segments = [s for s in result.segments if s.unit == unit]
        assert all(s.odo_end > s.odo_start for s in segments)
        assigned = sum(s.distance for s in segments if s.cls != UNALLOCATED)
        unexplained = sum(s.distance for s in segments if s.cls == UNALLOCATED)
        assert assigned + unexplained == known


def _classes(result: Result) -> list[tuple[str, float]]:
    return [(s.cls, s.distance) for s in result.segments]


def test_parking_separates_legs_and_short_stop_does_not() -> None:
    car = Car().park(12).drive(4).park(4).drive(3).park(8).drive(2).park(12)
    result = car.run()
    # The 20 min stop stays inside the first section; 40 min of parking split.
    assert _classes(result) == [(CANDIDATE_TRIP, 14), (CANDIDATE_TRIP, 4)]
    first = result.segments[0]
    assert first.start_basis == OPEN and first.start_lo == car.readings[0].at
    assert first.end_basis == FIRST_POLL
    assert first.end_hi - first.end_lo == 10 * MINUTE
    assert result.segments[1].start_lo == first.end_hi
    increases = (*range(12, 16), 20, 21, 22, 31, 32)
    assert result.increases == tuple(car.readings[i].at for i in increases)
    assert result.findings == ()
    # Unordered input gives the same rows (ANA-05).
    shuffled = car.readings[:]
    random.Random(1).shuffle(shuffled)
    assert evaluate("vehicle-synthetic-a", shuffled, now=car.at + HOUR) == result


def test_identical_end_points_give_no_trip_count() -> None:
    # Observed: two short trips there and back. Unobserved: the same round
    # trip inside a coverage gap gives one combined segment.
    seen = Car().park(12).drive(2, 3).park(10).drive(2, 3).park(12).run()
    assert _classes(seen) == [(CANDIDATE_TRIP, 6), (CANDIDATE_TRIP, 6)]
    hidden = Car().park(12).missing(3 * HOUR).poll(km=12).park(12).run()
    assert _classes(hidden) == [(COMBINED_SEGMENT, 12)]
    segment = hidden.segments[0]
    assert segment.flags & COVERAGE_GAP and segment.end_basis == OPEN
    assert segment.end_lo == Car().park(12).at


def test_restart_and_failed_poll_while_driving() -> None:
    car = Car().park(12).drive(2).unavailable().drive(2).missing(POLL).drive(2).park(12)
    (segment,) = car.run().segments
    assert (segment.cls, segment.distance) == (CANDIDATE_TRIP, 12)
    assert segment.flags & COVERAGE_GAP
    # Polls at most `obs_max_interval` apart are no gap (TRP-07).
    for interval, gap in ((20 * MINUTE, 0), (20 * MINUTE + 1, COVERAGE_GAP)):
        car = Car().park(12).drive(2)
        car.at += interval - POLL
        (segment,) = car.drive(2).park(12).run().segments
        assert segment.flags & COVERAGE_GAP == gap


@pytest.mark.parametrize(
    ("gap", "cls"),
    [  # up to the first poll after it; PAR-33 and PAR-34 belong to the longer class
        (30 * MINUTE - 1, CANDIDATE_TRIP),
        (30 * MINUTE, COMBINED_SEGMENT),
        (24 * HOUR - 1, COMBINED_SEGMENT),
        (24 * HOUR, UNALLOCATED),
    ],
)
def test_coverage_gap_during_movement(gap: int, cls: str) -> None:
    car = Car().park(12).drive(3).missing(gap - POLL).drive(3).park(12)
    assert _classes(car.run()) == [(cls, 12)]


def test_connected_cable_proves_parking_across_a_gap() -> None:
    car = Car().park(12).drive(3).park(2)
    plugged = car.at
    car.missing(HOUR).park(2).drive(3).park(12)
    assert _classes(car.run()) == [(COMBINED_SEGMENT, 12)]
    cable = (Interval(plugged - POLL, plugged + HOUR + POLL),)
    result = car.run(cable)
    assert _classes(result) == [(CANDIDATE_TRIP, 6), (CANDIDATE_TRIP, 6)]


def test_departure_report() -> None:
    car = Car().park(12).departure().park(1).departure().park(1).drive(3).park(12)
    result = car.run()
    (segment,) = result.segments
    first_report = car.changes[0]
    assert segment.start_basis == DEPARTURE_REPORT
    assert segment.departure_at == first_report.at
    assert (segment.start_lo, segment.start_hi) == (
        first_report.at - 10 * MINUTE,
        first_report.at,
    )
    assert segment.evidence["departure"] == first_report.key
    # A report without a following increase is nothing; one in the poll of
    # the first increase is no departure report.
    late = Car().park(12).departure().park(12)
    late.changes.append(Change(late.at + POLL - 1000, "s:late"))
    late.drive(2).park(12)
    (segment,) = late.run().segments
    assert segment.start_basis == OPEN and segment.departure_at is None


def test_state_follows_parking_proof_and_age() -> None:
    car = Car().park(12).drive(3)
    assert car.run(now=car.at).segments[0].state == OPEN
    car.park(7)
    assert car.run(now=car.at).segments[0].state == PROVISIONAL
    assert car.run(now=car.at + 24 * HOUR).segments[0].state == CONSOLIDATED
    gap = Car().park(12).drive(3).park(1)
    assert gap.run(now=gap.at + 2 * HOUR).segments[0].state == OPEN


def test_regression_outlier_and_conflict() -> None:
    outlier = Car().park(3).poll(value=990).poll(2).drive(2).park(12).run()
    assert _classes(outlier) == [(CANDIDATE_TRIP, 4)]
    (finding,) = outlier.findings
    assert (finding.kind, finding.state, len(finding.keys)) == (
        ODOMETER_REGRESSION,
        RESOLVED,
        1,
    )

    car = Car().park(3).drive(2).park(12)
    car.odo = 500
    car.park(12)
    assert car.run().findings[0].state == QUARANTINED
    car.park(290).drive(2).park(12)
    result = car.run()
    assert result.findings[0].state == CONFLICT
    # The chain continues from the new level without negative distance.
    assert _classes(result) == [(CANDIDATE_TRIP, 4), (CANDIDATE_TRIP, 4)]
    assert result.known_distance == {"km": 8}

    # F-29: back to an earlier level, the same odometer values again; the
    # new chain keeps the segment keys apart.
    car = Car().park(3).drive(2).park(12)
    car.odo = 1000
    car.park(300).drive(2).park(12)
    first, second = car.run().segments
    assert (first.odo_start, second.odo_start) == (1000, 1000)
    assert first.chain != second.chain


def test_implausible_jump() -> None:
    # PAR-36: the vehicle reports with a lag, so one poll may carry more
    # than `max_speed` over the poll interval alone (review M2).
    fast = Car().park(3).drive(1, km=30).park(12).run()
    assert _classes(fast) == [(CANDIDATE_TRIP, 30)] and not fast.findings
    outlier = Car().park(3).poll(value=1500).park(3).drive(2).park(12).run()
    assert _classes(outlier) == [(CANDIDATE_TRIP, 4)]
    assert [(f.kind, f.state) for f in outlier.findings] == [(ODOMETER_JUMP, RESOLVED)]

    car = Car().park(3)
    car.odo = 1500
    car.park(2)
    assert _classes(car.run()) == []
    assert car.run().findings[0].state == QUARANTINED
    car.drive(2).park(12)
    result = car.run()
    assert _classes(result) == [(UNALLOCATED, 500), (CANDIDATE_TRIP, 4)]
    jump = result.findings[0]
    assert (jump.state, jump.at_lo, jump.at_hi) == (CONFLICT, *[car.readings[3].at] * 2)
    assert jump.keys == (car.readings[3].key,)
    assert result.segments[0].start_lo is None
    # A jump that only persists is accepted after `quarantine_confirm`.
    still = Car().park(3)
    still.odo = 1500
    still.park(2)
    still.at = still.readings[3].at + 24 * HOUR - POLL - 1
    assert _classes(still.park(1).run()) == []
    still.at += 1 - POLL
    assert _classes(still.park(1).run()) == [(UNALLOCATED, 500)]


def test_imported_history_and_source_change() -> None:
    history = Car(source=HA_HISTORY)
    for km in (2, 2, 2):  # states on change only
        history.drive(1, km)
    history.at += HOUR
    history.drive(1, 3)
    own = Car(odo=history.odo + 7, at=history.at + 6 * HOUR)
    own.park(12).drive(2).park(12)
    result = evaluate(
        "vehicle-synthetic-a",
        history.readings + own.readings,
        now=own.at + HOUR,
    )
    _assert_chain(result)
    assert _classes(result) == [
        (CANDIDATE_TRIP, 4),
        (CANDIDATE_TRIP, 3),
        (UNALLOCATED, 7),
        (CANDIDATE_TRIP, 4),
    ]
    assert [bool(s.flags & RECONSTRUCTED) for s in result.segments] == [
        True,
        True,
        True,
        False,
    ]
    assert [s.source for s in result.segments] == [
        HA_HISTORY,
        HA_HISTORY,
        HA_HISTORY,
        "own",
    ]


def test_unit_change_starts_a_new_epoch() -> None:
    car = Car().park(3).drive(2).park(12)
    car.unit, car.odo = "mi", 623
    car.park(3).drive(2).park(12)
    result = car.run()
    assert result.known_distance == {"km": 4, "mi": 4}
    assert [s.unit for s in result.segments] == ["km", "mi"]
