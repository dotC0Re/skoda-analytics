"""Periods of the statistics and their earlier years, dates by hand (T-STA-03)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics.periods import to_us
from custom_components.skoda_analytics.spans import (
    COMPLETE,
    FUTURE,
    PARTS,
    RUNNING,
    Span,
    all_years,
    compared_end,
    day_range,
    neighbours,
    span_of,
    today,
)

BERLIN = ZoneInfo("Europe/Berlin")
D = date.fromisoformat


def utc(text: str) -> int:
    return to_us(datetime.fromisoformat(text).replace(tzinfo=UTC))


def days(span: Span | None) -> tuple[str, str] | None:
    return span and (str(span.first), str(span.after))


@pytest.mark.parametrize(
    ("kind", "day", "first", "after", "year"),
    [
        ("week", "2027-01-01", "2026-12-28", "2027-01-04", 2026),  # 53
        ("week", "2022-01-01", "2021-12-27", "2022-01-03", 2021),  # 52
        ("week", "2025-01-01", "2024-12-30", "2025-01-06", 2025),  # 1
        ("week", "2025-01-05", "2024-12-30", "2025-01-06", 2025),
        ("week", "2025-01-06", "2025-01-06", "2025-01-13", 2025),
        ("month", "2026-12-31", "2026-12-01", "2027-01-01", 2026),
        ("month", "2028-02-29", "2028-02-01", "2028-03-01", 2028),
        ("quarter", "2026-03-31", "2026-01-01", "2026-04-01", 2026),
        ("quarter", "2026-04-01", "2026-04-01", "2026-07-01", 2026),
        ("quarter", "2026-12-31", "2026-10-01", "2027-01-01", 2026),
        ("season", "2026-11-30", "2026-09-01", "2026-12-01", 2026),
        ("season", "2026-12-01", "2026-12-01", "2027-03-01", 2027),
        ("season", "2027-01-01", "2026-12-01", "2027-03-01", 2027),
        ("season", "2028-02-29", "2027-12-01", "2028-03-01", 2028),
        ("season", "2027-03-01", "2027-03-01", "2027-06-01", 2027),
        ("season", "2027-08-31", "2027-06-01", "2027-09-01", 2027),
        ("year", "2026-12-31", "2026-01-01", "2027-01-01", 2026),
        ("year", "2027-01-01", "2027-01-01", "2028-01-01", 2027),
    ],
)
def test_the_period_of_a_day(
    kind: str, day: str, first: str, after: str, year: int
) -> None:
    """T-STA-03: STA-06.1, 06.2; the parts are exactly the period (06.3). A
    winter is named after its January, a week after its ISO year (LOG-38.7)."""
    span = span_of(kind, D(day))
    assert days(span) == (first, after)
    assert span.year == year
    for part in PARTS[kind]:
        parts = span.parts(part)
        assert (parts[0].first, parts[-1].after) == (span.first, span.after)
        for a, b in zip(parts, parts[1:], strict=False):
            assert a.after == b.first
        if part != "day":
            assert all(p == span_of(part, p.first) for p in parts)


@pytest.mark.parametrize(
    ("kind", "day", "before", "after"),
    [
        ("week", "2026-12-28", "2026-12-21", "2027-01-04"),  # week 53
        ("week", "2027-01-04", "2026-12-28", "2027-01-11"),
        ("month", "2028-03-31", "2028-02-01", "2028-04-01"),
        ("month", "2026-12-05", "2026-11-01", "2027-01-01"),
        ("quarter", "2026-02-14", "2025-10-01", "2026-04-01"),
        ("season", "2027-01-14", "2026-09-01", "2027-03-01"),  # winter
        ("season", "2026-10-14", "2026-06-01", "2026-12-01"),
        ("year", "2026-02-14", "2025-01-01", "2027-01-01"),
        ("range", "2026-02-14", None, None),
        ("all", "2026-02-14", None, None),
    ],
)
def test_neighbours(kind: str, day: str, before: str | None, after: str | None) -> None:
    """T-LOG-30: LOG-38.1: one step back and forth returns to the same period."""

    def text(found: tuple[date | None, ...]) -> list[str | None]:
        return [d and d.isoformat() for d in found]

    on = date.fromisoformat(day)
    fixed = {"range": day_range(on, on), "all": all_years(on, on)}
    span = fixed.get(kind) or span_of(kind, on)
    assert text(neighbours(span, True, "complete")) == [before, after]
    # Nothing lies before the first record and after a period that lasts.
    assert text(neighbours(span, False, "complete")) == [None, after]
    for state in ("running", "future"):
        assert text(neighbours(span, True, state)) == [before, None]
    if before and after:
        earlier, later = (span_of(kind, date.fromisoformat(d)) for d in (before, after))
        assert (earlier.after, later.first) == (span.first, span.after)


def test_number_of_parts_all_years_and_ranges() -> None:
    """T-STA-03: STA-06.1, 06.3."""
    for kind, day, part, count in (
        ("week", "2026-03-29", "day", 7),
        ("month", "2028-02-01", "day", 29),
        ("quarter", "2026-05-05", "month", 3),
        ("season", "2026-12-05", "month", 3),
        ("year", "2026-05-05", "month", 12),
        ("year", "2026-05-05", "quarter", 4),
    ):
        assert len(span_of(kind, D(day)).parts(part)) == count, (kind, part)
    years = all_years(D("2024-12-31"), D("2027-01-01"))
    assert days(years) == ("2024-01-01", "2028-01-01")
    assert [p.first.year for p in years.parts("year")] == [2024, 2025, 2026, 2027]
    # A clock that was ahead: at least the current year.
    assert days(all_years(D("2028-01-01"), D("2027-01-01")))[0] == "2027-01-01"
    assert days(day_range(D("2026-05-01"), D("2026-05-01"))) == (
        "2026-05-01",
        "2026-05-02",
    )


def test_midnights() -> None:
    """T-STA-03: STA-06.1, 06.4: both DST days, midnight twice and never."""
    for zone, day, start, end in (
        ("Europe/Berlin", "2027-03-28", "2027-03-27T23:00", "2027-03-28T22:00"),
        ("Europe/Berlin", "2027-10-31", "2027-10-30T22:00", "2027-10-31T23:00"),
        ("America/Sao_Paulo", "2018-11-04", "2018-11-04T03:00", "2018-11-05T02:00"),
        ("America/Havana", "2018-11-04", "2018-11-04T04:00", "2018-11-05T05:00"),
    ):
        span = Span("day", D(day), date.fromordinal(D(day).toordinal() + 1))
        assert span.bounds(ZoneInfo(zone)) == (utc(start), utc(end)), day
    assert today(utc("2026-12-31T22:59:59"), BERLIN) == D("2026-12-31")
    assert today(utc("2026-12-31T23:00"), BERLIN) == D("2027-01-01")


def test_state_and_end_of_comparison() -> None:
    """T-STA-03: STA-06.6, 09.1, each at the first and the last moment."""
    span = span_of("month", D("2026-12-05"))
    start, end = bounds = span.bounds(BERLIN)
    assert (start, end) == (utc("2026-11-30T23:00"), utc("2026-12-31T23:00"))
    for now, state in (
        (start - 1, FUTURE),
        (start, RUNNING),
        (end - 1, RUNNING),
        (end, COMPLETE),
    ):
        assert span.state(now, BERLIN) == state
    for newest, compared in (
        (None, None),
        (start - 1, None),
        (start, start + 1),  # the value itself is included
        (end - 2, end - 1),
        (end - 1, end),
        (end, end),
        (end + 5, end),
    ):
        assert compared_end(bounds, newest) == compared, newest


@pytest.mark.parametrize(
    ("span", "years", "expected"),
    [
        # Weeks by number, their days by weekday.
        (span_of("week", D("2025-01-01")), 1, ("2024-01-01", "2024-01-08")),
        (span_of("week", D("2026-12-28")), 1, None),  # no week 53 in 2025
        (span_of("week", D("2026-12-28")), 6, ("2020-12-28", "2021-01-04")),
        (span_of("week", D("2025-01-01")).parts("day")[4], 1, "2024-01-05"),
        (span_of("week", D("2026-12-28")).parts("day")[0], 1, None),
        # Whole months, 29 February included.
        (span_of("month", D("2025-02-01")), 1, ("2024-02-01", "2024-03-01")),
        (span_of("month", D("2028-02-01")), 1, ("2027-02-01", "2027-03-01")),
        (span_of("season", D("2025-01-05")), 1, ("2023-12-01", "2024-03-01")),
        (span_of("quarter", D("2026-11-05")), 2, ("2024-10-01", "2025-01-01")),
        (span_of("year", D("2026-11-05")), 10, ("2016-01-01", "2017-01-01")),
        # Days of a month by date.
        (span_of("month", D("2026-12-01")).parts("day")[27], 1, "2025-12-28"),
        (span_of("month", D("2028-02-01")).parts("day")[28], 1, None),
        (span_of("month", D("2028-02-01")).parts("day")[28], 4, "2024-02-29"),
        # Ranges with 29 February.
        (day_range(D("2028-02-29"), D("2028-02-29")), 1, None),
        (day_range(D("2028-02-29"), D("2028-02-29")), 4, "2024-02-29"),
        (
            day_range(D("2028-02-29"), D("2028-03-10")),
            1,
            ("2027-03-01", "2027-03-11"),
        ),
        (
            day_range(D("2028-02-20"), D("2028-02-29")),
            1,
            ("2027-02-20", "2027-03-01"),
        ),
        # Longest range without an overlap, and one day more.
        (
            day_range(D("2026-03-01"), D("2027-02-28")),
            1,
            ("2025-03-01", "2026-03-01"),
        ),
        (day_range(D("2026-03-01"), D("2027-03-01")), 1, None),
        (day_range(D("2026-03-01"), D("2027-03-01")), 5, None),
        (
            day_range(D("2027-03-01"), D("2028-02-29")),
            1,
            ("2026-03-01", "2027-03-01"),
        ),
        (all_years(D("2024-01-01"), D("2026-01-01")), 1, None),
        (span_of("year", D("0003-01-01")), 2, None),
        (span_of("year", D("0003-01-01")), 1, ("0002-01-01", "0003-01-01")),
    ],
)
def test_counterparts(span: Span, years: int, expected: object) -> None:
    """T-STA-03: STA-10.1; a day is given by its first date."""
    found = span.earlier(years)
    if isinstance(expected, str):
        assert found is not None and str(found.first) == expected
        assert (found.after - found.first).days == 1
    else:
        assert days(found) == expected
    if found is not None:
        assert (found.kind, found.by_week) == (span.kind, span.by_week)


@pytest.mark.parametrize(
    ("span", "at", "years", "until"),
    [
        # Same date and time; the zone's offset of that year.
        (("year", "2026-05-05"), "2026-07-15T10:00", 1, "2025-07-15T10:00"),
        (("month", "2028-03-05"), "2028-03-05T10:00", 1, "2027-03-05T10:00"),
        # 26 March: summer time in 2028 only.
        (("month", "2028-03-05"), "2028-03-26T10:00", 1, "2027-03-26T11:00"),
        (("season", "2028-01-05"), "2028-01-05T10:00", 1, "2027-01-05T10:00"),
        # 29 February: the end of the 28th, also at the first moment.
        (("month", "2028-02-05"), "2028-02-28T23:00", 1, "2027-02-28T23:00"),
        (("year", "2028-02-05"), "2028-02-29T14:00", 1, "2027-02-28T23:00"),
        (("year", "2028-02-05"), "2028-02-29T14:00", 4, "2024-02-29T14:00"),
        # A week by weekday: Tuesday 29 February and Tuesday 2 March.
        (("week", "2028-02-29"), "2028-02-29T14:00", 1, "2027-03-02T14:00"),
        # 02:30 does not exist on 28 March 2027, and exists twice on 31 October.
        (("year", "2028-05-05"), "2028-03-28T00:30", 1, "2027-03-28T01:00"),
        (("year", "2028-05-05"), "2028-10-31T01:30", 1, "2027-10-31T00:30"),
        # The second 02:30 of this year.
        (("year", "2027-05-05"), "2027-10-31T01:30", 1, "2026-10-31T01:30"),
    ],
)
def test_cut(span: tuple, at: str, years: int, until: str) -> None:
    """T-STA-03: STA-10.2; times in UTC, local times are one or two hours later."""
    end = span_of(span[0], D(span[1])).cut(years, utc(at), BERLIN)
    whole_day = until == "2027-02-28T23:00"
    assert end == utc(until) + (not whole_day)


def test_cut_stays_inside_the_counterpart() -> None:
    """T-STA-03: STA-10.1, 10.2: nothing before its start, nothing after its end."""
    span = day_range(D("2028-02-29"), D("2028-03-10"))
    start, _ = span.earlier(1).bounds(BERLIN)
    assert span.cut(1, utc("2028-02-29T14:00"), BERLIN) == start  # empty
    assert span.cut(1, utc("2028-02-29T23:00"), BERLIN) == start + 1
    # The last moment of a day of a week.
    day = span_of("week", D("2028-02-29")).parts("day")[1]
    start, end = day.bounds(BERLIN)
    other = day.earlier(1).bounds(BERLIN)
    assert day.cut(1, end - 1, BERLIN) == other[1]
    assert day.cut(1, start, BERLIN) == other[0] + 1
    # 25 hours here, 24 there: the additional hour ends nowhere else.
    day = span_of("month", D("2027-10-31")).parts("day")[30]
    start, end = day.bounds(BERLIN)
    other = day.earlier(1).bounds(BERLIN)
    assert end - start > other[1] - other[0]
    assert day.cut(1, end - 1, BERLIN) == other[1]


def test_a_time_in_the_gap_ends_exactly_with_it() -> None:
    """T-STA-03: STA-10.2, to the microsecond."""
    span = span_of("year", D("2028-05-05"))
    gap = utc("2028-03-28T00:00")  # 02:00 to 03:00 local time in 2027
    end = utc("2027-03-28T01:00")
    assert span.cut(1, gap - 1, BERLIN) == end
    for later in (0, 1, 2, 3, 3_600_000_000 - 1):
        assert span.cut(1, gap + later, BERLIN) == end + 1, later
    assert span.cut(1, gap + 3_600_000_000 + 1, BERLIN) == end + 2
