"""The evaluation of one input state: evidence in, rows out (ANA-05).

Pure: the modules `segments.py`, `charging.py`, `validation.py` and
`energy_evidence.py` in their order, without database and Home Assistant.
`publication.py` stores the result, `evaluator.py` runs both.

Interpretations, each with its reason:

* Scope (ANA-05, D-39, F-26): a run computes only from a cutoff `C` on. `C`
  lies at least `consolidate_after` before the newest evidence of the
  published run, before every unsettled row and outside every row: each
  published row either ends before `C` (it is settled and kept) or begins
  (upper start bound) at or after it (it is computed again); a lower bound
  before `C` comes from the last state before the window. Raw evidence is read
  only from `C - WINDOW_MARGIN` on, or from the last parking proof before it if
  the recording was interrupted since (`evidence.proof_start`), plus the
  boundary states before it; the settled movement sections come from the
  published rows (with their raw bounds), so the MyŠkoda link still sees every
  section. Nothing published, an invalid range `all`, another generation or
  another configuration hash is a full rebuild.
* `as_of` (the horizon for `open`, `provisional` and `consolidated`) is the
  newest evidence time of the input state, never the wall clock (ANA-05:
  the same input state gives identical rows). Heartbeat reports advance it.
* The energy evidence (ANA-08) of kept rows is final, except for the parking
  after the last trip or charge before `C`: it grows with every run, and its
  row is updated in place (`energy_evidence.py`).
"""

from __future__ import annotations

import dataclasses
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import dropwhile
from typing import Any, Final

from . import charging, energy_evidence, segments, validation
from .evidence import Evidence, RoleBinding

ALGORITHM_VERSION: Final = 8
# Raw evidence read before the cutoff: covers the departure window and a
# parking proof (TRP-09), the charging merge gap (TRP-11) and the SoC spike
# span (TRP-10) with room to spare.
WINDOW_MARGIN: Final = energy_evidence.WINDOW_MARGIN
# Segment flag of TRP-10 next to those of `segments.py`.
SOC_PROVISIONAL: Final = 32


@dataclass(slots=True)
class Outcome:
    """Rows of one run, ready for publication (no IDs yet)."""

    segments: list[tuple[segments.Segment, dict[str, Any]]] = field(
        default_factory=list
    )
    charges: list[charging.ChargingSegment] = field(default_factory=list)
    sessions: list[charging.WallboxSession] = field(default_factory=list)
    findings: list[tuple[str | None, str, str, int | None, int | None, dict]] = field(
        default_factory=list
    )
    counts: dict[str, Any] = field(default_factory=dict)
    links: list[validation.Link] = field(default_factory=list)
    raw_bounds: dict[tuple, list] = field(default_factory=dict)
    # Kept rows whose parking has grown: table, row ID, evidence (ANA-08.2)
    grown: list[tuple[str, int, dict[str, Any]]] = field(default_factory=list)
    as_of: int = 0
    cutoff: int | None = None  # None: all rows (a rebuild)


@dataclass(slots=True)
class Scope:
    """A bounded run: the cutoff and what it keeps from the published rows.

    `sections` are the settled movement sections of sources `own` and
    `ha_history` per vehicle, as `segments.evaluate` produced them (raw
    bounds and flags); `first` is the earliest odometer value per vehicle,
    `restarts` time and key of the last settled one that began a new chain,
    `outliers` the keys of the settled odometer outliers.
    `tails` are the last kept trip or charge per vehicle and `session` the
    last kept wallbox session: the energy evidence continues from them.
    """

    cutoff: int
    sections: dict[str, list[segments.Segment]] = field(default_factory=dict)
    first: dict[str, Evidence] = field(default_factory=dict)
    restarts: dict[str, tuple[int, str]] = field(default_factory=dict)
    outliers: set[str] = field(default_factory=set)
    tails: dict[str, energy_evidence.Tail] = field(default_factory=dict)
    session: energy_evidence.PreviousSession | None = None
    since: int = 0  # start of the raw evidence, at least WINDOW_MARGIN before

    def __post_init__(self) -> None:
        self.since = self.cutoff - WINDOW_MARGIN


