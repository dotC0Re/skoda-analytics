"""MyŠkoda trips as evidence, links and validation rates: T-TRP-06.

All data is synthetic: hand-made sections and app trips in km.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.skoda_analytics.charging import PublicStop
from custom_components.skoda_analytics.segments import (
    CANDIDATE_TRIP,
    COMBINED_SEGMENT,
    CONSOLIDATED,
    CONTAINS_STOPS,
    DEPARTURE_REPORT,
    FIRST_POLL,
    HA_HISTORY,
    HOUR,
    MINUTE,
    MYSKODA,
    MYSKODA_BOUNDS,
    OPEN,
    OWN,
    Segment,
)
from custom_components.skoda_analytics.validation import (
    AMBIGUOUS_LINK,
    SOURCE_MISMATCH,
    Link,
    Trip,
    link,
)

V = "vehicle-1"
T0 = 1_780_000_000_000_000


def at(hours: float) -> int:
    return T0 + int(hours * HOUR)


def section(lo, hi, start, end, cls=CANDIDATE_TRIP, source=OWN) -> Segment:
    """A section with the boundaries of TRP-09: [t - boundary_lag, t]."""
    return Segment(
        V, cls, CONSOLIDATED, source, "km", float(lo), float(hi),
        start - 10 * MINUTE, start, DEPARTURE_REPORT,
        end - 10 * MINUTE, end, FIRST_POLL,
        0, start, end, None, {"first": f"s:{lo}"},
    )  # fmt: skip


def trip(trip_id, lo, hi, start, end, **kw) -> Trip:
    return Trip(trip_id, start, end, lo, hi, hi - lo, **kw)


def bounds(seg: Segment) -> tuple:
    return (seg.start_lo, seg.start_hi, seg.start_basis, seg.end_lo, seg.end_hi)


def test_precedence_links_and_fill_in() -> None:
    hist = section(950, 980, at(5), at(6), source=HA_HISTORY)
    leg1 = section(1000, 1020, at(10), at(10.5))
    leg2 = section(1020, 1040, at(11.25), at(12))  # 45 min stop inside the journey
    trips = [
        trip(1, 900, 950, at(1), at(2), driving_min=60, travel_min=70,
             soc_start=80, soc_end=70, public_stops=1, public_soc_gain=20),
        trip(2, 950, 980, at(5) - 5 * MINUTE, at(6) - 3 * MINUTE),
        trip(3, 1000, 1040, at(10) - 5 * MINUTE, at(12) - 3 * MINUTE),
        trip(4, 1040, 1040, at(13), at(13.1)),  # 0 km
        trip(5, 2000, 2010, at(11), at(11.1)),  # contradicts the own odometer
    ]  # fmt: skip
    result = link(V, [hist, leg1, leg2], trips, now=at(100))

    # Before own recording: a `myskoda` segment; covered ranges add nothing.
    [(seg, soc)] = result.imported
    assert (seg.source, seg.cls, seg.state) == (MYSKODA, CANDIDATE_TRIP, CONSOLIDATED)
    assert (seg.odo_start, seg.odo_end, seg.flags) == (900, 950, CONTAINS_STOPS)
    assert bounds(seg) == (at(1), at(1) + MINUTE, MYSKODA, at(2), at(2) + MINUTE)
    assert soc == {"soc_start": 80, "soc_end": 70, "soc_after": None}
    assert result.links == (
        Link((V, "km", "", 950.0), 2, 30.0),
        Link((V, "km", "", 1000.0), 3, 20.0),
        Link((V, "km", "", 1020.0), 3, 20.0),
    )
    # F-21: the first leg's start and the last leg's end, nothing in between.
    h, s1, s2 = result.segments
    app = at(10) - 5 * MINUTE
    assert bounds(s1) == (app, app + MINUTE, MYSKODA, *bounds(leg1)[3:])
    assert bounds(s2)[:3] == bounds(leg2)[:3]
    assert (s2.end_lo, s2.end_hi, s2.end_basis) == (
        at(12) - 3 * MINUTE,
        at(12) - 2 * MINUTE,
        MYSKODA,
    )
    assert h.flags == s1.flags == s2.flags == MYSKODA_BOUNDS
    [mismatch] = result.findings
    assert (mismatch.kind, mismatch.keys) == (SOURCE_MISMATCH, ("i:5",))
    assert result.public_stops == (PublicStop(1, at(1), at(2) + MINUTE, 1, 20),)


def test_ambiguous_and_conservative_links() -> None:
    combined = section(0, 30, at(1), at(3), cls=COMBINED_SEGMENT)
    late = section(100, 110, at(10), at(11))
    f = section(300, 311, at(20), at(21))
    g = section(311, 320, at(22), at(23))
    k = section(400, 410, at(30), at(31))
    near = section(500, 510, at(40), at(41))
    edge = section(600, 610, at(50), at(51))
    trips = [
        trip(1, 0, 10, at(1) - 5 * MINUTE, at(1.5)),
        trip(2, 10, 30, at(2), at(3) - 3 * MINUTE),
        trip(3, 100, 110, at(10) + 5 * MINUTE, at(11) - 3 * MINUTE),
        trip(4, 300, 310, at(20) - 5 * MINUTE, at(21) - 3 * MINUTE),
        trip(5, 310, 320, at(22) - 5 * MINUTE, at(23) - 3 * MINUTE),
        trip(6, 400, 410, at(30) - 5 * MINUTE, at(31) - 3 * MINUTE, inconsistent=1),
        trip(7, 500, 510, at(40) + MINUTE // 2, at(41) - 11 * MINUTE),
        trip(8, 600, 610, at(50), at(51) - 3 * MINUTE),
    ]
    sections = [combined, late, f, g, k, near, edge]
    result = link(V, sections, trips, now=at(100))
    c2, late2, f2, g2, k2, near2, edge2 = result.segments

    # One section for two app trips: ambiguous, not narrowed.
    shared, outside = result.findings
    assert (shared.kind, shared.keys) == (AMBIGUOUS_LINK, ("i:1", "i:2", "s:0"))
    assert c2 == combined
    # App start after the own start interval: finding, start kept, end narrowed.
    assert (outside.kind, outside.keys) == (AMBIGUOUS_LINK, ("i:3",))
    app = at(10) + 5 * MINUTE
    assert (outside.at_lo, outside.at_hi) == (app, app + MINUTE)
    assert bounds(late2)[:3] == bounds(late)[:3] and late2.end_basis == MYSKODA
    # A 1 km overlap is quantization: no ambiguity, both trips narrow.
    assert Link((V, "km", "", 300.0), 5, 1.0) in result.links
    assert f2.start_basis == f2.end_basis == g2.start_basis == g2.end_basis == MYSKODA
    # An inconsistent row (HIS-06) never narrows.
    assert k2 == k
    # A start less than a minute after the own interval is a clock offset
    # (F-31): narrowed to the tolerated part, no finding.
    assert bounds(near2)[:3] == (at(40) - MINUTE // 2, at(40), MYSKODA)
    # The app minute ends where the own end interval begins: no common time.
    assert bounds(near2)[3:] == (at(41) - 10 * MINUTE, at(41) - 9 * MINUTE)
    # The app minute begins where the own start interval ends: that instant.
    assert bounds(edge2)[:3] == (at(50), at(50), MYSKODA)
    assert result.imported == ()


def test_partial_coverage_and_time_flags() -> None:
    own = section(1000, 1010, at(1.5), at(2))
    t = trip(1, 990, 1010, at(1), at(2), time_flags=1, soc_start=60, soc_end=55)
    result = link(V, [own], [t], now=at(2))
    [(seg, soc)] = result.imported
    assert (seg.odo_start, seg.odo_end, seg.state) == (990, 1000, "provisional")
    assert seg.flags == 0  # travel time equal to the driving time: no stops
    # Consolidated from `consolidate_after` after the end on (TRP-09).
    settled = seg.end_hi + 24 * HOUR
    for now, state in ((settled - 1, "provisional"), (settled, CONSOLIDATED)):
        assert link(V, [own], [t], now=now).imported[0][0].state == state
    # Ambiguous local start time: open over the hour; the end is not reached.
    assert bounds(seg) == (at(0), at(2) + MINUTE, OPEN, at(1), at(2) + MINUTE)
    assert soc == {"soc_start": 60, "soc_end": None, "soc_after": None}
    assert result.links == (Link((V, "km", "", 1000.0), 1, 10.0),)


def test_validation_rates_equal_the_known_ones() -> None:
    m = MINUTE
    sections = [
        section(0, 10, at(0), at(1)),  # A1 one to one, start inside
        section(10, 20, at(4), at(5)),  # A2 one to one, app start 4 min before
        section(20, 30, at(8), at(9)),  # A3 split by a 3 h parking
        section(30, 40, at(12), at(13)),
        section(40, 60, at(16), at(17)),  # A4 and A5 merged
        section(60, 70, at(20), at(21)),  # no app trip
        section(70, 80, at(24), at(25), cls=COMBINED_SEGMENT),  # A6, 2 min after
    ]
    trips = [
        trip(1, 0, 10, at(0) - 5 * m, at(1) - 3 * m),
        trip(2, 10, 20, at(4) - 15 * m, at(5) - 3 * m),
        trip(3, 20, 40, at(8) - 5 * m, at(13) - 3 * m),
        trip(4, 40, 50, at(16) - 5 * m, at(16.5)),
        trip(5, 50, 60, at(16.6), at(17) - 3 * m),
        trip(6, 70, 80, at(24) + 2 * m, at(25) - 3 * m),
        # No odometer range (inconsistent row): nothing to compare.
        replace(trip(7, 45, 45, at(16.2), at(16.3)), distance_km=1),
    ]
    rates = link(V, sections, trips, now=at(100)).rates
    assert rates == {
        "validation.app_journeys": 6,
        "validation.own_journeys": 7,
        "validation.recall": 0.5,
        "validation.split": 0.167,
        "validation.merged": 0.333,
        "validation.precision": 0.857,
        "validation.abstention": 0.143,
        "validation.start_inside": 0.333,
        "validation.start_before": 0.333,
        "validation.start_after": 0.333,
        "validation.start_median_min": 1.0,  # beyond the clock offset (F-31)
        "validation.start_p90_min": 3.0,
        "validation.end_inside": 1.0,
        "validation.end_before": 0.0,
        "validation.end_after": 0.0,
        "validation.end_median_min": 0.0,
        "validation.end_p90_min": 0.0,
    }


@pytest.mark.parametrize(("odo_end", "recall"), [(10, 1.0), (9, 0.5)])
def test_validation_matches_by_half_of_the_section(odo_end, recall) -> None:
    """TRP-14: an overlap of at least half, by distance."""
    sections = [section(0, 20, at(0), at(1)), section(30, 40, at(4), at(5))]
    trips = [trip(1, 0, odo_end, at(0), at(0.5)), trip(2, 30, 40, at(4), at(5))]
    rates = link(V, sections, trips, now=at(100)).rates
    assert rates["validation.app_journeys"] == 2
    assert rates["validation.recall"] == recall


def test_no_rates_without_a_comparable_trip() -> None:
    # The only app trip reaches far beyond the own sections.
    sections = [section(0, 10, at(0), at(1)), section(10, 12, at(4), at(5))]
    rates = link(V, sections, [trip(1, 8, 100, at(0.5), at(9))], now=at(100)).rates
    assert rates == {"validation.app_journeys": 0, "validation.own_journeys": 1}


# Two own sections: [100, 110] km from 10 to 11 h, [130, 140] km from 20 to 21 h.
END = 11.0 - 1 / 60  # the app minute after it is at the end of the first section


@pytest.mark.parametrize(
    ("start", "end", "odo", "flags", "mismatch"),
    [
        (1, 2, (90, 101), 0, False),  # before all: up to the lowest later start
        (1, 2, (90, 102), 0, True),
        (12, 13, (109, 120), 0, False),  # from the highest earlier end on
        (12, 13, (108, 120), 0, True),
        (9, END, (90, 108), 0, True),  # the end value one minute after its time
        (9, END - 1 / 3_600_000_000, (90, 108), 0, False),
        (22, 23, (139, 150), 0, False),
        (22, 23, (138, 150), 0, True),
        # A daylight-saving flag (bits 1, 2: start; 4, 8: end) leaves out its side.
        (12, 13, (105, 120), 0, True),
        (12, 13, (105, 120), 1, False),
        (12, 13, (105, 120), 2, False),
        (12, 13, (105, 120), 4, True),
        (12, 13, (105, 120), 8, True),
        (12, 13, (110, 135), 0, True),
        (12, 13, (110, 135), 1, True),
        (12, 13, (110, 135), 2, True),
        (12, 13, (110, 135), 4, False),
        (12, 13, (110, 135), 8, False),
    ],
)
def test_app_values_against_the_own_odometer(start, end, odo, flags, mismatch) -> None:
    """TRP-13: a value outside the own bounds at its time by more than 1 km."""
    sections = [section(100, 110, at(10), at(11)), section(130, 140, at(20), at(21))]
    app = Trip(1, at(start), at(end), *odo, 1, time_flags=flags)
    findings = link(V, sections, [app], now=at(100)).findings
    assert any(f.kind == SOURCE_MISMATCH for f in findings) is mismatch


def test_links_in_km_from_every_unit() -> None:
    """TRP-13: the overlap in km to three digits; touching is no overlap."""
    before_reset = replace(section(15, 20, at(1), at(2)), chain="before")
    plain = section(10, 30, at(5), at(6))
    miles = replace(section(100, 110, at(10), at(11)), unit="mi")  # 160.9344 km on
    other = replace(section(200, 210, at(20), at(21)), unit="")  # counts as km
    trips = [
        trip(1, 20, 40, at(5), at(6)),
        trip(2, 150, 177, at(10), at(11)),
        trip(3, 200, 210, at(20), at(21)),
    ]
    links = link(V, [before_reset, plain, miles, other], trips, now=at(100)).links
    assert [(x.segment_key[3], x.trip_id, x.overlap_km) for x in links] == [
        (10.0, 1, 10.0),
        (100.0, 2, 16.066),
        (200.0, 3, 10.0),
    ]


@pytest.mark.parametrize(
    ("own", "apps", "imported"),
    [  # apps as (distance, odometer start, end)
        ([], [(0, 10, 20)], []),
        ([], [(1, 10, 11)], [(10, 11)]),
        ([], [(10, 0, 10), (10, 5, 15)], [(0, 10), (10, 15)]),  # counted once
        ([(10, 15), (20, 25)], [(40, 0, 40)], [(0, 10), (15, 20), (25, 40)]),
    ],
)
def test_imported_ranges(own, apps, imported) -> None:
    """TRP-13: the uncovered parts of the app trips, none for 0 km."""
    sections = [
        section(lo, hi, at(10 * k), at(10 * k + 1)) for k, (lo, hi) in enumerate(own, 1)
    ]
    trips = [Trip(k, at(1), at(30), lo, hi, km) for k, (km, lo, hi) in enumerate(apps)]
    result = link(V, sections, trips, now=at(100))
    assert [(s.odo_start, s.odo_end) for s, _ in result.imported] == imported
    if not own:
        assert result.rates["validation.app_journeys"] == 0


@pytest.mark.parametrize(
    ("own", "app", "counts"),
    [  # compared: an odometer midpoint in the range of both, limits included
        ((10, 30), (0, 20), (1, 1)),
        ((10, 30), (0, 18), (0, 0)),
        ((0, 20), (10, 30), (1, 1)),
        ((0, 20), (12, 30), (0, 0)),
        ((0, 30), (10, 11), (1, 0)),  # 1 km is a journey, 0 km below is none
    ],
)
def test_validation_range(own, app, counts) -> None:
    """TRP-14: only where both own sections and app trips exist."""
    none = Trip(2, at(5), at(5.5), 12, 14, 0)
    trips = [trip(1, *app, at(5), at(5.5))] + [none] * (app == (10, 11))
    rates = link(V, [section(*own, at(5), at(6))], trips, now=at(100)).rates
    assert (
        rates["validation.app_journeys"],
        rates["validation.own_journeys"],
    ) == counts


@pytest.mark.parametrize(("gap", "journeys"), [(2 * HOUR - 1, 1), (2 * HOUR, 2)])
def test_journey_gap(gap, journeys) -> None:
    """TRP-14: legs less than `journey_gap` apart are one journey."""
    sections = [section(0, 10, at(1), at(2)), section(10, 20, at(2) + gap, at(9))]
    rates = link(V, sections, [trip(1, 0, 20, at(1), at(9))], now=at(100)).rates
    assert rates["validation.own_journeys"] == journeys


@pytest.mark.parametrize(
    ("app", "precision"),
    [  # one own journey of [100, 140] km: half of the app trip must lie in it
        ((130, 150), 1.0),
        ((131, 150), 0.667),
        ((139, 140), 1.0),  # 1 km
    ],
)
def test_validation_matches_by_half_of_the_app_trip(app, precision) -> None:
    """TRP-14: related by at least half of the app trip."""
    legs = [(0, 10), (100, 140), (200, 210)]
    sections = [section(*x, at(4 * k + 1), at(4 * k + 2)) for k, x in enumerate(legs)]
    trips = [
        trip(k, *x, at(4 * k + 1), at(4 * k + 2) - 3 * MINUTE)
        for k, x in enumerate([(0, 10), app, (200, 210)])
    ]
    rates = link(V, sections, trips, now=at(100)).rates
    assert rates["validation.precision"] == precision


@pytest.mark.parametrize(
    ("offset", "before", "after", "median"),
    [  # app start minus the upper bound of the own start interval of 10 minutes
        (-12 * MINUTE - 1, 1.0, 0.0, 0.0),
        (-12 * MINUTE, 0.0, 0.0, 0.0),
        (-11 * MINUTE, 0.0, 0.0, 0.0),
        (MINUTE, 0.0, 0.0, 0.0),
        (MINUTE + 1, 0.0, 1.0, 0.0),
        (MINUTE + 7_000_000, 0.0, 1.0, 0.1),
    ],
)
def test_start_deviation(offset, before, after, median) -> None:
    """TRP-14, F-31: an app minute within 1 min of the interval is inside."""
    app = trip(1, 0, 10, at(10) + offset, at(11) - 3 * MINUTE)
    rates = link(V, [section(0, 10, at(10), at(11))], [app], now=at(100)).rates
    assert rates["validation.start_before"] == before
    assert rates["validation.start_after"] == after
    assert rates["validation.start_median_min"] == median
