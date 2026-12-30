"""Charging segments, wallbox sessions, link and SoC preparation (T-TRP-03,
T-TRP-04 SoC part; TRP-10 to TRP-12). Pure module, synthetic data only."""

from __future__ import annotations

from dataclasses import asdict, replace
from itertools import count

import pytest

from custom_components.skoda_analytics.charging import (
    MINUTE_US,
    Activity,
    ChargeFlag,
    ChargingParams,
    PublicStop,
    Sample,
    VehicleInput,
    WallboxInput,
    charging_polls,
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
    # A failed poll or a restart in between is bridged. It is a coverage gap
    # only if nothing was observed for longer than between two polls.
    usual = 1_200 * SEC
    for apart, gap in ((usual - 1, 0), (usual, 0), (usual + 1, 16)):
        polls = ((0, "charging"), (usual // 2, None), (apart, "charging"))
        states = points(*polls)
        restart = points(polls[0]) + points((apart, "charging"), session=2)
        for observed in (states, restart):
            (seg,) = run([VehicleInput("a", observed)]).segments
            assert seg.flags == gap
    # Silence after the last charging poll is none between the two.
    late = points((0, "charging"), (600 * SEC, None), (900 * SEC, "charging"))
    late += points((3 * usual, "connect_cable"))
    assert [s.flags for s in run([VehicleInput("a", late)]).segments] == [0]
    # Silence of the wallbox within one session is none, a restart before or not.
    status = points((0, "charging")) + points(
        (60 * SEC, "awaiting_start"), (usual + 120 * SEC, "charging"), session=2
    )
    (sess,) = run([], WallboxInput(status)).sessions
    assert sess.flags & ~ChargeFlag.UNBOUNDED_START == ChargeFlag.INTERRUPTED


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


def test_unplugging_counts_until_the_session_is_settled():
    """TRP-12, ANA-05: up to 24 h after the end; a later one is unknown."""
    day = 24 * 60 * MINUTE_US
    *charge, last = series(["disconnected", "charging", "completed", "disconnected"])
    for late, known in ((-1, True), (0, True), (1, False)):
        unplugged = at(2) + day + late
        status = (*charge, replace(last, t=unplugged))
        (sess,) = run([], WallboxInput(status=status)).sessions
        assert sess.end_hi == at(2)
        assert sess.disconnected_at == (unplugged if known else None)


def test_idle_power_report_is_no_plug_in():
    """A power report of 0 (as after a wallbox reconnect) leaves the status
    `disconnected`; plug-in is when the status leaves it (TRP-12)."""
    wb = WallboxInput(
        status=series(["disconnected", None, None, "awaiting_start", "charging"]),
        power=series([0, 0.0, None, None, 11], num=True),
    )
    (sess,) = run([], wb).sessions
    assert sess.connected_at == at(3)
    # Neither does one after the plug-in.
    status = series(["disconnected", "awaiting_start", None, "charging"])
    wb = WallboxInput(status, power=series([0, None, 0, 11], num=True))
    assert run([], wb).sessions[0].connected_at == at(1)


@pytest.mark.parametrize(
    ("kw", "states", "sessions"),
    [
        (0.99, None, 1),  # the car sleeps: still the plug-in of the charge
        (1.0, None, 2),
        (None, None, 2),  # without power nothing says that it is idle
        (0.99, "charging", 2),  # the vehicle itself says that it charges
    ],
)
def test_idle_after_a_charge_is_no_session(kw, states, sessions):
    """TRP-12, PAR-114: `charging` once more with less than a charge needs."""
    status = ["awaiting_start", "charging", "completed", *["completed"] * 8]
    wb = WallboxInput(
        status=series([*status, "charging", "completed", "disconnected"]),
        power=series([0, 11, 0, *[None] * 8, kw, 0 if kw else None], num=True),
    )
    quiet = ["ready_for_charging"] * 9
    car = vehicle(states=["ready_for_charging", "charging", *quiet, states or quiet[0]])
    found = run([car], wb).sessions
    assert len(found) == sessions
    assert found[0].link == "linked" and found[0].end_hi == at(2)
    # Only as one session does the charge know when it was unplugged.
    assert found[0].disconnected_at == (at(13) if sessions == 1 else None)


@pytest.mark.parametrize(
    ("burst", "charges"),
    [
        (("charging", "completed"), False),  # an old value repeated, then the new one
        (("completed", "charging"), True),  # the last value counts, not the lowest
        (("completed", "unknown"), False),  # an unknown value replaces none
        (("charging", "unknown"), True),
    ],
)
def test_last_value_of_a_role_counts_in_a_burst(burst, charges):
    """TRP-07, TRP-12: seen on R, where the heating of the parked car six hours
    later then belonged to the charge, which lost its vehicle."""
    before = series(["awaiting_start", "charging", "charging"])
    end = [replace(x, t=at(3) + k * 4000) for k, x in enumerate(series(burst, start=3))]
    later = series(["charging", "completed", "disconnected"], start=75)
    power = series([0, 11, 11, 0], num=True) + series([0.2, 0], num=True, start=75)
    car = vehicle(states=["ready_for_charging", "charging", "charging", *AC[-1:] * 80])
    result = run([car], WallboxInput((*before, *end, *later), power=power))
    (sess,) = result.sessions
    assert sess.end_lo == (at(75) if charges else at(2))
    assert sess.link == ("ambiguous" if charges else "linked")
    assert len(result.findings) == charges


HEAT = {"unplug": None, "gap": 0, "rise": (150, 362, 80), "after": 300,
        "charge": True, "online": True}  # fmt: skip


@pytest.mark.parametrize(
    ("changes", "kept"),
    [
        ({}, True),
        ({"unplug": 200}, False),  # perhaps another car
        ({"gap": 20}, True),  # a restart
        ({"gap": 21}, False),
        ({"online": False, "after": 40}, True),  # never observed, but as short
        ({"online": False, "after": 41}, False),
        ({"rise": (150, 362, 82)}, True),  # the display alone
        ({"rise": (150, 362, 83)}, False),  # a charge that the car does not report
        ({"rise": (375, 380, 83)}, False),  # it can begin with the end of the heating
        ({"rise": (376, 380, 83)}, True),
        ({"gap": 20, "rise": (150, 170, 83)}, False),  # or end just before it
        ({"gap": 20, "rise": (150, 169, 83)}, True),
        ({"after": 24 * 60}, True),
        ({"after": 24 * 60 + 1}, False),
        ({"charge": False}, False),  # the car did not charge, so whose is it?
    ],
)
def test_power_on_the_cable_after_a_charge(changes, kept):
    """TRP-12: seen on R, where the car was heated before a departure."""
    w = HEAT | changes
    start = 60 + w["after"]

    def of(*reports, num=False):
        return tuple(
            Sample(T0 + m * MINUTE_US, next(SEQ), 1 + (m > 150 and w["gap"] > 0),
                   v if num else None, None if num else v)
            for m, v in reports
        )  # fmt: skip

    gone = w["unplug"]
    unplugged = [(gone, "disconnected"), (gone + 9, "awaiting_start")] if gone else []
    restart = [(150 + w["gap"], "completed")] if w["gap"] else []
    first = [(0, "disconnected"), (9, "awaiting_start"), (10, "charging"),
             (60, "completed")]  # fmt: skip
    heating = [(start + 5 * k, s) for k, s in enumerate(["charging", "completed"] * 2)]
    status = [*first, *unplugged, *restart, *heating]
    power = [(10, 11), (60, 0), *((start + 5 * k, (2, 0)[k % 2]) for k in range(4))]
    online = [(0, "on"), *([(150 + w["gap"], "on")] if w["gap"] else [])]
    seen = of(*online) if w["online"] else ()
    box = WallboxInput(of(*status), of(*power, num=True), (), seen)
    a, b, value = w["rise"]
    car = VehicleInput(
        "a",
        of(*((m, "charging" if w["charge"] and 10 <= m < 60 else "ready_for_charging")
             for m in (*range(0, 151, 5), 150 + w["gap"], start + 60))),
        soc=of((0, 60), (60, 80), (a, 80), (b, value), num=True),
    )  # fmt: skip
    as_of = T0 + (start + 60) * MINUTE_US
    charge, *heated = evaluate_charging([car], box, as_of).sessions
    assert charge.link == ("linked" if w["charge"] else "none")
    assert [s.link for s in heated] == ["none"] and "after" not in charge.evidence
    after = heated[0].evidence.get("after")
    assert after == (charge.evidence_key if kept else None)
    # While it lasts it may still become a charge.
    lasting = replace(box, status=box.status[:-3], power=box.power[:-3])
    assert "after" not in evaluate_charging([car], lasting, as_of).sessions[1].evidence


def test_idle_ends_where_a_charge_begins():
    """TRP-12, PAR-114: the highest power counts, and only of its own interval."""
    status = series(["awaiting_start", "charging", "charging", "completed"])
    slow = WallboxInput(status, power=series([0, 0.3, 11, 0], num=True))
    (sess,) = run([], slow).sessions
    assert (sess.start_hi, sess.end_lo) == (at(1), at(2))
    # A restart and 40 minutes later the charge itself.
    status = series(["charging"]) + series(["charging"] * 2, start=8, session=2)
    power = series([0.3], num=True) + series([11, 11], num=True, start=8, session=2)
    (sess,) = run([], WallboxInput(status, power=power)).sessions
    assert (sess.start_hi, sess.end_lo) == (at(8), at(9))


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
    assert seg.flags == 0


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


# ------------------------------------------------------- limits of the rules

SEC = 1_000_000


def test_parameters_and_stored_flags():
    """The parameters of the specification; the flags are stored as numbers."""
    assert asdict(ChargingParams()) == {
        "obs_max_interval": 1_200 * SEC,
        "consolidate_after": 86_400 * SEC,
        "soc_spike_jump": 10,
        "soc_spike_max": 1_800 * SEC,
        "hidden_charge_min_rise": 2,
        "soc_lag": 600 * SEC,
        "charge_merge_gap": 1_800 * SEC,
        "idle_power_max": 1.0,
        "link_tolerance": 600 * SEC,
        "boundary_lag": 600 * SEC,
        "outage_lag": 1_200 * SEC,
    }
    assert [int(f) for f in ChargeFlag] == [1, 2, 4, 8, 16, 32]


def points(*values, num=False, session=1, imported=False):
    """Samples at exact times (µs after T0, value); None is `unavailable`."""
    return tuple(
        Sample(
            T0 + t,
            next(SEQ),
            session,
            num=v if num else None,
            text=None if num else v,
            imported=imported,
        )
        for t, v in values
    )


def test_one_poll_lasts_a_second():
    """TRP-07: reports up to 1 s apart are one poll."""
    for apart, start in ((SEC, 0), (SEC + 1, SEC + 1)):
        v = VehicleInput(
            "a",
            charging_state=points((0, "connect_cable")),
            charging_power=points((apart, 0.5), num=True),
        )
        assert run([v]).segments[0].start_hi == T0 + start


def test_what_says_something_about_charging():
    """ENE-25.1: state and power always, the cable only when it is off."""
    v = vehicle(
        states=["charging", None, None, None],
        power=[None, 0, None, None],
        cable=[None, None, "on", "off"],
    )
    assert [(p.t, p.act) for p in charging_polls(v)] == [
        (at(0), Activity.CHARGING),
        (at(1), Activity.IDLE),
        (at(3), Activity.DISCONNECTED),
    ]


@pytest.mark.parametrize(
    ("states", "start", "end"),
    [
        (["connect_cable", "charging", "connect_cable"], (0, "poll"), (2, "poll")),
        (["unavailable", "charging", "unavailable"], (None, "open"), (None, "open")),
        (
            ["connect_cable", "connect_cable", "unavailable", "charging"],
            (1, "open"),
            (None, "open"),
        ),
        (
            ["charging", "unavailable", "connect_cable", "connect_cable"],
            (None, "open"),
            (2, "open"),
        ),
    ],
)
def test_bounds_across_unknown_polls(states, start, end):
    """TRP-11: the bound is the next known poll, `poll` only if adjacent."""
    (seg,) = run([vehicle(states=states)]).segments
    for n, basis, lo_hi, found in (
        (*start, seg.start_lo, seg.start_basis),
        (*end, seg.end_hi, seg.end_basis),
    ):
        assert (lo_hi, found) == (None if n is None else at(n), basis)


def test_bounds_need_a_continuous_observation():
    """TRP-07: 20 min apart at most, and no imported state beside it."""
    lag = 1_200 * SEC
    for apart, basis in ((lag, "poll"), (lag + 1, "open")):
        states = points((0, "connect_cable"), (apart, "charging"))
        (seg,) = run([VehicleInput("a", states)]).segments
        assert seg.start_basis == basis
    states = points((0, "connect_cable"), imported=True) + points((lag, "charging"))
    (seg,) = run([VehicleInput("a", states)]).segments
    assert seg.start_basis == "open" and not seg.flags


def test_merging_of_two_runs():
    """TRP-11: less than 30 min apart; which gap is one of the observation."""
    gap = 1_800 * SEC
    for apart, n in ((gap - 1, 1), (gap, 2)):
        states = points((0, "charging"), (SEC * 900, "ready_for_charging"))
        states += points((apart, "charging"))
        assert len(run([VehicleInput("a", states)]).segments) == n
    # A missing observation next to imported history is no gap of the recording.
    own = points((0, "charging"), (gap - 60 * SEC + 600 * SEC, "charging"))
    history = points((gap - 60 * SEC, "charging"), imported=True)
    (seg,) = run([VehicleInput("a", own + history)]).segments
    assert seg.flags == ChargeFlag.RECONSTRUCTED
    # The wallbox is silent while nothing changes: charging goes on, but only
    # without another state in between.
    for between, n in (((), 1), (((900 * SEC, "awaiting_start"),), 2)):
        status = points((0, "charging"), *between, (2 * gap, "charging"))
        assert len(run([], WallboxInput(status)).sessions) == n


def test_consolidated_after_a_day():
    """TRP-09: 24 h after the end, to the microsecond."""
    v = VehicleInput("a", points((0, "charging"), (300 * SEC, "connect_cable")))
    end = T0 + 300 * SEC + 86_400 * SEC
    for as_of, state in ((end - 1, "provisional"), (end, "consolidated")):
        assert evaluate_charging([v], None, as_of).segments[0].state == state


def test_soc_after_begins_at_the_lag():
    """TRP-10: a value from 10 min after the end on."""
    for early, value in ((1, (61, False)), (0, (60, False))):
        valid = points((600 * SEC - early, 60), (601 * SEC, 61), num=True)
        assert soc_after(valid, T0, ChargingParams()) == value


@pytest.mark.parametrize(
    ("soc", "spike"),
    [
        ([60, 70, 60], True),
        ([70, 60, 70], True),
        ([60, 69, 60], False),
        ([60, 70, 61], False),
        ([61, 70, 60], False),
        ([60, 70, 80], False),
    ],
)
def test_size_of_a_spike(soc, spike):
    """TRP-10: 10 points to both sides, in opposite directions."""
    valid, found = prepare_soc(series(soc, num=True), [])
    assert (len(valid), len(found)) == ((2, 1) if spike else (3, 0))


def test_time_of_a_spike():
    """TRP-10: neighbours at most 30 min apart, no charging between them."""
    end = 1_800 * SEC
    for late, spikes in ((0, 1), (1, 0)):
        samples = points((0, 60), (SEC * 900, 75), (end + late, 60), num=True)
        assert len(prepare_soc(samples, [])[1]) == spikes
    samples = points((0, 60), (SEC * 900, 75), (end, 60), num=True)
    for lo, hi, spikes in (
        (end, 2 * end, 0),
        (end + 1, 2 * end, 1),
        (-end, 0, 0),
        (-end, -1, 1),
    ):
        assert len(prepare_soc(samples, [(T0 + lo, T0 + hi)])[1]) == spikes


def test_hidden_charge_beside_a_known_one():
    """TRP-10: a rise that a known charge touches is explained by it."""
    for lo, hi, hidden in (
        (at(2), at(9), 0),
        (at(2) + 1, at(9), 1),
        (at(0), at(1), 0),
        (at(0), at(1) - 1, 1),
    ):
        stop = PublicStop(7, lo, hi, 1, 3)
        found = run([vehicle(soc=[50, 50, 53, 53], public_stops=(stop,))]).segments
        assert sum(s.kind == "hidden" for s in found) == hidden, (lo, hi)
    # From the last state before the charge until the first one after it.
    early = ["connect_cable", *[None] * 4, "charging", "connect_cable"]
    kinds = [
        [s.kind for s in run([vehicle(states=early, soc=soc)]).segments]
        for soc in ([None, 50, 53], [None] * 6 + [50, 53])
    ]
    assert kinds == [["reported"], ["reported"]]
    ongoing = run([vehicle(states=early[:6], soc=[None] * 8 + [50, 53])]).segments
    assert [s.kind for s in ongoing] == ["reported"]
    later = run([vehicle(states=early, soc=[None] * 8 + [50, 53])]).segments
    assert [s.kind for s in later] == ["reported", "hidden"]


def test_hidden_charge_from_imported_values():
    """TRP-13: reconstructed if one of its two values is imported."""
    for first, second, flags in ((0, 0, 0), (1, 0, 4), (0, 1, 4)):
        soc = points((0, 50), num=True, imported=bool(first))
        soc += points((300 * SEC, 55), num=True, imported=bool(second))
        (seg,) = run([VehicleInput("a", soc=soc)]).segments
        assert (seg.kind, seg.flags) == ("hidden", flags)


def test_type_and_power_of_a_charge():
    """TRP-11: only what was reported during the charge counts."""
    states = ["connect_cable", "charging", "charging", "charging", "connect_cable"]

    def one(**kw):
        (seg,) = run([vehicle(states=states, **kw)]).segments
        return seg

    for n, found in ((0, None), (1, "ac"), (2, "ac"), (3, "ac"), (4, None)):
        assert one(types=[None] * n + ["ac"]).charge_type == found, n
    assert one(types=[None, "ac", "other"]).charge_type == "ac"
    for types, flags in ((["dc", "ac", "ac"], 0), ([None, "ac", "dc"], 2)):
        seg = one(types=types)
        assert (seg.charge_type, seg.flags) == (None if flags else "ac", flags)
    for power, peak in (
        ([None, 7], 7),
        ([None, None, None, 7], 7),
        ([None, 7, 9, 8], 9),
        ([], None),
    ):
        assert one(power=power).peak_power_kw == peak
    # Unavailable during the charge, and another charge with more power.
    lost = VehicleInput(
        "a",
        series([*states, *states]),
        series([None, 7], num=True)
        + points((2 * STEP, None), num=True)
        + series([50], num=True, start=6),
    )
    assert [s.peak_power_kw for s in run([lost]).segments] == [7, 50]


def test_soc_of_a_charge():
    """TRP-11: up to the first known poll after it; no gain without a start."""
    states = ["charging", "unavailable", "connect_cable", "connect_cable"]
    (seg,) = run([vehicle(states=states, soc=[50, 51, 52, 53])]).segments
    assert (seg.soc_start, seg.soc_end) == (50, 52)
    (seg,) = run([vehicle(states=states, soc=[None, 51])]).segments
    assert (seg.soc_start, seg.soc_end, seg.soc_gain) == (None, 51, None)
    # An old, higher value does not count if the last charging poll has its own
    # up to 1 s later.
    end = 1_200 * SEC
    states = points((0, "connect_cable"), (end, "charging"))
    states += points((end + 300 * SEC, "connect_cable"))
    for late, soc_end in ((SEC, 66), (SEC + 1, 76)):
        soc = points((0, 76), (end + late, 66), num=True)
        (seg,) = run([VehicleInput("a", states, soc=soc)]).segments
        assert seg.soc_end == soc_end, late


def test_charge_observed_again_after_an_outage():
    """TRP-11: two charging observations with a gap end no charge in between."""
    state = points((0, "charging"), (2_400 * SEC, "charging"))
    state += points((2_700 * SEC, "connect_cable"))
    soc = points((0, 50), (2_400 * SEC, 60), (2_700 * SEC, 61), num=True)
    first, second = run([VehicleInput("a", state, soc=soc)]).segments
    # 60 belongs to the second charge; counted for both it would be there twice.
    assert (first.soc_end, second.soc_end) == (50, 61)


def test_report_right_after_an_outage():
    """TRP-12: from the outage until 20 min after it a report proves no time."""
    lag = 1_200 * SEC
    online = points((0, "on"), (600 * SEC, "off"), (900 * SEC, "on"))
    for t, known in (
        (600 * SEC - 1, True),
        (600 * SEC, False),
        (900 * SEC + lag, False),
        (900 * SEC + lag + 1, True),
    ):
        status = points((0, "disconnected"), (t, "charging"))
        (sess,) = run([], WallboxInput(status, online=online)).sessions
        assert sess.connected_at == (T0 + t if known else None), t


def test_plug_in_time():
    """TRP-12: seen without a gap, or by the reset of the session energy."""
    status = points((0, "unavailable"), (300 * SEC, "disconnected"))
    status += points((600 * SEC, "charging"))
    assert run([], WallboxInput(status)).sessions[0].connected_at == T0 + 600 * SEC

    def reset(t, value=0, **kw):
        status = points((0, "awaiting_start"), (600 * SEC, "charging"))
        energy = points((t - 300 * SEC, 5), num=True, **kw)
        energy += points((t, value), num=True)
        (sess,) = run([], WallboxInput(status, session_energy=energy)).sessions
        return None if sess.connected_at is None else sess.connected_at - T0

    # Only during the observation before the first charging report.
    for t, found in ((-1, None), (0, 0), (600 * SEC, 600 * SEC), (601 * SEC, None)):
        assert reset(t) == found
    assert reset(0, value=5) is None
    assert reset(0, imported=True) is None


def test_session_from_imported_history():
    """TRP-13: a single imported report is enough."""
    status = points((0, "charging"), imported=True)
    (sess,) = run([], WallboxInput(status)).sessions
    assert sess.flags == ChargeFlag.RECONSTRUCTED | ChargeFlag.UNBOUNDED_START


def test_tolerance_of_the_link():
    """TRP-12: at most 10 min between the charge and the session."""
    lag = 600 * SEC
    for start, near in ((lag, True), (lag + 1, False), (-lag, True), (-lag - 1, False)):
        v = VehicleInput("a", points((start - SEC * 60, "connect_cable"),
                                     (start, "charging"),
                                     (start + 60 * SEC, "connect_cable")))  # fmt: skip
        wb = WallboxInput(points((-60 * SEC, "disconnected"), (0, "charging"),
                                 (60 * SEC, "disconnected")))  # fmt: skip
        assert (run([v], wb).sessions[0].link != "none") is near, start


def test_a_charge_of_two_sessions_is_ambiguous():
    """TRP-12: each session has one candidate, but both the same."""
    # The bounds of both sessions fit the charge, so only the count decides.
    status = [*[None] * 2, "charging", "disconnected", "charging", "disconnected"]
    states = ["connect_cable", *[None] * 2, "charging", *[None] * 3, "connect_cable"]
    res = run([vehicle(states=states)], WallboxInput(series(status)))
    assert [s.link for s in res.sessions] == ["ambiguous"] * 2
    assert res.segments[0].site == "unknown"


def test_link_takes_the_narrower_bounds():
    """TRP-12: intersection of both sides; another charge stays elsewhere."""
    v = vehicle(
        states=["connect_cable", None, "charging", None, "connect_cable"]
        + [None, "connect_cable", "charging", *["connect_cable"] * 6]
    )
    wb = WallboxInput(
        points((0, "disconnected"), (STEP + 5, "disconnected"))
        + points((2 * STEP + 5, "charging"), (3 * STEP, "disconnected")),
        online=points((0, "on")),
    )
    res = run([v], wb)
    first, second = res.segments
    assert (first.start_lo, first.start_hi) == (at(1) + 5, at(2))
    assert (first.end_lo, first.end_hi) == (at(2) + 5, at(3))
    assert (first.site, second.site) == ("wallbox", "elsewhere")
    assert [s.link for s in res.sessions] == ["linked"]


def test_elsewhere_to_the_microsecond():
    """TRP-11, F-32: observed from the first to the last charging report."""
    lag = 1_200 * SEC

    def site(online, last, status="disconnected"):
        v = VehicleInput("a", points((0, "charging"), (600 * SEC, "charging"),
                                     (last, "connect_cable")))  # fmt: skip
        wb = WallboxInput(points((-SEC, status)), online=points((online, "on")))
        return run([v], wb).segments[0].site

    assert site(0, 600 * SEC + lag) == "elsewhere"
    assert site(1, 600 * SEC + lag) == "unknown"
    assert site(0, 600 * SEC + lag - 1) == "unknown"
    # A charge of a single report, observed at this instant only.
    v = VehicleInput("a", points((0, "charging"), (lag, "connect_cable")))
    wb = WallboxInput(points((-SEC, "disconnected")), online=points((0, "on")))
    assert run([v], wb).segments[0].site == "elsewhere"
    wb = replace(wb, status=points((-2 * SEC, "disconnected")))
    # A power without a value ends the observation, an imported one does not.
    for imported, found in ((False, "unknown"), (True, "elsewhere")):
        power = points((-SEC // 2, None), num=True, imported=imported)
        assert run([v], replace(wb, power=power)).segments[0].site == found


def test_movement_while_charging():
    """TRP-11: from 10 min after the start until before the last report."""
    states = points(*((n * 300 * SEC, "charging") for n in range(6)))
    end = 1_500 * SEC
    for times, found in (
        ((600 * SEC,), None),
        ((600 * SEC + 1,), (600 * SEC + 1, 600 * SEC + 1)),
        ((end - 1, 700 * SEC), (700 * SEC, end - 1)),
        ((end,), None),
    ):
        increases = tuple(T0 + t for t in times)
        v = VehicleInput("a", states, odometer_increases=increases)
        findings = [(f.at_lo - T0, f.at_hi - T0) for f in run([v]).findings]
        assert findings == ([] if found is None else [found])


def test_order_of_the_findings():
    """By vehicle, then by time."""
    late = VehicleInput("a", soc=points((SEC * 900, 60), (SEC * 901, 80),
                                        (SEC * 902, 60), num=True))  # fmt: skip
    early = VehicleInput("b", soc=points((0, 60), (SEC, 80), (2 * SEC, 60), num=True))
    assert [f.vehicle_id for f in run([early, late]).findings] == ["a", "b"]
