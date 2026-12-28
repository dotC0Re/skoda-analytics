"""Periods of the statistics and their earlier years (STA-06, STA-09.1, STA-10).

Pure calendar rules: which days a period has, how it is divided, which days of
an earlier year belong to it, and where both sides end while a period is still
running. Days are local dates; instants are µs UTC and follow ANA-07
(`periods.py`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Final

from .periods import local_date, midnight, to_us

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

PARTS: Final = {
    "week": ("day",),
    "month": ("day",),
    "quarter": ("month",),
    "season": ("month",),
    "year": ("month", "quarter"),
    "all": ("year",),
    "range": (),
}
"""The kinds of a period and how each can be divided (STA-06.1, 06.3)."""

RUNNING: Final = "running"
FUTURE: Final = "future"
COMPLETE: Final = "complete"

_MONTHS: Final = {"month": 1, "quarter": 3, "season": 3, "year": 12}
_DAY: Final = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Span:
    """The local days [first, after) of one period."""

    kind: str
    first: date
    after: date
    by_week: bool = False  # a week or a day of one: compared by weekday

    @property
    def year(self) -> int:
        """The year it is named after: ISO for weeks, the January of a season."""
        if self.by_week:
            return self.first.isocalendar().year
        return self.first.year + (self.kind == "season" and self.first.month == 12)

    def bounds(self, tz: ZoneInfo) -> tuple[int, int]:
        """[start, end) in µs UTC."""
        return midnight(self.first, tz), midnight(self.after, tz)

    def state(self, now: int, tz: ZoneInfo) -> str:
        """STA-06.6."""
        start, end = self.bounds(tz)
        return FUTURE if now < start else RUNNING if now < end else COMPLETE

    def parts(self, kind: str) -> list[Span]:
        """The parts of one of the kinds of `PARTS` (STA-06.3)."""
        found = []
        first = self.first
        while first < self.after:
            if kind == "day":
                part = Span(kind, first, first + _DAY, self.by_week)
            else:
                part = Span(kind, first, _months_later(first, _MONTHS[kind]))
            found.append(part)
            first = part.after
        return found

    def earlier(self, years: int) -> Span | None:
        """The counterpart that many years before (STA-10.1)."""
        if self.kind == "all" or self.first.year - years <= date.min.year:
            return None
        if self.by_week:
            year, week, weekday = self.first.isocalendar()
            try:
                first = date.fromisocalendar(year - years, week, weekday)
            except ValueError:  # no week 53
                return None
            return replace(self, first=first, after=first + (self.after - self.first))
        if self.kind in _MONTHS:  # whole months, 29 February included
            first = self.first.replace(year=self.first.year - years)
            return Span(self.kind, first, _months_later(first, _MONTHS[self.kind]))
        last = self.after - _DAY
        if _year_before(last, 1, first=False) >= self.first:
            return None  # a range that would overlap its counterpart
        first = _year_before(self.first, years, first=True)
        last = _year_before(last, years, first=False)
        return None if last < first else replace(self, first=first, after=last + _DAY)

    def cut(self, years: int, at: int, tz: ZoneInfo) -> int:
        """Where the counterpart ends if this period is known up to `at` (STA-10.2).

        The end is exclusive: a value at the same local time still belongs to it.
        """
        other = self.earlier(years)
        assert other is not None
        start, end = other.bounds(tz)
        local = _local(at, tz)
        if self.by_week:
            day = other.first + (local.date() - self.first)
        else:
            day = _year_before(local.date(), years, first=False)
            if day.day != local.day:  # 29 February: with the end of the 28th
                return min(max(midnight(day + _DAY, tz), start), end)
        return min(max(_instant(day, local.time(), tz) + 1, start), end)


def span_of(kind: str, day: date) -> Span:
    """The week, month, quarter, season or year that contains a day (STA-06.1)."""
    if kind == "week":
        first = day - timedelta(days=day.weekday())
        return Span(kind, first, first + timedelta(days=7), by_week=True)
    months = _MONTHS[kind]
    # Months since the year 0; a season begins a month before a quarter.
    shift = 1 if kind == "season" else 0
    n = day.year * 12 + day.month - 1 + shift
    n -= n % months + shift
    first = date(n // 12, n % 12 + 1, 1)
    return Span(kind, first, _months_later(first, months))


def neighbours(span: Span, start_known: bool, state: str) -> tuple[date | None, ...]:
    """First days of the periods before and after it, if there are any (LOG-38.1).

    `start_known`: the vehicle has a record before the period.
    """
    if span.kind in ("all", "range"):
        return None, None
    before = span_of(span.kind, span.first - _DAY).first if start_known else None
    return before, span.after if state == COMPLETE else None


def all_years(first: date, today: date) -> Span:
    """From the year of the first record to the current one."""
    start = date(min(first, today).year, 1, 1)
    return Span("all", start, date(today.year + 1, 1, 1))


def day_range(first: date, last: date) -> Span:
    """A range that contains both days."""
    return Span("range", first, last + _DAY)


def compared_end(bounds: tuple[int, int], newest: int | None) -> int | None:
    """The end of comparison, exclusive (STA-09.1).

    `newest` is the time of the newest odometer value; None without a value
    since the start of the period.
    """
    start, end = bounds
    if newest is None or newest < start:
        return None
    return min(newest + 1, end)


def today(now: int, tz: ZoneInfo) -> date:
    """The local date at `now`."""
    return local_date(now, tz)


def _months_later(first: date, months: int) -> date:
    n = first.year * 12 + first.month - 1 + months
    return date(n // 12, n % 12 + 1, 1)


def _year_before(day: date, years: int, *, first: bool) -> date:
    """The same date; 29 February becomes 1 March as the first day of a period
    and 28 February as the last one."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return date(day.year - years, 3, 1) if first else date(day.year - years, 2, 28)


def _local(at: int, tz: ZoneInfo) -> datetime:
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=at)).astimezone(
        tz
    )


def _instant(day: date, clock: time, tz: ZoneInfo) -> int:
    """A local time in µs UTC: the first one of two, or the end of the gap."""
    local = datetime.combine(day, clock.replace(fold=0), tzinfo=tz)
    late = to_us(local)
    if _local(late, tz).replace(tzinfo=None) == local.replace(tzinfo=None):
        return late
    early = to_us(local.replace(fold=1))  # before the gap
    offset = _local(late, tz).utcoffset()
    while late - early > 1:
        middle = (early + late) // 2
        if _local(middle, tz).utcoffset() == offset:
            late = middle
        else:
            early = middle
    return late