def _sample(e: Evidence, unit: str | None = None) -> charging.Sample:
    return charging.Sample(
        t=e.at,
        seq=int(e.key[2:]),
        session=e.session_no or 0,
        num=energy_evidence.convert(e.value, unit),
        text=e.state,
        imported=e.source != "own",
    )


def _changes(series: Sequence[Evidence]) -> list[segments.Change]:
    """Departure evidence: a change of range or SoC (D-37)."""
    result, last = [], None
    for e in series:
        if e.value is None:
            continue
        if last is not None and e.value != last:
            result.append(segments.Change(e.at, e.key))
        last = e.value
    return result


def _not_charging(
    changes: Iterable[segments.Change], polls: Sequence[Any]
) -> list[segments.Change]:
    """Changes that a charge does not explain (TRP-09).

    The SoC and the range rise while charging, and once more in the first poll
    after it; none of that is a departure.
    """
    spans: list[list[int]] = []
    begin = None
    for x in polls:
        if x.act == charging.Activity.CHARGING:
            begin = x.t if begin is None else begin
        elif x.act != charging.Activity.UNKNOWN and begin is not None:
            spans.append([begin, x.t_end])
            begin = None
    if begin is not None:
        spans.append([begin, energy_evidence.FAR])
    lag = charging.POLL_CLUSTER_US
    result, i = [], 0
    for change in sorted(changes, key=lambda c: (c.at, c.key)):
        while i < len(spans) and spans[i][1] + lag < change.at:
            i += 1
        if i == len(spans) or change.at < spans[i][0] - lag:
            result.append(change)
    return result


def _parking(cable: Sequence[Evidence], state: Sequence[Evidence]) -> list:
    """Parking evidence: cable on, or charging or connected reported (D-37)."""
    marks = [(e.at, e.state == "on") for e in cable if e.source == "own"]
    marks += [
        (
            e.at,
            charging.map_charging_state(e.state)
            in (charging.Activity.CHARGING, charging.Activity.CONNECTED),
        )
        for e in state
        if e.source == "own"
    ]
    marks.sort()
    intervals = []
    for (at, parked), (nxt, _) in zip(marks, marks[1:], strict=False):
        if parked and nxt > at:
            intervals.append(segments.Interval(at, nxt))
    return intervals


def _start(
    frozen: Sequence[segments.Segment],
    readings: Sequence[segments.Reading],
    first: Evidence | None,
    restart: tuple[int, str] | None = None,
) -> segments.StartContext | None:
    """The chain at the start of the window (D-39, F-29).

    The settled section that is under way at the first value in the window
    or ended at its level continues; without one since then, the last settled
    regression that began a chain, or the earliest value of the vehicle.
    """
    head = next((r for r in readings if r.value is not None), None)
    if head is None:
        return None
    if restart is not None and restart[0] > head.at:
        restart = None
    for seg in sorted(frozen, key=lambda s: s.last_increase_at, reverse=True):
        if seg.first_increase_at > head.at:
            continue
        if restart is not None and restart[0] > seg.last_increase_at:
            break
        under_way = seg.last_increase_at > head.at
        if seg.unit == head.unit and (
            seg.odo_start <= head.value <= seg.odo_end
            if under_way
            else seg.odo_end == head.value
        ):
            since = seg.first_increase_at if under_way else seg.last_increase_at
            return segments.StartContext(head.value, seg.unit, seg.chain, since)
        break
    if restart is not None:
        return segments.StartContext(head.value, head.unit, restart[1], restart[0])
    if first is not None and first.value == head.value:
        return segments.StartContext(first.value, head.unit, first.key, first.at)
    return None


def _begin(*bounds: int | None) -> int | None:
    return next((b for b in bounds if b is not None), None)


