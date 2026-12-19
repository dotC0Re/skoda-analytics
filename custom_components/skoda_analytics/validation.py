"""MyŠkoda trips as evidence, links and validation (TRP-13, TRP-14; step 5).

Pure computation for one vehicle: no Home Assistant, no SQLite, no I/O. The
input is the movement sections of `segments.evaluate` (sources `own` and
`ha_history`) and the vehicle's rows of `imported_trip` as `Trip`. The
output (`Linked`) holds the sections with F-21 narrowing applied, the
segments of source `myskoda`, the rows of `segment_link`, the findings, the
public stops for `charging.py` (D-42) and the TRP-14 rates for
`eval_run.counts`.

Times are µs UTC (D-01); app times have minute resolution, so an app time
`a` stands for [a, a + 1 min) (TRP-09). App odometer values are km; own
values are converted to km for every comparison.

Interpretations of the specification (`docs/spec-0.2.md`) made here:

* TRP-07/TRP-13 coverage: an odometer range counts as covered by own or
  history evidence where a section of source `own` or `ha_history` spans it
  (the sections cover the accepted chain without a hole, TRP-08). Only the
  uncovered parts of an app trip become `myskoda` segments; a part that does
  not reach a trip end gets an `open` boundary over the whole trip interval
  and no SoC at that end. Overlapping app trips are counted once.
* TRP-13 mismatch: own values bound the true odometer at a time from below
  (the end value of every section that ended before) and from above (the
  start value of every section whose lower start bound lies after it, the
  end value of every section with a later first increase). The app's start
  value at its start time and its end value one minute after its end time
  must lie within these bounds ± `odometer_tolerance`; history sections count
  as own values (both outrank MyŠkoda). A contradicting trip is a finding
  `source_mismatch` (state `conflict`, own values win) and is not linked,
  adds no segment and is not compared; its public stops are kept.
* TRP-13 links: every positive overlap is a `segment_link` row, but an
  overlap of at most `odometer_tolerance` is quantization (TRP-07) and is
  ignored for ambiguity and narrowing.
* F-21 unambiguous: a link is unambiguous if the section is linked to no
  other trip. A section linked to several trips is a finding
  `ambiguous_link` (state `conflict`). The start of the first linked section
  is narrowed only if it starts at the trip's start value (± tolerance), the
  end of the last only if it ends at the trip's end value; never for an
  `unallocated` section, an `inconsistent` trip (HIS-06) or a time with a
  daylight-saving flag. Narrowing is the intersection with [app time,
  app time + 1 min); an empty intersection is a finding `ambiguous_link` and
  that boundary stays (as for the wallbox in TRP-12). The segment link stays.
* TRP-09 `contains_stops` is set on `myskoda` segments only; for own
  sections it is unknown which leg holds the app's stop.
* An app time with a daylight-saving flag (`imported_trip.time_flags`) is
  uncertain by an hour: its `myskoda` boundary becomes `open` over that hour,
  and it takes no part in the mismatch test or the boundary deviations.
* D-42: public stops for every trip with stops, over [start, end + 1 min).
* TRP-14 comparison: own journeys are built from `candidate_trip` and
  `combined_segment` sections of both higher-ranked sources, merged when the
  next start bound follows the previous end bound by less than
  `journey_gap`; an `unallocated` section separates journeys. Only journeys
  and valid app trips (not mismatched, above 0 km) whose odometer midpoint
  lies where both own sections and app trips exist are compared.
* TRP-14 matching: an own journey belongs to an app trip if at least half of
  its odometer range lies in the trip, and vice versa. One to one: each
  belongs to the other and to nothing else (`recall` = share of app trips).
  `split`: an app trip holding several own journeys; `merged`: an app trip
  belonging to an own journey that holds several; `precision`: share of own
  journeys related to any app trip; `abstention`: share of app km in
  `combined_segment` or `unallocated` sections.
* TRP-14 deviations: for one-to-one pairs, the app time against the
  unnarrowed boundary interval of the journey's start and end: shares
  inside, before and after, and median and 90th percentile of the absolute
  deviation in minutes (0 when inside). These are aggregates (D-43); no
  times, distances or lists leave this module.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import accumulate
from typing import Final

from .charging import PublicStop
from .segments import (
    CANDIDATE_TRIP,
    COMBINED_SEGMENT,
    CONFLICT,
    CONSOLIDATED,
    CONTAINS_STOPS,
    HOUR,
    MINUTE,
    MYSKODA,
    MYSKODA_BOUNDS,
    OPEN,
    PROVISIONAL,
    UNALLOCATED,
    Finding,
    Params,
    Segment,
)

SOURCE_MISMATCH: Final = "source_mismatch"
AMBIGUOUS_LINK: Final = "ambiguous_link"
# Bits of `imported_trip.time_flags` (`trips.py`): ambiguous or nonexistent.
START_TIME_FLAGS: Final = 1 | 2
END_TIME_FLAGS: Final = 4 | 8
_KM_PER_UNIT: Final = {"km": 1.0, "mi": 1.609344}


@dataclass(frozen=True, slots=True)
class LinkParams:
    """Parameters of section 6 used here (km, µs)."""

    odometer_tolerance: float = 1  # PAR-29
    journey_gap: int = 2 * HOUR  # PAR-46
    clock_offset: int = MINUTE  # PAR-48


@dataclass(frozen=True, slots=True)
class Trip:
    """The columns of one `imported_trip` row that the evaluation uses."""

    trip_id: int
    start_at: int
    end_at: int
    odo_start_km: int
    odo_end_km: int
    distance_km: int
    time_flags: int = 0
    driving_min: int = 0
    travel_min: int = 0
    soc_start: int | None = None
    soc_end: int | None = None
    public_stops: int = 0
    public_soc_gain: int = 0
    inconsistent: int = 0

    @property
    def key(self) -> str:
        """Evidence key, as for `charging_segment.evidence_key` (D-38)."""
        return f"i:{self.trip_id}"


@dataclass(frozen=True, slots=True)
class Link:
    """One row of `segment_link`; the section by its D-38 key."""

    segment_key: tuple[str, str, str, float]
    trip_id: int
    overlap_km: float


@dataclass(frozen=True, slots=True)
class Linked:
    """Result for one vehicle.

    `segments` are the input sections in their order, narrowed under F-21.
    `imported` are the `myskoda` segments with their SoC values in the shape
    of `evaluation.Outcome.segments`. `rates` are the TRP-14 figures with keys
    `validation.*`.
    """

    segments: tuple[Segment, ...]
    imported: tuple[tuple[Segment, dict[str, int | None]], ...]
    links: tuple[Link, ...]
    findings: tuple[Finding, ...]
    public_stops: tuple[PublicStop, ...]
    rates: dict[str, float | int]


@dataclass(frozen=True, slots=True)
class _Span:
    """A higher-ranked section with its odometer range in km."""

    index: int
    lo: float
    hi: float
    seg: Segment


def _km(unit: str) -> float:
    return _KM_PER_UNIT.get(unit, 1.0)


def segment_key(seg: Segment) -> tuple[str, str, str, float]:
    """The key of D-38 with the chain of F-29."""
    return (seg.vehicle_id, seg.unit, seg.chain, seg.odo_start)


def link(
    vehicle_id: str,
    sections: Sequence[Segment],
    trips: Iterable[Trip],
    *,
    now: int,
    params: LinkParams = LinkParams(),  # noqa: B008 - frozen
    seg_params: Params = Params(),  # noqa: B008 - frozen
) -> Linked:
    """Link, narrow, fill in and validate the MyŠkoda trips of one vehicle."""
    tol = params.odometer_tolerance
    spans = [
        _Span(i, s.odo_start * _km(s.unit), s.odo_end * _km(s.unit), s)
        for i, s in enumerate(sections)
        if s.source != MYSKODA
    ]
    ordered = sorted(trips, key=lambda t: (t.odo_start_km, t.start_at, t.trip_id))
    bounds = _Bounds(spans)
    findings: list[Finding] = []
    valid: list[Trip] = []
    for t in ordered:
        if bounds.contradicts(t, tol):
            findings.append(
                Finding(
                    vehicle_id,
                    SOURCE_MISMATCH,
                    CONFLICT,
                    t.start_at,
                    t.end_at,
                    (t.key,),
                )
            )
        else:
            valid.append(t)

    index = _Index(spans)
    links: list[Link] = []
    linked: dict[int, list[_Span]] = defaultdict(list)  # trip ID -> sections
    owners: dict[int, list[Trip]] = defaultdict(list)  # span index -> trips
    for t in valid:
        for sp, overlap in index.overlaps(t.odo_start_km, t.odo_end_km):
            links.append(Link(segment_key(sp.seg), t.trip_id, round(overlap, 3)))
            if overlap > tol:
                linked[t.trip_id].append(sp)
                owners[sp.index].append(t)

    out = list(sections)
    for i, owning in sorted(owners.items()):
        if len(owning) > 1:
            seg = sections[i]
            keys = (*(t.key for t in owning), *seg.evidence.values())
            findings.append(
                Finding(
                    vehicle_id, AMBIGUOUS_LINK, CONFLICT, seg.start_hi, seg.end_hi, keys
                )
            )
    for t in valid:
        legs = sorted(linked.get(t.trip_id, ()), key=lambda s: s.lo)
        if not legs or t.inconsistent:
            continue
        first, last = legs[0], legs[-1]
        if (
            _narrowable(first, owners, t, t.time_flags & START_TIME_FLAGS)
            and abs(first.lo - t.odo_start_km) <= tol
        ):
            out[first.index] = _narrow(out[first.index], t, "start", findings, params)
        if (
            _narrowable(last, owners, t, t.time_flags & END_TIME_FLAGS)
            and abs(last.hi - t.odo_end_km) <= tol
        ):
            out[last.index] = _narrow(out[last.index], t, "end", findings, params)

    return Linked(
        segments=tuple(out),
        imported=tuple(_fill_in(vehicle_id, spans, valid, now, seg_params)),
        links=tuple(links),
        findings=tuple(findings),
        public_stops=tuple(
            PublicStop(
                t.trip_id,
                t.start_at,
                t.end_at + MINUTE,
                t.public_stops,
                t.public_soc_gain,
            )
            for t in sorted(ordered, key=lambda t: (t.start_at, t.trip_id))
            if t.public_stops > 0
        ),
        rates=_rates(spans, valid, params),
    )


# ------------------------------------------------------------ evidence


class _Bounds:
    """Bounds of the true odometer (km) at a time from the own sections."""

    def __init__(self, spans: Sequence[_Span]) -> None:
        by_end = sorted(spans, key=lambda s: s.seg.end_hi)
        self._end_at = [s.seg.end_hi for s in by_end]
        self._lower = list(accumulate((s.hi for s in by_end), max))
        started = sorted(
            (s for s in spans if s.seg.start_lo is not None),
            key=lambda s: s.seg.start_lo,
        )
        self._start_lo = [s.seg.start_lo for s in started]
        self._upper_start = _suffix_min(s.lo for s in started)
        by_first = sorted(spans, key=lambda s: s.seg.first_increase_at)
        self._first_at = [s.seg.first_increase_at for s in by_first]
        self._upper_first = _suffix_min(s.hi for s in by_first)

    def contradicts(self, t: Trip, tol: float) -> bool:
        checks = []
        if not t.time_flags & START_TIME_FLAGS:
            checks.append((t.start_at, t.odo_start_km))  # still parked
        if not t.time_flags & END_TIME_FLAGS:
            checks.append((t.end_at + MINUTE, t.odo_end_km))  # parked again
        for at, value in checks:
            i = bisect_right(self._end_at, at)
            lower = self._lower[i - 1] if i else -math.inf
            upper = min(
                self._upper_start[bisect_left(self._start_lo, at)],
                self._upper_first[bisect_left(self._first_at, at)],
            )
            if value < lower - tol or value > upper + tol:
                return True
        return False


def _suffix_min(values: Iterable[float]) -> list[float]:
    """Suffix minima with a trailing infinity for an empty suffix."""
    return [*reversed(list(accumulate(reversed(list(values)), min))), math.inf]


class _Index:
    """Overlap queries over the sections' odometer ranges."""

    def __init__(self, spans: Sequence[_Span]) -> None:
        self._spans = sorted(spans, key=lambda s: s.lo)
        self._los = [s.lo for s in self._spans]
        self._max_hi = list(accumulate((s.hi for s in self._spans), max))

    def overlaps(self, lo: float, hi: float) -> list[tuple[_Span, float]]:
        """Sections overlapping [lo, hi] by a positive length, by range."""
        result = []
        i = bisect_left(self._los, hi) - 1
        while i >= 0 and self._max_hi[i] > lo:
            sp = self._spans[i]
            overlap = min(hi, sp.hi) - max(lo, sp.lo)
            if overlap > 0:
                result.append((sp, overlap))
            i -= 1
        return result[::-1]

    def covered(self) -> list[tuple[float, float]]:
        """The union of the ranges, sorted and disjoint."""
        union: list[list[float]] = []
        for sp in self._spans:
            if union and sp.lo <= union[-1][1]:
                union[-1][1] = max(union[-1][1], sp.hi)
            else:
                union.append([sp.lo, sp.hi])
        return [(a, b) for a, b in union]


