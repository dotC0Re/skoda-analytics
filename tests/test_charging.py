"""Charging segments, wallbox sessions, link and SoC preparation (T-TRP-03,
T-TRP-04 SoC part; TRP-10 to TRP-12). Pure module, synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from itertools import count

from custom_components.skoda_analytics.charging import (
    MINUTE_US,
    Activity,
    ChargeFlag,
    ChargingParams,
    PublicStop,
    Sample,
    VehicleInput,
    WallboxInput,
    evaluate_charging,
    map_charging_state,
    map_wallbox_status,
    prepare_soc,
    soc_after,
    soc_at,
)

STEP = 301_000_000  # polls every 301 s
T0 = 1_000 * MINUTE_US
AS_OF = T0 + 100 * MINUTE_US
SEQ = count(1)


def at(n: int) -> int:
    return T0 + n * STEP


def series(values, *, num=False, start=0, session=1, imported=False):
    """One sample per poll; None entries are skipped (no report)."""
    return tuple(
        Sample(
            at(start + i),
            next(SEQ),
            session,
            num=v if num else None,
            text=None if num else v,
            imported=imported,
        )
        for i, v in enumerate(values)
        if v is not None
    )


def vehicle(vid="a", *, states=(), power=(), cable=(), types=(), soc=(), **kw):
    return VehicleInput(
        vid,
        series(states),
        series(power, num=True),
        series(cable),
        series(types),
        series(soc, num=True),
        **kw,
    )


def run(vehicles, wallbox=None, **kw):
    return evaluate_charging(vehicles, wallbox, AS_OF, **kw)


AC = ["connect_cable", "charging", "charging", "charging", "charging_interrupted"]


def test_mappings():
    assert map_charging_state("charging") == Activity.CHARGING
    assert map_charging_state("connect_cable") == Activity.DISCONNECTED
    for raw in ("conserving", "ready_for_charging", "charging_interrupted"):
        assert map_charging_state(raw) == Activity.CONNECTED
    for raw in ("discharging", "new_value", None, "unavailable"):
        assert map_charging_state(raw) == Activity.UNKNOWN
    assert map_wallbox_status("awaiting_authorization") == Activity.CONNECTED
    assert map_wallbox_status("ready_to_charge") == Activity.CONNECTED
    assert map_wallbox_status("completed") == Activity.CONNECTED
    assert map_wallbox_status("disconnected") == Activity.DISCONNECTED
    for raw in ("unknown", "unknown 0", "unavailable", "offline", "error_x"):
        assert map_wallbox_status(raw) == Activity.UNKNOWN


def test_ac_segment_linked_to_wallbox_narrows_boundaries():
    v = vehicle(
        states=AC,
        power=[0, 7, 7, 7, 0],
        types=[None, "ac", "ac"],
        soc=[50, 50, 52, 55, 56],
    )
    # Plug-in and unplugging are observed on the wallbox.
    wb = WallboxInput(
        status=series(
            [
                "disconnected",
                "awaiting_start",
                "charging",
                "charging",
                "charging",
                "awaiting_start",
                "disconnected",
            ]
        ),
        power=series([0, 0, 7, 7, 7, 0, 0], num=True),
    )
    res = run([v], wb)
    (seg,) = res.segments
    (sess,) = res.sessions
    assert (seg.kind, seg.charge_type, seg.site, seg.peak_power_kw) == (
        "reported",
        "ac",
        "wallbox",
        7,
    )
    assert seg.session_key == sess.evidence_key and sess.link == "linked"
    assert (seg.soc_start, seg.soc_end, seg.soc_gain) == (50, 56, 6)
    # The wallbox sees the start one poll later: intersection of both intervals.
    assert (seg.start_basis, seg.end_basis) == ("wallbox", "wallbox")
    assert seg.start_lo == at(1) and seg.start_hi == at(1)
    assert sess.connected_at == at(1) and sess.disconnected_at == at(6)
    assert seg.state == "provisional"
    done = run([v], wb, params=ChargingParams(consolidate_after=MINUTE_US))
    assert done.segments[0].state == "consolidated"


def test_elsewhere_needs_a_provably_observed_wallbox():
    """TRP-11, F-32: `elsewhere` only with the wallbox online throughout."""
    states = [*AC, *["charging_interrupted"] * 10]
    v = vehicle(states=states, types=["dc", "dc", "dc"], power=[0, 50, 50, 50, 0])

    def site(online, status=("disconnected",), **kw):
        wb = WallboxInput(status=series(status), online=series(online), **kw)
        (seg,) = run([v], wb).segments
        assert seg.charge_type == "dc"
        return seg.site

    # Reported on change only: silence within a recording session is an
    # unchanged state up to its last evidence (review N2).
    assert site(["on"]) == "elsewhere"
    assert site(["on"], power=series([0] * 5, num=True)) == "elsewhere"
    # Nothing proves an observation: no `online`, offline, unknown values.
    assert site([]) == "unknown"
    assert site(["off"]) == "unknown"
    assert site(["on"], ["disconnected", None, "unavailable"]) == "unknown"
    # An outage is reported up to `outage_lag` late (4 polls).
    assert site(["on", *[None] * 5, "off", "on"]) == "unknown"
    assert site(["on", *[None] * 7, "off", "on"]) == "elsewhere"
    assert site(["off", None, "on"]) == "unknown"
    # The outage may not be reported yet at the end of the evidence.
    early = vehicle(states=AC, types=["dc", "dc", "dc"])
    wb = WallboxInput(status=series(["disconnected"]), online=series(["on"]))
    assert run([early], wb).segments[0].site == "unknown"
    # A restart in between is a gap.
    restart = WallboxInput(
        status=series(["disconnected"]) + series(["disconnected"], start=2, session=2),
        online=series(["on"]) + series(["on"], start=2, session=2),
    )
    both = VehicleInput(
        "a", series(states[:2]) + series(states[2:], start=2, session=2)
    )
    assert run([both], restart).segments[0].site == "unknown"


def test_outage_hides_plug_times():
    """TRP-12: a change reported right after an outage has no known time."""
    status = ["disconnected", *[None] * 8, "awaiting_start", "charging", "completed"]

    def connected_at(online):
        wb = WallboxInput(status=series(status), online=series(online))
        return run([], wb).sessions[0].connected_at

    assert connected_at(["on"]) == at(9)
    assert connected_at(["on", *[None] * 6, "off", "on"]) is None
    # reports are live again some time after the outage
    assert connected_at(["on", None, "off", "on"]) == at(9)


def test_wallbox_session_survives_silence_while_charging():
    """Review N2: a constant power is not reported; one session, no gap."""
    quiet = [None] * 12  # an hour without any wallbox message
    wb = WallboxInput(
        status=series(["disconnected", "charging", *quiet, "disconnected"]),
        power=series([0, 11, *quiet, 0], num=True),
    )
    (sess,) = run([], wb).sessions
    assert not sess.flags & (ChargeFlag.COVERAGE_GAP | ChargeFlag.INTERRUPTED)
    assert (sess.connected_at, sess.disconnected_at) == (at(1), at(14))


def test_interruption_merge_rule():
    # A failed poll before the first run is no gap between the runs.
    short = ["unavailable", "charging", "charging_interrupted", "charging"]
    (seg,) = run([vehicle(states=short)]).segments
    assert (
        seg.flags & ChargeFlag.INTERRUPTED and not seg.flags & ChargeFlag.COVERAGE_GAP
    )
    # The cable alone: on is connected, off is disconnected.
    for cable, n in (("on", 1), ("off", 2)):
        v = vehicle(states=["charging", None, "charging"], cable=[None, cable])
        assert len(run([v]).segments) == n
    # Longer than charge_merge_gap: two segments.
    long = ["charging"] + ["charging_interrupted"] * 7 + ["charging"]
    assert len(run([vehicle(states=long)]).segments) == 2
    # A disconnected observation in between keeps them apart.
    unplugged = ["charging", "connect_cable", "charging"]
    assert len(run([vehicle(states=unplugged)]).segments) == 2
    # A failed poll in between is bridged, flagged as coverage gap.
    failed = ["charging", "unavailable", "charging"]
    (seg,) = run([vehicle(states=failed)]).segments
    assert (
        seg.flags & ChargeFlag.COVERAGE_GAP and not seg.flags & ChargeFlag.INTERRUPTED
    )


def test_boundaries_open_across_gaps_and_ongoing_segment():
    v = vehicle(states=["connect_cable", None, None, None, "charging", "charging"])
    (seg,) = run([v]).segments
    assert (seg.start_basis, seg.start_lo, seg.start_hi) == ("open", at(0), at(4))
    assert (seg.end_hi, seg.end_basis, seg.state) == (None, "open", "open")


def test_conflict_odometer_increase_inside_segment():
    states = ["connect_cable", *["charging"] * 6, "ready_for_charging"]
    v = vehicle(states=states, odometer_increases=(at(1), at(4) + 5))
    res = run([v])
    (seg,) = res.segments
    assert seg.flags & ChargeFlag.CHARGING_CONFLICT
    (f,) = res.findings
    assert (f.kind, f.at_lo, f.at_hi) == (
        "charging_during_movement",
        at(4) + 5,
        at(4) + 5,
    )
    # No conflict: an increase at the start poll, one reported on the first
    # poll after parking (within boundary_lag), or one in the end interval.
    v = vehicle(states=states, odometer_increases=(at(1), at(2) + 5, at(7)))
    assert not run([v]).findings


def test_wallbox_unknown_values_neither_start_nor_end():
    status = ["charging", "unknown", "unknown 0", "charging", "awaiting_start"]
    wb = WallboxInput(
        status=series(status), power=series([7, None, None, 7, 0], num=True)
    )
    (sess,) = run([], wb).sessions
    assert (sess.end_lo, sess.end_hi) == (
        at(3),
        at(4),
    ) and sess.start_lo == sess.start_hi
    assert sess.flags & ChargeFlag.UNBOUNDED_START
    # Only unknown values never open a session; `completed` is just connected.
    only = WallboxInput(status=series(["unknown 0", "unknown", "completed", "offline"]))
    assert not run([], only).sessions


def test_unplugging_inside_restart_stays_unknown():
    status = [
        "disconnected",
        "charging",
        "charging",
        "unknown",
        "unknown 0",
        "disconnected",
    ]
    (sess,) = run([], WallboxInput(status=series(status))).sessions
    assert sess.disconnected_at is None and sess.end_hi == at(5)
    assert sess.connected_at == at(1)
    # The first value after a restart: unplugged some time before it.
    restart = series(["charging", "charging"]) + series(
        ["disconnected"], start=2, session=2
    )
    (sess,) = run([], WallboxInput(status=restart)).sessions
    assert sess.disconnected_at is None and sess.end_hi == at(2)


def test_idle_power_report_is_no_plug_in():
    """A power report of 0 (as after a wallbox reconnect) leaves the status
    `disconnected`; plug-in is when the status leaves it (TRP-12)."""
    wb = WallboxInput(
        status=series(["disconnected", None, None, "awaiting_start", "charging"]),
        power=series([0, 0.0, None, None, 11], num=True),
    )
    (sess,) = run([], wb).sessions
    assert sess.connected_at == at(3)


def test_session_energy_reset_marks_plug_in():
    wb = WallboxInput(
        status=series(["awaiting_start", "awaiting_start", "charging", "charging"]),
        session_energy=series([9, 0, 0.1, 0.3], num=True),
    )
    (sess,) = run([], wb).sessions
    assert sess.connected_at == at(1)
    # The reset is timed only if the values are at most 20 min apart (TRP-07).
    for early, connected in ((0, at(1)), (1, None)):
        old, *rest = wb.session_energy
        old = replace(old, t=at(1) - 20 * MINUTE_US - early)
        late = replace(wb, session_energy=(old, *rest))
        assert run([], late).sessions[0].connected_at == connected


def test_two_vehicles_ambiguous_and_guest_unlinked():
    wb = WallboxInput(
        status=series(["awaiting_start", "charging", "charging", "awaiting_start"])
    )
    both = [vehicle("a", states=AC), vehicle("b", states=AC)]
    res = run(both, wb)
    assert res.sessions[0].link == "ambiguous"
    assert [f.kind for f in res.findings] == ["ambiguous_link"]
    assert {s.site for s in res.segments} == {"unknown"} and not any(
        s.session_key for s in res.segments
    )
    # Guest vehicle: a session without a vehicle segment is unlinked.
    guest = run([vehicle("a", states=["connect_cable"] * 4)], wb)
    assert guest.sessions[0].link == "none" and not guest.findings


def test_empty_intersection_makes_no_link():
    v = vehicle(states=["connect_cable"] * 3 + ["charging"] * 2)
    wb = WallboxInput(
        status=series(
            ["awaiting_start", "charging", "charging", "charging", "charging"]
        ),
        power=series([0, 7, 7, 7, 7], num=True),
    )
    res = run([v], wb)
    assert res.sessions[0].link == "ambiguous" and res.segments[0].session_key is None
    assert res.findings[0].kind == "ambiguous_link"


def test_cable_and_power_evidence():
    v = vehicle(
        states=["connect_cable", "unavailable", None],
        cable=["on", "on", "off"],
        power=[0, 3, 0],
    )
    (seg,) = run([v]).segments
    assert seg.end_lo == at(1)  # power above 0 counts as charging
    assert not run(
        [vehicle(states=["connect_cable", "discharging"], cable=["on", "on"])]
    ).segments


def test_soc_spike_quarantined_and_rises():
    valid, found = prepare_soc(series([67, 100, 54], num=True), [], vehicle_id="a")
    assert [round(s.num) for s in valid] == [67, 54]
    assert [(f.kind, f.state) for f in found] == [("soc_spike", "quarantined")]
    # Charging in between: no spike.
    samples = series([67, 100, 54], num=True)
    assert not prepare_soc(samples, [(at(0), at(2))])[1]
    # No spike for a slow change.
    assert not prepare_soc(series([60, 65, 60], num=True), [])[1]


def test_hidden_charging_and_ignored_rises():
    ignored = run([vehicle(soc=[50, 51, 53, 53])])  # 1 point, then exactly 2 points
    assert not ignored.segments
    res = run([vehicle(soc=[50, 50, 53, 53])])
    (seg,) = res.segments
    assert (seg.kind, seg.soc_gain, seg.start_basis, seg.end_basis) == (
        "hidden",
        3,
        "open",
        "open",
    )
    assert (seg.start_lo, seg.start_hi) == (at(1), at(2)) and seg.site == "unknown"
    # The spike does not create a hidden segment; reported charging explains the rise.
    assert not run([vehicle(soc=[67, 100, 54])]).segments
    assert [
        s.kind for s in run([vehicle(states=AC, soc=[50, 50, 60, 70, 70])]).segments
    ] == ["reported"]


def test_imported_history_is_reconstructed_and_open():
    v = VehicleInput(
        "a",
        charging_state=series(
            ["connect_cable", "charging", "connect_cable"], imported=True
        ),
    )
    (seg,) = run([v]).segments
    assert seg.flags & ChargeFlag.RECONSTRUCTED
    assert (seg.evidence_key, seg.start_basis, seg.end_basis) == (
        f"i:{seg.evidence['first_seq']}",
        "open",
        "open",
    )


def test_end_soc_comes_with_the_first_poll_after_charging():
    """The final SoC arrives with the poll after the charge (observed on R)."""
    v = VehicleInput(
        "a",
        charging_state=series(
            ["charging", *[None] * 5, "charging_interrupted"], imported=True
        ),
        # imported history keeps only changes: the power stays constant
        charging_power=series([10.0, 10.4, 10.2, 10.3], num=True, imported=True),
        soc=series([36, 38, 40, 42, 44, 46, 48, 45, None, 60], num=True, imported=True),
    )
    seg = next(s for s in run([v]).segments if s.kind == "reported")
    assert seg.end_lo == at(3) and seg.end_hi == at(6)
    # not the SoC at the last change (42), not a later value (45 after a
    # drive, 60 after another charge)
    assert (seg.soc_start, seg.soc_end, seg.soc_gain) == (36, 48, 12)


def test_public_stop_is_imported_segment_without_conflict():
    stop = PublicStop(7, at(0), at(9), 2, 40)
    v = vehicle(public_stops=(stop,), odometer_increases=(at(3),))
    res = run([v])
    (seg,) = res.segments
    assert (seg.kind, seg.site, seg.stop_count, seg.soc_gain, seg.evidence_key) == (
        "imported_public",
        "elsewhere",
        2,
        40,
        "i:7",
    )
    assert (seg.start_basis, seg.end_basis) == ("open", "open") and not res.findings


def test_same_input_same_output():
    v = vehicle(
        states=AC,
        soc=[50, 50, 80, 55, 56],
        types=["ac", "dc"],
        odometer_increases=(at(2),),
    )
    assert run([v]) == run([v])


def test_soc_helpers():
    valid = series([50, 49, 48, 60], num=True)  # at(0)..at(3)
    p = ChargingParams()
    assert soc_at(valid, at(1) + 1) == 49 and soc_at(valid, at(0) - 1) is None
    # First SoC at least 10 min after the end: at(2) is only 5 min later.
    assert soc_after(valid, at(1), p) == (60, False)
    assert soc_after(valid, at(3), p) == (None, True)
    assert soc_after(valid, at(1), p, limit=at(1) + MINUTE_US) == (49, False)
