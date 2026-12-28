"""Evaluation runs and publication (ANA-05, D-33 to D-39; step 6 of spec 0.2).

A run reads its input state and all evidence of the read roles through the
writer in pages (`evidence.py`), computes in an executor job with the pure
modules `segments.py` and `charging.py`, and publishes in one writer
transaction that checks the meta keys it read. A mismatch discards the
result and schedules the run again; an old generation is never published.

Interpretations, each with its reason:

* Scope (ANA-05, D-39, F-26): a run computes only from a cutoff `C` on. `C`
  lies at least `consolidate_after` before the newest evidence of the
  published run, before every unsettled row and outside every row: each
  published row either ends before `C` (it is settled and kept) or begins
  (upper start bound) at or after it (it is computed again); a lower bound
  before `C` comes from the last state before the window. Raw evidence is read only from
  `C - WINDOW_MARGIN` on, plus the boundary states before it; the settled
  movement sections come from the published rows (with their raw bounds), so
  the MyŠkoda link still sees every section. Nothing published, an invalid
  range `all`, another generation or another configuration hash is a full
  rebuild.
* `as_of` (the horizon for `open`, `provisional` and `consolidated`) is the
  newest evidence time of the input state, never the wall clock (ANA-05:
  the same input state gives identical rows). Heartbeat reports advance it.
* The energy evidence (ANA-08) of kept rows is final, except for the parking
  after the last trip or charge before `C`: it grows with every run, and its
  row is updated in place (`energy_evidence.py`).
* `revised` (ANA-01) compares with the published rows by their D-38 keys,
  so it depends on what was published before, unlike every other column.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import time
import traceback
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from itertools import dropwhile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from . import balance, charging, energy_evidence, segments, validation
from .const import CONF_VEHICLE_ID, CONF_WALLBOX, DOMAIN
from .db import now_us
from .energy_model import EnergyResult
from .entries import read_entries
from .evidence import (
    Evidence,
    InputState,
    RoleBinding,
    async_read_binding,
    async_read_trips,
    read_bindings,
    read_first_valued,
    read_input_state,
    window_start,
)

if TYPE_CHECKING:
    from .db import Database
    from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)

ALGORITHM_VERSION: Final = 6
# Raw evidence read before the cutoff: covers the departure window and a
# parking proof (TRP-09), the charging merge gap (TRP-11) and the SoC spike
# span (TRP-10) with room to spare.
WINDOW_MARGIN: Final = energy_evidence.WINDOW_MARGIN
# Flags of `segments.py` (the others are added by the evaluation).
_RAW_FLAGS: Final = segments.COVERAGE_GAP | segments.RECONSTRUCTED
_SETTLED: Final = ("consolidated", "revised")
# Segment flag of TRP-10 next to those of `segments.py`.
SOC_PROVISIONAL: Final = 32
TABLES: Final = (
    "segment_link",
    "finding",
    "charging_segment",
    "wallbox_session",
    "segment",
    "eval_run",
)

CURRENT, OUTDATED, REBUILDING, FAILED = "current", "outdated", "rebuilding", "failed"
# F-30: a repair issue once runs fail persistently, removed by a publication.
ISSUE_FAILED: Final = "evaluation_failed"
FAILURES_FOR_ISSUE: Final = 3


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

    @property
    def since(self) -> int:
        """Start of the raw evidence window."""
        return self.cutoff - WINDOW_MARGIN


def config_hash(bindings: Sequence[RoleBinding]) -> str:
    """ANA-05: algorithm, parameters, mapping versions and bindings read."""
    payload = {
        "algorithm": ALGORITHM_VERSION,
        "segments": dataclasses.asdict(segments.Params()),
        "charging": dataclasses.asdict(charging.ChargingParams()),
        "link": dataclasses.asdict(validation.LinkParams()),
        "energy": dataclasses.asdict(energy_evidence.EvidenceParams()),
        "mappings": [
            charging.CHARGING_STATE_MAPPING_VERSION,
            charging.WALLBOX_STATUS_MAPPING_VERSION,
        ],
        "bindings": sorted(b.binding_id for b in bindings),
    }
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()[:16]


def _rows_are_current(db: Database) -> bool:
    """Whether the published rows have the present configuration (ANA-05)."""
    row = db.conn.execute(
        "SELECT config_hash FROM eval_run WHERE run_id ="
        " (SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'eval_published_run')"
    ).fetchone()
    return row is not None and row[0] == config_hash(read_bindings(db))


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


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


_COUNTS: Final = (
    ("segment", "SELECT class, state, count(*) FROM segment GROUP BY 1, 2"),
    ("charging", "SELECT kind, state, count(*) FROM charging_segment GROUP BY 1, 2"),
    ("wallbox_session", "SELECT link, count(*) FROM wallbox_session GROUP BY 1"),
    ("finding", "SELECT kind, state, count(*) FROM finding GROUP BY 1, 2"),
)


def _counts(db: Database) -> dict[str, Any]:
    """Counts and states of all published rows only (D-43)."""
    counts: dict[str, Any] = {}
    for prefix, sql in _COUNTS:
        for *names, n in db.conn.execute(sql):
            counts[".".join((prefix, *names))] = n
    return counts


# Begin of a row: settled rows start before the cutoff, all others after it.
_SEGMENT_BEGIN: Final = "start_hi"
_CHARGE_BEGIN: Final = "coalesce(start_hi, start_lo, end_lo, end_hi)"
_SESSION_BEGIN: Final = "start_hi"
_FINDING_BEGIN: Final = "coalesce(at_lo, at_hi)"
# Rows that may not be kept: not settled, or begun but not ended before the
# cutoff. Only the begin matters: a lower bound before it comes from the last
# state before the window, which a bounded run reads (`evidence.py`).
_SCOPE_QUERIES: Final = (
    f"SELECT min({_SEGMENT_BEGIN}) FROM segment WHERE {_SEGMENT_BEGIN} < :c"
    " AND (state NOT IN ('consolidated','revised') OR flags & 32"
    " OR end_hi IS NULL OR end_hi >= :c)",
    f"SELECT min({_CHARGE_BEGIN}) FROM charging_segment WHERE {_CHARGE_BEGIN} < :c"
    " AND (state NOT IN ('consolidated','revised')"
    " OR coalesce(end_hi, end_lo) IS NULL OR coalesce(end_hi, end_lo) >= :c)",
    f"SELECT min({_SESSION_BEGIN}) FROM wallbox_session WHERE {_SESSION_BEGIN} < :c"
    " AND (state NOT IN ('consolidated','revised') OR end_hi IS NULL"
    " OR end_hi >= :c)",
    f"SELECT min({_FINDING_BEGIN}) FROM finding"
    f" WHERE state = 'quarantined' AND {_FINDING_BEGIN} < :c",
    # A charging segment and its wallbox session are kept or replaced together.
    "SELECT min(min(coalesce(c.start_hi, c.start_lo, c.end_lo, c.end_hi),"
    " s.start_hi)) FROM charging_segment c JOIN wallbox_session s"
    " ON s.session_id = c.session_id WHERE"
    " (coalesce(c.start_hi, c.start_lo, c.end_lo, c.end_hi) < :c)"
    " != (s.start_hi < :c)",
)


def read_scope(
    db: Database, state: InputState, chash: str, consolidate_after: int
) -> Scope | None:
    """The cutoff of a bounded run and its settled sections, or None (D-39)."""
    if state.published_run == 0 or state.invalid_from == "all":
        return None
    row = db.conn.execute(
        "SELECT as_of, config_hash, generation, upper_seq FROM eval_run"
        " WHERE run_id = ?",
        (state.published_run,),
    ).fetchone()
    if row is None or row[1] != chash or row[2] != state.generation:
        return None
    cutoff = row[0] - consolidate_after
    (captured,) = db.conn.execute(
        "SELECT min(captured_at) FROM observation WHERE seq > ?", (row[3],)
    ).fetchone()
    if captured is not None and captured < cutoff:
        return None  # the clock was set far back: everything anew
    if state.invalid_from:
        cutoff = min(cutoff, int(state.invalid_from))
    while True:
        found = [
            v
            for sql in _SCOPE_QUERIES
            for (v,) in db.conn.execute(sql, {"c": cutoff}).fetchall()
            if v is not None
        ]
        earlier = min(found, default=cutoff)
        if earlier >= cutoff:
            break
        cutoff = earlier
    scope = Scope(cutoff)
    for row in db.conn.execute(
        "SELECT vehicle_id, class, source, unit, odo_start, odo_end, start_lo,"
        " start_hi, start_basis, end_lo, end_hi, end_basis, flags, first_increase_at,"
        " last_increase_at, departure_at, evidence, chain, raw_bounds FROM segment"
        " WHERE source IN ('own','ha_history') AND start_hi < ?"
        " ORDER BY vehicle_id, start_hi, odo_start",
        (cutoff,),
    ).fetchall():
        (vid, cls, source, unit, odo_start, odo_end, *bounds, flags, first_at,
         last_at, departure_at, evidence, chain, raw) = row  # fmt: skip
        if raw is not None:
            bounds = json.loads(raw)
        keys = json.loads(evidence)
        keys.pop("energy", None)  # it stays in its row (ANA-08.4)
        scope.sections.setdefault(vid, []).append(
            segments.Segment(
                vid,
                cls,
                segments.CONSOLIDATED,
                source,
                unit,
                odo_start,
                odo_end,
                *bounds,
                flags & _RAW_FLAGS,
                first_at,
                last_at,
                departure_at,
                keys,
                chain,
            )  # fmt: skip
        )
    kinds = (segments.ODOMETER_REGRESSION, segments.ODOMETER_JUMP)
    for vid, kind, found, at, evidence in db.conn.execute(
        "SELECT vehicle_id, kind, state, at_lo, evidence FROM finding"
        " WHERE kind IN (?, ?) AND at_lo < ? ORDER BY at_lo",
        (*kinds, cutoff),
    ).fetchall():
        keys = json.loads(evidence)["keys"]
        if found == segments.RESOLVED:
            scope.outliers.update(keys)
        elif kind == segments.ODOMETER_REGRESSION:
            scope.restarts[vid] = at, keys[0]
    _read_tails(db, scope)
    return scope


def _read_tails(db: Database, scope: Scope) -> None:
    """The kept rows from which the energy evidence continues (ANA-08.2)."""
    for (vid,) in db.conn.execute("SELECT vehicle_id FROM vehicle").fetchall():
        tails = []
        row = db.conn.execute(
            "SELECT segment_id, start_hi, odo_start, end_lo, end_hi, evidence"
            " FROM segment WHERE vehicle_id = ? AND start_hi < ?"
            " ORDER BY start_hi DESC, odo_start DESC LIMIT 1",
            (vid, scope.cutoff),
        ).fetchone()
        if row is not None:
            tails.append(
                energy_evidence.Tail(
                    "segment",
                    row[0],
                    energy_evidence.segment_order(row[1], row[2]),
                    energy_evidence.segment_park(row[1], row[3], row[4]),
                    json.loads(row[5]),
                )
            )
        row = db.conn.execute(
            "SELECT charge_id, start_hi, evidence_key, kind, end_lo, end_hi, evidence"
            " FROM charging_segment WHERE vehicle_id = ? AND start_hi < ?"
            " AND kind != 'imported_public'"
            " ORDER BY start_hi DESC, evidence_key DESC LIMIT 1",
            (vid, scope.cutoff),
        ).fetchone()
        if row is not None:
            tails.append(
                energy_evidence.Tail(
                    "charging_segment",
                    row[0],
                    energy_evidence.charge_order(row[1], row[2]),
                    energy_evidence.charge_park(*row[3:6]),
                    json.loads(row[6]),
                )
            )
        if tails:
            scope.tails[vid] = max(tails, key=lambda t: t.order)
    row = db.conn.execute(
        "SELECT end_hi, evidence FROM wallbox_session WHERE start_hi < ?"
        " ORDER BY start_hi DESC, evidence_key DESC LIMIT 1",
        (scope.cutoff,),
    ).fetchone()
    if row is not None:
        energy = json.loads(row[1])["energy"]
        scope.session = energy_evidence.PreviousSession(
            energy["high"], energy["peak"], row[0]
        )


def publish(
    db: Database,
    state: InputState,
    kind: str,
    chash: str,
    started_at: int,
    outcome: Outcome,
) -> int | None:
    """One transaction: check the meta keys, replace the rows of the scope."""
    current = read_input_state(db)
    if current is None or (
        current.generation,
        current.published_run,
        current.invalid_count,
    ) != (
        state.generation,
        state.published_run,
        state.invalid_count,
    ):
        return None
    cutoff = outcome.cutoff
    revised = _Revisions(db, cutoff)
    for table, begin in (
        ("segment_link", None),
        ("finding", _FINDING_BEGIN),
        ("charging_segment", _CHARGE_BEGIN),
        ("wallbox_session", _SESSION_BEGIN),
        ("segment", _SEGMENT_BEGIN),
    ):
        if cutoff is None:
            db.conn.execute(f"DELETE FROM {table}")  # noqa: S608 - constants
        elif begin is None:
            db.conn.execute(
                "DELETE FROM segment_link WHERE segment_id IN"
                f" (SELECT segment_id FROM segment WHERE {_SEGMENT_BEGIN} >= ?)",
                (cutoff,),
            )
        else:
            db.conn.execute(
                f"DELETE FROM {table} WHERE {begin} IS NULL OR {begin} >= ?",  # noqa: S608
                (cutoff,),
            )
    for table, row_id, grown in outcome.grown:
        key = "segment_id" if table == "segment" else "charge_id"
        db.conn.execute(
            f"UPDATE {table} SET evidence = ? WHERE {key} = ?",  # noqa: S608
            (_canonical(grown), row_id),
        )
    # Run IDs keep rising although rows are replaced (eval_published_run).
    run_id = current.published_run + 1
    db.conn.execute(
        "INSERT INTO eval_run (run_id, kind, generation, upper_seq, upper_import,"
        " config_hash, scope_from, as_of, started_at, published_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            kind,
            state.generation,
            state.upper_seq,
            state.upper_import or None,
            chash,
            cutoff,
            outcome.as_of,
            started_at,
            now_us(),
        ),
    )
    db.conn.executemany(
        "INSERT INTO segment (run_id, vehicle_id, class, state, source, unit, chain,"
        " odo_start, odo_end, start_lo, start_hi, start_basis, end_lo, end_hi,"
        " end_basis, soc_start, soc_end, soc_after, flags, evidence,"
        " first_increase_at, last_increase_at, departure_at, raw_bounds)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
        " ?)",
        [
            (
                run_id, s.vehicle_id, s.cls, revised.segment(s), s.source, s.unit,
                s.chain, s.odo_start, s.odo_end, s.start_lo, s.start_hi,
                s.start_basis, s.end_lo, s.end_hi, s.end_basis, soc["soc_start"],
                soc["soc_end"], soc["soc_after"], s.flags, _canonical(s.evidence),
                s.first_increase_at, s.last_increase_at, s.departure_at,
                _raw(outcome.raw_bounds.get(validation.segment_key(s))),
            )
            for s, soc in outcome.segments
        ],
    )  # fmt: skip
    segment_ids = {
        (vid, unit, chain, odo): sid
        for sid, vid, unit, chain, odo in db.conn.execute(
            "SELECT segment_id, vehicle_id, unit, chain, odo_start FROM segment"
            " WHERE run_id = ?",
            (run_id,),
        )
    }
    db.conn.executemany(
        "INSERT INTO segment_link (segment_id, trip_id, overlap_km) VALUES (?, ?, ?)",
        [
            (segment_ids[link.segment_key], link.trip_id, link.overlap_km)
            for link in outcome.links
            if link.segment_key in segment_ids
        ],
    )
    session_ids = {}
    for w in outcome.sessions:
        session_ids[w.evidence_key] = db.conn.execute(
            "INSERT INTO wallbox_session (run_id, evidence_key, state,"
            " mapping_version, connected_at, disconnected_at, start_lo, start_hi,"
            " end_lo, end_hi, link, flags, evidence)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, w.evidence_key, revised.session(w), w.mapping_version,
                w.connected_at,
                w.disconnected_at, w.start_lo, w.start_hi, w.end_lo, w.end_hi,
                w.link, w.flags, _canonical(w.evidence),
            ),
        ).lastrowid  # fmt: skip
    db.conn.executemany(
        "INSERT INTO charging_segment (run_id, vehicle_id, evidence_key, kind,"
        " state, mapping_version, charge_type, site, session_id, start_lo,"
        " start_hi, start_basis, end_lo, end_hi, end_basis, soc_start, soc_end,"
        " soc_gain, stop_count, peak_power_kw, flags, evidence)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                run_id, c.vehicle_id, c.evidence_key, c.kind, revised.charge(c),
                c.mapping_version, c.charge_type, c.site,
                session_ids.get(c.session_key or ""), c.start_lo, c.start_hi,
                c.start_basis, c.end_lo, c.end_hi, c.end_basis, c.soc_start,
                c.soc_end, c.soc_gain, c.stop_count, c.peak_power_kw, int(c.flags),
                _canonical(c.evidence),
            )
            for c in outcome.charges
        ],
    )  # fmt: skip
    db.conn.executemany(
        "INSERT INTO finding (run_id, vehicle_id, kind, state, at_lo, at_hi,"
        " evidence) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(run_id, *f[:5], _canonical(f[5])) for f in outcome.findings],
    )
    db.conn.execute(
        "DELETE FROM eval_run WHERE run_id != :r AND run_id NOT IN"
        " (SELECT run_id FROM segment UNION SELECT run_id FROM charging_segment"
        " UNION SELECT run_id FROM wallbox_session UNION SELECT run_id FROM finding)",
        {"r": run_id},
    )
    db.conn.execute(
        "UPDATE eval_run SET counts = ? WHERE run_id = ?",
        (_canonical(_counts(db) | outcome.counts), run_id),
    )
    db.conn.executemany(
        "UPDATE meta SET value = ? WHERE key = ?",
        [(str(run_id), "eval_published_run"), ("", "eval_invalid_from")],
    )
    return run_id


def _raw(bounds: list | None) -> str | None:
    return None if bounds is None else _canonical(bounds)


class _Revisions:
    """ANA-01: a consolidated row whose content changes becomes `revised`.

    Rows are matched by their D-38 keys; a revised row stays revised.
    """

    _SETTLED = ("consolidated", "revised")

    def __init__(self, db: Database, cutoff: int | None) -> None:
        c = -(2**62) if cutoff is None else cutoff
        self._segments = {
            row[:4]: row[4:]
            for row in db.conn.execute(
                "SELECT vehicle_id, unit, chain, odo_start, state, class, odo_end,"
                " start_lo, start_hi, end_lo, end_hi, flags FROM segment"
                f" WHERE {_SEGMENT_BEGIN} >= ?",
                (c,),
            )
        }
        self._charges = {
            row[:2]: row[2:]
            for row in db.conn.execute(
                "SELECT vehicle_id, evidence_key, state, kind, start_lo, start_hi,"
                " end_lo, end_hi, soc_gain FROM charging_segment"
                f" WHERE {_CHARGE_BEGIN} IS NULL OR {_CHARGE_BEGIN} >= ?",
                (c,),
            )
        }
        self._sessions = {
            row[0]: row[1:]
            for row in db.conn.execute(
                "SELECT evidence_key, state, start_lo, start_hi, end_lo, end_hi,"
                f" link FROM wallbox_session WHERE {_SESSION_BEGIN} >= ?",
                (c,),
            )
        }

    def _state(self, old: tuple | None, state: str, content: tuple) -> str:
        if old is None or old[0] not in self._SETTLED:
            return state
        return "revised" if old[0] == "revised" or old[1:] != content else state

    def segment(self, s: segments.Segment) -> str:
        """State of a segment row."""
        content = (
            s.cls, s.odo_end, s.start_lo, s.start_hi, s.end_lo, s.end_hi,
            s.flags & ~SOC_PROVISIONAL,
        )  # fmt: skip
        old = self._segments.get(validation.segment_key(s))
        if old is not None:
            old = (*old[:-1], old[-1] & ~SOC_PROVISIONAL)
        return self._state(old, s.state, content)

    def charge(self, c: charging.ChargingSegment) -> str:
        """State of a charging segment row."""
        content = (c.kind, c.start_lo, c.start_hi, c.end_lo, c.end_hi, c.soc_gain)
        old = self._charges.get((c.vehicle_id, c.evidence_key))
        return self._state(old, c.state, content)

    def session(self, w: charging.WallboxSession) -> str:
        """State of a wallbox session row."""
        content = (w.start_lo, w.start_hi, w.end_lo, w.end_hi, w.link)
        return self._state(self._sessions.get(w.evidence_key), w.state, content)


def invalidate(db: Database, raise_generation: bool = False) -> None:
    """Mark everything invalid (ANA-05); with a rebuild request also D-35."""
    _mark_invalid(db, None)
    db.conn.execute(
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
        " WHERE key = 'eval_invalid_count'"
        + (" OR key = 'generation'" if raise_generation else "")
    )


def invalidate_imports(db: Database) -> None:
    """ANA-05: an import marks invalid from its earliest imported time.

    The imported rows not yet included in the published run (import runs
    above its `upper_import`) decide; with none, nothing becomes invalid,
    but a run that read the old state is still discarded.
    """
    (upper,) = db.conn.execute(
        "SELECT coalesce(max(upper_import), 0) FROM eval_run WHERE run_id ="
        " (SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'eval_published_run')"
    ).fetchone()
    earliest = [
        v
        for sql in (
            "SELECT min(at) FROM imported_state WHERE run_id > ?",
            "SELECT min(start_at) FROM imported_trip WHERE run_id > ?",
        )
        for (v,) in db.conn.execute(sql, (upper,)).fetchall()
        if v is not None
    ]
    if earliest:
        _mark_invalid(db, min(earliest))
    db.conn.execute(
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
        " WHERE key = 'eval_invalid_count'"
    )


def _mark_invalid(db: Database, at: int | None) -> None:
    (current,) = db.conn.execute(
        "SELECT value FROM meta WHERE key = 'eval_invalid_from'"
    ).fetchone()
    if at is None or current == "all":
        value = "all"
    else:
        value = str(at if current == "" else min(at, int(current)))
    db.conn.execute(
        "UPDATE meta SET value = ? WHERE key = 'eval_invalid_from'", (value,)
    )


def _where(err: BaseException) -> str:
    """Type and place of an error for the log, without its text (D-43)."""
    frames = traceback.extract_tb(err.__traceback__)
    place = f" ({Path(frames[-1].filename).name}:{frames[-1].lineno})" if frames else ""
    return type(err).__name__ + place


class Evaluator:
    """Schedules runs of one hub: at most one at a time (ANA-05)."""

    def __init__(self, hass: HomeAssistant, runtime: Runtime) -> None:
        self.hass = hass
        self.runtime = runtime
        self.view = OUTDATED
        self.published_run = 0
        self.listeners: list[Callable[[], None]] = []
        self._task: asyncio.Task | None = None
        self._again = False
        self._paused = 0
        self._unsub: list[CALLBACK_TYPE] = []
        self._state_unsub: CALLBACK_TYPE | None = None
        self._following: list[str] = []
        self._debounce: CALLBACK_TYPE | None = None
        self._retry: CALLBACK_TYPE | None = None
        self._pending_since: float | None = None  # first unpublished change
        self._failures = 0  # consecutive failed runs (F-30)
        self._energy_stale = False  # a capacity changed (ENE-31.3)

    @callback
    def async_start(self, entity_ids: Sequence[str]) -> None:
        """Triggers: start, changes of read roles, the periodic tick.

        The first run may read before the writer has stored the whole start
        snapshot; a second one after the debounce sees all of it.
        """
        params = self.runtime.params
        self._unsub.append(
            async_track_time_interval(
                self.hass,
                self._on_tick,
                timedelta(seconds=params.eval_interval),
            )
        )
        self._follow(entity_ids)
        self._on_change(None)
        self.async_schedule()

    @callback
    def async_bindings_changed(self, entity_ids: Sequence[str], changed: bool) -> None:
        """Follow the bound entities; a changed binding triggers a run (ANA-05).

        The configuration hash covers the bindings, so that run is a rebuild;
        the debounce lets the writer persist the binding change first.
        """
        self._follow(entity_ids)
        if changed:
            self._on_change(None)

    def _follow(self, entity_ids: Sequence[str]) -> None:
        if list(entity_ids) == self._following:
            return
        self._following = list(entity_ids)
        if self._state_unsub is not None:
            self._state_unsub()
            self._state_unsub = None
        if entity_ids:
            self._state_unsub = async_track_state_change_event(
                self.hass, list(entity_ids), self._on_change
            )

    @callback
    def async_stop(self) -> None:
        """Cancel timers and a running run (its result is discarded)."""
        for unsub in (*self._unsub, self._state_unsub, self._debounce, self._retry):
            if unsub is not None:
                unsub()
        self._unsub = []
        self._state_unsub = None
        self._following = []
        if self._task is not None:
            self._task.cancel()
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_FAILED)

    @callback
    def _on_tick(self, _now: Any) -> None:
        """ANA-05: `outdated` after two intervals with unpublished inputs."""
        pending = self._pending_since
        limit = 2 * self.runtime.params.eval_interval
        if (
            self.view == CURRENT
            and pending is not None
            and time.monotonic() - pending > limit
        ):
            self._set_view(OUTDATED)
        self.async_schedule()

    @callback
    def _on_change(self, _event: Event | None) -> None:
        if self._pending_since is None:
            self._pending_since = time.monotonic()
        if self._debounce is not None:
            self._debounce()
        self._debounce = async_call_later(
            self.hass, self.runtime.params.eval_debounce, self._fire
        )

    @callback
    def _fire(self, _now: Any) -> None:
        self._debounce = None
        self.async_schedule()

    @callback
    def _on_retry(self, _now: Any) -> None:
        self._retry = None
        self.async_schedule()

    @callback
    def async_pause(self) -> None:
        """No run starts while an import runs (ANA-05)."""
        self._paused += 1

    @callback
    def async_resume(self) -> None:
        """End of an import: schedule a run."""
        self._paused = max(self._paused - 1, 0)
        self.async_schedule()

    @callback
    def async_schedule(self) -> None:
        """Start a run, or run once more after the current one."""
        if self._paused or self.runtime.stopping or not self.runtime.activated:
            return
        if self._task is not None and not self._task.done():
            self._again = True
            return
        self._task = self.hass.async_create_background_task(
            self._async_run(), "skoda_analytics evaluation"
        )

    async def async_imported(self, import_task: Any) -> Any:
        """Run an import without evaluation runs, then invalidate (ANA-05)."""
        self.async_pause()
        try:
            return await import_task
        finally:
            try:
                await self.runtime.async_transaction(
                    lambda db, _session: invalidate_imports(db)
                )
            finally:
                self._set_view(OUTDATED)  # an invalid range is pending
                self.async_resume()

    @callback
    def async_capacity_changed(self) -> None:
        """ENE-31.3: compute the energy again, without an evaluation run.

        A task that is running does it before it ends.
        """
        self._energy_stale = True
        if self.runtime.stopping or (self._task is not None and not self._task.done()):
            return
        self._task = self.hass.async_create_background_task(
            self._async_recompute(), "skoda_analytics energy"
        )

    @callback
    def async_entries_changed(self, energy: bool) -> None:
        """A command was stored (LOG-28.2): announce it, with new energies if any.

        Without a change of an energy the listeners read again at once
        (ANA-11.4); otherwise they are told after the computation, too.
        """
        self._set_view(self.view)
        if energy:
            self.async_capacity_changed()

    async def _async_recompute(self) -> None:
        await self._async_energy(published=False)
        self._set_view(self.view)  # the notice; the view stays as it is
        self._run_again()

    async def _async_energy(self, published: bool = True) -> None:
        """Compute the energy of the published run (ANA-08.5 to 08.7, D-54).

        It never fails a run: a failure leaves a result with its reason code.
        Without a publication just now the rows can come from another algorithm
        version, without evidence for the energy: then the next one computes.
        """
        runtime = self.runtime
        self._energy_stale = False
        revision = 1 + (0 if runtime.energy is None else runtime.energy.revision)
        run_id = 0
        try:
            if not published and not await runtime.async_query(_rows_are_current):
                return
            rows = await balance.async_read_rows(runtime, ALGORITHM_VERSION)
            run_id = rows.run_id
            if run_id == 0:
                return  # nothing published yet
            ids = [s.data[CONF_VEHICLE_ID] for s in runtime.vehicle_subentries()]
            capacities = {v: c for v in ids if (c := runtime.capacity(v))}
            # A command stored from here on computes once more (LOG-28.2).
            entries = await runtime.async_query(
                lambda db: read_entries(db, runtime.logbooks, ids)
            )
            runtime.energy = await self.hass.async_add_executor_job(
                partial(
                    balance.compute,
                    rows,
                    capacities,
                    dt_util.get_default_time_zone(),
                    revision,
                    bool(runtime.entry.options.get(CONF_WALLBOX)),
                    entries=entries,
                )
            )
        except Exception as err:  # noqa: BLE001 - reason code only (D-43)
            reason = type(err).__name__
            _LOGGER.warning("Energy computation failed: %s", _where(err))
            _LOGGER.debug("Energy computation failure", exc_info=True)
            runtime.energy = EnergyResult(run_id, revision, error=reason)

    def _run_again(self) -> None:
        if self._again or self._energy_stale:
            recompute = not self._again
            self._again = False
            self.hass.loop.call_soon(
                self.async_capacity_changed if recompute else self.async_schedule
            )

    async def async_rebuild(self) -> None:
        """Hub option "Rebuild evaluation": raise the generation (D-35)."""
        await self.runtime.async_transaction(
            lambda db, _session: invalidate(db, raise_generation=True)
        )
        self.async_schedule()

    async def _async_run(self) -> None:
        params = self.runtime.params
        started = now_us()
        pending, self._pending_since = self._pending_since, None
        try:
            state = await self.runtime.async_query(read_input_state)
            if state is None:
                return
            bindings = await self.runtime.async_query(read_bindings)
            chash = config_hash(bindings)
            consolidate = segments.Params().consolidate_after
            scope = await self.runtime.async_query(
                lambda db: read_scope(db, state, chash, consolidate)
            )
            kind = "rebuild" if scope is None else "incremental"
            self._set_view(REBUILDING if kind == "rebuild" else self.view)
            evidence = await self._async_read(state, bindings, scope)
            trips = await async_read_trips(self.runtime, state, params.eval_page_rows)
            outcome = await self.hass.async_add_executor_job(
                compute, bindings, evidence, trips, scope, state.clock
            )
            run_id = await self.runtime.async_transaction(
                lambda db, _session: publish(db, state, kind, chash, started, outcome)
            )
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - reason code only (D-43)
            reason = type(err).__name__
            _LOGGER.warning("Evaluation failed: %s", _where(err))
            _LOGGER.debug("Evaluation failure", exc_info=True)
            self._failures += 1
            if self._failures >= FAILURES_FOR_ISSUE:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    ISSUE_FAILED,
                    config_entry_id=self.runtime.entry.entry_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_FAILED,
                    translation_placeholders={"reason": reason},
                )
            self._set_view(FAILED)
            self._restore_pending(pending)
            if self._retry is not None:
                self._retry()
            self._retry = async_call_later(
                self.hass, self.runtime.params.retry_backoff_max, self._on_retry
            )
            if self._energy_stale or self.runtime.energy is None:  # D-54
                self.hass.loop.call_soon(self.async_capacity_changed)
            return
        if run_id is None:
            self._again = True  # inputs changed meanwhile: discard, run again
            self._restore_pending(pending)
        else:
            await self._async_energy()  # before the notice (ANA-08.6)
            self.published_run = run_id
            if self._retry is not None:  # a retry of an earlier failure
                self._retry()
                self._retry = None
            if self._failures:
                self._failures = 0
                ir.async_delete_issue(self.hass, DOMAIN, ISSUE_FAILED)
            self._set_view(CURRENT)
        self._run_again()

    async def _async_read(
        self,
        state: InputState,
        bindings: Sequence[RoleBinding],
        scope: Scope | None,
    ) -> dict[int, list[Evidence]]:
        """All evidence, or the window of a bounded run (D-39)."""
        rows = self.runtime.params.eval_page_rows
        if scope is None:
            return {
                b.binding_id: await async_read_binding(
                    self.runtime, b.binding_id, state, rows
                )
                for b in bindings
            }
        since = scope.since
        first_seq = await self.runtime.async_query(lambda db: window_start(db, since))
        evidence = {}
        for b in bindings:
            ended = b.valid_to is not None and b.valid_to < since
            if ended and b.role == "sensor.mileage":
                continue  # ended before the window: nothing to continue
            evidence[b.binding_id] = await async_read_binding(
                self.runtime, b.binding_id, state, rows, (since, first_seq)
            )
            if b.role == "sensor.mileage" and b.vehicle_id:
                first = await self.runtime.async_query(
                    lambda db, bid=b.binding_id: read_first_valued(db, bid)
                )
                known = scope.first.get(b.vehicle_id)
                if first is not None and (
                    known is None or (first.at, first.key) < (known.at, known.key)
                ):
                    scope.first[b.vehicle_id] = first
        return evidence

    def _restore_pending(self, pending: float | None) -> None:
        if pending is not None and (
            self._pending_since is None or pending < self._pending_since
        ):
            self._pending_since = pending

    def _set_view(self, view: str) -> None:
        self.view = view
        for listener in self.listeners:
            listener()
