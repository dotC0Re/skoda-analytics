"""Odometer chain, quarantine and movement sections (TRP-07 to TRP-09).

Pure computation for one vehicle: no Home Assistant, no SQLite, no I/O. The
evidence reader produces the inputs (`Reading`, `Change`, `Interval`), the
evaluation stores the outputs (`Segment` as a row of `segment`, `Finding` as
a row of `finding`) and adds what this module does not know: run ID, SoC
values (TRP-10), the `revised` state (comparison with the published rows),
the `charging_conflict` flag (TRP-11) and MyŠkoda links (TRP-13).

Times are µs UTC (D-01). Odometer values are floats in the binding unit.

Interpretations of the specification (`docs/spec-0.2.md`) made here:

* TRP-07 epochs: every unit change starts a new epoch, and no segment spans
  two epochs. With a proven conversion the difference lies within the
  quantization of one unit, so no distance is lost either way.
* TRP-08 regression: a persistent regression (`conflict`) starts a new chain
  run from the first low value; the known distance is the sum of last minus
  first over the runs, so it never contains the negative step.
* TRP-08 jump: a later value above the jumped value accepts the jump, a value
  below it makes it an outlier; values equal to it decide nothing until they
  have persisted for `quarantine_confirm` (by analogy with the regression),
  which accepts it. An accepted jump is a finding in state `conflict` (the
  chain continues from contradicting data, as for a regression).
* TRP-09 parking proof: charging or cable intervals and continuous mileage
  observation may together fill one interval of at least `park_min`.
* TRP-09 departure evidence: the change must lie after the previous increase,
  at least `SAME_POLL` before the first increase (a change in the poll of the
  increase is no report "while the mileage stands still"), and after a
  parking proof of `park_min` was already established.
* TRP-09 start without departure evidence of the first section of a chain
  run: the lower bound is the first accepted value of the run (there is no
  previous section).
* D-38, F-29 chain: a chain run is named by the evidence key of its first
  accepted value; the segment key is (vehicle, unit, chain, odometer start),
  so a persistent regression that drives through old values again gives new
  keys.
* ANA-05, D-39 bounded runs: `StartContext` continues the chain of the last
  settled segment, so a run that reads only a recent window computes the
  same segments after the cutoff as a run over all evidence.
* TRP-08 jump: the allowance includes `boundary_lag` (review M2): the
  mileage of a moving vehicle is reported up to two polls apart.
* TRP-09 `unallocated` increases between two sources or from an accepted
  jump are segments of their own with unknown lower bounds; the source is the
  lower-ranked of the two readings (TRP-07 precedence).
* TRP-13 imported history: consecutive valued states of the history count as
  covered (states are recorded on change), so its sections are classified
  like own ones and are separated by `park_min` without an increase; they get
  the flag `reconstructed`. A history state is never continuous with an own
  observation.
* TRP-09 state: only the last segment of a chain run can be `open`; `now` is
  the evidence horizon passed by the evaluation, not the wall clock
  (ANA-05: no wall clock in the results).
* `coverage_gap` is set for any gap in the mileage coverage of a section.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

from .units import HOUR, MINUTE, km_per

# A change this close before an increase belongs to the increase's poll.
SAME_POLL: Final = MINUTE

# Segment flags (TRP-09), stored as bits in `segment.flags`.
COVERAGE_GAP: Final = 1
RECONSTRUCTED: Final = 2
CONTAINS_STOPS: Final = 4
MYSKODA_BOUNDS: Final = 8
CHARGING_CONFLICT: Final = 16

# Sources in order of precedence (TRP-07).
OWN: Final = "own"
HA_HISTORY: Final = "ha_history"
MYSKODA: Final = "myskoda"
_RANK: Final = {OWN: 0, HA_HISTORY: 1, MYSKODA: 2}

CANDIDATE_TRIP: Final = "candidate_trip"
COMBINED_SEGMENT: Final = "combined_segment"
UNALLOCATED: Final = "unallocated"

OPEN: Final = "open"
PROVISIONAL: Final = "provisional"
CONSOLIDATED: Final = "consolidated"

# Boundary bases (TRP-09); `open` is shared with the state name.
DEPARTURE_REPORT: Final = "departure_report"
FIRST_POLL: Final = "first_poll"

ODOMETER_REGRESSION: Final = "odometer_regression"
ODOMETER_JUMP: Final = "odometer_jump"
QUARANTINED: Final = "quarantined"
RESOLVED: Final = "resolved"
CONFLICT: Final = "conflict"

_NORMAL, _JUMP, _CROSS = "normal", "jump", "cross"


@dataclass(frozen=True, slots=True)
class Params:
    """Parameters of section 6 with their initial values (µs, km/h)."""

    obs_max_interval: int = 20 * MINUTE  # PAR-30
    quarantine_confirm: int = 24 * HOUR  # PAR-31
    max_speed: float = 250.0  # PAR-32, km/h, converted to the binding unit
    park_min: int = 30 * MINUTE  # PAR-33
    unallocated_after: int = 24 * HOUR  # PAR-34
    departure_window: int = 20 * MINUTE  # PAR-35
    boundary_lag: int = 10 * MINUTE  # PAR-36
    consolidate_after: int = 24 * HOUR  # PAR-37


@dataclass(frozen=True, slots=True)
class Reading:
    """One observation of the mileage role (TRP-07).

    `at` is the evidence time, `value` the numeric value or None for
    `unavailable`, `unknown` and non-numeric states (they break continuous
    observation). `key` names the evidence: `s:<seq>` or `i:<import ID>`.
    `source` is `own` or `ha_history`; `session` is the recording session of
    an own observation (None for imported history).
    """

    at: int
    value: float | None
    unit: str
    key: str
    source: str = OWN
    session: int | None = None


@dataclass(frozen=True, slots=True)
class Change:
    """A change of the electric range or SoC: departure evidence (D-37)."""

    at: int
    key: str


@dataclass(frozen=True, slots=True)
class Interval:
    """Parking evidence: the vehicle reported charging or a connected cable."""

    lo: int
    hi: int


@dataclass(frozen=True, slots=True)
class Segment:
    """An odometer segment: one row of `segment` without run ID and SoC.

    `cls` is the column `class`. The boundaries are intervals with a basis;
    a None bound is unknown. `departure_at`, `first_increase_at` and
    `last_increase_at` are the evidence times TRP-10 needs for the SoC.
    """

    vehicle_id: str
    cls: str
    state: str
    source: str
    unit: str
    odo_start: float
    odo_end: float
    start_lo: int | None
    start_hi: int
    start_basis: str
    end_lo: int | None
    end_hi: int
    end_basis: str
    flags: int
    first_increase_at: int
    last_increase_at: int
    departure_at: int | None
    evidence: dict[str, str]
    chain: str = ""  # F-29: key of the first accepted value of the chain run
    # Time and mileage of every accepted increase (ENE-42.1)
    readings: tuple[tuple[int, float], ...] = ()

    @property
    def distance(self) -> float:
        """Distance in the binding unit (±1 unit, TRP-07)."""
        return self.odo_end - self.odo_start


@dataclass(frozen=True, slots=True)
class Finding:
    """One row of `finding` without run ID; `keys` are its evidence."""

    vehicle_id: str
    kind: str
    state: str
    at_lo: int
    at_hi: int
    keys: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Result:
    """Segments and findings of one vehicle, ordered by time.

    `known_distance` maps each unit to the sum of last minus first accepted
    value over the chain runs (TRP-08); it equals the summed distance of the
    segments of that unit. `increases` are the evidence times of all
    accepted odometer increases, ascending (quarantined values excluded),
    for the conflict test of TRP-11 (`charging.py`).
    """

    segments: tuple[Segment, ...]
    findings: tuple[Finding, ...]
    known_distance: dict[str, float]
    increases: tuple[int, ...]


@dataclass(slots=True)
class _Increase:
    prev: Reading  # last accepted reading of the old level
    new: Reading  # first reading of the new level
    kind: str


@dataclass(frozen=True, slots=True)
class StartContext:
    """The chain at the end of the settled segments (ANA-05, D-39).

    `odo` and `unit` are the level the chain stood at, `chain` its key and
    `since` the evidence time of the increase that reached the level (or of
    the first accepted value if there was none). A bounded run continues
    from it when its first accepted value has this level.
    """

    odo: float
    unit: str
    chain: str
    since: int


@dataclass(slots=True)
class _Run:
    first: Reading
    last: Reading
    level_at: int  # first observation of the current level
    chain: str
    prev_at: int  # end of the previous section, for the first section
    increases: list[_Increase] = field(default_factory=list)


def evaluate(
    vehicle_id: str,
    readings: Iterable[Reading],
    departures: Iterable[Change] = (),
    parking: Iterable[Interval] = (),
    *,
    now: int,
    params: Params = Params(),  # noqa: B008 - frozen
    start: StartContext | None = None,
) -> Result:
    """Odometer chain, quarantine and movement sections of one vehicle."""
    ordered = sorted(readings, key=lambda r: (r.at, r.key))
    valued = [r for r in ordered if r.value is not None]
    deps = sorted(departures, key=lambda c: (c.at, c.key))
    ctx = _Context(
        vehicle_id,
        params,
        now,
        coverage(ordered, now, params),
        _merge((i.lo, i.hi) for i in parking),
        deps,
        [c.at for c in deps],
        [r.at for r in valued],
    )
    runs: list[_Run] = []
    findings: list[Finding] = []
    for epoch in _epochs(valued):
        _chain(vehicle_id, epoch, params, runs, findings, start)
        start = None  # only the first run continues the settled chain
    known: dict[str, float] = {}
    segments: list[Segment] = []
    for run in runs:
        unit = run.first.unit
        known[unit] = known.get(unit, 0.0) + run.last.value - run.first.value
        segments.extend(ctx.sections(run))
    increases = sorted(inc.new.at for run in runs for inc in run.increases)
    return Result(tuple(segments), tuple(findings), known, tuple(increases))


def _epochs(valued: Sequence[Reading]) -> list[list[Reading]]:
    """Maximal runs of the same unit (TRP-07)."""
    epochs: list[list[Reading]] = []
    for r in valued:
        if epochs and epochs[-1][-1].unit == r.unit:
            epochs[-1].append(r)
        else:
            epochs.append([r])
    return epochs


def _chain(
    vehicle_id: str,
    epoch: list[Reading],
    p: Params,
    runs: list[_Run],
    findings: list[Finding],
    start: StartContext | None = None,
) -> None:
    """Accept values into non-decreasing runs; quarantine the rest (TRP-08)."""
    speed = p.max_speed / km_per(epoch[0].unit) / HOUR
    n = len(epoch)
    run: _Run | None = None
    i = 0

    def finding(kind: str, state: str, lo: int, hi: int) -> None:
        keys = tuple(r.key for r in epoch[lo:hi])
        findings.append(
            Finding(vehicle_id, kind, state, epoch[lo].at, epoch[hi - 1].at, keys)
        )

    while i < n:
        r = epoch[i]
        if run is None:
            if start and not runs and r.unit == start.unit and r.value == start.odo:
                run = _Run(r, r, start.since, start.chain, start.since)
            else:
                run = _Run(r, r, r.at, r.key, r.at)
            start = None
            i += 1
            continue
        level = run.last.value
        if r.value == level:
            run.last = r
            i += 1
        elif r.value < level:
            j = i
            while (
                j < n
                and epoch[j].value < level
                and epoch[j].at - r.at < p.quarantine_confirm
            ):
                j += 1
            if j < n and epoch[j].value < level:
                # Persisted: the chain continues from the new level.
                finding(ODOMETER_REGRESSION, CONFLICT, i, j + 1)
                runs.append(run)
                run = None
                continue
            finding(ODOMETER_REGRESSION, RESOLVED if j < n else QUARANTINED, i, j)
            i = j
        elif r.value - level > speed * (r.at - run.level_at + p.boundary_lag) + 1:
            j = i + 1
            while (
                j < n
                and epoch[j].value == r.value
                and epoch[j].at - r.at < p.quarantine_confirm
            ):
                j += 1
            if j == n:
                finding(ODOMETER_JUMP, QUARANTINED, i, j)
                i = j
            elif epoch[j].value >= r.value:
                finding(ODOMETER_JUMP, CONFLICT, i, i + 1)
                run.increases.append(_Increase(run.last, r, _JUMP))
                run.last, run.level_at = r, r.at
                i += 1
            else:
                finding(ODOMETER_JUMP, RESOLVED, i, j)
                i = j
        else:
            kind = _CROSS if r.source != run.last.source else _NORMAL
            run.increases.append(_Increase(run.last, r, kind))
            run.last, run.level_at = r, r.at
            i += 1
    if run is not None:
        runs.append(run)


def _continuous(a: Reading, b: Reading, p: Params) -> bool:
    if a.source == OWN and b.source == OWN:
        return (
            a.session is not None
            and a.session == b.session
            and b.at - a.at <= p.obs_max_interval
        )
    return a.source == HA_HISTORY and b.source == HA_HISTORY


def coverage(ordered: Sequence[Reading], now: int, p: Params) -> list[tuple[int, int]]:
    """Intervals in which the mileage is continuously observed (TRP-07)."""
    pieces: list[tuple[int, int]] = []
    prev: Reading | None = None
    for r in ordered:
        if r.value is None:
            prev = None
            continue
        pieces.append(
            (prev.at, r.at) if prev and _continuous(prev, r, p) else (r.at, r.at)
        )
        prev = r
    if prev is not None and prev.source == HA_HISTORY:
        pieces.append((prev.at, max(prev.at, now)))  # TRP-13: history up to now
    return _merge(pieces)


def _merge(pieces: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for lo, hi in sorted(pieces):
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def _clip(pieces: Iterable[tuple[int, int]], lo: int, hi: int) -> list[tuple[int, int]]:
    return [(max(a, lo), min(b, hi)) for a, b in pieces if a <= hi and b >= lo]


@dataclass(slots=True)
class _Context:
    vehicle_id: str
    p: Params
    now: int
    cov: list[tuple[int, int]]
    parking: list[tuple[int, int]]
    departures: list[Change]
    dep_times: list[int]
    times: list[int]  # evidence times of all valued readings

    def _before(self, at: int) -> int:
        """Time of the last valued reading before `at`."""
        return self.times[bisect_left(self.times, at) - 1]

    def _proof(self, lo: int, hi: Reading | None, until: int | None = None) -> bool:
        """A parking proof between `lo` and the next increase `hi` (TRP-09).

        The mileage counts only up to its last observation before `hi` (the
        movement lies after it); charging and cable count up to `hi`.
        `until` asks whether the proof was established by that time.
        """
        end = self.now if hi is None else hi.at
        mileage_end = end if hi is None or hi.source != OWN else self._before(hi.at)
        if until is not None:
            end, mileage_end = min(end, until), min(mileage_end, until)
        pieces = _merge(_clip(self.cov, lo, mileage_end) + _clip(self.parking, lo, end))
        return any(b - a >= self.p.park_min for a, b in pieces)

    def _gaps(self, lo: int, hi: int) -> list[int]:
        """Lengths of the coverage gaps inside [lo, hi]."""
        gaps, at = [], lo
        for a, b in _clip(self.cov, lo, hi):
            if a > at:
                gaps.append(a - at)
            at = max(at, b)
        if hi > at:
            gaps.append(hi - at)
        return gaps

    def _gap_start(self, at: int) -> int | None:
        """Start of a coverage gap that ends at `at`, or None."""
        k = bisect_right(self.cov, (at, math.inf)) - 1  # the piece containing `at`
        if self.cov[k][0] < at:
            return None
        return self.cov[k - 1][1] if k > 0 else None

    def sections(self, run: _Run) -> list[Segment]:
        """Group the increases of a run into segments (TRP-09)."""
        groups: list[list[_Increase]] = []
        prev_at = run.prev_at
        for inc in run.increases:
            last = groups[-1][-1] if groups else None
            if (
                last is not None
                and inc.kind == _NORMAL
                and last.kind == _NORMAL
                and last.new.source == inc.new.source
                and not self._proof(prev_at, inc.new)
            ):
                groups[-1].append(inc)
            else:
                groups.append([inc])
            prev_at = inc.new.at
        out: list[Segment] = []
        prev_at = run.prev_at
        for k, group in enumerate(groups):
            nxt = groups[k + 1][0].new if k + 1 < len(groups) else None
            out.append(self._segment(run, group, prev_at, nxt))
            prev_at = group[-1].new.at
        return out

    def _segment(
        self, run: _Run, group: list[_Increase], prev_at: int, nxt: Reading | None
    ) -> Segment:
        p = self.p
        first, last = group[0], group[-1]
        a0, a1 = first.new.at, last.new.at
        flags, departure = 0, None
        if first.kind == _NORMAL:
            source = first.new.source
            gaps = self._gaps(self._before(a0), a1)
            longest = max(gaps, default=0)
            cls = (
                UNALLOCATED
                if longest >= p.unallocated_after
                else COMBINED_SEGMENT
                if longest >= p.park_min
                else CANDIDATE_TRIP
            )
            flags |= COVERAGE_GAP if gaps else 0
            departure = self._departure(prev_at, a0)
            if departure is not None:
                start = (departure.at - p.boundary_lag, departure.at, DEPARTURE_REPORT)
            else:
                start = (prev_at, a0, OPEN)
            gap_start = self._gap_start(a1)
            end = (
                (gap_start, a1, OPEN)
                if gap_start is not None
                else (a1 - p.boundary_lag, a1, FIRST_POLL)
            )
        else:
            cls = UNALLOCATED
            source = max(
                first.prev.source, first.new.source, key=lambda s: _RANK.get(s, 3)
            )
            start, end = (None, a0, OPEN), (None, a1, OPEN)
        if source != OWN:
            flags |= RECONSTRUCTED
        if nxt is None and not self._proof(a1, None):
            state = OPEN
        elif self.now - a1 >= p.consolidate_after:
            state = CONSOLIDATED
        else:
            state = PROVISIONAL
        evidence = {
            "from": first.prev.key,
            "first": first.new.key,
            "last": last.new.key,
        }
        if departure is not None:
            evidence["departure"] = departure.key
        return Segment(
            self.vehicle_id,
            cls,
            state,
            source,
            run.first.unit,
            first.prev.value,
            last.new.value,
            *start,
            *end,
            flags,
            a0,
            a1,
            None if departure is None else departure.at,
            evidence,
            run.chain,
            tuple((inc.new.at, inc.new.value) for inc in group),
        )

    def _departure(self, prev_at: int, first_at: int) -> Change | None:
        """The earliest departure report before the first increase (TRP-09)."""
        lo = max(prev_at, first_at - self.p.departure_window)
        hi = first_at - SAME_POLL
        for change in self.departures[bisect_left(self.dep_times, lo) :]:
            if change.at > hi:
                break
            if change.at > prev_at and self._proof(prev_at, None, until=change.at):
                return change
        return None