def _narrowable(
    sp: _Span, owners: dict[int, list[Trip]], t: Trip, flagged: int
) -> bool:
    return not flagged and sp.seg.cls != UNALLOCATED and owners[sp.index] == [t]


def _intersection(lo: int | None, hi: int, a: int, b: int) -> tuple[int, int] | None:
    """[lo, hi] intersected with [a, b), None if empty."""
    if (lo is not None and lo >= b) or hi < a:
        return None
    return max(a, lo if lo is not None else a), min(hi, b)


def _narrow(
    seg: Segment, t: Trip, side: str, findings: list[Finding], p: LinkParams
) -> Segment:
    """Intersect one boundary with [app time, app time + 1 min) (F-21).

    If that is empty, with the app time widened by `clock_offset` on both
    sides (F-31); only if that is empty too, a finding.
    """
    app = t.start_at if side == "start" else t.end_at
    lo, hi = (
        (seg.start_lo, seg.start_hi) if side == "start" else (seg.end_lo, seg.end_hi)
    )
    cut = _intersection(lo, hi, app, app + MINUTE) or _intersection(
        lo, hi, app - p.clock_offset, app + MINUTE + p.clock_offset
    )
    if cut is None:
        findings.append(
            Finding(
                seg.vehicle_id, AMBIGUOUS_LINK, CONFLICT, app, app + MINUTE, (t.key,)
            )
        )
        return seg
    lo, hi = cut
    flags = seg.flags | MYSKODA_BOUNDS
    if side == "start":
        return replace(seg, start_lo=lo, start_hi=hi, start_basis=MYSKODA, flags=flags)
    return replace(seg, end_lo=lo, end_hi=hi, end_basis=MYSKODA, flags=flags)


