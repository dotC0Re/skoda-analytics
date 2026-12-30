"""Evidence of the evaluation for the energy balance (ENE-23 to ENE-25,
ENE-28, ENE-33; ANA-08; steps 2 and 3 of `docs/spec-0.3.md`).

Pure computation: no Home Assistant, no SQLite, no I/O. The result is the key
`energy` of the JSON column `evidence`; its format stands in `energy_model.py`.
It holds measured values and times only. Times are µs UTC, energy in kWh,
power in kW, SoC in percent; the caller converts the units.

Interpretations of the specification made here, each with its reason:

* **Settled rows (ANA-08.2, 08.3).** Whatever the evidence of a trip, parking
  or session needs lies between `WINDOW_MARGIN` before its start and
  `LOOK_AHEAD` after its end. A row that a bounded run keeps ended at least
  that long before the newest evidence of the run that wrote it, so it is
  final. Only the last trip or charge before the cutoff has a parking that
  still grows (`Tail`).
* **ENE-24.3, climate control.** A state other than `off` that is reported
  more than `LOOK_AHEAD` after the end of a parking does not reach back into
  it; the time between is not observed and counts as `blind`. Without an
  earlier `off` it begins with the state itself. Imported states are no
  observation (TRP-07), but one other than `off` counts.
* **ENE-25.1, gaps.** A gap is judged as a whole, also if it reaches into the
  next trip or parking; the part inside the watch is listed. `soc_after` of a
  part that ends with the watch is the SoC there, and `charging_after` is
  unknown: the watch that follows holds the rest. A connected cable alone
  says nothing about charging.
* **Watch of a trip.** It begins with the last mileage report before the first
  increase or with the departure, whichever is earlier, but at most
  `WINDOW_MARGIN` before the upper start bound. The parking before covers the
  time up to that bound, so nothing is lost.
* **ENE-28.2, start value.** The start of a session is taken at most
  `WINDOW_MARGIN` before its upper bound: wallbox values are reported on change
  only, so the lower bound can be days old. The counter counts as reset if its
  value there is below the highest one of the session before or decreases until
  the session energy rises.
* **ENE-33.5, temperature.** `unavailable` ends the silence like a restart, so
  the value before it counts for `temperature_max_age`.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, Final, NamedTuple

from . import charging
from .charging import (
    HOUR_US,
    MINUTE_US,
    POLL_CLUSTER_US,
    Activity,
    ChargingParams,
    ChargingSegment,
    Sample,
    WallboxSession,
)
from .segments import MYSKODA, Segment

FAR: Final = 2**62
WINDOW_MARGIN: Final = 2 * HOUR_US
LOOK_AHEAD: Final = 22 * HOUR_US  # `consolidate_after` minus `WINDOW_MARGIN`
TEMPERATURE_RANGE: Final = (-40.0, 50.0)

Point = list
Watch = dict[str, list[list]]


@dataclass(frozen=True, slots=True)
class EvidenceParams:
    """Parameters of section 5 that decide on stored evidence, in µs."""

    charge_gap_max: int = 30 * MINUTE_US  # PAR-59
    meter_lag: int = 75 * MINUTE_US  # PAR-65
    temperature_max_age: int = 3 * HOUR_US  # PAR-82
    temperature_silence: int = 24 * HOUR_US  # PAR-84


# --------------------------------------------------------------- values


def convert(value: float | None, unit: str | None) -> float | None:
    """A state in kWh, kW or °C; other units stay as they are."""
    if value is None:
        return None
    if unit in ("Wh", "W"):
        return round(value / 1000, 6)
    if unit == "MWh":
        return round(value * 1000, 6)
    if unit == "°F":
        return round((value - 32) / 1.8, 3)
    if unit == "K":
        return round(value - 273.15, 3)
    return value


def _last(series: Sequence[Sample], t: int) -> Sample | None:
    """The last sample at or before `t`."""
    i = bisect_right(series, t, key=lambda s: s.t)
    return series[i - 1] if i else None


def _first(series: Sequence[Sample], t: int) -> Sample | None:
    """The first sample at or after `t`."""
    i = bisect_left(series, t, key=lambda s: s.t)
    return series[i] if i < len(series) else None


def _soc(s: Sample | None) -> Point | None:
    return None if s is None else [s.t, round(s.num)]  # type: ignore[arg-type]


def _value(s: Sample | None) -> Point | None:
    return None if s is None else [s.t, s.num]


# ------------------------------------------------------------- SoC anchors


def departure(
    valid: Sequence[Sample],
    seg: Segment,
    charged: int | None = None,
    climate: bool = False,
) -> dict[str, Any]:
    """The SoC at the departure (ENE-23.1, 23.2) from the prepared series.

    The SoC of the departure report may arrive a moment after the report
    itself, so its poll is included; the poll of the first increase is not.
    A value reported up to `charged`, the last observation of the charge
    before, is none (23.2). Imported history holds changes only, so there the
    last value still holds. With `climate` control from the report on, the
    change can come from it, so there is no departure report (23.2).
    """
    last = _last(valid, seg.first_increase_at - POLL_CLUSTER_US - 1)
    if (
        charged is not None
        and last is not None
        and not last.imported
        and last.t <= charged + POLL_CLUSTER_US
    ):
        return {"kind": "none", "soc": None}
    before = _soc(last)
    if seg.departure_at is None or climate:
        return {"kind": "none", "soc": before}
    report = _last(valid, seg.departure_at + POLL_CLUSTER_US)
    old = _last(valid, seg.departure_at - POLL_CLUSTER_US - 1)
    if report is not None and old is not None and _soc(report)[1] != _soc(old)[1]:  # type: ignore[index]
        return {"kind": "soc", "soc": _soc(report)}
    return {"kind": "range", "soc": before, "report": _soc(report)}


def soc_start(found: Mapping[str, Any]) -> int | None:
    """TRP-10: the SoC at the departure report, else before the first increase."""
    point = found.get("report") or found["soc"]
    return None if point is None else point[1]


def parked(
    valid: Sequence[Sample],
    seg: Segment,
    following: Iterable[Segment],
    charges: Iterable[ChargingSegment],
    p: ChargingParams,
) -> Point | None:
    """The first settled SoC before the next departure or charge (ENE-23.3)."""
    limits = [s.departure_at or s.first_increase_at for s in following]
    limits += [
        c.start_hi
        for c in charges
        if c.kind != "imported_public"
        and c.start_hi is not None
        and c.start_hi > seg.last_increase_at - p.boundary_lag
    ]
    found = _first(valid, seg.end_hi + p.soc_lag)
    if found is None or found.t >= min(limits, default=FAR) - POLL_CLUSTER_US:
        return None
    return _soc(found)


def _charge(
    c: ChargingSegment,
    valid: Sequence[Sample],
    limits: Sequence[Sample],
    trip_end: int | None,
    p: ChargingParams,
) -> dict[str, Any]:
    """The anchors of a charge (ENE-23.4 to 23.6, 23.9)."""
    lo, hi = c.start_hi, c.end_lo
    assert lo is not None and hi is not None
    # A hidden charge ended at its second SoC value at the latest.
    end = c.end_hi if c.kind == "hidden" and c.end_hi is not None else hi
    limit = _last(limits, end + POLL_CLUSTER_US)
    bounds = c.vehicle_bounds or (c.start_lo, c.start_hi, c.end_lo, c.end_hi)
    # The wallbox can begin just after a poll of the vehicle: what that poll said
    # is from before the charge. The first poll that saw the charge counts.
    seen = max(lo, bounds[1] or lo)
    result: dict[str, Any] = {
        "q0": _soc(_last(valid, min(lo, seen - POLL_CLUSTER_US - 1))),
        "q1": None,
        "q2": None,
        "last": None,
        "start": list(bounds[:2]),
        "end": list(bounds[2:]),
        "peak": c.peak_power_kw,
        "limit": None if limit is None else limit.num,
    }
    if c.kind != "reported":
        return result
    a = bisect_left(valid, seen - POLL_CLUSTER_US, key=lambda s: s.t)
    b = bisect_right(valid, hi + POLL_CLUSTER_US, key=lambda s: s.t)
    during = valid[a:b]
    if during:
        result["q1"], result["last"] = _soc(during[0]), _soc(during[-1])
        if trip_end is not None and during[0].t < trip_end + p.soc_lag:
            result["q2"] = _soc(_first(during, trip_end + p.soc_lag))
    return result


# --------------------------------------------- climate control and charging


class _Piece(NamedTuple):
    lo: int
    hi: int
    known: int = -FAR  # climate: the first state other than `off`


class _Gap(NamedTuple):
    lo: int
    hi: int
    before: bool | None
    after: bool | None


def _overlapping[T: (_Piece, _Gap)](pieces: Sequence[T], lo: int, hi: int) -> list[T]:
    """The pieces with a part inside (lo, hi); they are disjoint and in order."""
    i = bisect_right(pieces, lo, key=lambda x: x.hi)
    result = []
    while i < len(pieces) and pieces[i].lo < hi:
        result.append(pieces[i])
        i += 1
    return result


def _join(pieces: Iterable[Sequence[int]]) -> list[list[int]]:
    result: list[list[int]] = []
    for lo, hi in sorted((p[0], p[1]) for p in pieces):
        if hi <= lo:
            continue
        if result and lo <= result[-1][1]:
            result[-1][1] = max(result[-1][1], hi)
        else:
            result.append([lo, hi])
    return result


@dataclass(slots=True)
class Tail:
    """The last kept trip or charge of a vehicle: its parking still grows."""

    table: str
    row_id: int
    order: tuple
    start: int  # begin of the parking
    evidence: dict[str, Any]


class Track:
    """What happened to climate control and charging of one vehicle in time.

    With `since` (a bounded run) the series begin with the last states before
    the window. States older than the last known one are dropped: what lies
    between them was not read.
    """

    def __init__(
        self,
        v: charging.VehicleInput,
        climate: Sequence[Sample],
        valid: Sequence[Sample],
        as_of: int,
        since: int | None = None,
        p: EvidenceParams = EvidenceParams(),
        cp: ChargingParams = ChargingParams(),  # noqa: B008 - frozen
    ) -> None:
        self.valid, self.as_of, self.p, self.cp = valid, as_of, p, cp
        polls = charging.charging_polls(v)
        self.seam_polls = self.seam_climate = self.seam_blind = -FAR
        if since is not None:
            k = _last_index(polls, since, lambda x: x.act != Activity.UNKNOWN)
            if k is not None:
                polls, self.seam_polls = polls[k:], polls[k].t_end
            k = _last_index(climate, since, lambda s: s.text is not None)
            if k is not None:
                self.seam_climate = climate[k].t
            own = [s for s in climate if not s.imported]
            k = _last_index(own, since, lambda s: s.text is not None)
            if k is not None:
                own, self.seam_blind = own[k:], own[k].t
            climate = [s for s in climate if s.t >= self.seam_climate]
        else:
            own = [s for s in climate if not s.imported]
        self._gaps = self._charging_gaps(polls)
        self._climate = _climate_on(climate)
        self._blind = self._unobserved(own)

    def _charging_gaps(self, polls: Sequence[Any]) -> list[_Gap]:
        """Parts between two known states without a continuous observation."""
        gaps: list[_Gap] = []
        prev, clean = None, True
        for x in polls:
            if x.act == Activity.UNKNOWN:
                clean = False
                continue
            now = x.act == Activity.CHARGING
            if prev is None:
                gaps.append(_Gap(-FAR, x.t, None, now))
            elif not (clean and charging.continuous(prev, x, self.cp)):
                gaps.append(_Gap(prev.t_end, x.t, prev.act == Activity.CHARGING, now))
            prev, clean = x, True
        if prev is None:
            gaps.append(_Gap(-FAR, FAR, None, None))
        elif self.as_of - prev.t_end > self.cp.obs_max_interval:
            gaps.append(_Gap(prev.t_end, FAR, prev.act == Activity.CHARGING, None))
        return gaps

    def _unobserved(self, own: Sequence[Sample]) -> list[_Piece]:
        """Parts between two known states that are longer than PAR-59.

        Vehicles report far more often, so a restart needs no rule of its own.
        """
        times = [-FAR, *(s.t for s in own if s.text is not None), FAR]
        return [
            _Piece(a, b) for a, b in pairwise(times) if b - a > self.p.charge_gap_max
        ]

    def _before(self, t: int) -> int | None:
        found = _last(self.valid, t + POLL_CLUSTER_US)
        return None if found is None else round(found.num)  # type: ignore[arg-type]

    def _after(self, t: int) -> int | None:
        """The SoC of the poll at `t`, or the next one.

        Imported history holds changes only: there the last value still holds.
        """
        last = _last(self.valid, t + POLL_CLUSTER_US)
        if last is None or not (last.imported or last.t >= t - POLL_CLUSTER_US):
            last = _first(self.valid, t)
            if last is None or last.t > t + LOOK_AHEAD:
                return None
        return round(last.num)  # type: ignore[arg-type]

    def _excluded(self, g: _Gap) -> bool:
        """A short gap that counts as observed without charging (ENE-25.1)."""
        if g.hi - g.lo > self.p.charge_gap_max or g.before or g.after is not False:
            return False
        before, after = self._before(g.lo), self._after(g.hi)
        return before is not None and after is not None and after <= before

    def watch(
        self, lo: int, hi: int, first: int | None = None, last: int | None = None
    ) -> Watch:
        """The evidence of [lo, hi] (ANA-08.2).

        `first` and `last` are the SoC at the ends, where it is known better
        than from the series; they count for a gap that reaches beyond.
        """
        climate = [
            (max(x.lo, lo), min(x.hi, hi))
            for x in _overlapping(self._climate, lo, hi)
            if x.known <= hi + LOOK_AHEAD
        ]
        blind = [
            [max(x.lo, lo), min(x.hi, hi)] for x in _overlapping(self._blind, lo, hi)
        ]
        gaps = []
        for g in _overlapping(self._gaps, lo, hi):
            a, b = max(g.lo, lo), min(g.hi, hi)
            if b - a <= POLL_CLUSTER_US or self._excluded(g):
                continue
            open_lo, open_hi = g.lo < lo - POLL_CLUSTER_US, g.hi > hi + POLL_CLUSTER_US
            gaps.append(
                [
                    a,
                    b,
                    g.before,
                    None if open_hi else g.after,
                    first if open_lo and first is not None else self._before(a),
                    last if open_hi and last is not None else self._after(b),
                ]
            )
        return {
            "climate": _join(climate),
            "blind": [x for x in blind if x[1] - x[0] > self.p.charge_gap_max],
            "gaps": gaps,
        }

    def climate_before(self, seg: Segment) -> bool:
        """Climate control between the departure report and the first increase."""
        at = seg.departure_at
        return at is not None and bool(
            _overlapping(self._climate, at - POLL_CLUSTER_US, seg.first_increase_at)
        )

    def grown(self, stored: Watch, new: Watch, start: int, cutoff: int) -> Watch:
        """ANA-08.2: the stored part of a parking and the recomputed one.

        They meet at the last known state before the window, for which both
        are right. The gap that begins there was decided by the run before if
        it ended before the cutoff; otherwise only its SoC before is taken
        over, which this run may not have read.
        """
        seam = self.seam_climate
        climate = [(a, min(b, seam)) for a, b in stored["climate"] if a < seam]
        blind = [x for x in stored["blind"] if x[1] <= self.seam_blind]
        blind += [x for x in new["blind"] if x[1] > self.seam_blind]
        gaps = [g for g in stored["gaps"] if g[1] <= self.seam_polls]
        begin = max(self.seam_polls, start)
        crossing = next((g for g in self._gaps if g.lo == self.seam_polls), None)
        old, settled = None, False
        if crossing is not None and crossing.hi > begin:
            settled = crossing.hi < cutoff
            old = next((g for g in stored["gaps"] if g[0] == begin), None)
            if old is not None and settled:
                gaps.append(old)
        for g in new["gaps"]:
            if g[1] <= self.seam_polls or (g[0] == begin and settled):
                continue
            if old is not None and g[0] == begin:
                g = [*g[:4], old[4], g[5]]
            gaps.append(g)
        return {
            "climate": _join([*climate, *new["climate"]]),
            "blind": blind,
            "gaps": gaps,
        }


def _last_index(series: Sequence[Any], since: int, known: Any) -> int | None:
    """Index of the last known element before `since`."""
    found = None
    for i, x in enumerate(series):
        if x.t >= since:
            break
        if known(x):
            found = i
    return found


def _climate_on(samples: Iterable[Sample]) -> list[_Piece]:
    """From the last `off` before to the first one after another state (24.3)."""
    pieces: list[_Piece] = []
    off = on = None
    for s in samples:
        if s.text is None:
            continue
        if s.text == "off":
            if on is not None:
                pieces.append(_Piece(on.lo, s.t, on.known))
            off, on = s.t, None
        elif on is None:
            on = _Piece(s.t if off is None else off, FAR, s.t)
    return pieces if on is None else [*pieces, on]


# ------------------------------------------------------------ temperature


@dataclass(frozen=True, slots=True)
class Thermometer:
    """One outdoor temperature sensor in °C and when it was bound."""

    samples: Sequence[Sample]
    valid_from: int
    valid_to: int | None


def temperature(
    sensors: Iterable[Thermometer],
    ends: Mapping[int, int],
    t: int,
    p: EvidenceParams = EvidenceParams(),
) -> Point | None:
    """The lowest outdoor temperature valid at `t` (ENE-33.5, 33.6).

    `ends` is the last evidence of each recording session.
    """
    found = []
    for sensor in sensors:
        if t < sensor.valid_from or (
            sensor.valid_to is not None and t >= sensor.valid_to
        ):
            continue
        i = bisect_right(sensor.samples, t, key=lambda s: s.t) - 1
        silent = True
        while i >= 0 and sensor.samples[i].num is None:
            silent = False
            i -= 1
        if i < 0:
            continue
        s = sensor.samples[i]
        silent = silent and not s.imported and t <= ends.get(s.session, -FAR)
        limit = p.temperature_silence if silent else p.temperature_max_age
        lo, hi = TEMPERATURE_RANGE
        if t - s.t <= limit and lo <= s.num <= hi:  # type: ignore[operator]
            found.append(s)
    return _value(min(found, key=lambda s: (s.num, s.t), default=None))


# ---------------------------------------------------------------- vehicle


@dataclass(slots=True)
class VehicleEvidence:
    """The key `energy` per segment and charge, and the parking that grew."""

    segments: dict[tuple, dict[str, Any]] = field(default_factory=dict)
    charges: dict[str, dict[str, Any]] = field(default_factory=dict)
    tail: Watch | None = None


def segment_order(start_hi: int, odo_start: float) -> tuple:
    """Order of trips and charges in time; the same as in `read_scope`."""
    return (start_hi, 0, odo_start, "")


def charge_order(start_hi: int, evidence_key: str) -> tuple:
    """Order of trips and charges in time; the same as in `read_scope`."""
    return (start_hi, 1, 0.0, evidence_key)


def segment_park(start_hi: int, end_lo: int | None, end_hi: int) -> int:
    """Begin of the parking after a trip."""
    return max(end_hi if end_lo is None else end_lo, start_hi - WINDOW_MARGIN)


def charge_park(kind: str, end_lo: int, end_hi: int | None) -> int:
    """Begin of the parking after a charge.

    A hidden charge lies between two SoC values; the parking before it reaches
    to the second one.
    """
    return end_hi if kind == "hidden" and end_hi is not None else end_lo


def vehicle_evidence(
    track: Track,
    trips: Sequence[tuple[Segment, Mapping[str, int | None]]],
    charges: Sequence[ChargingSegment],
    *,
    known: Sequence[Segment],
    near: Sequence[ChargingSegment],
    mileage: Sequence[int],
    limits: Sequence[Sample],
    sensors: Sequence[Thermometer],
    ends: Mapping[int, int],
    tail: Tail | None = None,
    cutoff: int | None = None,
) -> VehicleEvidence:
    """The evidence of the trips and charges that a run publishes.

    `known` are all segments of the vehicle including settled ones, `near` all
    charges the run saw (they bound the parked SoC); `mileage` are the times
    of the mileage reports with a value, `limits` the charge limit.
    """
    valid, cp = track.valid, track.cp
    own = [s for s in known if s.source != MYSKODA]
    position = {segment_id(s): i for i, s in enumerate(own)}
    result = VehicleEvidence()
    # (order, end of the parking before, begin of the one after, SoC at the start
    # and the end, target)
    items: list[tuple[tuple, int, int, int | None, int | None, dict | None]] = []
    for seg, soc in trips:
        app = seg.source == MYSKODA
        leaves = seg.start_hi
        lo = max(seg.start_lo or -FAR, seg.start_hi - WINDOW_MARGIN) if app else None
        if app:
            first, last = soc["soc_start"], soc["soc_end"]
            begin: dict[str, Any] = {
                "kind": "app",
                "soc": None if first is None else [seg.first_increase_at, first],
            }
            rest = None if last is None else [seg.last_increase_at, last]
        else:
            first_at = seg.first_increase_at - POLL_CLUSTER_US
            # By the reports of the vehicle; the wallbox reports in between.
            charged = [
                c.end_lo
                for c in near
                if c.kind == "reported"
                and (c.vehicle_bounds or (None, c.start_hi))[1] < first_at  # type: ignore[operator]
            ]
            if climate := track.climate_before(seg):
                leaves = seg.first_increase_at  # the anchor is that late (23.2)
            begin = departure(valid, seg, max(charged, default=None), climate)
            first = None if begin["soc"] is None else begin["soc"][1]
            last = None
            i = position[segment_id(seg)]
            rest = parked(valid, seg, own[i + 1 : i + 2], near, cp)
            k = bisect_left(mileage, seg.first_increase_at)
            before = mileage[k - 1] if k else seg.first_increase_at
            lo = max(min(seg.start_hi, before), seg.start_hi - WINDOW_MARGIN)
        energy = {
            "departure": begin,
            "parked": rest,
            "temp": temperature(sensors, ends, seg.start_hi, track.p),
            "trip": track.watch(lo, seg.end_hi, first, last),  # type: ignore[arg-type]
        }
        if not app:
            energy["readings"] = [list(x) for x in seg.readings]
        result.segments[segment_id(seg)] = energy
        park = segment_park(seg.start_hi, seg.end_lo, seg.end_hi)
        order = segment_order(seg.start_hi, seg.odo_start)
        items.append((order, leaves, park, first if app else None, last, energy))
    before_charge = sorted(known, key=lambda s: s.start_hi)
    for c in charges:
        if c.kind == "imported_public":
            continue  # inside its trip (ENE-25.5)
        assert c.start_hi is not None and c.end_lo is not None
        k = bisect_left(before_charge, c.start_hi, key=lambda s: s.start_hi)
        trip_end = before_charge[k - 1].end_hi if k else None
        energy = _charge(c, valid, limits, trip_end, cp)
        result.charges[c.evidence_key] = energy
        park = charge_park(c.kind, c.end_lo, c.end_hi)
        order = charge_order(c.start_hi, c.evidence_key)
        items.append((order, c.start_hi, park, None, None, energy))
    if tail is not None:
        items.append((tail.order, tail.order[0], tail.start, None, None, None))
    items.sort(key=lambda x: x[0])
    for i, (_, _, park, _, last, target) in enumerate(items):
        end, following = track.as_of, None
        if i + 1 < len(items):
            end, following = items[i + 1][1], items[i + 1][3]
        # A charge inside a trip begins before the trip ends.
        watch = track.watch(park, max(park, end), last, following)
        if target is not None:
            target["park"] = watch
        elif tail is not None and cutoff is not None:
            stored = tail.evidence["energy"]["park"]
            result.tail = track.grown(stored, watch, park, cutoff)
    return result


def segment_id(seg: Segment) -> tuple:
    """Name of a segment within its vehicle (D-38)."""
    return (seg.unit, seg.chain, seg.odo_start)


# ---------------------------------------------------------------- wallbox


@dataclass(frozen=True, slots=True)
class PreviousSession:
    """What a session needs from the one before (ENE-28.2)."""

    high: Point | None
    peak: float | None
    end: int | None


def _missing(s: PreviousSession) -> float | None:
    """The energy that the last step of a session can hide."""
    if s.high is None or s.peak is None or s.end is None:
        return None
    return round(s.peak * max(s.end - s.high[0], 0) / HOUR_US, 6)


def session_evidence(
    sessions: Sequence[WallboxSession],
    energy: Sequence[Sample],
    power: Sequence[Sample],
    counter: Sequence[Sample],
    observed: Sequence[tuple[int, int]],
    previous: PreviousSession | None = None,
    p: EvidenceParams = EvidenceParams(),
) -> list[dict[str, Any]]:
    """The key `energy` of each session (ENE-28.2 to 28.4), in time order.

    `counter` is the total counter with its states without a value;
    `observed` are the intervals in which the wallbox was provably observed.
    """
    energy = [s for s in energy if s.num is not None]

    def total(t: int | None) -> float | None:
        if t is None or not any(lo <= t <= hi for lo, hi in observed):
            return None
        s = _last(counter, t)
        return None if s is None or s.imported else s.num

    starts = [max(s.start_lo, s.start_hi - WINDOW_MARGIN) for s in sessions]
    result = []
    for n, sess in enumerate(sessions):
        start, end = starts[n], sess.end_hi
        # The counter follows late: close to another session it holds both.
        read: list[int | None] = [start, None if end is None else end + p.meter_lag]
        if previous is not None and (
            previous.end is None or previous.end + p.meter_lag > start
        ):
            read[0] = None
        until = FAR if end is None else end + LOOK_AHEAD
        if n + 1 < len(sessions):
            until = min(until, starts[n + 1])
            if read[1] is not None and read[1] > starts[n + 1]:
                read[1] = None
        a = bisect_left(power, sess.start_hi, key=lambda s: s.t)
        b = bisect_right(power, sess.end_lo or FAR, key=lambda s: s.t)
        peak = max((s.num for s in power[a:b] if s.num), default=None)
        reset, first, high, unseen = _session_energy(energy, start, sess, until)
        old = None if previous is None or previous.high is None else previous.high[1]
        if first is not None and (first[1] < old if old is not None else not first[1]):
            reset = True
        missing = None if previous is None else _missing(previous)
        if unseen and not reset and first is not None:
            # The value may have returned to 0 unseen: from 0 to the old value.
            missing = None if missing is None else missing + first[1]
            first = [first[0], 0.0]
        result.append(
            {
                "reset": reset,
                "first": [first[0], 0.0] if reset and first else first,
                "high": high,
                "peak": peak,
                "missing": 0.0 if reset else missing,
                "counter": [total(t) for t in read],
            }
        )
        previous = PreviousSession(high, peak, end)
    return result


def _session_energy(
    energy: Sequence[Sample], start: int, sess: WallboxSession, until: int
) -> tuple[bool, Point | None, Point | None, bool]:
    """(reset, start value, first report of the highest value, unseen).

    Values from `start` to `until`; a decrease before the energy has risen is
    the reset of this session, a later one belongs to the next plug-in. A value
    that never rises counts from `start` on. The start value of a reset is the
    value at that moment; the caller counts it as 0. Without a value before the start
    and without a reset there is no start value. `unseen`: the value was higher
    after an interruption of the recording, so a reset may have gone unseen.
    """
    before = _last(energy, start)
    first = _value(before)
    high = None if first is None else [start, first[1]]
    reset = risen = unseen = False
    for s in energy[bisect_right(energy, start, key=lambda s: s.t) :]:
        if s.t > until:
            break
        # After a restart the value can have been there since the one before.
        since = s.t
        if before is not None and before.session != s.session:
            ended = sess.end_hi is not None and s.t > sess.end_hi
            if ended and s.num > before.num:  # type: ignore[operator]
                break  # by a session that nobody saw
            since = max(before.t, start)
            unseen |= s.num > before.num  # type: ignore[operator]
        before = s
        if high is not None and s.num < high[1]:  # type: ignore[operator]
            over = risen or (sess.end_hi is not None and s.t > sess.end_hi)
            if over and s.t > sess.start_hi + POLL_CLUSTER_US:
                break
            first = high = _value(s)
            reset, risen, unseen = True, False, False
        elif high is None or s.num > high[1]:  # type: ignore[operator]
            risen = high is not None
            high = [since, s.num]
    return reset, first, high, unseen
