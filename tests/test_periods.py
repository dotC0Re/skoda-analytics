"""Period values (ANA-07, STA-01, T-ANA-04); synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics.periods import (
    GRANULARITIES,
    PublishedSegment,
    compute_periods,
    compute_windows,
    period_bounds,
    split_period,
)

BER = ZoneInfo("Europe/Berlin")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def us(y, mo, d, h=0, mi=0, tz=BER):
    return (datetime(y, mo, d, h, mi, tzinfo=tz) - EPOCH) // timedelta(microseconds=1)


def utc(us_):
    return EPOCH + timedelta(microseconds=us_)


def seg(lo, hi, dist=10.0, cls="candidate_trip", src="own"):
    return PublishedSegment(cls, src, dist, lo, hi)


def run(segs, now, ev=(), tz=BER):
    return compute_periods(segs, sorted(ev), now, tz).periods


@pytest.mark.parametrize(
    ("gran", "day", "hours"),
    [
        ("day", (2026, 3, 29), 23),
        ("day", (2026, 10, 25), 25),
        ("day", (2026, 6, 1), 24),
        ("week", (2026, 3, 25), 7 * 24 - 1),  # the week of the DST day
        ("month", (2028, 2, 10), 29 * 24),
        ("year", (2028, 5, 1), 366 * 24),
        ("year", (2027, 5, 1), 365 * 24),
    ],
)
def test_period_lengths(gran, day, hours):
    start, end = period_bounds(gran, us(*day, 12), BER)
    assert (end - start) // 3_600_000_000 == hours
    local = utc(start).astimezone(BER)
    assert (local.hour, local.minute) == (0, 0)


def test_iso_week_starts_monday_and_week_53():
    start, end = period_bounds(
        "week", us(2027, 1, 1, 12), BER
    )  # Friday of ISO week 53 of 2026
    assert utc(start).astimezone(BER).date().isoformat() == "2026-12-28"
    assert utc(end).astimezone(BER).date().isoformat() == "2027-01-04"
    assert utc(start).astimezone(BER).isoweekday() == 1
    assert datetime(2027, 1, 4).isocalendar().week == 1


def test_midnight_that_does_not_exist_or_is_ambiguous():
    # Brazil 2018: the day started at 01:00 local time (midnight skipped).
    sp = ZoneInfo("America/Sao_Paulo")
    start, _ = period_bounds("day", us(2018, 11, 4, 12, tz=sp), sp)
    assert utc(start) == datetime(2018, 11, 4, 3, tzinfo=UTC)
    assert utc(start).astimezone(sp).hour == 1
    # Cuba 2020: midnight occurs twice, the earlier instant (fold 0) applies.
    cu = ZoneInfo("America/Havana")
    start, _ = period_bounds("day", us(2020, 11, 1, 12, tz=cu), cu)
    assert utc(start) == datetime(2020, 11, 1, 4, tzinfo=UTC)
    # Samoa 2011: 30 December does not exist; the day before is the 29th.
    apia = ZoneInfo("Pacific/Apia")
    day = run([], us(2011, 12, 31, 12, tz=apia), tz=apia)["day"]
    assert day.previous.start == utc(us(2011, 12, 29, tz=apia))
    assert day.previous.end == day.current.start == utc(us(2011, 12, 31, tz=apia))
    # The previous period ends exactly where the next starts.
    prev = run([], us(2020, 11, 1, 12, tz=cu), tz=cu)["day"]
    assert prev.previous.end == prev.current.start == utc(start)


def test_allocation_to_start_period_without_split():
    now = us(2026, 6, 10, 12)  # Wednesday
    # Starts Tuesday 23:40-23:50, ends after midnight: all of it to Tuesday.
    s = [seg(us(2026, 6, 9, 23, 40), us(2026, 6, 9, 23, 50), 42.0)]
    p = run(s, now)
    assert p["day"].previous.known_distance == 42.0
    assert p["day"].current.known_distance is None
    assert p["week"].current.known_distance == 42.0


def test_start_interval_crossing_midnight_is_uncertain_per_granularity():
    """F-28: the period of the upper start bound, marked as uncertain."""
    now = us(2026, 6, 10, 12)  # Wednesday, ISO week of Mon 8 June
    s = [
        seg(
            us(2026, 6, 9, 23, 50),
            us(2026, 6, 10, 0, 10),
            5.0,
            "combined_segment",
            "ha_history",
        )
    ]
    p = run(s, now)
    today, yesterday = p["day"].current, p["day"].previous
    assert (today.known_distance, today.detected_sections) == (5.0, 1)
    assert (today.uncertain_distance, today.uncertain_sections) == (5.0, 1)
    assert today.imported_distance == 5.0
    assert yesterday.known_distance is None and yesterday.uncertain_distance == 0
    # A start interval from midnight on lies in one day.
    p_exact = run([seg(us(2026, 6, 10), us(2026, 6, 10, 0, 10))], now)
    assert p_exact["day"].current.uncertain_distance == 0.0
    # Inside one week, month and year: allocated there and not uncertain.
    for g in ("week", "month", "year"):
        assert p[g].current.known_distance == 5.0
        assert p[g].current.detected_sections == 1
        assert p[g].current.imported_distance == 5.0
        assert p[g].current.uncertain_distance == 0.0


def test_crossings_of_week_month_and_year_boundaries():
    # Sunday -> Monday, 30 Jun -> 1 Jul, 31 Dec -> 1 Jan (ISO week 53 spans it).
    for lo, hi, gran in (
        (us(2026, 6, 28, 23, 50), us(2026, 6, 29, 0, 10), "week"),
        (us(2026, 6, 30, 23, 55), us(2026, 7, 1, 0, 5), "month"),
        (us(2026, 12, 31, 23, 55), us(2027, 1, 1, 0, 5), "year"),
    ):
        p = run([seg(lo, hi)], hi + 12 * 3_600_000_000)
        assert p[gran].current.known_distance == 10.0
        assert p[gran].current.uncertain_distance == 10.0
        assert p[gran].current.uncertain_sections == 1
        assert p[gran].previous.known_distance is None
        assert p[gran].previous.uncertain_distance == 0.0
    assert p["week"].current.start == utc(us(2026, 12, 28))  # ISO week 53
    assert p["week"].current.uncertain_distance == 0.0  # inside that week


def test_unbounded_start_counts_by_upper_bound_as_uncertain():
    s = [seg(None, us(2026, 6, 10, 8))]
    p = run(s, us(2026, 6, 10, 12))
    for g in GRANULARITIES:
        assert p[g].current.known_distance == 10.0
        assert p[g].current.uncertain_distance == 10.0


def test_quantities_and_zero_with_evidence():
    now = us(2026, 6, 10, 12)
    s = [
        seg(us(2026, 6, 10, 7), us(2026, 6, 10, 8), 12.0),
        seg(us(2026, 6, 10, 9), us(2026, 6, 10, 9, 5), 8.0, "combined_segment"),
        seg(
            us(2026, 6, 10, 10), us(2026, 6, 10, 10, 5), 30.0, "unallocated", "myskoda"
        ),
    ]
    day = run(s, now)["day"].current
    assert (day.known_distance, day.unexplained_distance, day.detected_sections) == (
        50.0,
        30.0,
        2,
    )
    assert day.imported_distance == 30.0
    # Evidence without movement: 0; without evidence: no value.
    day = run([], now, [us(2026, 6, 10, 3)])["day"].current
    assert (day.known_distance, day.unexplained_distance, day.detected_sections) == (
        0.0,
        0.0,
        0,
    )
    day = run([], now, [us(2026, 6, 9, 23, 59)])["day"]
    assert day.current.known_distance is None
    assert day.previous.known_distance == 0.0  # evidence in yesterday only
    day = run([], now, [us(2026, 6, 10)])["day"]  # midnight belongs to today
    assert (day.previous.known_distance, day.current.known_distance) == (None, 0.0)
    assert run([], now, [us(2026, 6, 9, 23, 59)])["week"].current.known_distance == 0.0


def test_rollover_resets_current_and_previous_carries_the_value():
    s = [seg(us(2026, 6, 10, 7), us(2026, 6, 10, 8), 12.0)]
    before = compute_periods(s, [us(2026, 6, 10, 8)], us(2026, 6, 10, 23, 59), BER)
    after = compute_periods(s, [us(2026, 6, 10, 8)], us(2026, 6, 11, 0, 1), BER)
    assert (
        before.next_rollover
        == utc(us(2026, 6, 11))
        == after.periods["day"].current.start
    )
    assert after.next_rollover == utc(us(2026, 6, 12))
    assert after.periods["day"].current.known_distance is None  # no evidence yet
    assert after.periods["day"].previous.known_distance == 12.0
    assert (
        after.periods["week"].current.known_distance == 12.0
    )  # same week, no rollover
    # Downward revision after the rollover lowers previous (and the week).
    revised = compute_periods(
        [seg(us(2026, 6, 10, 7), us(2026, 6, 10, 8), 9.0)], [], us(2026, 6, 11, 1), BER
    )
    assert revised.periods["day"].previous.known_distance == 9.0


def test_week_month_year_rollover_values():
    s = [seg(us(2026, 6, 28, 10), us(2026, 6, 28, 11), 7.0)]  # Sunday
    p = run(s, us(2026, 6, 29, 0, 30), [us(2026, 6, 29, 0, 20)])  # Monday
    assert p["week"].previous.known_distance == 7.0
    assert p["week"].current.known_distance == 0.0
    assert p["week"].current.start == utc(us(2026, 6, 29))
    assert p["week"].previous.start == utc(us(2026, 6, 22))
    assert p["month"].current.known_distance == 7.0
    # 1 January: the previous year carries the value, the new year has no value yet.
    s = [seg(us(2026, 12, 31, 10), us(2026, 12, 31, 11), 3.0)]
    p = run(s, us(2027, 1, 1, 0, 5))
    assert p["year"].previous.known_distance == 3.0
    assert p["year"].current.known_distance is None
    assert p["month"].previous.known_distance == 3.0


def test_leap_day():
    s = [seg(us(2028, 2, 29, 10), us(2028, 2, 29, 11), 4.0)]
    p = run(s, us(2028, 3, 1, 9))
    assert p["day"].previous.known_distance == 4.0
    assert (p["day"].previous.start, p["day"].previous.end) == (
        utc(us(2028, 2, 29)),
        utc(us(2028, 3, 1)),
    )
    assert p["month"].previous.known_distance == 4.0
    assert p["month"].previous.end - p["month"].previous.start == timedelta(days=29)


def test_dst_days_and_section_across_the_switch():
    # Spring: the section starts before the switch at 02:00; the day is 23 h long.
    s = [seg(us(2026, 3, 29, 1, 40), us(2026, 3, 29, 1, 50), 15.0)]
    p = run(s, us(2026, 3, 30, 9))
    assert p["day"].previous.known_distance == 15.0
    assert p["day"].previous.end - p["day"].previous.start == timedelta(hours=23)
    # Autumn day of 25 h: a start interval across the repeated hour is inside it.
    fall = [seg(us(2026, 10, 25, 1, 30), us(2026, 10, 25, 3, 30), 6.0)]
    p = run(fall, us(2026, 10, 26, 9))
    assert p["day"].previous.known_distance == 6.0
    assert p["day"].previous.end - p["day"].previous.start == timedelta(hours=25)


def test_imported_data_in_past_and_previous_periods():
    now = us(2026, 6, 10, 12)
    old = seg(us(2026, 1, 5, 8), us(2026, 1, 5, 9), 100.0, src="myskoda")
    prev_month = seg(
        us(2026, 5, 20, 8), us(2026, 5, 20, 9), 40.0, "combined_segment", "ha_history"
    )
    p = run([old, prev_month], now, [us(2026, 6, 9)])
    assert p["month"].previous.known_distance == 40.0
    assert p["month"].previous.imported_distance == 40.0
    assert p["month"].current.known_distance == 0.0
    assert (
        p["year"].current.known_distance == 140.0
    )  # past imported periods count in the year
    assert p["year"].current.imported_distance == 140.0
    assert p["week"].previous.known_distance is None  # a past period without evidence


def test_open_section_across_midnight_counts_in_start_period():
    s = [seg(us(2026, 6, 10, 23, 30), us(2026, 6, 10, 23, 40), 25.0)]
    p = run(s, us(2026, 6, 11, 0, 30))  # still driving, current distance 25
    assert p["day"].previous.known_distance == 25.0
    assert p["day"].current.known_distance is None


def test_time_zone_change_recomputes_without_rebuild():
    s = [seg(us(2026, 6, 10, 22, 30), us(2026, 6, 10, 22, 40), 10.0)]  # 20:30 UTC
    now = us(2026, 6, 10, 22, 50)
    assert run(s, now, tz=BER)["day"].current.known_distance == 10.0
    tokyo = ZoneInfo("Asia/Tokyo")  # already 11 June 05:30 there
    t = compute_periods(s, [], now, tokyo)
    assert t.time_zone == "Asia/Tokyo"
    assert t.periods["day"].current.start == utc(us(2026, 6, 10, 15, tz=UTC))
    assert t.periods["day"].current.known_distance == 10.0
    assert t.periods["day"].previous.known_distance is None
    assert t.periods["day"].current.start != run(s, now)["day"].current.start


def test_any_window_and_the_finer_periods_inside() -> None:
    """ANA-07: any window by the same rules, with the limits of a period."""
    lo, hi = period_bounds("day", us(2026, 6, 10, 12), BER)
    assert period_bounds("day", lo - 1, BER)[1] == lo
    assert period_bounds("day", lo, BER) == (lo, hi)
    for at, evidence, distance in (  # the upper start bound decides
        (lo - 1, [], None),
        (lo, [], 10.0),
        (hi - 1, [], 10.0),
        (hi, [], None),
        (hi, [lo], 0.0),
    ):
        [got] = compute_windows([seg(None, at)], evidence, [(lo, hi)])
        assert got.known_distance == distance, (at - lo, evidence)
    week = period_bounds("week", lo, BER)
    days = split_period("day", *week, BER)
    assert len(days) == 7 and (days[0][0], days[-1][1]) == week
    assert [end for _, end in days[:-1]] == [start for start, _ in days[1:]]