def _app_bound(at: int, flagged: int) -> tuple[int, int, str]:
    """The boundary of an app time (TRP-09); an hour wider with a DST flag."""
    if flagged:
        return at - HOUR, at + HOUR + MINUTE, OPEN
    return at, at + MINUTE, MYSKODA


def _fill_in(
    vehicle_id: str, spans: Sequence[_Span], trips: Sequence[Trip], now: int, p: Params
) -> list[tuple[Segment, dict[str, int | None]]]:
    """Segments of source `myskoda` for uncovered odometer ranges (TRP-13)."""
    covered = _Index(spans).covered()
    starts = [a for a, _ in covered]
    result = []
    high = -math.inf  # end of the ranges already filled from earlier trips
    for t in trips:
        if t.distance_km <= 0 or t.odo_end_km <= t.odo_start_km:
            continue  # rows of 0 km produce no segment
        cur, end = max(t.odo_start_km, high), t.odo_end_km
        high = max(high, end)
        pieces = []
        for a, b in covered[max(bisect_right(starts, cur) - 1, 0) :]:
            if a >= end:
                break
            if a > cur:
                pieces.append((cur, a))
            cur = max(cur, b)
        if cur < end:
            pieces.append((cur, end))
        whole = (t.start_at, t.end_at + MINUTE, OPEN)
        for lo, hi in pieces:
            at_start, at_end = lo == t.odo_start_km, hi == t.odo_end_km
            s = (
                _app_bound(t.start_at, t.time_flags & START_TIME_FLAGS)
                if at_start
                else whole
            )
            e = _app_bound(t.end_at, t.time_flags & END_TIME_FLAGS) if at_end else whole
            seg = Segment(
                vehicle_id=vehicle_id,
                cls=CANDIDATE_TRIP,
                state=PROVISIONAL if now < e[1] + p.consolidate_after else CONSOLIDATED,
                source=MYSKODA,
                unit="km",
                odo_start=float(lo),
                odo_end=float(hi),
                start_lo=s[0],
                start_hi=s[1],
                start_basis=s[2],
                end_lo=e[0],
                end_hi=e[1],
                end_basis=e[2],
                flags=CONTAINS_STOPS if t.travel_min > t.driving_min else 0,
                first_increase_at=t.start_at,
                last_increase_at=t.end_at,
                departure_at=None,
                evidence={"trip": t.key},
                chain=MYSKODA,  # app ranges are disjoint among themselves
            )
            soc = {
                "soc_start": t.soc_start if at_start else None,
                "soc_end": t.soc_end if at_end else None,
                "soc_after": None,
            }
            result.append((seg, soc))
    return result


