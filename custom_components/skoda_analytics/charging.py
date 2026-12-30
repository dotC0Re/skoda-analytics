"""Charging evaluation: SoC preparation, vehicle charging segments, wallbox
sessions and their link (TRP-10 to TRP-12, D-40 to D-42; implementation step 4
of `docs/spec-0.2.md`).

The module is pure: no Home Assistant, no SQLite, no I/O. The evidence reader
produces the inputs (`Sample` series per role, grouped in `VehicleInput` and
`WallboxInput`), the evaluation stores the outputs. The output dataclasses
mirror the tables `charging_segment`, `wallbox_session` and `finding` of
section 5 without the ids assigned on publication (`run_id`, `charge_id`,
`session_id`): a segment names its wallbox session by `session_key` (the
session's `evidence_key`). The table `segment_link` (odometer segment to
MyŠkoda trip) belongs to TRP-13; the link of this module is `link` of the
session plus `session_key` of the charging segment.

Times are µs UTC. The evidence for the energy balance (0.3) is added by
`energy_evidence.py`.
Parameter defaults are the initial values of section 6.

Observations of one role that arrive within `POLL_CLUSTER_US` of each other
form one poll (all entities of a poll arrive within about 50 ms, PAR-44). Each
poll gets one `Activity`; unknown values give `Activity.UNKNOWN`, never start
or end anything and break the continuous observation (TRP-07).

Flag bits (`ChargeFlag`) are defined once here. Interpretations of an
ambiguous spec are marked with the requirement ID in comments.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import IntEnum, IntFlag
from itertools import pairwise
from typing import Any, Final

from .units import HOUR as HOUR_US
from .units import MINUTE as MINUTE_US

POLL_CLUSTER_US: Final = 1_000_000
_FAR_FUTURE: Final = 2**62

CHARGING_STATE_MAPPING_VERSION: Final = 1
WALLBOX_STATUS_MAPPING_VERSION: Final = 1


class Activity(IntEnum):
    """Interpretation of one poll; the value is the precedence inside a poll.

    `IDLE` is internal: a value that says "not charging" (power 0) without
    saying anything about the cable.
    """

    UNKNOWN = 0
    IDLE = 1
    DISCONNECTED = 2
    CONNECTED = 3
    CHARGING = 4


# Vehicle `sensor.charging_state`, mapping version 1 (D-40, TRP-11).
CHARGING_STATE_MAPPING: Final = {
    "charging": Activity.CHARGING,
    "charging_interrupted": Activity.CONNECTED,
    "ready_for_charging": Activity.CONNECTED,
    "conserving": Activity.CONNECTED,
    "connect_cable": Activity.DISCONNECTED,
    "discharging": Activity.UNKNOWN,
}
# Never observed on R yet (owner decision F-24); the others were confirmed by
# T-TRP-09.
UNVERIFIED_CHARGING_STATES: Final = frozenset({"discharging"})

# Wallbox `wallbox_status`, mapping version 1, Easee 2026.11.0 (D-23, TRP-12).
# Everything not listed (`offline`, `error*`, `unknown`, `unknown 0`,
# `unavailable`, new values) is unknown.
WALLBOX_STATUS_MAPPING: Final = {
    "disconnected": Activity.DISCONNECTED,
    "charging": Activity.CHARGING,
    "ready_to_charge": Activity.CONNECTED,
    "completed": Activity.CONNECTED,
}
WALLBOX_AWAITING_PREFIX: Final = "awaiting_"


def map_charging_state(text: str | None) -> Activity:
    """Map a raw vehicle charging state (D-40)."""
    return CHARGING_STATE_MAPPING.get(text or "", Activity.UNKNOWN)


def map_wallbox_status(text: str | None) -> Activity:
    """Map a raw wallbox status (D-23)."""
    if text and text.startswith(WALLBOX_AWAITING_PREFIX):
        return Activity.CONNECTED
    return WALLBOX_STATUS_MAPPING.get(text or "", Activity.UNKNOWN)


class ChargeFlag(IntFlag):
    """Flag bits of charging segments and wallbox sessions."""

    INTERRUPTED = 1  # runs merged across connected observations (TRP-11)
    MIXED_TYPE = 2  # both `ac` and `dc` reported; `charge_type` stays NULL
    RECONSTRUCTED = 4  # built (partly) from imported history (TRP-13)
    CHARGING_CONFLICT = 8  # odometer increase inside the segment (TRP-11)
    COVERAGE_GAP = 16  # observation gap between merged runs
    UNBOUNDED_START = 32  # session without any earlier wallbox observation


@dataclass(frozen=True, slots=True)
class ChargingParams:
    """Parameters of section 6 used here, in µs and whole SoC points."""

    obs_max_interval: int = 20 * MINUTE_US  # PAR-30
    consolidate_after: int = 24 * HOUR_US  # PAR-37
    soc_spike_jump: int = 10  # PAR-38
    soc_spike_max: int = 30 * MINUTE_US  # PAR-39
    soc_lag: int = 10 * MINUTE_US  # PAR-40
    hidden_charge_min_rise: int = 2  # PAR-41
    charge_merge_gap: int = 30 * MINUTE_US  # PAR-42
    idle_power_max: float = 1.0  # PAR-114, kW: less than any car can charge with
    link_tolerance: int = 10 * MINUTE_US  # PAR-43
    boundary_lag: int = 10 * MINUTE_US  # PAR-36: mileage reported after parking
    outage_lag: int = 20 * MINUTE_US  # PAR-49: a wallbox outage is reported late


# ----------------------------------------------------------------- input


@dataclass(frozen=True, slots=True)
class Sample:
    """One observation of a role with an evidence time (TRP-07).

    `t`: evidence time, µs UTC. `seq`: observation sequence (own) or import
    ID (`imported`). `session`: recording session; imported samples never form
    a continuous observation. `num` is `value_num` (None for `unavailable`,
    `unknown` and non-numeric states), `text` the raw state.
    """

    t: int
    seq: int
    session: int = 0
    num: float | None = None
    text: str | None = None
    imported: bool = False


@dataclass(frozen=True, slots=True)
class PublicStop:
    """Public charging stops of one MyŠkoda trip (D-42): count and summed gain."""

    trip_id: int
    start: int
    end: int
    stop_count: int
    soc_gain: int | None = None


@dataclass(frozen=True, slots=True)
class VehicleInput:
    """Evidence of one vehicle, every series sorted by (t, seq).

    `soc` is `sensor.battery_percentage` in whole percent,
    `charging_power` is in kW, `charging_cable` has the states `on`/`off`.
    `odometer_increases` are the evidence times of the accepted odometer
    increases (from `segments.py`; quarantined values are not included).
    """

    vehicle_id: str
    charging_state: tuple[Sample, ...] = ()
    charging_power: tuple[Sample, ...] = ()
    charging_cable: tuple[Sample, ...] = ()
    charge_type: tuple[Sample, ...] = ()
    soc: tuple[Sample, ...] = ()
    odometer_increases: tuple[int, ...] = ()
    public_stops: tuple[PublicStop, ...] = ()


@dataclass(frozen=True, slots=True)
class WallboxInput:
    """Evidence of the wallbox (hub roles); `status` holds raw text.

    `online` has the states `on`/`off`: the source may keep the last values
    during an outage, so only `on` proves an observed wallbox (TRP-07).
    """

    status: tuple[Sample, ...] = ()
    power: tuple[Sample, ...] = ()
    session_energy: tuple[Sample, ...] = ()
    online: tuple[Sample, ...] = ()


# ---------------------------------------------------------------- output


@dataclass(frozen=True, slots=True)
class Finding:
    """Row of `finding`; `vehicle_id` None for the installation (wallbox).

    `evidence` holds sequence numbers and ids only, no values (D-43).
    """

    kind: str  # 'soc_spike', 'charging_during_movement', 'ambiguous_link'
    vehicle_id: str | None
    state: str  # 'quarantined', 'conflict'
    at_lo: int | None
    at_hi: int | None
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChargingSegment:
    """Row of `charging_segment` (section 5).

    `kind`: reported, hidden, imported_public. `state`: open, provisional,
    consolidated (`revised` is set by the publication). `site`: wallbox,
    elsewhere, unknown. `start_basis`/`end_basis`: poll, wallbox, open.
    `soc_*` are whole percent, `peak_power_kw` as reported.
    """

    vehicle_id: str
    evidence_key: str
    kind: str
    state: str
    mapping_version: int
    start_basis: str
    charge_type: str | None = None
    site: str = "unknown"
    session_key: str | None = None
    start_lo: int | None = None
    start_hi: int | None = None
    end_lo: int | None = None
    end_hi: int | None = None
    end_basis: str | None = None
    soc_start: int | None = None
    soc_end: int | None = None
    soc_gain: int | None = None
    stop_count: int | None = None
    peak_power_kw: float | None = None
    # start and end [lo, hi] as the vehicle reported them, before the link
    vehicle_bounds: tuple[int | None, ...] | None = None
    flags: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class WallboxSession:
    """Row of `wallbox_session` (section 5); `link`: linked, ambiguous, none."""

    evidence_key: str
    state: str
    mapping_version: int
    start_lo: int
    start_hi: int
    end_lo: int | None
    end_hi: int | None
    link: str = "none"
    connected_at: int | None = None
    disconnected_at: int | None = None
    flags: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChargingResult:
    """Everything one evaluation produces, in deterministic order.

    `soc` is the prepared (spike-free) SoC series per vehicle for
    `soc_at` / `soc_after` (movement sections, TRP-10). `observed` are the
    intervals in which the wallbox was provably observed (ENE-28.4).
    """

    segments: tuple[ChargingSegment, ...]
    sessions: tuple[WallboxSession, ...]
    findings: tuple[Finding, ...]
    soc: dict[str, tuple[Sample, ...]]
    observed: tuple[tuple[int, int], ...] = ()


# ------------------------------------------------------------------ polls


@dataclass(frozen=True, slots=True)
class _Poll:
    t: int
    t_end: int
    act: Activity
    seq: int
    session: int
    imported: bool
    changes: bool = False  # from roles reported on change only (wallbox)


def _polls(
    *roles: Iterable[tuple[Sample, Activity]], changes: bool = False
) -> list[_Poll]:
    """Cluster the classified samples of the roles into polls.

    Within a poll the last known value of a role replaces its earlier ones. Seen
    on R: at the end of a charge the wallbox repeats `charging` a few
    milliseconds before it reports `completed` (TRP-12).
    """
    ordered = sorted(
        ((s, a, role) for role, items in enumerate(roles) for s, a in items),
        key=lambda x: (x[0].t, x[0].seq),
    )
    clusters: list[list[tuple[Sample, Activity, int]]] = []
    for item in ordered:
        if clusters and item[0].t - clusters[-1][-1][0].t <= POLL_CLUSTER_US:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    polls = []
    for cluster in clusters:
        last = {role: a for _, a, role in cluster if a != Activity.UNKNOWN}
        act = max(last.values(), default=Activity.UNKNOWN)
        first = next(s for s, a, role in cluster if a == act == last.get(role, a))
        polls.append(
            _Poll(
                cluster[0][0].t,
                cluster[-1][0].t,
                act,
                first.seq,
                cluster[0][0].session,
                any(s.imported for s, _, _ in cluster),
                changes,
            )
        )
    return polls


def continuous(a: _Poll, b: _Poll, p: ChargingParams) -> bool:
    """Continuous observation of two adjacent polls (TRP-07).

    Roles reported on change only (`changes_heartbeat`, the wallbox) are
    silent while nothing changes: within one recording session silence is
    an unchanged state, not a gap (review N2). A failed source reports
    `unavailable` (unknown) and a restart starts a new session; both end
    continuous observation.
    """
    return (
        Activity.UNKNOWN not in (a.act, b.act)
        and not (a.imported or b.imported)
        and a.session == b.session
        and (b.t - a.t <= p.obs_max_interval or (a.changes and b.changes))
    )


def _power_activity(s: Sample) -> Activity:
    if s.num is None:
        return Activity.UNKNOWN
    return Activity.CHARGING if s.num > 0 else Activity.IDLE


def _cable_activity(s: Sample) -> Activity:
    if s.text == "on":
        return Activity.CONNECTED  # at least connected (TRP-11)
    return Activity.DISCONNECTED if s.text == "off" else Activity.UNKNOWN


def charging_polls(v: VehicleInput) -> list[_Poll]:
    """What the vehicle says about charging, per poll (ENE-25.1).

    A connected cable alone says nothing about it, so it is left out.
    """
    return _polls(
        [(s, map_charging_state(s.text)) for s in v.charging_state],
        [(s, _power_activity(s)) for s in v.charging_power],
        [(s, _cable_activity(s)) for s in v.charging_cable if s.text != "on"],
    )


def _groups(polls: list[_Poll], p: ChargingParams) -> list[tuple[int, int, int]]:
    """Runs of charging polls as (first index, last index, flags).

    Two runs are merged if only connected or unknown polls lie between and
    their charging polls are less than `charge_merge_gap` apart; anything else
    (disconnected, idle, a longer gap) keeps them apart (TRP-11). Unobserved
    time between the runs is no evidence of disconnecting, so it is bridged
    like a connected observation (flag COVERAGE_GAP, not INTERRUPTED, if it is
    longer than the usual silence between two polls: a short restart is not); this
    keeps a failed poll from splitting a session and its wallbox link
    (interpretation of TRP-11).
    """
    groups: list[list[int]] = []
    for i, poll in enumerate(polls):
        if poll.act != Activity.CHARGING:
            continue
        if groups:
            j = groups[-1][1]
            between = polls[j + 1 : i]
            silent = not between and continuous(polls[j], poll, p)
            if (silent or poll.t - polls[j].t < p.charge_merge_gap) and all(
                b.act in (Activity.CONNECTED, Activity.UNKNOWN) for b in between
            ):
                if any(b.act == Activity.CONNECTED for b in between):
                    groups[-1][2] |= ChargeFlag.INTERRUPTED
                if _unobserved(polls[j : i + 1], p):
                    groups[-1][2] |= ChargeFlag.COVERAGE_GAP
                groups[-1][1] = i
                continue
        groups.append([i, i, 0])
    return [(a, b, f) for a, b, f in groups]


def _unobserved(polls: Sequence[_Poll], p: ChargingParams) -> bool:
    """Whether nothing was observed for longer than between two usual polls.

    A failed poll or a restart in less than that hides no charging (TRP-11).
    """
    known = [k for k, x in enumerate(polls) if x.act != Activity.UNKNOWN]
    return any(
        polls[b].t - polls[a].t_end > p.obs_max_interval
        and not (polls[a].imported or polls[b].imported)
        and any(not continuous(polls[k], polls[k + 1], p) for k in range(a, b))
        for a, b in pairwise(known)
    )


def _bounds(
    polls: list[_Poll], i0: int, i1: int, p: ChargingParams
) -> tuple[int | None, int, str, int, int | None, str]:
    """Start and end interval with their basis (TRP-11, TRP-12).

    Start [last observation not charging, first charging observation], end
    [last charging observation, first observation not charging]; `poll` only
    if the neighbour is the adjacent, continuously observed poll, otherwise
    `open` (across a coverage gap, next to imported history, at the data end).
    """
    k = i0 - 1
    while k >= 0 and polls[k].act == Activity.UNKNOWN:
        k -= 1
    if k < 0:
        start_lo, start_basis = None, "open"
    else:
        start_lo = polls[k].t_end
        start_basis = (
            "poll" if k == i0 - 1 and continuous(polls[k], polls[i0], p) else "open"
        )
    q = i1 + 1
    while q < len(polls) and polls[q].act == Activity.UNKNOWN:
        q += 1
    if q >= len(polls):
        end_hi, end_basis = None, "open"
    else:
        end_hi = polls[q].t
        end_basis = (
            "poll" if q == i1 + 1 and continuous(polls[i1], polls[q], p) else "open"
        )
    return start_lo, polls[i0].t, start_basis, polls[i1].t_end, end_hi, end_basis


def _state(end_hi: int | None, as_of: int, p: ChargingParams) -> str:
    """open without a known end, consolidated after `consolidate_after` (TRP-09)."""
    if end_hi is None:
        return "open"
    return "consolidated" if end_hi <= as_of - p.consolidate_after else "provisional"


def _key(poll: _Poll) -> str:
    return f"{'i' if poll.imported else 's'}:{poll.seq}"


# -------------------------------------------------------------------- SoC


def _soc_int(s: Sample) -> int:
    return round(s.num)  # type: ignore[arg-type]


def soc_at(valid: Sequence[Sample], t: int) -> int | None:
    """SoC valid at `t`: the last prepared value at or before it."""
    i = bisect_right(valid, t, key=lambda s: s.t)
    return _soc_int(valid[i - 1]) if i else None


def soc_at_charge_end(
    valid: Sequence[Sample], last: int, first_not: int | None
) -> int | None:
    """SoC at the end of a charging segment (TRP-11).

    The highest SoC valid at the last charging observation or reported up to
    and including the first observation not charging: the vehicle reports the
    final value with the poll after the charge (observed on R). Charging
    cannot continue unnoticed beyond that poll, and a drive in between would
    only lower the SoC, so the maximum is the end value.
    """
    # The SoC of a poll may arrive a moment after its charging state.
    last += POLL_CLUSTER_US
    values = [soc_at(valid, last)]
    if first_not is not None:
        lo = bisect_right(valid, last, key=lambda s: s.t)
        hi = bisect_right(valid, first_not + POLL_CLUSTER_US, key=lambda s: s.t)
        values += [_soc_int(s) for s in valid[lo:hi]]
    return max((v for v in values if v is not None), default=None)


def soc_after(
    valid: Sequence[Sample], end: int, p: ChargingParams, limit: int | None = None
) -> tuple[int | None, bool]:
    """End anchor `soc_after` of a movement section (TRP-10, ENE-22).

    The first SoC at least `soc_lag` after `end`, or the SoC valid at `limit`
    (next departure report or charging start) if that comes earlier; `limit`
    may lie before `end`, which is an upper bound. Returns (value,
    provisional); provisional while neither exists yet.
    """
    i = bisect_right(valid, end + p.soc_lag - 1, key=lambda s: s.t)
    if i < len(valid) and (limit is None or valid[i].t <= limit):
        return _soc_int(valid[i]), False
    if limit is not None:
        return soc_at(valid, limit), False
    return None, True


def prepare_soc(
    samples: Sequence[Sample],
    charging: Sequence[tuple[int, int]],
    p: ChargingParams = ChargingParams(),
    vehicle_id: str = "",
) -> tuple[tuple[Sample, ...], tuple[Finding, ...]]:
    """Quarantine SoC spikes (TRP-10); returns (valid series, findings).

    A value that differs from both neighbours by at least `soc_spike_jump` in
    opposite directions, with both neighbours within `soc_spike_max` of each
    other and no charging interval between them, is a spike. Only single
    values are tested (interpretation of TRP-10). `charging` are the (lo, hi)
    extents of the charging segments.
    """
    vals = [s for s in sorted(samples, key=lambda s: (s.t, s.seq)) if s.num is not None]
    spikes: set[int] = set()
    for i in range(1, len(vals) - 1):
        a, b, c = vals[i - 1], vals[i], vals[i + 1]
        d1, d2 = b.num - a.num, c.num - b.num  # type: ignore[operator]
        if (
            d1 * d2 < 0
            and min(abs(d1), abs(d2)) >= p.soc_spike_jump
            and c.t - a.t <= p.soc_spike_max
            and not any(lo <= c.t and hi >= a.t for lo, hi in charging)
        ):
            spikes.add(i)
    findings = tuple(
        Finding(
            "soc_spike",
            vehicle_id,
            "quarantined",
            vals[i].t,
            vals[i].t,
            {"seq": vals[i].seq, "imported": vals[i].imported},
        )
        for i in sorted(spikes)
    )
    return tuple(s for i, s in enumerate(vals) if i not in spikes), findings


def _hidden(
    vehicle_id: str,
    valid: Sequence[Sample],
    extents: Sequence[tuple[int, int]],
    as_of: int,
    p: ChargingParams,
) -> list[ChargingSegment]:
    """Rises without charging evidence become `hidden` segments (TRP-10, ENE-08).

    A rise must exceed `hidden_charge_min_rise` (a rise of exactly the
    parameter is ignored: conservative reading of "below ... ignored, larger
    ... charging"). Charging evidence is any reported or imported segment of
    the vehicle; a linked wallbox session always comes with such a segment.
    """
    out = []
    for a, b in zip(valid, valid[1:], strict=False):
        rise = _soc_int(b) - _soc_int(a)
        if rise <= p.hidden_charge_min_rise:
            continue
        if any(lo <= b.t and hi >= a.t for lo, hi in extents):
            continue
        out.append(
            ChargingSegment(
                vehicle_id,
                f"{'i' if b.imported else 's'}:{b.seq}",
                "hidden",
                _state(b.t, as_of, p),
                CHARGING_STATE_MAPPING_VERSION,
                "open",
                start_lo=a.t,
                start_hi=b.t,
                end_lo=a.t,
                end_hi=b.t,
                end_basis="open",
                soc_start=_soc_int(a),
                soc_end=_soc_int(b),
                soc_gain=rise,
                flags=ChargeFlag.RECONSTRUCTED if a.imported or b.imported else 0,
                evidence={"first_seq": a.seq, "last_seq": b.seq},
            )
        )
    return out


# ------------------------------------------------------ vehicle segments


def _vehicle_segments(
    v: VehicleInput, as_of: int, p: ChargingParams
) -> tuple[list[ChargingSegment], list[Finding], tuple[Sample, ...]]:
    polls = _polls(
        [(s, map_charging_state(s.text)) for s in v.charging_state],
        [(s, _power_activity(s)) for s in v.charging_power],
        [(s, _cable_activity(s)) for s in v.charging_cable],
    )
    layout = [(i0, i1, f, _bounds(polls, i0, i1, p)) for i0, i1, f in _groups(polls, p)]
    public = [
        ChargingSegment(
            v.vehicle_id,
            f"i:{stop.trip_id}",
            "imported_public",
            _state(stop.end, as_of, p),
            CHARGING_STATE_MAPPING_VERSION,
            "open",
            site="elsewhere",
            start_lo=stop.start,
            start_hi=stop.end,
            end_lo=stop.start,
            end_hi=stop.end,
            end_basis="open",
            soc_gain=stop.soc_gain,
            stop_count=stop.stop_count,
            evidence={"trip_id": stop.trip_id},
        )
        for stop in v.public_stops
    ]
    extents = [
        (b[0] if b[0] is not None else b[1], b[4] if b[4] is not None else _FAR_FUTURE)
        for _, _, _, b in layout
    ] + [(stop.start, stop.end) for stop in v.public_stops]
    valid, findings = prepare_soc(v.soc, extents, p, v.vehicle_id)

    reported = []
    for i0, i1, flags, (slo, shi, sb, elo, ehi, eb) in layout:
        lo, hi = polls[i0].t, polls[i1].t_end
        types = {
            s.text for s in v.charge_type if lo <= s.t <= hi and s.text in ("ac", "dc")
        }
        if len(types) > 1:
            flags |= ChargeFlag.MIXED_TYPE
        if any(polls[k].imported for k in range(i0, i1 + 1)):
            flags |= ChargeFlag.RECONSTRUCTED
        powers = [
            s.num for s in v.charging_power if lo <= s.t <= hi and s.num is not None
        ]
        soc_start = soc_at(valid, polls[i0].t_end)
        q = i1 + 1
        while q < len(polls) and polls[q].act == Activity.UNKNOWN:
            q += 1
        # Charging again after an unobserved time is no observation of the end.
        ended = ehi is not None and polls[q].act != Activity.CHARGING
        soc_end = soc_at_charge_end(valid, elo, polls[q].t_end if ended else None)
        reported.append(
            ChargingSegment(
                v.vehicle_id,
                _key(polls[i0]),
                "reported",
                _state(ehi, as_of, p),
                CHARGING_STATE_MAPPING_VERSION,
                sb,
                charge_type=types.pop() if len(types) == 1 else None,
                start_lo=slo,
                start_hi=shi,
                end_lo=elo,
                end_hi=ehi,
                end_basis=eb,
                soc_start=soc_start,
                soc_end=soc_end,
                soc_gain=None
                if soc_start is None or soc_end is None
                else soc_end - soc_start,
                peak_power_kw=max(powers, default=None),
                vehicle_bounds=(slo, shi, elo, ehi),
                flags=flags,
                evidence={"first_seq": polls[i0].seq, "last_seq": polls[i1].seq},
            )
        )
    hidden = _hidden(v.vehicle_id, valid, extents, as_of, p)
    return reported + public + hidden, list(findings), valid


# ------------------------------------------------------- wallbox sessions


def _wallbox_polls(w: WallboxInput, p: ChargingParams) -> list[_Poll]:
    """Polls of status and power; an outage counts as an unknown poll.

    Only if a report arrived during it or up to `outage_lag` after its end:
    that report may describe an earlier change. Later reports are live again.
    """
    polls = _polls(
        [(s, map_wallbox_status(s.text)) for s in w.status],
        [(s, _power_activity(s)) for s in w.power],
        changes=True,
    )
    outages = [
        _Poll(off.t, off.t, Activity.UNKNOWN, off.seq, off.session, False, True)
        for off, on in _outages(w.online)
        if any(
            off.t <= x.t and (on is None or x.t <= on.t + p.outage_lag) for x in polls
        )
    ]
    return sorted(polls + outages, key=lambda x: (x.t, x.seq))


def _outages(online: Sequence[Sample]) -> list[tuple[Sample, Sample | None]]:
    """(first report not `on`, next `on` or None) of the own recording."""
    result: list[tuple[Sample, Sample | None]] = []
    off: Sample | None = None
    for s in online:
        if s.imported:
            continue
        if s.text != "on":
            off = off or s
        elif off is not None:
            result.append((off, s))
            off = None
    if off is not None:
        result.append((off, None))
    return result


def _spans(
    marks: Iterable[tuple[int, int, bool]],
) -> list[tuple[int, int, int | None]]:
    """(session, start, end) of the good marks (t, session, good).

    The end is the first mark that is not good, None if the session has none.
    """
    spans: list[tuple[int, int, int | None]] = []
    current: tuple[int, int] | None = None  # session, start
    for t, session, good in marks:
        if current is not None and (current[0] != session or not good):
            spans.append((*current, t if current[0] == session else None))
            current = None
        if good and current is None:
            current = (session, t)
    if current is not None:
        spans.append((*current, None))
    return spans


def _observed(
    w: WallboxInput, vehicles: Iterable[VehicleInput], p: ChargingParams
) -> list[tuple[int, int]]:
    """Intervals in which the wallbox was provably observed (TRP-07, F-32).

    Known values and `online` = on within one recording session. The values
    are reported on change only, so silence is an unchanged state up to the
    last evidence of the session. An outage shows late: the last `outage_lag`
    before it, or before the end of the session, prove nothing.
    """
    last: dict[int, int] = {}
    for series in (
        *(w.status, w.power, w.online),
        *(s for v in vehicles for s in (v.charging_state, v.charging_power, v.soc)),
    ):
        for s in series:
            if not s.imported:
                last[s.session] = max(last.get(s.session, s.t), s.t)
    known = _spans(
        (x.t, x.session, x.act != Activity.UNKNOWN)
        for x in _polls(
            [(s, map_wallbox_status(s.text)) for s in w.status if not s.imported],
            [(s, _power_activity(s)) for s in w.power if not s.imported],
        )
    )
    online = _spans(
        (s.t, s.session, s.text == "on") for s in w.online if not s.imported
    )
    result = []
    for session, lo, hi in known:
        for other, on, off in online:
            if other != session:
                continue
            start = max(lo, on)
            end = (last[session] if off is None else off) - p.outage_lag
            if hi is not None:
                end = min(end, hi)
            if start <= end:
                result.append((start, end))
    return result


def _connected_at(
    polls: list[_Poll], i0: int, w: WallboxInput, p: ChargingParams
) -> int | None:
    """Plug-in: the status left `disconnected` or the session energy reset.

    Only when observed without a gap before the first charging poll. A power
    report of 0 (idle) leaves the status as it was: it marks no plug-in.
    """
    k = i0
    plug_in = polls[i0].t
    while k > 0 and continuous(polls[k - 1], polls[k], p):
        k -= 1
        if polls[k].act == Activity.CHARGING:
            return None
        if polls[k].act == Activity.CONNECTED:
            plug_in = polls[k].t
        if polls[k].act == Activity.DISCONNECTED:
            return plug_in
    energy = [s for s in w.session_energy if s.num is not None]
    for a, b in zip(reversed(energy[:-1]), reversed(energy[1:]), strict=True):
        if (
            polls[k].t <= b.t <= polls[i0].t_end
            and b.num < a.num  # type: ignore[operator]
            and a.session == b.session
            and not (a.imported or b.imported)
            and b.t - a.t <= p.obs_max_interval
        ):
            return b.t
    return None


def _disconnected_at(
    polls: list[_Poll], i1: int, ehi: int | None, p: ChargingParams
) -> int | None:
    """Unplugging, only if observed without a gap after the last charging poll.

    At most `consolidate_after` after the end: then the session is settled,
    and a bounded run would not change it any more (ANA-05).
    """
    limit = _FAR_FUTURE if ehi is None else ehi + p.consolidate_after
    k = i1
    while k + 1 < len(polls) and continuous(polls[k], polls[k + 1], p):
        k += 1
        if polls[k].act == Activity.DISCONNECTED:
            return polls[k].t if polls[k].t <= limit else None
        if polls[k].act == Activity.CHARGING:
            return None
    return None


def _without_idle(
    polls: list[_Poll],
    w: WallboxInput,
    segments: Sequence[ChargingSegment],
    p: ChargingParams,
) -> list[_Poll]:
    """A plugged-in car that draws less than any charge is only connected.

    Seen on R: the wallbox reports `charging` once more after the end of a
    charge, or a few watts while the cable is pulled (TRP-12). The energy then
    belongs to the charge before, whose final value comes with the unplugging.
    Not if a vehicle itself says that it charges.
    """
    result = list(polls)
    for i0, i1, _ in _groups(polls, p):
        lo, hi = polls[i0].t, polls[i1].t_end
        power = [s.num for s in w.power if lo <= s.t <= hi and s.num]
        if (
            power
            and max(power) < p.idle_power_max
            and not any(
                s.kind == "reported" and s.start_hi <= hi and lo <= s.end_lo
                for s in segments
            )
        ):
            for i in range(i0, i1 + 1):
                if result[i].act == Activity.CHARGING:
                    result[i] = replace(result[i], act=Activity.CONNECTED)
    return result


def _wallbox_sessions(
    w: WallboxInput,
    segments: Sequence[ChargingSegment],
    as_of: int,
    p: ChargingParams,
) -> list[WallboxSession]:
    """Wallbox sessions (TRP-12).

    Sessions use the same merge rule as vehicle charging so that both sides of
    an interruption stay one-to-one (interpretation of TRP-12: "maximal
    interval").
    """
    polls = _without_idle(_wallbox_polls(w, p), w, segments, p)
    sessions = []
    for i0, i1, flags in _groups(polls, p):
        slo, shi, _, elo, ehi, _ = _bounds(polls, i0, i1, p)
        if slo is None:
            slo, flags = shi, flags | ChargeFlag.UNBOUNDED_START
        if any(polls[k].imported for k in range(i0, i1 + 1)):
            flags |= ChargeFlag.RECONSTRUCTED
        sessions.append(
            WallboxSession(
                _key(polls[i0]),
                _state(ehi, as_of, p),
                WALLBOX_STATUS_MAPPING_VERSION,
                slo,
                shi,
                elo,
                ehi,
                connected_at=_connected_at(polls, i0, w, p),
                disconnected_at=_disconnected_at(polls, i1, ehi, p),
                flags=flags,
                evidence={"first_seq": polls[i0].seq, "last_seq": polls[i1].seq},
            )
        )
    return sessions


# ------------------------------------------------------------------ link


def _intersect(
    lo1: int | None, hi1: int | None, lo2: int | None, hi2: int | None
) -> tuple[int | None, int | None] | None:
    los = [x for x in (lo1, lo2) if x is not None]
    his = [x for x in (hi1, hi2) if x is not None]
    lo, hi = (max(los) if los else None), (min(his) if his else None)
    return None if lo is not None and hi is not None and lo > hi else (lo, hi)


def _on_cable(
    sessions: list[WallboxSession],
    segments: Sequence[ChargingSegment],
    polls: Sequence[_Poll],
    observed: Sequence[tuple[int, int]],
    p: ChargingParams,
) -> None:
    """Sessions of a parked car that does not charge (TRP-12), such as heating.

    `after` in the evidence is the session of the charge since which the cable
    was provably never pulled.
    """
    longest = p.obs_max_interval + p.outage_lag  # `observed` ends that much early

    def watched(a: int, b: int) -> bool:
        for lo, hi in sorted(observed):
            if lo - a > longest:
                break
            a = max(a, hi)
        return b - a <= longest

    def hidden(s: WallboxSession) -> bool:
        return any(
            c.kind == "hidden"
            and c.start_lo <= s.end_hi  # type: ignore[operator]
            and s.start_lo <= c.end_hi  # type: ignore[operator]
            for c in segments
        )

    for n in range(1, len(sessions)):
        before, sess = sessions[n - 1], sessions[n]
        linked = before.link == "linked"
        after = before.evidence_key if linked else before.evidence.get("after")
        if (
            after is not None
            and sess.link == "none"
            and None not in (before.end_hi, sess.end_hi)
            and sess.start_hi - before.end_hi <= p.consolidate_after  # type: ignore[operator]
            and not any(
                x.act == Activity.DISCONNECTED and before.end_lo < x.t < sess.start_hi  # type: ignore[operator]
                for x in polls
            )
            and watched(before.end_hi, sess.start_hi)  # type: ignore[arg-type]
            and not hidden(sess)
        ):
            sessions[n] = replace(sess, evidence=sess.evidence | {"after": after})


def evaluate_charging(
    vehicles: Sequence[VehicleInput],
    wallbox: WallboxInput | None,
    as_of: int,
    params: ChargingParams = ChargingParams(),
) -> ChargingResult:
    """Charging segments, wallbox sessions and their link for all vehicles.

    `as_of` is the latest evidence time of the input state (no wall clock, so
    the result is reproducible, ANA-05); it decides `provisional` against
    `consolidated`.
    """
    p = params
    segments: list[ChargingSegment] = []
    findings: list[Finding] = []
    soc: dict[str, tuple[Sample, ...]] = {}
    for v in sorted(vehicles, key=lambda v: v.vehicle_id):
        segs, found, valid = _vehicle_segments(v, as_of, p)
        segments += segs
        findings += found
        soc[v.vehicle_id] = valid
    sessions = _wallbox_sessions(wallbox, segments, as_of, p) if wallbox else []
    observed = _observed(wallbox, vehicles, p) if wallbox else []

    def overlaps(seg: ChargingSegment, sess: WallboxSession) -> bool:
        return (
            seg.kind == "reported"
            and seg.start_hi <= sess.end_lo + p.link_tolerance  # type: ignore[operator]
            and sess.start_hi <= seg.end_lo + p.link_tolerance  # type: ignore[operator]
        )

    cands = {
        s.evidence_key: [i for i, seg in enumerate(segments) if overlaps(seg, s)]
        for s in sessions
    }
    claims = [i for c in cands.values() if len(c) == 1 for i in c]
    linked: set[int] = set()
    for n, sess in enumerate(sessions):
        c = cands[sess.evidence_key]
        link = "none"
        if len(c) > 1 or (len(c) == 1 and claims.count(c[0]) > 1):
            link = "ambiguous"  # TRP-12; also a segment claimed by two sessions
        elif c:
            seg = segments[c[0]]
            start = _intersect(seg.start_lo, seg.start_hi, sess.start_lo, sess.start_hi)
            end = _intersect(seg.end_lo, seg.end_hi, sess.end_lo, sess.end_hi)
            if start is None or end is None:
                link = "ambiguous"  # empty intersection: no link (TRP-12)
            else:
                link = "linked"
                linked.add(c[0])
                segments[c[0]] = replace(
                    seg,
                    start_lo=start[0],
                    start_hi=start[1],
                    start_basis="wallbox",
                    end_lo=end[0],
                    end_hi=end[1],
                    end_basis="wallbox",
                    site="wallbox",
                    session_key=sess.evidence_key,
                    state=_state(end[1], as_of, p),
                )
        if link == "ambiguous":
            findings.append(
                Finding(
                    "ambiguous_link",
                    None,
                    "conflict",
                    sess.start_hi,
                    sess.end_lo,
                    {"session": sess.evidence_key},
                )
            )
        sessions[n] = replace(sess, link=link)
    if wallbox:
        _on_cable(sessions, segments, _wallbox_polls(wallbox, p), observed, p)

    vehicles_by_id = {v.vehicle_id: v for v in vehicles}
    for i, seg in enumerate(segments):
        if seg.kind != "reported":
            continue
        # No session overlaps: elsewhere, if the wallbox was provably
        # observed over the whole segment (TRP-11, F-32).
        if not any(i in c for c in cands.values()) and any(
            lo <= seg.start_hi and seg.end_lo <= hi  # type: ignore[operator]
            for lo, hi in observed
        ):
            seg = replace(seg, site="elsewhere")
        # TRP-11: the last increase of a trip is reported on the first poll
        # after parking (TRP-09 `first_poll`, up to `boundary_lag` late); an
        # increase reported that close after the charging start proves no
        # movement while charging (seen on R: plugged in right after parking).
        inc = [
            t
            for t in vehicles_by_id[seg.vehicle_id].odometer_increases
            if seg.start_hi < t - p.boundary_lag and t < seg.end_lo  # type: ignore[operator]
        ]
        if inc:
            seg = replace(seg, flags=seg.flags | ChargeFlag.CHARGING_CONFLICT)
            findings.append(
                Finding(
                    "charging_during_movement",
                    seg.vehicle_id,
                    "conflict",
                    min(inc),
                    max(inc),
                    {"charge": seg.evidence_key},
                )
            )
        segments[i] = seg

    segments.sort(
        key=lambda s: (s.vehicle_id, s.start_hi or s.start_lo or 0, s.evidence_key)
    )
    sessions.sort(key=lambda s: (s.start_hi, s.evidence_key))
    findings.sort(key=lambda f: (f.kind, f.vehicle_id or "", f.at_lo or 0))
    return ChargingResult(
        tuple(segments), tuple(sessions), tuple(findings), soc, tuple(observed)
    )
