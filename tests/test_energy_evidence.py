"""What the evaluation stores for the energy balance (ANA-08.1): the evidence
parts of T-ENE-01, T-ENE-07, T-ENE-08, T-ENE-16 and T-ANA-07.

All data is synthetic. Bands and limits as numbers belong to `test_balance.py`.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from custom_components.skoda_analytics.charging import (
    ChargingParams,
    ChargingSegment,
    Sample,
    VehicleInput,
    WallboxSession,
)
from custom_components.skoda_analytics.db import Database
from custom_components.skoda_analytics.energy_evidence import (
    PreviousSession,
    Thermometer,
    Track,
    _charge,
    charge_order,
    charge_park,
    convert,
    departure,
    parked,
    segment_order,
    session_evidence,
    soc_start,
    temperature,
)
from custom_components.skoda_analytics.evidence import read_input_state
from custom_components.skoda_analytics.publication import invalidate, invalidate_imports
from custom_components.skoda_analytics.segments import Segment
from custom_components.skoda_analytics.validation import Trip

from .synthetic_polls import (
    CAR,
    MIN,
    ROLES,
    WALLBOX,
    Story,
    data_set,
    evaluate,
    store,
)
from .test_bounded import _run, _Runtime

SEC = 1_000_000
MS = 1_000
HOUR = 60
CP = ChargingParams()


def us(minute: float, more: int = 0) -> int:
    return round(minute * MIN) + more


def series(*points: tuple, session: int = 1, imported: bool = False) -> list[Sample]:
    """Samples (µs, value); a text is a state, None is `unavailable`."""
    return [
        Sample(
            at,
            n,
            session,
            value if isinstance(value, int | float) else None,
            value if isinstance(value, str) else None,
            imported,
        )
        for n, (at, value) in enumerate(points)
    ]


def trip(
    first: int, last: int, at: int | None = None, end: int | None = None
) -> Segment:
    """A trip with increases from `first` to `last` and a departure at `at`."""
    end, at_hi = last if end is None else end, at or first
    return Segment(
        CAR, "candidate_trip", "consolidated", "own", "km", 1000.0, 1020.0,
        at_hi - 10 * MIN, at_hi, "open", end - 10 * MIN, end, "first_poll",
        0, first, last, at, {},
    )  # fmt: skip


def charge(start: int, end: int, **changes: Any) -> ChargingSegment:
    base = ChargingSegment(CAR, "s:1", "reported", "consolidated", 1, "poll")
    bounds = {"start_lo": start - 5 * MIN, "start_hi": start}
    bounds |= {"end_lo": end, "end_hi": end + 5 * MIN}
    return replace(base, **(bounds | changes))


# ---------------------------------------------------------------- anchors


@pytest.mark.parametrize(
    ("report", "changes", "kind", "soc", "at_report", "published"),
    [
        # The SoC comes a moment after the report, at the latest after 1 s.
        (us(40), [(us(40, 40 * MS), 78)], "soc", 78, None, 78),
        (us(40), [(us(40, SEC), 78)], "soc", 78, None, 78),
        (us(40), [(us(40, SEC + 1), 78)], "range", 78, 80, 80),
        # What the poll of the report says is no value before it.
        (us(40), [(us(40, -SEC), 78)], "soc", 78, None, 78),
        (us(40), [(us(40, -SEC - 1), 78)], "range", 78, 78, 78),
        # Two values in the poll: the last one.
        (us(40), [(us(40), 79), (us(40, 40 * MS), 78)], "soc", 78, None, 78),
        # Unchanged at the report, but lower before the first increase.
        (us(42), [(us(42, 40 * MS), 80), (us(52), 79)], "range", 79, 80, 80),
        (us(42), [(us(30), 77), (us(42), 77)], "range", 77, 77, 77),
        # No report; the poll of the first increase is no longer before it.
        (None, [(us(60, -SEC - 1), 79)], "none", 79, None, 79),
        (None, [(us(60, -SEC), 79)], "none", 80, None, 80),
        (None, [(us(60, -40 * MS), 79)], "none", 80, None, 80),
    ],
)
def test_departure(
    report: int | None,
    changes: list,
    kind: str,
    soc: int,
    at_report: Any,
    published: int,
) -> None:
    """T-ENE-01: ENE-23.1, 23.2, the last SoC of the poll of the report."""
    found = departure(series((0, 80), *changes), trip(us(60), us(80), report))
    assert (found["kind"], found["soc"][1]) == (kind, soc)
    assert (found.get("report") or [None, None])[1] == at_report
    assert soc_start(found) == published
    # Nothing before: no anchor instead of a later value (23.10).
    late = departure(series((us(61), 70)), trip(us(60), us(80), report))
    assert late["soc"] is None and soc_start(late) is None


def test_departure_after_a_charge() -> None:
    """T-ENE-01: ENE-23.2: a value from during the charge is no anchor."""
    seg, end = trip(us(60), us(80)), us(50)
    for shift, soc in ((0, None), (SEC, None), (SEC + 1, 79)):
        values = series((0, 80), (end + shift, 79))
        found = departure(values, seg, charged=end)
        assert (found["kind"], soc_start(found)) == ("none", soc), shift
    # Imported history holds changes only: the value still holds.
    assert soc_start(departure(series((0, 80), imported=True), seg, end)) == 80


def test_departure_and_charges_of_a_recording() -> None:
    """T-ENE-01: ENE-23.2: only what was charged before the trip counts."""

    def day(leaves: int, *charges: tuple[int, int], **box: Any) -> dict:
        """Charges from and to the minute; the mileage rises at `leaves`."""
        story = Story(400, **(WALLBOX if box else {})).at(20, km=1010.0, soc=60)
        for start, end in charges:
            story.at(start, state="charging", power=11.0, cable="on", soc=62)
            story.at(end, state="connect_cable", power=0.0, cable="off", soc=64)
        story.at(leaves, km=1020.0)
        story.at(max(charges)[1] + 60, soc=55)
        for minute, state in box.items():
            story.at(float(minute[1:]), box=state)
        *_, (last, _) = evaluate(story).segments
        return last.evidence["energy"]["departure"]

    # The poll after the charge has the mileage: nothing seen before it.
    assert day(150, (100, 150))["soc"] is None
    assert day(155, (100, 150))["soc"] == [us(150, 40 * MS), 64]
    # The mileage rises while the vehicle still reports charging.
    assert day(150, (100, 160))["soc"] is None
    # The latest charge counts.
    assert day(200, (100, 120), (160, 200))["soc"] is None
    # A charge that begins in the poll of the mileage follows the departure,
    # even if the wallbox reported it a little earlier.
    assert day(100, (100, 150))["soc"] == [us(95, 40 * MS), 60]
    box = {"m98": "charging", "m149": "completed", "m150": "disconnected"}
    assert day(100, (100, 150), **box)["soc"] == [us(95, 40 * MS), 60]


@pytest.mark.parametrize(
    ("off", "kind", "soc"),
    [
        (95, "soc", 77),  # off before the poll that lowers the SoC
        (100, "none", 76),  # on until then: the change can come from it
        (105, "none", 76),
    ],
)
def test_climate_before_the_departure(off: int, kind: str, soc: int) -> None:
    """T-ENE-01: ENE-23.1, 23.2, 24.1: no change by climate is a departure."""
    story = Story(200).at(20, km=1010.0)
    story.at(85, climate="heating").at(off, climate="off")
    story.at(100, soc=77).at(110, soc=76).at(115, km=1020.0, soc=70)
    first, second = (s.evidence["energy"] for s, _ in evaluate(story).segments)
    found = second["departure"]
    assert (found["kind"], found["soc"][1]) == (kind, soc)
    # The parking before has all of it, also what follows the change.
    assert first["park"]["climate"] == [[us(80), us(off)]]


def test_parked() -> None:
    """T-ENE-01: ENE-23.3, from `soc_lag` on and before what follows."""
    seg = trip(us(40), us(70))
    valid = series((us(70), 63), (us(80), 60), (us(90), 59))

    def value(following: list = (), charges: list = (), soc: list = valid) -> Any:
        found = parked(soc, seg, following, charges, CP)
        return None if found is None else found[1]

    for shift, expected in ((-1, 59), (0, 60), (1, 60)):
        moved = [valid[0], replace(valid[1], t=us(80, shift)), valid[2]]
        assert value(soc=moved) == expected, shift
    # A departure or charge: its poll is not before it.
    for shift, expected in ((SEC, None), (SEC + 1, 60)):
        at = us(80, shift)
        assert value([trip(at, us(200))]) == expected, shift
        assert value([trip(us(95), us(200), at)]) == expected, shift
        assert value(charges=[charge(at, us(200))]) == expected, shift
        hidden = charge(at, us(75), kind="hidden", end_hi=at)
        assert value(charges=[hidden]) == expected, shift
    # The earlier one counts.
    both = [trip(us(79), us(200))], [charge(us(95), us(200))]
    assert value(*both) is None and value(both[0]) is None
    # A charge from before the end of the trip bounds nothing, a public one is
    # inside the trip; one reported before the late last increase follows it.
    assert value(charges=[charge(us(60), us(65))]) == 60
    assert value(charges=[charge(us(60, 1), us(65))]) is None
    assert value(charges=[charge(us(75), us(76), kind="imported_public")]) == 60
    assert value(soc=valid[:1]) is None


@pytest.mark.parametrize("late", [0, 1, 2, 3, 4])
def test_late_display(late: int) -> None:
    """T-ENE-16: ENE-23.3, 23.11: what shows up at the next departure stays apart."""
    story = Story(300).drive(30, 70)  # ends at 50
    story.at(170, soc=70 - late, range=200).at(180, km=1040, soc=66)
    (first, _), (second, soc) = evaluate(story).segments
    energy = first.evidence["energy"]
    assert energy["parked"] == [us(60, 40 * MS), 70]
    begin = second.evidence["energy"]["departure"]
    assert (begin["kind"], begin["soc"][1]) == (("soc" if late else "range"), 70 - late)
    assert soc["soc_start"] == 70 - late
    # The newest trip has its parked value, but nothing follows it.
    assert second.evidence["energy"]["parked"] == [us(190, 40 * MS), 66]
    assert energy["park"] == {"climate": [], "blind": [], "gaps": []}


def test_charge_anchors() -> None:
    """T-ENE-01: ENE-23.4 to 23.6, 23.9: q0, q1, q2, the last SoC, the limit."""
    c = charge(us(100), us(130), peak_power_kw=11.0, vehicle_bounds=(1, 2, 3, None))
    points = [(us(95), 60), (us(100, 40 * MS), 63), (us(110), 62), (us(130, SEC), 70)]
    valid = series((0, 64), *points, (us(130, SEC + 1), 71))
    end = us(130, SEC)
    limits = series((0, 90), (end, 80), (end + 1, 85), (us(136), 100))

    def of(trip_end: int | None = None, c: ChargingSegment = c) -> dict:
        return _charge(c, valid, limits, trip_end, CP)

    assert of() == {
        "q0": [us(95), 60],
        "q1": [us(100, 40 * MS), 63],
        "q2": None,
        "last": [us(130, SEC), 70],
        "start": [1, 2],  # of the vehicle, before the link
        "end": [3, None],
        "peak": 11.0,
        "limit": 80,
    }
    # Unsettled: q1 less than `soc_lag` after the end of the trip before.
    q1 = us(100, 40 * MS)
    for early, q2 in ((-1, None), (0, None), (1, [us(110), 62])):
        assert of(q1 - 10 * MIN + early)["q2"] == q2, early
    assert of(us(125))["q2"] is None  # no value late enough while charging
    # The poll of the start is during the charge, from 1 s before it.
    for early, q0, value in ((SEC, 60, 63), (SEC + 1, 63, 62)):
        found = of(c=replace(c, start_hi=q1 + early))
        assert (found["q0"][1], found["q1"][1]) == (q0, value), early
    # The wallbox starts just after a poll that did not see the charge yet: its
    # value is the last one before, however close the start is.
    for early in (0, 1, SEC, SEC + 1):
        box = replace(c, start_hi=q1 + early, vehicle_bounds=(1, us(110), 3, None))
        found = of(c=box)
        assert (found["q0"], found["q1"]) == ([q1, 63], [us(110), 62]), early
    hidden = of(c=replace(c, kind="hidden", end_hi=us(136)))
    assert hidden["q0"] == [us(95), 60] and hidden["limit"] == 100
    assert (hidden["q1"], hidden["q2"], hidden["last"]) == (None, None, None)
    # Nothing reported: nothing instead of a value from elsewhere.
    empty = _charge(replace(c, vehicle_bounds=None), [], [], us(99), CP)
    assert (empty["q0"], empty["q1"], empty["limit"]) == (None, None, None)
    assert empty["end"] == [us(130), us(135)]


def test_anchors_belong_to_the_neighbours() -> None:
    """T-ENE-01: ENE-23.3, 23.4, 24.1: which trip a rest or a charge follows."""
    lost = dict.fromkeys(("state", "power", "cable"))
    story = Story(400).drive(30, 70).at(55, soc=None).at(100, **lost)
    story.at(130, soc=68, km=None)
    story.at(145, km=1030.0).at(150, km=1040.0, soc=64).charge(155, 68, box=False)
    outcome = evaluate(story)
    first, second = (s.evidence["energy"] for s, _ in outcome.segments)
    # The first SoC after the rest is already the one of the next departure.
    assert second["departure"] == {"kind": "soc", "soc": [us(130, 40 * MS), 68]}
    assert first["parked"] is None
    # The watch of the trip begins at the last mileage before; the SoC of its
    # gap is that of the departure, not the older one of that moment.
    (gap, *_) = second["trip"]["gaps"]
    assert (gap[0], gap[4]) == (us(125), 68)
    # The charge follows the second trip by less than `soc_lag`.
    energy = outcome.charges[0].evidence["energy"]
    assert energy["q1"] == [us(155, 40 * MS), 64]
    assert energy["q2"] == [us(160, 40 * MS), 65]


def test_order_and_begin_of_a_parking() -> None:
    """ANA-08.2: a trip comes before a charge that begins at the same time; a
    hidden charge is over at its second SoC value."""
    assert segment_order(5, 1000.0) < charge_order(5, "s:1") < segment_order(6, 0.0)
    assert charge_park("hidden", 1, 5) == 5
    assert charge_park("hidden", 1, None) == 1 == charge_park("reported", 1, 5)


def test_no_quarantined_value_is_an_anchor() -> None:
    """T-ENE-01: ENE-23.8, a spike just when the parked value is read."""
    story = Story(200).drive(30, 70)
    story.at(60, soc=95).at(65, soc=70)
    outcome = evaluate(story)
    assert [f[1] for f in outcome.findings] == ["soc_spike"]
    ((seg, _),) = outcome.segments
    assert seg.evidence["energy"]["parked"] == [us(65, 40 * MS), 70]
    assert not outcome.charges
    assert "energy" not in str(outcome.findings) and "95" not in str(outcome.findings)


# ----------------------------------------------- climate control, charging


def polled(*changes: tuple, end: int = 400, step: int = 5) -> list[Sample]:
    """States by poll: (minute, state); None is `unavailable`, "" no report."""
    result, state, todo = [], None, sorted(changes, key=lambda c: c[0])
    for minute in range(0, end + 1, step):
        while todo and todo[0][0] <= minute:
            state = todo.pop(0)[1]
        if state != "":
            result.append((us(minute), state))
    return series(*result)


def track(
    states: list[Sample] = (), climate: list[Sample] = (), soc: list = (), **kw: Any
) -> Track:
    v = VehicleInput(CAR, charging_state=tuple(states), **kw)
    return Track(v, climate, soc, us(400))


@pytest.mark.parametrize(
    ("states", "window", "on", "blind"),
    [
        ([(0, "off")], (50, 300), [], []),
        # On from the last `off` before to the first one after.
        ([(0, "off"), (100, "heat_cool"), (130, "off")], (50, 300), [(95, 130)], []),
        # `unavailable` does not end it, and hides at most `charge_gap_max`.
        (
            [(0, "off"), (100, "cool"), (105, None), (130, "off")],
            (50, 300),
            [(95, 130)],
            [],
        ),
        ([(0, "off"), (100, None), (125, "off")], (50, 300), [], []),
        ([(0, "off"), (100, None), (130, "off")], (50, 300), [], [(95, 130)]),
        ([(0, "off"), (100, ""), (130, "off")], (50, 300), [], [(95, 130)]),
        # Only the part inside the watch counts, 30 min are not enough.
        ([(0, "off"), (100, None), (130, "off")], (100, 300), [], []),
        ([(0, "off"), (100, None), (130, "off")], (99, 300), [], [(99, 130)]),
        ([(0, "off"), (100, None), (130, "off")], (50, 125), [], []),
        ([(0, "off"), (100, "cool")], (50, 300), [(95, 300)], []),
        ([(0, "off"), (100, "cool"), (130, "off")], (110, 120), [(110, 120)], []),
        ([(0, "off"), (100, "cool"), (130, "off")], (130, 300), [], []),
        ([(0, "off"), (100, "cool"), (130, "off")], (110, 110), [], []),
        # A single `off` in between: one part.
        (
            [(0, "off"), (100, "cool"), (110, "off"), (115, "cool"), (125, "off")],
            (50, 300),
            [(95, 125)],
            [],
        ),
        # Never reported, or only later: not observed.
        ([], (50, 300), [], [(50, 300)]),
        (
            [(0, None), (200, "cool"), (220, "off")],
            (50, 300),
            [(200, 220)],
            [(50, 200)],
        ),
    ],
)
def test_climate_control(states: list, window: tuple, on: list, blind: list) -> None:
    """T-ENE-01: ENE-24.3, ANA-08.2, for polls every 5 min."""
    found = track(climate=polled(*states)).watch(us(window[0]), us(window[1]))
    assert found["climate"] == [[us(a), us(b)] for a, b in on]
    assert found["blind"] == [[us(a), us(b)] for a, b in blind]


def test_climate_control_without_observation() -> None:
    """T-ENE-01: ENE-24.3: 30 min to the microsecond, restart, history, silence."""
    for length, listed in ((30 * MIN - 1, 0), (30 * MIN, 0), (30 * MIN + 1, 1)):
        points = series((0, "off"), (us(20), "off")) + series(
            (us(20) + length, "off"), session=2
        )
        assert len(track(climate=points).watch(0, us(20) + length)["blind"]) == listed
    # Imported states are no observation, but one other than `off` counts.
    history = series((us(10), "off"), (us(20), "cool"), (us(35), "off"), imported=True)
    found = track(climate=history).watch(0, us(100))
    assert found["climate"] == [[us(10), us(35)]] and found["blind"] == [[0, us(100)]]
    # A state long after the end does not reach back into a closed parking.
    for hours, reaches in ((22, True), (22.1, False)):
        late = series((0, "off"), (us(5), None), (us(60 + hours * 60), "cool"))
        assert bool(track(climate=late).watch(0, us(60))["climate"]) == reaches


GAP = [(0, "connect_cable"), (100, "")]


@pytest.mark.parametrize("change", [-1, 0, 1, None])
@pytest.mark.parametrize("length", [us(30, -1), us(30), us(30, 1)])
@pytest.mark.parametrize("before", ["connect_cable", "charging"])
@pytest.mark.parametrize("after", ["ready_for_charging", "charging"])
def test_gap_in_the_charging_state(
    change: int | None, length: int, before: str, after: str
) -> None:
    """T-ENE-07: ENE-25.1 to 25.3: which gaps count as observed."""
    a, b = us(100), us(100) + length
    states = series((us(90), before), (a, before), (b, after), (b + us(5), after))
    soc = [(a, 60)] if change is None else [(a, 60), (b, 60 + change)]
    gaps = track(states, soc=series(*soc)).watch(us(90), us(300))["gaps"]
    gap = [a, b, before == "charging", after == "charging", 60]
    gap.append(None if change is None else 60 + change)
    excluded = (
        length <= us(30)
        and (before, after) == ("connect_cable", "ready_for_charging")
        and change in (-1, 0)
    )
    # The last state is old at the end of the data: one more open gap.
    assert gaps[-1][0] == b + us(5) and gaps[-1][3] is None
    assert gaps[:-1] == ([] if excluded else [gap])


def test_what_observes_charging() -> None:
    """T-ENE-07: ENE-25.1: continuous reports, and which role says something."""
    idle = polled((0, "connect_cable"))
    soc = polled((0, 60))
    soc = [replace(s, num=60.0) for s in soc]

    def gaps(states: list, lo: int = 50, hi: int = 300, **kw: Any) -> list:
        return track(states, soc=soc, **kw).watch(us(lo), us(hi))["gaps"]

    assert gaps(idle) == []
    # `unavailable` ends the observation, another role may continue it.
    broken = polled((0, "connect_cable"), (100, None), (140, "connect_cable"))
    assert gaps(broken) == [[us(95), us(140), False, False, 60, 60]]
    power = tuple(polled((0, 0)))
    assert gaps(broken, charging_power=power) == []
    # A connected cable alone says nothing, an unplugged one does.
    assert gaps(broken, charging_cable=tuple(polled((0, "off")))) == []
    assert gaps(broken, charging_cable=tuple(polled((0, "on")))) == gaps(broken)
    assert gaps(idle, charging_cable=tuple(polled((0, "on"), step=7))) == []
    # Imported history is no observation, a new session interrupts one.
    history = series((0, "connect_cable"), (us(200), "connect_cable"), imported=True)
    assert [g[:2] for g in gaps(history)][0] == [us(50), us(200)]
    # Cut to the watch: the rest belongs to the next one. A sliver between two
    # entities of a poll is no gap.
    assert gaps(broken, 100, 120) == [[us(100), us(120), False, None, 60, 60]]
    assert gaps(broken, 50, 95) == [] == gaps(broken, 140, 300)
    sliver = track(broken, soc=soc)
    assert sliver.watch(us(50), us(95, SEC))["gaps"] == []
    assert len(sliver.watch(us(50), us(95, SEC + 1))["gaps"]) == 1
    # No state at all: nothing is known at either end.
    assert gaps([]) == [[us(50), us(300), None, None, 60, 60]]


def test_soc_at_the_ends_of_a_gap() -> None:
    """T-ENE-07: ENE-25.2: the poll at the begin counts, a known SoC beyond."""
    a, b = us(100), us(200)
    states = series((us(90), "charging"), (a, "charging"), (b, "connect_cable"))
    late = series((us(90), 62), (a + SEC, 61), (a + SEC + 1, 60), (b, 55))
    found = track(states, soc=late)
    assert found.watch(us(90), us(300))["gaps"][0][4:] == [61, 55]
    for shift, first, last in ((0, 61, 55), (SEC, 60, 55), (SEC + 1, 99, 98)):
        # The watch begins later, or ends earlier, than the gap.
        (gap, *_) = found.watch(a + shift, us(150), 99, None)["gaps"]
        assert gap[4] == first, shift
        (*_, gap) = found.watch(us(90), b - shift, None, 98)["gaps"]
        assert (gap[3], gap[5]) == (None if shift > SEC else False, last), shift


def test_end_of_the_recording() -> None:
    """T-ENE-07: ENE-25.1: 20 min without a report at the end are observed."""
    for early, state, before in ((0, "charging", None), (1, "charging", True),
                                 (1, "connect_cable", False)):  # fmt: skip
        last = us(400) - CP.obs_max_interval - early
        found = track(series((last - 1, state), (last, state)), soc=series((0, 60)))
        gaps = found.watch(last, us(400))["gaps"]
        expected = [[last, us(400), before, None, 60, None]]
        assert gaps == (expected if early else []), (early, state)


def test_soc_after_a_gap() -> None:
    """T-ENE-07: ENE-25.2: the next SoC, not the old one, within a day."""
    states = polled((0, "connect_cable"), (100, ""), (200, "connect_cable"))

    def after(*soc: tuple, imported: bool = False) -> int | None:
        points = series((us(95), 60), *soc, imported=imported)
        (gap,) = track(states, soc=points).watch(us(50), us(300))["gaps"]
        return gap[5]

    assert after((us(200, -SEC), 61)) == 61
    assert after((us(200, -SEC - 1), 61), (us(210), 62)) == 62
    assert after((us(200, -SEC // 2), 61), (us(210), 62)) == 61
    assert after((us(200 + 22 * HOUR), 61)) == 61
    assert after((us(200 + 22 * HOUR, 1), 61)) is None
    # History holds changes only: the last value still holds.
    assert after((us(150), 61), (us(210), 55), imported=True) == 61


def test_outage_that_begins_while_charging() -> None:
    """T-ENE-07: ENE-23.6, 25.3: 4 h without data, the same SoC afterwards."""
    story = Story(700).drive(30, 60).charge(100, 66, box=False).down(112, 352)
    story.at(120, soc=62).drive(400, 58)
    outcome = evaluate(story)
    (c,) = outcome.charges
    energy = c.evidence["energy"]
    assert energy["end"] == [us(110), us(355)]
    assert energy["last"] == [us(110, 40 * MS), 62]
    (gap,) = energy["park"]["gaps"]
    assert gap[:5] == [us(110), us(355), True, False, 62]
    # The trips beside it carry nothing of it.
    for seg, _ in outcome.segments:
        assert seg.evidence["energy"]["trip"]["gaps"] == []


def test_imported_trips() -> None:
    """T-ENE-07: ENE-23.7, 25.2, 25.5: an app trip has the SoC of the app."""
    story = Story(300, outside=4.0).at(0, soc=50).drive(100, 45)
    trips = [
        Trip(1, us(-900), us(-860), 900, 940, 40, soc_start=80, soc_end=72),
        Trip(2, us(-600), us(-500), 940, 1000, 60, soc_start=71, soc_end=90,
             public_stops=1, public_soc_gain=30),
    ]  # fmt: skip
    story.trips = trips
    outcome = evaluate(story)
    app = [s.evidence["energy"] for s, _ in outcome.segments if s.source == "myskoda"]
    own = next(s.evidence["energy"] for s, _ in outcome.segments if s.source == "own")
    assert [e["departure"] for e in app] == [
        {"kind": "app", "soc": [us(-900), 80]},
        {"kind": "app", "soc": [us(-600), 71]},
    ]
    assert [e["parked"] for e in app] == [[us(-860), 72], [us(-500), 90]]
    unknown = [None, None]
    assert [e["trip"]["gaps"] for e in app] == [
        [[us(-900), us(-859), *unknown, 80, 72]],
        [[us(-600), us(-499), *unknown, 71, 90]],
    ]
    # T-ENE-30: ENE-42.1: readings only of what was observed.
    assert not any("readings" in e for e in app)
    assert own["readings"][-1][1] == 1020 and len(own["readings"]) > 1
    # The parking between them, and the one up to the first own trip.
    assert app[0]["park"]["gaps"] == [[us(-860), us(-599), *unknown, 72, 71]]
    assert app[1]["park"]["gaps"] == [[us(-500), 0, None, False, 90, 50]]
    # Never observed: climate control unknown, no temperature.
    assert app[0]["park"]["blind"] == [[us(-860), us(-599)]]
    assert app[0]["temp"] is None and own["temp"] == [0, 4.0]
    assert own["trip"]["gaps"] == [] == own["park"]["gaps"]
    (public,) = outcome.charges
    assert public.kind == "imported_public" and "energy" not in public.evidence


def test_watch_of_a_trip_after_silence() -> None:
    """T-ENE-07: ENE-24.1, 24.3: a trip during an outage holds the outage."""
    story = Story(600).drive(30, 70).down(100, 220).at(150, km=1050, soc=66)
    segments = [s for s, _ in evaluate(story).segments]
    first, second = (s.evidence["energy"] for s in segments)
    assert segments[1].cls == "combined_segment"
    gap = [us(95), us(220), False, False, 70, 66]
    # At most 2 h before the first increase; the parking has all of it.
    assert second["trip"]["gaps"] == [[us(100), *gap[1:]]]
    assert second["trip"]["blind"] == [[us(100), us(220)]]
    assert first["park"]["gaps"] == [gap] and first["park"]["blind"] == [gap[:2]]
    assert first["trip"] == {"climate": [], "blind": [], "gaps": []}


# ---------------------------------------------------------------- wallbox


def session(start: int, end: int | None, start_lo: int | None = None) -> WallboxSession:
    lo = start - 5 * MIN if start_lo is None else start_lo
    last = start + 30 * MIN if end is None else end - 5 * MIN
    return WallboxSession(f"s:{start}", "consolidated", 1, lo, start, last, end)


ALWAYS = [(-(2**60), 2**60)]
S = 1 / 60  # a second in minutes


@pytest.mark.parametrize(
    ("energy", "reset", "first", "high"),
    [
        # Reset at plug-in long before, between the bounds, and after the start.
        ([(10, 9), (50, 0), (110, 1), (120, 2)], True, (50, 0), (120, 2)),
        ([(10, 9), (97, 0), (110, 1), (120, 2)], True, (97, 0), (120, 2)),
        ([(10, 9), (104, 0.1), (110, 1), (120, 2)], True, (104, 0), (120, 2)),
        # Continues from the value before.
        ([(10, 12), (110, 13), (120, 14)], False, (10, 12), (120, 14)),
        # The first report of the highest value, also if it is repeated.
        ([(10, 12), (110, 13), (115, 13), (129, 13)], False, (10, 12), (110, 13)),
        # The last step comes after the end, the next plug-in resets.
        ([(10, 12), (110, 13), (140, 14), (200, 0)], False, (10, 12), (140, 14)),
        ([(10, 12), (200, 0), (210, 0.5)], False, (10, 12), (95, 12)),
        ([(10, 12), (110, 13), (125, 0.5)], False, (10, 12), (110, 13)),
        ([(10, 12), (110, 13), (115, 13), (120, 14)], False, (10, 12), (120, 14)),
        # Without a rise the reset may come until the end.
        ([(10, 12), (130, 0), (131, 1)], True, (130, 0), (131, 1)),
        ([(10, 12), (131, 0), (132, 1)], False, (10, 12), (95, 12)),
        # A late last step of the session before, then the reset at the start.
        ([(10, 12), (96, 13), (100 + S, 0), (110, 1)], True, (100 + S, 0), (110, 1)),
        ([(10, 12), (96, 13), (100 + 2 * S, 0)], False, (10, 12), (96, 13)),
        # Reset between the two sessions: below the highest value before.
        ([(10, 0.5), (110, 1)], True, (10, 0), (110, 1)),
        # A step up to 22 h after the end.
        ([(10, 12), (130 + 22 * 60, 14)], False, (10, 12), (130 + 22 * 60, 14)),
        ([(10, 12), (131 + 22 * 60, 14)], False, (10, 12), (95, 12)),
        # Never a value before the start: no start value.
        ([(110, 13), (120, 14)], False, None, (120, 14)),
        ([], False, None, None),
    ],
)
def test_session_energy(energy: list, reset: bool, first: Any, high: Any) -> None:
    """T-ENE-08: ENE-28.2, 28.3: start value, reset and first report."""
    values = series(*((us(m), v) for m, v in energy))
    previous = PreviousSession([us(10), 12.0], 6.0, us(20))
    (found,) = session_evidence(
        [session(us(100), us(130))], values, [], [], ALWAYS, previous
    )
    assert found["reset"] is reset
    assert found["first"] == (first and [us(first[0]), first[1]])
    assert found["high"] == (high and [us(high[0]), high[1]])
    # 6 kW for the 10 min after the last step of the session before.
    assert found["missing"] == (0 if reset else 1.0)


@pytest.mark.parametrize(
    ("after", "reset", "first", "high", "missing"),
    [
        # Lower than before: the reset is seen.
        ([(115, 5), (120, 6)], True, (115, 0), (120, 6), 0),
        # Higher: from 0 or from 12, and there since the start at the latest.
        ([(115, 14)], False, (10, 0), (95, 14), 13),
        ([(115, 14), (120, 15)], False, (10, 0), (120, 15), 13),
        # Higher after the end: from a session that nobody saw.
        ([(130, 14)], False, (10, 0), (95, 14), 13),
        ([(130 + 1e-6, 14)], False, (10, 12), (95, 12), 1),
        ([(120, 13), (131, 14)], False, (10, 0), (131, 14), 13),
        ([(131, 12), (135, 13)], False, (10, 12), (135, 13), 1),  # a late report
        # The same value: nothing has changed.
        ([(115, 12), (120, 13)], False, (10, 12), (120, 13), 1),
    ],
)
def test_session_energy_after_an_interruption(
    after: list, reset: bool, first: Any, high: Any, missing: float
) -> None:
    """T-ENE-08: ENE-28.2, 28.3: a reset can go unseen while HA is down."""
    values = series((us(10), 12))
    values += [replace(s, session=2) for s in series(*((us(m), v) for m, v in after))]
    previous = PreviousSession([us(10), 12.0], 6.0, us(20))
    (found,) = session_evidence(
        [session(us(100), us(130))], values, [], [], ALWAYS, previous
    )
    assert found["reset"] is reset
    assert found["first"] == [us(first[0]), first[1]]
    assert found["high"] == [us(high[0]), high[1]]
    assert found["missing"] == missing


def test_what_a_session_hides_from_the_next() -> None:
    """T-ENE-08: ENE-28.2, 28.3: missing step, highest power, unknown power."""
    energy = series((0, 0), (us(110), 1), (us(120), 2), (us(310), 2.5))
    power = series((us(100, -1), 99), (us(100), 7), (us(125), 11), (us(125, 1), 99))
    runs = [session(us(100), us(130)), session(us(300), us(330))]
    first, second = session_evidence(runs, energy, power, [], ALWAYS)
    assert first["reset"] and first["first"] == [0, 0]  # 0 is a start value of 0
    assert (first["peak"], second["peak"]) == (11, None)
    assert first["missing"] == 0 and not second["reset"]
    assert second["first"] == [us(120), 2]
    assert second["missing"] == pytest.approx(11 / 6)  # 10 min
    assert session_evidence(runs, energy, [], [], ALWAYS)[1]["missing"] is None
    # A session before without any energy value hides nothing that is known.
    (found,) = session_evidence(
        runs[:1], energy, [], [], ALWAYS, PreviousSession(None, 6.0, us(20))
    )
    assert found["reset"] and found["missing"] == 0
    # The start lies at most 2 h before its upper bound, however old the state.
    old = session(us(300), us(330), start_lo=0)
    (found,) = session_evidence([old], energy, power, [], ALWAYS)
    assert found["high"] == [us(310), 2.5] and found["first"] == [us(120), 2]


@pytest.mark.parametrize(
    ("minute", "value"), [(74, 510.0), (75, 510.0), (75 + 1e-6, 500.0), (76, 500.0)]
)
def test_total_counter(minute: float, value: float) -> None:
    """T-ENE-08: ENE-28.4, 28.6: 75 min after the end, then silence."""
    counter = series((0, 500.0), (us(130 + minute), 510.0))
    run = session(us(100), us(130))
    (found,) = session_evidence([run], [], [], counter, ALWAYS)
    assert found["counter"] == [500.0, value]


@pytest.mark.parametrize(
    ("pause", "counters"),
    [
        (74, [[500.0, None], [None, 520.0]]),
        # The session before must have ended 75 min before the lower start.
        (75, [[500.0, 510.0], [510.0, 520.0]]),
        (76, [[500.0, 510.0], [510.0, 520.0]]),
    ],
)
def test_total_counter_between_two_sessions(pause: int, counters: list) -> None:
    """T-ENE-08: ENE-28.4: one report can hold the energy of both."""
    start = 130 + pause
    counter = series((0, 500.0), (us(140), 510.0), (us(start + 40), 520.0))
    runs = [session(us(100), us(130))]
    runs.append(session(us(start), us(start + 30), start_lo=us(start)))
    found = session_evidence(runs, [], [], counter, ALWAYS)
    assert [f["counter"] for f in found] == counters
    # The same from the session that an earlier run has settled.
    (second,) = session_evidence(
        runs[1:], [], [], counter, ALWAYS, PreviousSession(None, None, us(130))
    )
    assert second["counter"] == counters[1]
    open_end = PreviousSession(None, None, None)
    (second,) = session_evidence(runs[1:], [], [], counter, ALWAYS, open_end)
    assert second["counter"][0] is None


def test_total_counter_needs_an_observed_wallbox() -> None:
    """T-ENE-08: ENE-28.4: silent, not observed, unavailable, imported, open."""
    run = session(us(100), us(130))

    def counter(points: list, observed: list = ALWAYS, run: Any = run) -> list:
        return session_evidence([run], [], [], points, observed)[0]["counter"]

    silent = series((0, 500.0))
    assert counter(silent) == [500.0, 500.0]  # no report is no change
    assert counter(silent, [(us(95), us(205))]) == [500.0, 500.0]
    assert counter(silent, [(us(95, 1), us(205))]) == [None, 500.0]
    assert counter(silent, [(us(95), us(205, -1))]) == [500.0, None]
    assert counter(series((0, 500.0), (us(150), None))) == [500.0, None]
    assert counter(series((0, 500.0), imported=True)) == [None, None]
    assert counter([]) == [None, None]
    assert counter(silent, run=session(us(100), None)) == [500.0, None]


def test_units() -> None:
    """T-ENE-08: ENE-28.3, 33.5: Wh, MWh, W and °F are converted first."""
    assert [
        convert(v, u)
        for v, u in (
            (1500, "Wh"), (1.5, "MWh"), (7400, "W"), (7.4, "kW"), (14, "°F"),
            (273.15, "K"), (5, "°C"), (70, "%"), (None, "Wh"),
        )
    ] == [1.5, 1500, 7.4, 7.4, -10, 0, 5, 70, None]  # fmt: skip
    # Without the noise of the arithmetic.
    noise = ((0.0015, "Wh"), (1.5e-9, "MWh"), (14.5, "°F"), (273.1234, "K"))
    assert [convert(v, u) for v, u in noise] == [2e-6, 2e-6, -9.722, -0.027]
    units = {"power": "W", "box_power": "W", "box_energy": "Wh", "meter": "MWh"}
    box = WALLBOX | {"meter": 0.5}
    story = Story(500, units=units | {"outside": "°F"}, outside=14.0, **box)
    story.drive(30, 60).charge(100, 64, kw=11_000)
    outcome = evaluate(story)
    (seg, _), (c,), (sess,) = outcome.segments[0], outcome.charges, outcome.sessions
    assert seg.evidence["energy"]["temp"] == [0, -10.0]
    assert c.peak_power_kw == 11 == c.evidence["energy"]["peak"]
    energy = sess.evidence["energy"]
    assert energy["peak"] == 11 and energy["high"][1] == pytest.approx(0.0032)
    assert energy["counter"][0] == 500.0


# ------------------------------------------------------------ temperature


def test_outdoor_temperature() -> None:
    """ENE-33.5, 33.6: age, gaps, range, several and replaced sensors."""
    t = us(3000)

    def at(*sensors: Any, end: int = t) -> float | None:
        found = [
            s if isinstance(s, Thermometer) else Thermometer(s, 0, None)
            for s in sensors
        ]
        point = temperature(found, {1: end}, t)
        return None if point is None else point[1]

    day, three = t - us(24 * HOUR), t - us(3 * HOUR)
    for early, silent, across in ((-1, None, None), (0, 5, 5), (1, 5, 5)):
        assert at(series((day + early, 5))) == silent, early
        # The session ended before the trip began, or the value was lost.
        assert at(series((three + early, 5)), end=t - 1) == across, early
        assert at(series((three + early, 5), (t - 1, None))) == across, early
        assert at(series((three + early, 5), imported=True)) == across, early
    assert at(series((t, 5), (t + 1, 9))) == 5 and at(series((t + 1, 9))) is None
    assert at(series((t, None))) is None  # never a value
    assert at(series((day, 5), session=2)) is None  # a session without its end
    # Of several sensors the lowest; what is impossible does not count.
    assert at(series((0, 9), (t, 7)), series((t, 4)), series((t, 6))) == 4
    for value, counts in ((-41, 0), (-40, 1), (50, 1), (51, 0)):
        assert at(series((t, value))) == (value if counts else None)
    assert at(series((t, -41)), series((t, 20))) == 20
    # A replaced sensor counts for the trips of its time only.
    old, new = series((t - 1, 1)), series((t - 1, 2))
    for change, value in ((t + 1, 1), (t, 2), (t - 1, 2)):
        assert at(Thermometer(old, 0, change), Thermometer(new, change, None)) == value
    assert at() is None


# ----------------------------------------------------------- bounded runs


def _evidence(db: Database) -> dict[str, list]:
    """The published `energy` of every row, by table and begin."""
    return {
        table: [
            (start, json.loads(text).get("energy"))
            for start, text in db.conn.execute(
                f"SELECT start_hi, evidence FROM {table} ORDER BY start_hi, 2"
            )
        ]
        for table in ("segment", "charging_segment", "wallbox_session")
    }


def _parkings(after_charge: bool) -> Story:
    """Parkings of 23, 25 and 60 h; the last one with a gap and climate control."""
    story = Story(8 * 24 * HOUR, step=10, outside=3.0, **WALLBOX)
    at = 60
    for hours in (23, 25, 60):
        story.drive(at, story.states(at)["soc"] - 6)
        if after_charge:
            story.charge(at + 120, story.states(at + 100)["soc"] + 4)
        second_day = at + 26 * HOUR
        at += 20 + (240 if after_charge else 0) + hours * HOUR
    story.at(second_day, climate="heat_cool").at(second_day + 40, climate="off")
    lost = dict.fromkeys(("state", "power", "cable"))
    story.at(second_day + 120, **lost)
    story.at(second_day + 300, state="connect_cable", power=0.0, cable="off")
    return story.drive(at, 50)


def _sessions() -> Story:
    """Two sessions without a reset, the first with a missing step; an outage of
    4 h that begins while charging; counter silent; restart three days later."""
    story = Story(11 * 24 * HOUR, step=10, outside=3.0, **WALLBOX).drive(60, 60)
    story.charge(200, 66)
    day = 24 * HOUR
    start = 200 + 2 * day
    story.at(start, box="charging", box_power=11.0, state="charging", cable="on")
    story.at(start + 20, box_energy=5.6, soc=67).at(start + 40, box_energy=6.4, soc=68)
    story.at(start + 50, box="completed", box_power=0.0, state="ready_for_charging")
    story.drive(5 * day, 60).charge(5 * day + 100, 66)
    story.down(5 * day + 125, 5 * day + 365)
    return story.down(6 * day, 9 * day).drive(9 * day + 120, 55)


def _busy() -> Story:
    """Three days of parking in which every state changes all the time."""
    story = Story(5 * 24 * HOUR, step=10, outside=3.0, **WALLBOX).drive(60, 70)
    lost, seen = dict.fromkeys(("state", "power", "cable")), ("connect_cable", 0.0)
    for k in range(85):
        at = 200 + 50 * k
        story.at(at, climate="cool" if k % 4 else None)
        story.at(at + (20 if k % 4 else 40), climate="off")
        if k % 3 == 0:
            story.at(at + 10, **lost).at(at + 30, soc=70 - k // 6)
            story.at(at + 60, state=seen[0], power=seen[1], cable="off")
    return story.at(2 * 24 * HOUR, climate="cool").at(3 * 24 * HOUR, climate="off")


def _unknown() -> Story:
    """A parking of five days without climate control and charging state."""
    lost = dict.fromkeys(("climate", "state", "power", "cable"))
    return Story(5 * 24 * HOUR, step=10, **lost).drive(60, 70)


@pytest.mark.parametrize(
    "story",
    [_parkings(False), _parkings(True), _sessions(), _busy(), _unknown()],
    ids=["after a trip", "after a charge", "sessions", "busy", "unknown"],
)
async def test_bounded_runs_give_the_evidence_of_a_rebuild(
    tmp_path: Path, story: Story
) -> None:
    """T-ANA-07: ANA-08.2, 08.3 and 08.4, ENE-42.1, runs through the whole recording."""
    db = data_set(tmp_path / "bounded.db")
    full = data_set(tmp_path / "full.db")
    bounded, rebuilt = _Runtime(db), _Runtime(full)
    rows = story.observations()
    kept = done = 0
    # Runs an hour apart would find nothing else, but take a minute.
    for number, until in enumerate(range(0, round(story.end) + 420, 420)):
        n = sum(r[1] <= until * MIN for r in rows)
        store(db.conn, rows[done:n])
        store(full.conn, rows[done:n])
        done = n
        scope = await _run(bounded)
        if scope is not None and scope.tails:
            kept += 1
            sections = scope.sections[CAR]
            assert not any("energy" in s.evidence for s in sections)  # 08.4
        if number % 3 and done < len(rows):
            continue
        await rebuilt.async_transaction(lambda d, _s: invalidate(d))
        assert await _run(rebuilt) is None
        assert _evidence(db) == _evidence(full), until
    assert kept > 10
    found = _evidence(db)
    assert all(e["readings"] for _, e in found["segment"])  # ENE-42.1
    parks = [e["park"] for name in ("segment", "charging_segment")
             for _, e in found[name]]  # fmt: skip
    if story.pauses:
        sessions = [e for _, e in found["wallbox_session"]]
        assert [s["reset"] for s in sessions] == [True, False, True]
        assert sessions[1]["missing"] == pytest.approx(11 / 60, abs=1e-5)
        assert any(g[2] for p in parks for g in p["gaps"])
    else:
        climate = any(name == "climate" and value for _, name, value in story.changes)
        assert any(p["gaps"] and p["climate" if climate else "blind"] for p in parks)
    db.close()
    full.close()


def test_parking_continued_exactly_at_the_seam() -> None:
    """T-ANA-07: ANA-08.2: a part that ends there is kept, and the gap before
    the parking decides nothing about the next one."""
    states = series(*((us(m), "connect_cable") for m in (10, 100, 180)))
    v = VehicleInput(CAR, charging_state=tuple(states))
    climate = series((us(10), "off"), (us(400), "off"))
    found = Track(v, climate, series((0, 60)), us(400), since=us(50))
    new = found.watch(us(100), us(400))
    # The run before knew the states up to minute 150.
    stored = new | {"gaps": [[us(100), us(150), False, None, 60, None]]}
    assert found.grown(stored, new, us(100), us(170))["gaps"] == new["gaps"]
    assert new["gaps"][0][:2] == [us(100), us(180)]
    stored = {"climate": [], "gaps": [], "blind": [[-us(60), us(10)]]}
    grown = found.grown(stored, found.watch(-us(60), us(400)), -us(60), us(170))
    assert grown["blind"] == [[-us(60), us(10)], [us(10), us(400)]]


async def test_new_history_reaches_the_evidence(tmp_path: Path) -> None:
    """T-ANA-07: ANA-08.3 after an import into a settled parking."""
    db = data_set(tmp_path / "o.db")
    rt = _Runtime(db)
    story = Story(5 * 24 * HOUR, step=10).drive(60, 70).down(600, 1200)
    rows = story.observations()
    store(db.conn, rows)
    await _run(rt)
    climate = list(ROLES).index("climate") + 1
    db.conn.execute(
        "INSERT INTO import_run (run_id, kind, session_no, started_at, finished_at,"
        " status, tz) VALUES (1, 'ha_history', 1, 0, 0, 'done', 'UTC')"
    )
    db.conn.executemany(
        "INSERT INTO imported_state (run_id, binding_id, kind, at, state, own_coverage)"
        " VALUES (1, ?, 'changed', ?, ?, 0)",
        [(climate, us(700), "cool"), (climate, us(720), "off")],
    )
    await rt.async_transaction(lambda d, _s: invalidate_imports(d))
    await _run(rt)
    bounded = _evidence(db)
    ((_, energy),) = bounded["segment"]
    assert energy["park"]["climate"] == [[us(590), us(720)]]
    await rt.async_transaction(lambda d, _s: invalidate(d))
    assert await _run(rt) is None and _evidence(db) == bounded
    assert read_input_state(db).upper_import == 1
    db.close()