def compute(
    bindings: Sequence[RoleBinding],
    evidence: dict[int, list[Evidence]],
    trips: dict[str, list[validation.Trip]] | None = None,
    scope: Scope | None = None,
    clock: int | None = None,
) -> Outcome:
    """The evaluation of one input state, deterministic (ANA-05).

    With a `scope` only rows that start at or after its cutoff are returned;
    they equal those of a run over all evidence. `clock` is the capture time
    of the newest observation: own evidence later than it (a clock that was
    ahead) moves neither the horizon nor, with it, the next cutoff.
    """
    cutoff = None if scope is None else scope.cutoff

    def keep(at: int | None) -> bool:
        return cutoff is None or at is None or at >= cutoff

    by_role: dict[tuple[str | None, str], list[Evidence]] = defaultdict(list)
    units: dict[int, str | None] = {b.binding_id: b.unit for b in bindings}
    for b in bindings:
        by_role[(b.vehicle_id, b.role)] += evidence.get(b.binding_id, [])
    for series in by_role.values():
        series.sort(key=lambda e: (e.at, e.key))
    as_of = max(
        (
            e.at if clock is None or e.source != "own" else min(e.at, clock)
            for series in by_role.values()
            for e in series
        ),
        default=0,
    )
    vehicles = sorted({b.vehicle_id for b in bindings if b.vehicle_id})

    def role(vehicle_id: str | None, name: str) -> list[Evidence]:
        return by_role.get((vehicle_id, name), [])

    outcome = Outcome(as_of=as_of, cutoff=cutoff)
    results: dict[str, segments.Result] = {}
    linked: dict[str, validation.Linked] = {}

    def samples(vid: str | None, name: str) -> tuple[charging.Sample, ...]:
        return tuple(_sample(e, units[e.binding_id]) for e in role(vid, name))

    inputs_of: dict[str, list[segments.Segment]] = {}
    frozen_n: dict[str, int] = {}
    for vid in vehicles:
        readings = [
            segments.Reading(
                e.at,
                e.value,
                units[e.binding_id] or "km",
                e.key,
                e.source,
                e.session_no,
            )
            for e in role(vid, "sensor.mileage")
        ]
        departures = _not_charging(
            _changes(role(vid, "sensor.battery_percentage"))
            + _changes(role(vid, "sensor.remaining_electric_range")),
            charging.charging_polls(
                charging.VehicleInput(
                    vehicle_id=vid,
                    charging_state=samples(vid, "sensor.charging_state"),
                    charging_power=samples(vid, "sensor.charging_power"),
                    charging_cable=samples(vid, "binary_sensor.charging_cable"),
                )
            ),
        )
        parking = _parking(
            role(vid, "binary_sensor.charging_cable"),
            role(vid, "sensor.charging_state"),
        )
        frozen = [] if scope is None else scope.sections.get(vid, [])
        start = None
        if scope is not None:
            # A settled outlier does not start the window.
            readings = list(
                dropwhile(
                    lambda r: r.value is None or r.key in scope.outliers,
                    sorted(readings, key=lambda r: (r.at, r.key)),
                )
            )
            start = _start(
                frozen, readings, scope.first.get(vid), scope.restarts.get(vid)
            )
        results[vid] = segments.evaluate(
            vid, readings, departures, parking, now=as_of, start=start
        )
        window = [s for s in results[vid].segments if keep(s.start_hi)]
        inputs_of[vid] = [*frozen, *window]
        frozen_n[vid] = len(frozen)
        linked[vid] = validation.link(
            vid, inputs_of[vid], (trips or {}).get(vid, ()), now=as_of
        )

    inputs = [
        charging.VehicleInput(
            vehicle_id=vid,
            charging_state=samples(vid, "sensor.charging_state"),
            charging_power=samples(vid, "sensor.charging_power"),
            charging_cable=samples(vid, "binary_sensor.charging_cable"),
            charge_type=samples(vid, "sensor.charge_type"),
            soc=samples(vid, "sensor.battery_percentage"),
            odometer_increases=results[vid].increases,
            public_stops=linked[vid].public_stops,
        )
        for vid in vehicles
    ]
    installation = [b for b in bindings if b.scope == "installation"]
    wallbox = (
        charging.WallboxInput(
            status=samples(None, "wallbox_status"),
            power=samples(None, "wallbox_power"),
            session_energy=samples(None, "wallbox_session_energy"),
            online=samples(None, "wallbox_online"),
        )
        if installation
        else None
    )
    charged = charging.evaluate_charging(inputs, wallbox, as_of)
    conflicts = defaultdict(list)
    for f in charged.findings:
        if f.kind == "charging_during_movement" and f.vehicle_id:
            conflicts[f.vehicle_id].append((f.at_lo, f.at_hi))

    cparams = charging.ChargingParams()
    for vid in vehicles:
        valid = charged.soc.get(vid, ())
        charges = [c for c in charged.segments if c.vehicle_id == vid]
        kept_keys = set()
        for i, seg in enumerate(linked[vid].segments):
            if i < frozen_n[vid]:
                continue  # settled: the published row stays
            raw = inputs_of[vid][i]
            flags = seg.flags
            if any(_overlap(seg, lo, hi) for lo, hi in conflicts[vid]):
                flags |= segments.CHARGING_CONFLICT
            following = linked[vid].segments[i + 1 : i + 2]
            limit = _soc_limit(seg, following, charges, cparams)
            after, provisional = charging.soc_after(valid, seg.end_hi, cparams, limit)
            if provisional:
                flags |= SOC_PROVISIONAL
            soc = {
                "soc_start": energy_evidence.soc_start(
                    energy_evidence.departure(valid, seg)
                ),
                "soc_end": charging.soc_at(valid, seg.last_increase_at),
                "soc_after": after,
            }
            key = validation.segment_key(seg)
            kept_keys.add(key)
            bounds = [raw.start_lo, raw.start_hi, raw.start_basis]
            bounds += [raw.end_lo, raw.end_hi, raw.end_basis]
            if bounds != [seg.start_lo, seg.start_hi, seg.start_basis,
                          seg.end_lo, seg.end_hi, seg.end_basis]:  # fmt: skip
                outcome.raw_bounds[key] = bounds
            outcome.segments.append((dataclasses.replace(seg, flags=flags), soc))
        outcome.segments += [
            pair for pair in linked[vid].imported if keep(pair[0].start_hi)
        ]
        outcome.links += [x for x in linked[vid].links if x.segment_key in kept_keys]
        outcome.findings += [
            (f.vehicle_id, f.kind, f.state, f.at_lo, f.at_hi, {"keys": list(f.keys)})
            for f in (*results[vid].findings, *linked[vid].findings)
            if keep(_begin(f.at_lo, f.at_hi))
        ]
    outcome.charges = [
        c
        for c in charged.segments
        if keep(_begin(c.start_hi, c.start_lo, c.end_lo, c.end_hi))
    ]
    outcome.sessions = [w for w in charged.sessions if keep(w.start_hi)]
    ends: dict[int, int] = {}  # last evidence of each recording session
    for series in by_role.values():
        for e in series:
            if e.session_no is not None:
                ends[e.session_no] = max(ends.get(e.session_no, e.at), e.at)
    sensors = [
        energy_evidence.Thermometer(
            [
                _sample(e, b.unit)
                for e in sorted(
                    evidence.get(b.binding_id, []), key=lambda e: (e.at, e.key)
                )
            ],
            b.valid_from,
            b.valid_to,
        )
        for b in bindings
        if b.role == "outdoor_temperature"
    ]
    for v in inputs:
        vid = v.vehicle_id
        _add_energy(
            outcome,
            scope,
            energy_evidence.Track(
                v,
                samples(vid, "climate.air_conditioning"),
                charged.soc.get(vid, ()),
                as_of,
                None if scope is None else scope.since,
            ),
            vid,
            known=[*linked[vid].segments, *(s for s, _ in linked[vid].imported)],
            near=[c for c in charged.segments if c.vehicle_id == vid],
            mileage=[e.at for e in role(vid, "sensor.mileage") if e.value is not None],
            limits=[
                s for s in samples(vid, "number.charge_limit") if s.num is not None
            ],
            sensors=sensors,
            ends=ends,
        )
    if wallbox is not None:
        found = energy_evidence.session_evidence(
            outcome.sessions,
            wallbox.session_energy,
            wallbox.power,
            samples(None, "wallbox_energy_total"),
            charged.observed,
            None if scope is None else scope.session,
        )
        outcome.sessions = [
            dataclasses.replace(w, evidence=w.evidence | {"energy": e})
            for w, e in zip(outcome.sessions, found, strict=True)
        ]
    outcome.findings += [
        (f.vehicle_id, f.kind, f.state, f.at_lo, f.at_hi, f.evidence)
        for f in charged.findings
        if keep(_begin(f.at_lo, f.at_hi))
    ]
    for number, vid in enumerate(vehicles, 1):  # no vehicle IDs (D-43)
        outcome.counts |= {
            f"vehicle_{number}.{k}": v for k, v in sorted(linked[vid].rates.items())
        }
    return outcome


