"""Evaluation runs and publication (ANA-05, D-33 to D-39; step 6 of spec 0.2).

A run reads its input state and all evidence of the read roles through the
writer in pages (`evidence.py`), computes in an executor job with the pure
modules `segments.py` and `charging.py`, and publishes in one writer
transaction that checks the meta keys it read. A mismatch discards the
result and schedules the run again; an old generation is never published.

Interpretations and limits of this first version, each with its reason:

* Every run reads all evidence and replaces all evaluation rows (scope
  `all`). The segment keys of D-38 keep rows stable across runs, so the
  result equals an incremental run with an unchanged input state; bounded
  incremental reads (D-39) follow once T-TRP-08 measures a need.
* `as_of` (the horizon for `open`, `provisional` and `consolidated`) is the
  newest evidence time of the input state, never the wall clock (ANA-05:
  the same input state gives identical rows). Heartbeat reports advance it.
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
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)

from . import charging, segments, validation
from .db import now_us
from .evidence import (
    Evidence,
    InputState,
    RoleBinding,
    async_read_binding,
    async_read_trips,
    read_bindings,
    read_input_state,
)

if TYPE_CHECKING:
    from .db import Database
    from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)

ALGORITHM_VERSION: Final = 1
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
    mileage_times: dict[str, list[int]] = field(default_factory=dict)
    links: list[validation.Link] = field(default_factory=list)


def config_hash(bindings: Sequence[RoleBinding]) -> str:
    """ANA-05: algorithm, parameters, mapping versions and bindings read."""
    payload = {
        "algorithm": ALGORITHM_VERSION,
        "segments": dataclasses.asdict(segments.Params()),
        "charging": dataclasses.asdict(charging.ChargingParams()),
        "link": dataclasses.asdict(validation.LinkParams()),
        "mappings": [
            charging.CHARGING_STATE_MAPPING_VERSION,
            charging.WALLBOX_STATUS_MAPPING_VERSION,
        ],
        "bindings": sorted(b.binding_id for b in bindings),
    }
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()[:16]


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _sample(e: Evidence) -> charging.Sample:
    return charging.Sample(
        t=e.at,
        seq=int(e.key[2:]),
        session=e.session_no or 0,
        num=e.value,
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


def compute(
    bindings: Sequence[RoleBinding],
    evidence: dict[int, list[Evidence]],
    trips: dict[str, list[validation.Trip]] | None = None,
) -> Outcome:
    """The whole evaluation of one input state, deterministic (ANA-05)."""
    by_role: dict[tuple[str | None, str], list[Evidence]] = defaultdict(list)
    units: dict[int, str] = {}
    for b in bindings:
        by_role[(b.vehicle_id, b.role)] += evidence.get(b.binding_id, [])
        units[b.binding_id] = b.unit or "km"
    for series in by_role.values():
        series.sort(key=lambda e: (e.at, e.key))
    every = [e.at for series in by_role.values() for e in series]
    as_of = max(every, default=0)
    vehicles = sorted({b.vehicle_id for b in bindings if b.vehicle_id})

    def role(vehicle_id: str | None, name: str) -> list[Evidence]:
        return by_role.get((vehicle_id, name), [])

    outcome = Outcome()
    results: dict[str, segments.Result] = {}
    linked: dict[str, validation.Linked] = {}
    for vid in vehicles:
        readings = [
            segments.Reading(
                e.at, e.value, units[e.binding_id], e.key, e.source, e.session_no
            )
            for e in role(vid, "sensor.mileage")
        ]
        departures = _changes(role(vid, "sensor.battery_percentage")) + _changes(
            role(vid, "sensor.remaining_electric_range")
        )
        parking = _parking(
            role(vid, "binary_sensor.charging_cable"),
            role(vid, "sensor.charging_state"),
        )
        results[vid] = segments.evaluate(vid, readings, departures, parking, now=as_of)
        linked[vid] = validation.link(
            vid, results[vid].segments, (trips or {}).get(vid, ()), now=as_of
        )
        outcome.mileage_times[vid] = [r.at for r in readings if r.value is not None]

    def samples(vid: str | None, name: str) -> tuple[charging.Sample, ...]:
        return tuple(_sample(e) for e in role(vid, name))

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
        for seg in linked[vid].segments:
            flags = seg.flags
            if any(_overlap(seg, lo, hi) for lo, hi in conflicts[vid]):
                flags |= segments.CHARGING_CONFLICT
            anchor = seg.departure_at or seg.first_increase_at - 1
            after, provisional = charging.soc_after(valid, seg.end_hi, cparams)
            if provisional:
                flags |= SOC_PROVISIONAL
            soc = {
                "soc_start": charging.soc_at(valid, anchor),
                "soc_end": charging.soc_at(valid, seg.last_increase_at),
                "soc_after": after,
            }
            outcome.segments.append((dataclasses.replace(seg, flags=flags), soc))
        outcome.segments += linked[vid].imported
        outcome.links += linked[vid].links
        outcome.findings += [
            (f.vehicle_id, f.kind, f.state, f.at_lo, f.at_hi, {"keys": list(f.keys)})
            for f in (*results[vid].findings, *linked[vid].findings)
        ]
    outcome.charges = list(charged.segments)
    outcome.sessions = list(charged.sessions)
    outcome.findings += [
        (f.vehicle_id, f.kind, f.state, f.at_lo, f.at_hi, f.evidence)
        for f in charged.findings
    ]
    outcome.counts = _counts(outcome)
    for number, vid in enumerate(vehicles, 1):  # no vehicle IDs (D-43)
        outcome.counts |= {
            f"vehicle_{number}.{k}": v for k, v in sorted(linked[vid].rates.items())
        }
    return outcome


def _overlap(seg: segments.Segment, lo: int | None, hi: int | None) -> bool:
    """A conflict of TRP-11 inside the section's boundaries."""
    return lo is not None and hi is not None and lo < seg.end_hi and seg.start_hi < hi


