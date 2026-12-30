"""Odometer chain, quarantine and movement sections: T-TRP-01, T-TRP-04 (odometer).

All data is synthetic: a simulated vehicle polled every 301 s.
"""

from __future__ import annotations

import random
from dataclasses import astuple, dataclass, field

import pytest

from custom_components.skoda_analytics.segments import (
    CANDIDATE_TRIP,
    CHARGING_CONFLICT,
    COMBINED_SEGMENT,
    CONFLICT,
    CONSOLIDATED,
    CONTAINS_STOPS,
    COVERAGE_GAP,
    DEPARTURE_REPORT,
    FIRST_POLL,
    HA_HISTORY,
    HOUR,
    MINUTE,
    MYSKODA_BOUNDS,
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
    Params,
    Reading,
    Result,
    StartContext,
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
    # A drive observed after the gap ends with its first poll.
    later = Car().park(12).missing(3 * HOUR).park(12).drive(2).park(12)
    assert later.run().segments[0].end_basis == FIRST_POLL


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


def test_readings_of_a_segment() -> None:
    """T-ENE-30: ENE-42.1: every accepted increase, neither more nor less."""
    car = Car().park(12).drive(2).park(2).unavailable().drive(1, 5)
    car.poll(value=car.odo + 500).poll(value=car.odo - 3).drive(1).park(12)
    increases = [car.readings[i] for i in (12, 13, 17, 20)]
    car.drive(1, 7).park(12)
    first, second = car.run().segments
    assert first.readings == tuple((r.at, r.value) for r in increases)
    assert first.readings[0][0] == first.first_increase_at
    assert first.readings[-1] == (first.last_increase_at, first.odo_end)
    assert second.readings == ((second.first_increase_at, second.odo_end),)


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
    car = Car().park(12).drive(3).missing(gap - POLL).drive(1)
    car.missing(10 * MINUTE).drive(2).park(12)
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
    last = car.readings[14].at  # the last increase
    for age, state in ((24 * HOUR - 1, PROVISIONAL), (24 * HOUR, CONSOLIDATED)):
        assert car.run(now=last + age).segments[0].state == state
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


def test_parameters_and_stored_bits() -> None:
    """PAR-30 to PAR-37 in µs and the bits of `segment.flags` as stored."""
    s = 1_000_000
    assert astuple(Params()) == (
        *(1200 * s, 86400 * s, 250.0, 1800 * s),
        *(86400 * s, 1200 * s, 600 * s, 86400 * s),
    )
    bits = COVERAGE_GAP, RECONSTRUCTED, CONTAINS_STOPS, MYSKODA_BOUNDS
    assert (*bits, CHARGING_CONFLICT) == (1, 2, 4, 8, 16)


@pytest.mark.parametrize(
    ("unit", "seconds", "step", "jump"),
    [  # 250 km/h over the time since the level plus 10 minutes, plus one unit
        ("km", 301, 63, False),
        ("km", 301, 64, True),
        ("km", 840, 101, False),  # exactly 100 km plus one
        ("km", 840, 102, True),
        ("mi", 301, 39, False),
        ("mi", 301, 40, True),
        ("", 301, 63, False),  # anything else counts as km
        ("", 301, 64, True),
    ],
)
def test_jump_limit(unit: str, seconds: int, step: int, jump: bool) -> None:
    """TRP-08: faster than `max_speed` with `boundary_lag` is a jump."""
    car = Car(unit=unit).park(1)
    assert car.run().segments == ()  # a single reading is a chain of its own
    car.at += seconds * 1_000_000 - POLL
    car.odo += step
    findings = car.park(1).run().findings
    assert [f.state for f in findings] == ([QUARANTINED] if jump else [])


@pytest.mark.parametrize(
    ("lower_for", "state"),
    [(24 * HOUR - 1, QUARANTINED), (24 * HOUR, CONFLICT)],
)
def test_regression_is_confirmed_after_a_day(lower_for: int, state: str) -> None:
    """TRP-08: lower for `quarantine_confirm` replaces the level."""
    car = Car().park(3)
    car.odo = 500
    car.park(1)
    car.at += lower_for - POLL
    (finding,) = car.park(1).run().findings
    assert (finding.state, finding.keys) == (state, ("s:3", "s:4"))


def test_driving_on_after_a_jump() -> None:
    """TRP-08, TRP-09: every later increase counts; only the newest is open."""
    car = Car().park(3)
    car.odo = 1500
    result = car.park(1).drive(2).run()
    assert result.increases == tuple(r.at for r in car.readings[3:])
    assert [f.state for f in result.findings] == [CONFLICT]
    assert [s.state for s in result.segments] == [PROVISIONAL, OPEN]


@pytest.mark.parametrize(
    ("odo", "unit", "continued"),
    [(1000, "km", True), (999, "km", False), (1000, "mi", False)],
)
def test_a_bounded_run_continues_the_chain(odo, unit: str, continued: bool) -> None:
    """ANA-05, D-39: the settled chain goes on only at its level and unit."""
    car = Car().park(3).drive(2).park(12)
    since = T0 - 24 * HOUR
    start = StartContext(odo, unit, "s:settled", since)
    result = evaluate("vehicle-synthetic-a", car.readings, now=car.at, start=start)
    (segment,) = result.segments
    expected = ("s:settled", since) if continued else ("s:0", car.readings[0].at)
    assert (segment.chain, segment.start_lo) == expected


@pytest.mark.parametrize("cable", [False, True])
@pytest.mark.parametrize(
    ("after", "basis"),
    [(30 * MINUTE - 1, OPEN), (30 * MINUTE, DEPARTURE_REPORT)],
)
def test_departure_needs_a_parking_proof(cable: bool, after: int, basis: str) -> None:
    """TRP-09: a report counts if `park_min` of parking was proven by then."""
    car = Car().park(12).drive(3)
    stop = car.at
    if cable:  # the mileage is not observed while the cable is connected
        car.missing(35 * MINUTE)
        parking = (Interval(stop, stop + HOUR),)
    else:
        car.park(7)
        parking = ()
    car.drive(3).park(12)
    car.changes = [Change(stop + after, "s:r0")]
    assert car.run(parking).segments[-1].start_basis == basis


def test_history_next_to_own_readings() -> None:
    """TRP-07, TRP-13: history holds up to now, but not up to an own reading."""
    history = Car(source=HA_HISTORY).park(1).drive(1)
    (segment,) = history.run(now=history.at + HOUR).segments
    assert segment.state == PROVISIONAL  # unchanged, so parked
    own = Car(odo=history.odo, at=history.at + 3 * HOUR).park(1)
    readings = history.readings + own.readings
    (segment,) = evaluate("vehicle-synthetic-a", readings, now=own.at).segments
    assert segment.state == OPEN  # nothing covers the time between
    # An increase between the sources has the lower-ranked one.
    own = Car().park(1)
    later = Car(odo=1007, at=own.at + HOUR, source=HA_HISTORY).park(1)
    readings = own.readings + later.readings
    (segment,) = evaluate("vehicle-synthetic-a", readings, now=later.at).segments
    assert (segment.cls, segment.source) == (UNALLOCATED, HA_HISTORY)


@pytest.mark.parametrize(("parked", "trips"), [(30 * MINUTE - 1, 1), (30 * MINUTE, 2)])
def test_parking_counts_up_to_the_last_reading(parked: int, trips: int) -> None:
    """TRP-09: `park_min` up to the last observation before the next increase."""
    car = Car().park(12).drive(3)
    stop = car.at
    car.park(5)
    car.at = stop + parked - POLL
    car.park(1).drive(3).park(12)
    assert len(car.run().segments) == trips


@pytest.mark.parametrize(
    ("lead", "basis"), [(MINUTE, DEPARTURE_REPORT), (MINUTE - 1, OPEN)]
)
def test_departure_before_the_poll_of_the_increase(lead: int, basis: str) -> None:
    """TRP-09: a change closer than a minute belongs to that poll."""
    car = Car().park(12).drive(3).park(12)
    car.changes = [Change(car.readings[12].at - lead, "s:r0")]
    assert car.run().segments[0].start_basis == basis