# ---------------------------------------------------------- validation


@dataclass(slots=True)
class _Journey:
    legs: list[_Span]

    @property
    def lo(self) -> float:
        return self.legs[0].lo

    @property
    def hi(self) -> float:
        return self.legs[-1].hi


def _journeys(spans: Sequence[_Span], gap: int) -> list[_Journey]:
    """Own sections merged at journey level (F-20, PAR-46)."""
    journeys: list[_Journey] = []
    current: _Journey | None = None
    for sp in sorted(spans, key=lambda s: s.lo):
        if sp.seg.cls == UNALLOCATED:
            current = None
        elif current and sp.seg.start_hi - current.legs[-1].seg.end_hi < gap:
            current.legs.append(sp)
        else:
            current = _Journey([sp])
            journeys.append(current)
    return journeys


def _rates(
    spans: Sequence[_Span], trips: Sequence[Trip], params: LinkParams
) -> dict[str, float | int]:
    """TRP-14 rates of one vehicle: rates and counts only (D-43)."""
    apps = [t for t in trips if t.distance_km > 0 and t.odo_end_km > t.odo_start_km]
    own = _journeys(spans, params.journey_gap)
    if apps and own:
        lo = max(min(j.lo for j in own), min(t.odo_start_km for t in apps))
        hi = min(max(j.hi for j in own), max(t.odo_end_km for t in apps))
        apps = [t for t in apps if lo <= (t.odo_start_km + t.odo_end_km) / 2 <= hi]
        own = [j for j in own if lo <= (j.lo + j.hi) / 2 <= hi]
    else:
        apps, own = [], []
    result: dict[str, float | int] = {
        "validation.app_journeys": len(apps),
        "validation.own_journeys": len(own),
    }
    if not apps or not own:
        return result

    def overlap(t: Trip, j: _Journey) -> float:
        return min(t.odo_end_km, j.hi) - max(t.odo_start_km, j.lo)

    owns_of: dict[int, list[int]] = defaultdict(list)  # app -> own journeys in it
    apps_of: dict[int, list[int]] = defaultdict(list)  # own -> app trips in it
    related: set[int] = set()
    for a, t in enumerate(apps):
        for o, j in enumerate(own):
            ov = overlap(t, j)
            if ov <= 0:
                continue
            if ov >= (j.hi - j.lo) / 2:
                owns_of[a].append(o)
                related.add(o)
            if ov >= (t.odo_end_km - t.odo_start_km) / 2:
                apps_of[o].append(a)
                related.add(o)
    pairs = [
        (t, own[owns_of[a][0]])
        for a, t in enumerate(apps)
        if len(owns_of[a]) == 1 and apps_of[owns_of[a][0]] == [a]
    ]
    merged = sum(len(v) for v in apps_of.values() if len(v) > 1)
    app_km = sum(t.odo_end_km - t.odo_start_km for t in apps)
    index = _Index(spans)
    abstained = sum(
        ov
        for t in apps
        for sp, ov in index.overlaps(t.odo_start_km, t.odo_end_km)
        if sp.seg.cls in (COMBINED_SEGMENT, UNALLOCATED)
    )
    result |= {
        "validation.recall": _rate(len(pairs), len(apps)),
        "validation.split": _rate(sum(len(v) > 1 for v in owns_of.values()), len(apps)),
        "validation.merged": _rate(merged, len(apps)),
        "validation.precision": _rate(len(related), len(own)),
        "validation.abstention": _rate(abstained, app_km),
    }
    starts, ends = [], []
    for t, j in pairs:
        first, last = j.legs[0].seg, j.legs[-1].seg
        if not t.time_flags & START_TIME_FLAGS:
            starts.append(
                _deviation(t.start_at, first.start_lo, first.start_hi, params)
            )
        if not t.time_flags & END_TIME_FLAGS:
            ends.append(_deviation(t.end_at, last.end_lo, last.end_hi, params))
    for side, devs in (("start", starts), ("end", ends)):
        if devs:
            absolute = sorted(abs(d) for d in devs)
            result |= {
                f"validation.{side}_inside": _rate(
                    sum(d == 0 for d in devs), len(devs)
                ),
                f"validation.{side}_before": _rate(sum(d < 0 for d in devs), len(devs)),
                f"validation.{side}_after": _rate(sum(d > 0 for d in devs), len(devs)),
                f"validation.{side}_median_min": _minutes(
                    absolute[(len(devs) - 1) // 2]
                ),
                f"validation.{side}_p90_min": _minutes(
                    absolute[math.ceil(0.9 * len(devs)) - 1]
                ),
            }
    return result


def _deviation(app: int, lo: int | None, hi: int, p: LinkParams) -> int:
    """App time [app, app + 1 min) against a boundary: 0 inside, < 0 before.

    Beyond the tolerated `clock_offset` (F-31).
    """
    if lo is not None and app + MINUTE + p.clock_offset <= lo:
        return app + MINUTE + p.clock_offset - lo
    return max(app - p.clock_offset - hi, 0)


def _rate(part: float, whole: float) -> float:
    return round(part / whole, 3) if whole else 0.0


def _minutes(us: int) -> float:
    return round(us / MINUTE, 1)