def _add_energy(
    outcome: Outcome,
    scope: Scope | None,
    track: energy_evidence.Track,
    vid: str,
    **context: Any,
) -> None:
    """The key `energy` for the published rows of a vehicle (ANA-08.1)."""
    tail = None if scope is None else scope.tails.get(vid)
    found = energy_evidence.vehicle_evidence(
        track,
        [pair for pair in outcome.segments if pair[0].vehicle_id == vid],
        [c for c in outcome.charges if c.vehicle_id == vid],
        tail=tail,
        cutoff=outcome.cutoff,
        **context,
    )
    for i, (seg, soc) in enumerate(outcome.segments):
        if seg.vehicle_id == vid:
            energy = found.segments[energy_evidence.segment_id(seg)]
            seg = dataclasses.replace(seg, evidence=seg.evidence | {"energy": energy})
            outcome.segments[i] = (seg, soc)
    for i, c in enumerate(outcome.charges):
        if c.vehicle_id == vid and c.evidence_key in found.charges:
            energy = found.charges[c.evidence_key]
            outcome.charges[i] = dataclasses.replace(
                c, evidence=c.evidence | {"energy": energy}
            )
    if tail is not None and found.tail is not None:
        energy = tail.evidence["energy"] | {"park": found.tail}
        if energy != tail.evidence["energy"]:
            outcome.grown.append(
                (tail.table, tail.row_id, tail.evidence | {"energy": energy})
            )


def _departure(seg: segments.Segment) -> int:
    """The departure report, or just before the first increase (TRP-10)."""
    return seg.departure_at or seg.first_increase_at - 1


def _soc_limit(
    seg: segments.Segment,
    following: Sequence[segments.Segment],
    charges: Sequence[charging.ChargingSegment],
    p: charging.ChargingParams,
) -> int | None:
    """The next departure or charging start after a section (TRP-10).

    A charge may be reported before the last increase, which arrives up to
    `boundary_lag` late. A hidden charge lies between two SoC values; the
    second one already carries the rise. Public stops are inside a trip.
    """
    limits = [_departure(s) for s in following]
    for c in charges:
        if (
            c.kind == "imported_public"
            or c.start_hi is None
            or c.start_hi <= seg.last_increase_at - p.boundary_lag
        ):
            continue
        if c.kind == "hidden" and c.start_lo is not None:
            limits.append(max(c.start_lo, seg.last_increase_at))
        else:
            limits.append(c.start_hi)
    return min(limits, default=None)


def _overlap(seg: segments.Segment, lo: int | None, hi: int | None) -> bool:
    """A conflict of TRP-11 inside the section's boundaries."""
    return lo is not None and hi is not None and lo < seg.end_hi and seg.start_hi < hi