def _counts(outcome: Outcome) -> dict[str, Any]:
    """Counts and states only (D-43)."""
    counts: dict[str, Any] = defaultdict(int)
    for seg, _ in outcome.segments:
        counts[f"segment.{seg.cls}.{seg.state}"] += 1
    for charge in outcome.charges:
        counts[f"charging.{charge.kind}.{charge.state}"] += 1
    for session in outcome.sessions:
        counts[f"wallbox_session.{session.link}"] += 1
    for finding in outcome.findings:
        counts[f"finding.{finding[1]}.{finding[2]}"] += 1
    return dict(sorted(counts.items()))


def publish(
    db: Database,
    state: InputState,
    kind: str,
    chash: str,
    started_at: int,
    outcome: Outcome,
) -> int | None:
    """One transaction: check the meta keys, replace all rows (ANA-05)."""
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
    revised = _Revisions(db)
    for table in TABLES:
        db.conn.execute(f"DELETE FROM {table}")  # noqa: S608 - constant names
    # Run IDs keep rising although the rows are replaced (eval_published_run).
    run_id = current.published_run + 1
    db.conn.execute(
        "INSERT INTO eval_run (run_id, kind, generation, upper_seq, upper_import,"
        " config_hash, scope_from, started_at, published_at, counts)"
        " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
        (
            run_id,
            kind,
            state.generation,
            state.upper_seq,
            state.upper_import or None,
            chash,
            started_at,
            now_us(),
            _canonical(outcome.counts),
        ),
    )
    db.conn.executemany(
        "INSERT INTO segment (run_id, vehicle_id, class, state, source, unit,"
        " odo_start, odo_end, start_lo, start_hi, start_basis, end_lo, end_hi,"
        " end_basis, soc_start, soc_end, soc_after, flags, evidence)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                run_id, s.vehicle_id, s.cls, revised.segment(s), s.source, s.unit,
                s.odo_start, s.odo_end, s.start_lo, s.start_hi, s.start_basis,
                s.end_lo, s.end_hi, s.end_basis, soc["soc_start"], soc["soc_end"],
                soc["soc_after"], s.flags, _canonical(s.evidence),
            )
            for s, soc in outcome.segments
        ],
    )  # fmt: skip
    segment_ids = {
        (vid, unit, odo): sid
        for sid, vid, unit, odo in db.conn.execute(
            "SELECT segment_id, vehicle_id, unit, odo_start FROM segment"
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
    db.conn.executemany(
        "UPDATE meta SET value = ? WHERE key = ?",
        [(str(run_id), "eval_published_run"), ("", "eval_invalid_from")],
    )
    return run_id


class _Revisions:
    """ANA-01: a consolidated row whose content changes becomes `revised`.

    Rows are matched by their D-38 keys; a revised row stays revised.
    """

    _SETTLED = ("consolidated", "revised")

    def __init__(self, db: Database) -> None:
        self._segments = {
            row[:3]: row[3:]
            for row in db.conn.execute(
                "SELECT vehicle_id, unit, odo_start, state, class, odo_end,"
                " start_lo, start_hi, end_lo, end_hi FROM segment"
            )
        }
        self._charges = {
            row[:2]: row[2:]
            for row in db.conn.execute(
                "SELECT vehicle_id, evidence_key, state, kind, start_lo, start_hi,"
                " end_lo, end_hi, soc_gain FROM charging_segment"
            )
        }
        self._sessions = {
            row[0]: row[1:]
            for row in db.conn.execute(
                "SELECT evidence_key, state, start_lo, start_hi, end_lo, end_hi,"
                " link FROM wallbox_session"
            )
        }

    def _state(self, old: tuple | None, state: str, content: tuple) -> str:
        if old is None or old[0] not in self._SETTLED:
            return state
        return "revised" if old[0] == "revised" or old[1:] != content else state

    def segment(self, s: segments.Segment) -> str:
        """State of a segment row."""
        content = (s.cls, s.odo_end, s.start_lo, s.start_hi, s.end_lo, s.end_hi)
        old = self._segments.get((s.vehicle_id, s.unit, s.odo_start))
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
    db.conn.execute("UPDATE meta SET value = 'all' WHERE key = 'eval_invalid_from'")
    db.conn.execute(
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
        " WHERE key = 'eval_invalid_count'"
        + (" OR key = 'generation'" if raise_generation else "")
    )


class Evaluator:
    """Schedules runs of one hub: at most one at a time (ANA-05)."""

    def __init__(self, hass: HomeAssistant, runtime: Runtime) -> None:
        self.hass = hass
        self.runtime = runtime
        self.view = OUTDATED
        self.published_run = 0
        self.outcome: Outcome | None = None
        self.listeners: list[Callable[[], None]] = []
        self._task: asyncio.Task | None = None
        self._again = False
        self._paused = 0
        self._unsub: list[CALLBACK_TYPE] = []
        self._debounce: CALLBACK_TYPE | None = None
        self._retry: CALLBACK_TYPE | None = None
        self._pending_since: float | None = None  # first unpublished change

    @callback
    def async_start(self, entity_ids: Sequence[str]) -> None:
        """Triggers: start, changes of read roles, the periodic tick."""
        params = self.runtime.params
        self._unsub.append(
            async_track_time_interval(
                self.hass,
                self._on_tick,
                timedelta(seconds=params.eval_interval),
            )
        )
        if entity_ids:
            self._unsub.append(
                async_track_state_change_event(
                    self.hass, list(entity_ids), self._on_change
                )
            )
        self.async_schedule()

    @callback
    def async_stop(self) -> None:
        """Cancel timers and a running run (its result is discarded)."""
        for unsub in (*self._unsub, self._debounce, self._retry):
            if unsub is not None:
                unsub()
        self._unsub = []
        if self._task is not None:
            self._task.cancel()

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
    def _on_change(self, _event: Event) -> None:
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
                    lambda db, _session: invalidate(db)
                )
            finally:
                self._set_view(OUTDATED)  # an invalid range is pending
                self.async_resume()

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
            kind = "rebuild" if state.invalid_from == "all" else "incremental"
            self._set_view(REBUILDING if kind == "rebuild" else self.view)
            bindings = await self.runtime.async_query(read_bindings)
            evidence = {
                b.binding_id: await async_read_binding(
                    self.runtime, b.binding_id, state, params.eval_page_rows
                )
                for b in bindings
            }
            trips = await async_read_trips(self.runtime, state, params.eval_page_rows)
            outcome = await self.hass.async_add_executor_job(
                compute, bindings, evidence, trips
            )
            chash = config_hash(bindings)
            run_id = await self.runtime.async_transaction(
                lambda db, _session: publish(db, state, kind, chash, started, outcome)
            )
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - reason code only (D-43)
            _LOGGER.warning("Evaluation failed: %s", type(err).__name__)
            _LOGGER.debug("Evaluation failure", exc_info=True)
            self._set_view(FAILED)
            self._restore_pending(pending)
            self._retry = async_call_later(
                self.hass, self.runtime.params.retry_backoff_max, self._fire
            )
            return
        if run_id is None:
            self._again = True  # inputs changed meanwhile: discard, run again
            self._restore_pending(pending)
        else:
            self.published_run = run_id
            self.outcome = outcome
            self._set_view(CURRENT)
        if self._again:
            self._again = False
            self.hass.loop.call_soon(self.async_schedule)

    def _restore_pending(self, pending: float | None) -> None:
        if pending is not None and (
            self._pending_since is None or pending < self._pending_since
        ):
            self._pending_since = pending

    def _set_view(self, view: str) -> None:
        self.view = view
        for listener in self.listeners:
            listener()
