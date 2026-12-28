"""Period values of the domain sensors (ANA-07, STA-01; F-23).

A pure function of the published segments of one vehicle, the evidence times
of its accepted odometer values, the time zone and the current time. No Home
Assistant, no database, no I/O: the runtime maps the stored rows to the input
types below and runs :func:`compute_periods` on every publication, at the next
rollover and on a change of the time zone. Nothing here is stored.

Periods are calendar day, ISO week (Monday start), month and year as
half-open intervals [start, end) in the given time zone. All instants are
microseconds since the epoch (UTC, D-01); the output carries aware UTC
datetimes for ``last_reset`` and the attributes.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Sequence
    from zoneinfo import ZoneInfo

GRANULARITIES: Final = ("day", "week", "month", "year")
"""Period keys, also the suffix of the sensor unique IDs (ANA-06)."""

SOURCE_OWN: Final = "own"
"""Any other source (`ha_history`, `myskoda`) counts as imported."""

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_DETECTED: Final = frozenset({"candidate_trip", "combined_segment"})
_UNEXPLAINED: Final = "unallocated"


@dataclass(frozen=True, slots=True)
class PublishedSegment:
    """What the periods need of one published odometer segment (TRP-09).

    ``classification`` is the segment class (``candidate_trip``,
    ``combined_segment``, ``unallocated``), ``source`` its source (``own``,
    ``ha_history``, ``myskoda``). ``distance`` is ``odo_end - odo_start`` in the
    binding unit; the module is unit-agnostic. The start interval is
    [``start_lo_us``, ``start_hi_us``] with ``lo <= hi``; a missing lower bound
    is unknown. An ``open`` section is passed with its current distance.
    """

    classification: str
    source: str
    distance: float
    start_lo_us: int | None
    start_hi_us: int


@dataclass(frozen=True, slots=True)
class PeriodValue:
    """The values of one period (ANA-07).

    The three quantities are ``None`` ("no value") until the period has
    evidence: an accepted odometer value with an evidence time inside it or an
    allocated segment. With evidence and no movement they are 0.
    ``uncertain_*`` and ``imported_distance`` are always numbers: the part of
    the allocated segments whose start interval begins before the period
    (F-28), and the part of ``known_distance`` from imported segments.
    """

    start: datetime
    end: datetime
    known_distance: float | None
    unexplained_distance: float | None
    detected_sections: int | None
    uncertain_distance: float
    uncertain_sections: int
    imported_distance: float


@dataclass(frozen=True, slots=True)
class PeriodPair:
    """The running period and the completed one before it."""

    current: PeriodValue
    previous: PeriodValue


@dataclass(frozen=True, slots=True)
class PeriodResult:
    """All granularities for one vehicle at one instant.

    ``periods`` is keyed by :data:`GRANULARITIES`. ``next_rollover`` is the next
    period boundary of any granularity (always the end of the current day).
    """

    time_zone: str
    periods: dict[str, PeriodPair]
    next_rollover: datetime


def period_bounds(granularity: str, at_us: int, tz: ZoneInfo) -> tuple[int, int]:
    """Return [start, end) in µs UTC of the period containing ``at_us``."""
    return _bounds(
        granularity, _first_day(granularity, local_date(at_us, tz)), tz, at_us
    )


def windows(now_us: int, tz: ZoneInfo) -> list[tuple[int, int]]:
    """All previous and current periods of every granularity at ``now_us``.

    The runtime looks up the first odometer evidence inside each; those times
    suffice as ``evidence_us`` of :func:`compute_periods`.
    """
    return [w for g in GRANULARITIES for w in _windows(g, now_us, tz)]


def compute_periods(
    segments: Sequence[PublishedSegment],
    evidence_us: Sequence[int],
    now_us: int,
    tz: ZoneInfo,
) -> PeriodResult:
    """Compute the current and previous period values per granularity (ANA-07).

    ``evidence_us`` are the evidence times (TRP-07) of the accepted odometer
    values of the vehicle, ascending; the first inside each of :func:`windows`
    suffices.
    """
    windows = {g: _windows(g, now_us, tz) for g in GRANULARITIES}
    accs = {g: (_Acc(), _Acc()) for g in GRANULARITIES}  # (previous, current)
    for seg in segments:
        for gran, (prev, cur) in windows.items():
            for window, acc in ((prev, accs[gran][0]), (cur, accs[gran][1])):
                acc.add(seg, *window)
    periods = {}
    for gran, (prev, cur) in windows.items():
        pair = []
        for window, acc in ((cur, accs[gran][1]), (prev, accs[gran][0])):
            has_evidence = acc.allocated > 0 or _any_between(evidence_us, *window)
            pair.append(acc.value(window, has_evidence))
        periods[gran] = PeriodPair(current=pair[0], previous=pair[1])
    next_rollover = min(w[1][1] for w in windows.values())
    return PeriodResult(tz.key, periods, _utc(next_rollover))


def split_period(
    granularity: str, start: int, end: int, tz: ZoneInfo
) -> list[tuple[int, int]]:
    """The periods of a finer granularity inside [start, end), ascending."""
    parts = []
    while start < end:
        parts.append(period_bounds(granularity, start, tz))
        start = parts[-1][1]
    return parts


def compute_windows(
    segments: Sequence[PublishedSegment],
    evidence_us: Sequence[int],
    windows: Sequence[tuple[int, int]],
) -> list[PeriodValue]:
    """The values of any windows, by the same rules as :func:`compute_periods`."""
    values = []
    for window in windows:
        acc = _Acc()
        for seg in segments:
            acc.add(seg, *window)
        values.append(
            acc.value(window, acc.allocated > 0 or _any_between(evidence_us, *window))
        )
    return values


class _Acc:
    """Sums of one period; allocation by the upper start bound (STA-01, F-28)."""

    __slots__ = (
        "allocated",
        "detected",
        "imported",
        "known",
        "unexplained",
        "unc_dist",
        "unc_n",
    )

    def __init__(self) -> None:
        self.allocated = self.detected = self.unc_n = 0
        self.known = self.unexplained = self.imported = self.unc_dist = 0.0

    def add(self, seg: PublishedSegment, start: int, end: int) -> None:
        hi = seg.start_hi_us
        if not start <= hi < end:
            return  # F-28: the period of the upper start bound
        detected = seg.classification in _DETECTED
        self.allocated += 1
        self.known += seg.distance
        if seg.source != SOURCE_OWN:
            self.imported += seg.distance
        if seg.classification == _UNEXPLAINED:
            self.unexplained += seg.distance
        self.detected += detected
        lo = seg.start_lo_us
        if lo is None or lo < start:  # the start interval crosses the boundary
            self.unc_dist += seg.distance
            self.unc_n += detected  # ANA-07: counts sections like `detected_sections`

    def value(self, window: tuple[int, int], has_evidence: bool) -> PeriodValue:
        return PeriodValue(
            start=_utc(window[0]),
            end=_utc(window[1]),
            known_distance=self.known if has_evidence else None,
            unexplained_distance=self.unexplained if has_evidence else None,
            detected_sections=self.detected if has_evidence else None,
            uncertain_distance=self.unc_dist,
            uncertain_sections=self.unc_n,
            imported_distance=self.imported,
        )


def _any_between(times: Sequence[int], start: int, end: int) -> bool:
    i = bisect_left(times, start)
    return i < len(times) and times[i] < end


def _windows(
    granularity: str, now_us: int, tz: ZoneInfo
) -> tuple[tuple[int, int], tuple[int, int]]:
    """Return (previous, current) bounds; the previous ends where the current starts."""
    first = _first_day(granularity, local_date(now_us, tz))
    cur = _bounds(granularity, first, tz, now_us)
    prev = _bounds(
        granularity, _first_day(granularity, first - timedelta(days=1)), tz, cur[0] - 1
    )
    return prev, cur


def _bounds(granularity: str, first: date, tz: ZoneInfo, at_us: int) -> tuple[int, int]:
    """Bounds of the period starting on ``first``, corrected to contain ``at_us``.

    The correction only matters if a zone has skipped or repeated whole days.
    """
    for _ in range(4):
        start, end = (
            midnight(first, tz),
            midnight(_next_first(granularity, first), tz),
        )
        if at_us < start:
            first = _first_day(granularity, first - timedelta(days=1))
        elif at_us >= end:
            first = _next_first(granularity, first)
        else:
            break
    return start, end


def _first_day(granularity: str, day: date) -> date:
    if granularity == "week":  # ISO week: Monday (also across 31 December)
        return day - timedelta(days=day.weekday())
    if granularity == "month":
        return day.replace(day=1)
    if granularity == "year":
        return day.replace(month=1, day=1)
    return day


def _next_first(granularity: str, first: date) -> date:
    if granularity == "day":
        return first + timedelta(days=1)
    if granularity == "week":
        return first + timedelta(days=7)
    if granularity == "month":
        return first.replace(
            year=first.year + (first.month == 12), month=first.month % 12 + 1
        )
    return first.replace(year=first.year + 1)


def midnight(day: date, tz: ZoneInfo) -> int:
    """Local midnight of ``day`` in µs UTC.

    ``fold = 0`` gives the earlier instant if midnight is ambiguous and, for a
    midnight that does not exist, the first existing local time after it (the
    offset before the switch applies), as ANA-07 and HIS-06 require.
    """
    local = datetime(day.year, day.month, day.day, tzinfo=tz)
    return to_us(local)


def to_us(at: datetime) -> int:
    """An aware time in µs UTC."""
    return (at - _EPOCH) // timedelta(microseconds=1)


def local_date(at_us: int, tz: ZoneInfo) -> date:
    return _utc(at_us).astimezone(tz).date()


def _utc(us: int) -> datetime:
    return _EPOCH + timedelta(microseconds=us)
