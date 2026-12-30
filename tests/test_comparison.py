"""Figures, obstacles, means, differences, drivers and lengths (T-STA-01, 02, 07).

Everything is invented; the energies come from a stub or from the balance.
"""

from __future__ import annotations

from collections.abc import Container
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.skoda_analytics.comparison import (
    COMPARED,
    FIGURES,
    FILTERED,
    OPEN,
    Charge,
    Compared,
    Comparison,
    Entry,
    Figure,
    Period,
    Selection,
    Source,
    Trip,
    groups,
    length,
    obstacle,
    other_source,
    plan,
)
from custom_components.skoda_analytics.energy_model import (
    ChargeEnergy,
    Doubts,
    Part,
    PeriodEnergy,
    Quantity,
)
from custom_components.skoda_analytics.periods import to_us
from custom_components.skoda_analytics.spans import Span, day_range, span_of

BERLIN = ZoneInfo("Europe/Berlin")
MIN, DAY = 60_000_000, 86_400_000_000
D = date.fromisoformat


def at(text: str) -> int:
    """Local time in Berlin as µs UTC."""
    return to_us(datetime.fromisoformat(text).replace(tzinfo=BERLIN))


def trip(number: int, begin: str, km: float, **changes: Any) -> Trip:
    """A trip of 30 min whose start is known to 5 min."""
    start = at(begin)
    row = Trip(number, "candidate_trip", "own", km, start - 5 * MIN, start,
               start + 30 * MIN)  # fmt: skip
    return row._replace(**changes)


def near(value: float) -> Any:
    return pytest.approx(value, abs=1e-9)


@dataclass
class Energy:
    """An energy whose sums are given by the first moment of the period."""

    sums: dict[int, PeriodEnergy] = field(default_factory=dict)
    parts: dict[int, Part] = field(default_factory=dict)
    unsure: dict[int, Doubts] = field(default_factory=dict)
    charges: dict[int, ChargeEnergy] = field(default_factory=dict)
    per_km: float = 0.2
    chosen: list = field(default_factory=list)
    long: dict[int, tuple[float, float]] = field(default_factory=dict)
    asked: list = field(default_factory=list)
    flags: tuple[str, ...] = ()

    def period(self, start: int, end: int, seen: bool) -> PeriodEnergy:
        return self.sums.get(start, PeriodEnergy())

    def used(self, start: int, end: int) -> Part:
        return self.parts.get(start, Part())

    def doubts(self, start: int, end: int) -> Doubts:
        return self.unsure.get(start, Doubts())

    def selected(self, start: int, end: int, ids: Container[int], seen: bool) -> Part:
        self.chosen.append(set(ids))
        kwh = 5.0 * len(self.chosen[-1])
        return Part(Quantity(kwh, kwh - 1, kwh + 1), Quantity(20, 19, 21),
                    25.0 * len(self.chosen[-1]))  # fmt: skip

    def converted(self, start: int, end: int, ids: Container[int]) -> Part:
        """The long trips of `long`: km and kWh/100 km at the base speed."""
        found = [x for i, x in sorted(self.long.items()) if i in set(ids)]
        self.asked.append(set(ids))
        km = sum(x[0] for x in found)
        if not km:
            return Part()
        use = sum(a * b for a, b in found) / km
        energy = Quantity(*(x * km / 100 for x in (use, use - 2, use + 3)))
        return Part(energy, Quantity(use, use - 2, use + 3), km, flags=self.flags)


def quantity(value: float, off: float = 1.0) -> Quantity:
    return Quantity(value, value - off, value + off)


def part(kwh: float, km: float, known: float | None = None, off: float = 1.0,
         flags: tuple = ()) -> Part:  # fmt: skip
    return Part(
        quantity(kwh, off),
        Quantity(*(100 * x / (km or 1) for x in (kwh, kwh - off, kwh + off))),
        km, known or km, None, flags,
    )  # fmt: skip


def may(year: int) -> int:
    return at(f"{year}-05-01")


def source(*trips: Trip, energy: Any = None, **changes: Any) -> Source:
    values = {"unit": "km", "first": may(2000), "newest": at("2026-07-01")}
    return Source(trips=list(trips), energy=energy, **values | changes)


MAY = span_of("month", D("2026-05-05"))
NOW = at("2026-07-01T12:00")


def compared(s: Source, name: str, span: Span = MAY, now: int = NOW,
             select: Selection = Selection()) -> Comparison:  # noqa: B008  # fmt: skip
    return Compared(s, plan(span, s.newest, now, BERLIN), select)[name]


# -------------------------------------------------------- which parts (STA-09.1)


def test_parts_that_are_compared() -> None:
    """T-STA-03: STA-06.6, 09.1, 10.1, 10.2: running, silent, future, all years."""
    middle = at("2026-05-10T12:00")
    whole = (may(2026), at("2026-06-01"))
    for now, newest, state, until in (
        (NOW, NOW, "complete", whole[1]),
        (middle + DAY, middle, "running", middle + 1),
        # Silent since the last period, or since the middle of a past one.
        (middle, may(2026) - 1, "running", None),
        (NOW, middle, "complete", middle + 1),
        (NOW, None, "complete", None),
        # What a clock ahead of time has recorded is not compared.
        (may(2026) - 1, middle, "future", None),
    ):
        p = plan(MAY, newest, now, BERLIN)
        assert (p.state, p.own) == (state, whole)
        assert p.current == (None if until is None else (whole[0], until))
        assert [year for year, _ in p.earlier] == list(range(2025, 2015, -1))
        end = at("2025-06-01")
        if until == middle + 1:
            end = at("2025-05-10T12:00") + 1
        assert p.earlier[0] == (2025, (may(2025), end))
        assert set(p.windows()) >= {whole, p.earlier[9][1]}
    everything = Span("all", D("2020-01-01"), D("2027-01-01"))
    assert plan(everything, NOW, NOW, BERLIN).earlier == ()
    # 29 February is over: nothing is left of the counterpart.
    p = plan(day_range(D("2028-02-29"), D("2028-03-05")), at("2028-02-29T12:00"),
             at("2028-02-29T12:00"), BERLIN)  # fmt: skip
    assert p.earlier[0] == (2027, None) and p.earlier[3][1] is not None
    # The year of a season is that of its January, of a week the ISO year.
    for span, year in (
        (span_of("season", D("2026-12-05")), 2026),
        (span_of("season", D("2027-03-05")), 2026),
        (span_of("week", D("2026-12-31")), 2025),
        (span_of("week", D("2024-12-31")), 2024),
        (span_of("year", D("2026-12-31")), 2025),
    ):
        assert plan(span, NOW, NOW, BERLIN).earlier[0][0] == year


# --------------------------------------------------------- figures (STA-07)


def test_distance_and_its_range() -> None:
    """T-STA-01: STA-07.1, 07.6: trips that cross the start, the end and both."""
    start, end = may(2026), at("2026-06-01")
    trips = [
        trip(1, "2026-04-20", 10),
        trip(2, "2026-05-01T00:03", 20),  # may have started before
        trip(3, "2026-05-10", 40, cls="unallocated"),
        trip(4, "2026-05-20", 30, cls="combined_segment", lo=None),  # after 3
        trip(5, "2026-06-01T00:00", 50),  # may have started in it
        trip(6, "2026-06-01T01:00", 60),
        trip(7, "2026-06-02", 70, lo=end - 1),  # though 6 came between
    ]
    period = Period(source(*trips), start, end)
    assert period["distance"] == Figure(90, 70, 210)
    assert period["unexplained_distance"] == Figure(40)
    assert (period["trips"], period["combined"]) == (Figure(1), Figure(1))
    april = Period(source(*trips), at("2026-04-01"), start)
    assert april["distance"] == Figure(10, 10, 30)
    # Several around both ends: only those that may lie on the other side.
    lows = (start, end - 1, end - 1, end, end - 1)
    begins = ("05-01", "06-02", "06-03", "06-04", "06-05")
    several = [
        trip(i, f"2026-{day}", 2**i, lo=lo)
        for i, (day, lo) in enumerate(zip(begins, lows, strict=True))
    ]
    assert Period(source(*several), start, end)["distance"] == Figure(1, 1, 23)
    # At the boundary itself nothing is uncertain.
    exact = [t._replace(lo=t.begin) for t in trips[:-1]]
    assert Period(source(*exact), start, end)["distance"] == Figure(90, 90, 90)
    # An unknown start: since the end of the one before, or since ever.
    unknown = [t._replace(lo=None) for t in trips]
    late = Period(source(*unknown), at("2026-05-10"), end)["distance"]
    assert late == Figure(70, 30, 120)
    first = Period(source(unknown[0]), at("2026-01-01"), at("2026-02-01"))
    assert first["distance"] == Figure(reason="no_evidence")
    known = source(unknown[0], evidence=[at("2026-01-31")])
    first = Period(known, first.start, first.end)
    assert first["distance"] == Figure(0, 0, 10)
    # 0 with an odometer value of the period, nothing with one beside it.
    for value, seen in ((start - 1, False), (start, True), (end - 1, True),
                        (end, False)):  # fmt: skip
        quiet = Period(source(evidence=[value]), start, end)
        for name in ("distance", "unexplained_distance", "trips", "combined"):
            assert (quiet[name].value == 0) is seen
            assert quiet[name].reason == (None if seen else "no_evidence")


def test_energies_and_the_reasons_for_none() -> None:
    """T-STA-01: STA-07.3 to 07.5, 08.4."""
    start, end = may(2026), at("2026-06-01")
    days = [trip(1, "2026-05-05", 80), trip(2, "2026-05-06", 20, source="myskoda")]
    assumed = ("assumed_uncharged",)
    sums = PeriodEnergy(
        quantity(16), quantity(30), quantity(20), 3.5, 0.5, (33, None), 0.8, 1, None,
        assumed, (), quantity(2), 0.9, (),
    )  # fmt: skip
    energy = Energy(
        {start: sums}, {start: part(19, 90, 100)}, {start: Doubts(25, True, False)},
        {7: ChargeEnergy(wallbox=(33, None)), 8: ChargeEnergy()},
    )  # fmt: skip
    charges = [Charge(i, site, start + i) for i, site in
               ((7, "wallbox"), (8, "wallbox"), (9, "elsewhere"))]  # fmt: skip
    period = Period(source(*days, energy=energy, charges=charges), start, end)
    assert period["used"] == Figure(19, 18, 20, share=0.9, energy=quantity(19), km=90)
    assert period["total_consumption"].value == near(100 * 19 / 90)
    assert period["driving"].share == near(0.8) and period["driving"].assumed
    assert period["driving_consumption"].km == near(80)
    assert period["standby"] == Figure(2, 1, 3, share=0.9)
    assert period["estimated"] == Figure(3.5)  # in no other sum
    assert period["charged"] == Figure(30, 29, 31, without=1)
    assert period["wallbox"] == Figure(33, 33, None, without=1)
    assert (period.imported(), period.assumed()) == (near(0.2), near(0.25))
    other = replace(period.source, other_unit=[start])
    assert Period(other, start, end).assumed() is None
    miles = replace(period.source, unit="mi")
    period = Period(miles, start, end)
    km = 100 * 1.609344
    assert period.assumed() == near(25 / km)
    assert period["driving"].km == near(0.8 * km)
    assert period.chosen(Selection("length", "long"))[2].known == near(0.8 * km)
    # Each reason.
    low = Quantity(None, 1, 2)
    for name, change, reason in (
        ("driving", PeriodEnergy(low, reason="below_resolution"), "below_resolution"),
        ("driving", PeriodEnergy(reason="charge_bridged"), "charge_bridged"),
        ("driving", PeriodEnergy(), "no_energy"),
        ("driving_consumption", PeriodEnergy(quantity(3)), "too_short"),
        ("standby", PeriodEnergy(standby=low), "below_resolution"),
        ("standby", PeriodEnergy(), "no_energy"),
        ("estimated", PeriodEnergy(), "no_energy"),
        ("charged", PeriodEnergy(), "no_energy"),
        ("wallbox", PeriodEnergy(), "no_energy"),
        ("used", Part(low, reason="below_resolution"), "below_resolution"),
        ("total_consumption", Part(low, reason="no_anchor"), "no_anchor"),
        ("total_consumption", Part(quantity(3), km=19, known=19), "too_short"),
        ("used", Part(), "no_energy"),
    ):
        stub = Energy({start: change}, {start: change})
        p = Period(source(*days, energy=stub, charges=charges), start, end)
        assert (p[name].value, p[name].reason) == (None, reason), name
        if name.startswith("driving"):  # without a coverage: none of it
            assert p[name].share == 0
    none = Period(source(energy=Energy(unsure={start: Doubts(possible=True)})),
                  start, end)  # fmt: skip
    assert none["charged"].reason == "charging_possible"
    assert none["wallbox"].reason == "no_charge"
    assert none["used"].reason == "no_evidence"
    assert (none.imported(), none.assumed()) == (None, None)
    # Without a capacity distances stay.
    bare = Period(source(*days, energy_state="capacity_missing"), start, end)
    for name in FIGURES:
        energetic = name not in ("distance", "unexplained_distance", "trips",
                                 "combined")  # fmt: skip
        reason = "capacity_missing" if energetic else None
        assert (bare[name].reason, bare[name].value is None) == (reason, energetic)
    assert bare.assumed() is None and bare.doubts == Doubts()


# ------------------------------------------------- comparability (STA-09.2, 09.3)


def _full(km: float = 100, **changes: Any) -> tuple[Source, Energy]:
    """A May that can be compared with everything."""
    start = may(2026)
    sums = PeriodEnergy(
        quantity(16), quantity(30), quantity(16), None, None, (33, 34), 1.0, 0, None,
        standby=quantity(2), standby_coverage=1.0,
    )  # fmt: skip
    energy = Energy({start: sums}, {start: part(20, km)}, long={1: (km, 20)},
                    charges={7: ChargeEnergy(wallbox=(33, 34))})  # fmt: skip
    charges = [Charge(7, "wallbox", start + DAY)]
    trips = [trip(1, "2026-05-05", km)]
    return source(*trips, energy=energy, charges=charges, **changes), energy


def but(s: Source, index: int, **changes: Any) -> Source:
    """The same with one trip changed."""
    trips = list(s.trips)
    trips[index] = trips[index]._replace(**changes)
    return replace(s, trips=trips)


def test_what_can_be_compared() -> None:
    """T-STA-01: STA-09.2, 09.4, 09.5: every reason and its limit."""
    start, end = may(2026), at("2026-06-01")

    def why(name: str, s: Source, select: Selection = Selection()) -> str | None:  # noqa: B008
        return obstacle(Period(s, start, end, select), name)

    s, energy = _full()
    assert [why(n, s) for n in COMPARED] == [None] * len(COMPARED)
    assert not {"estimated", "unexplained_distance", "charges"} & set(COMPARED)
    # Records from the first moment on.
    for first, reason in (
        (start - 1, None),
        (start, None),
        (start + 1, "before_records"),
        (None, "before_records"),
    ):
        assert why("distance", _full(first=first)[0]) == reason, first
    for other, reason in ((start - 1, None), (start, "other_unit"),
                          (end - 1, "other_unit"), (end, None)):  # fmt: skip
        assert why("distance", _full(other_unit=[other])[0]) == reason, other
    # 5 % at the start or at the end, the larger one counts.
    for km, reason in ((4.9, None), (5.0, None), (5.1, "boundary")):
        early = [trip(1, "2026-05-01", km), trip(2, "2026-05-05", 100 - km)]
        late = [trip(1, "2026-05-05", 100), trip(2, "2026-06-01", km)]
        for trips in (early, late):
            assert why("distance", source(*trips)) == reason
    both = [trip(1, "2026-05-01", 4), trip(2, "2026-05-05", 96),
            trip(3, "2026-06-01", 4)]  # fmt: skip
    assert why("distance", source(*both)) is None
    for km, reason in ((0, None), (0.1, "boundary")):
        quiet = source(trip(1, "2026-06-01", km), evidence=[start])
        assert why("distance", quiet) == reason
    # Shares of the energy.
    for name, least in (("total_consumption", 80), ("used", 95),
                        ("driving", 95), ("driving_consumption", 80)):  # fmt: skip
        for off, reason in ((-0.1, "coverage"), (0, None), (0.1, None)):
            s, energy = _full()
            energy.parts[start] = part(20, least + off, 100)
            energy.sums[start] = replace(energy.sums[start],
                                         coverage=(least + off) / 100)  # fmt: skip
            assert why(name, s) == reason, (name, off)
    for share, reason in ((0.949, "coverage"), (0.95, None), (None, None)):
        s, energy = _full()
        energy.sums[start] = replace(energy.sums[start], standby_coverage=share)
        assert why("standby", s) == reason
    # Charges without energy, and a wallbox without an upper bound.
    for change, charged, wallbox in (
        ({"charges_without_energy": 1}, "coverage", None),
        ({"wallbox": (33, None)}, None, "coverage"),
        ({"charging": Quantity(), "wallbox": None}, "no_value", "no_value"),
    ):
        s, energy = _full()
        energy.sums[start] = replace(energy.sums[start], **change)
        assert (why("charged", s), why("wallbox", s)) == (charged, wallbox)
    s, energy = _full()
    energy.charges.clear()
    assert (why("charged", s), why("wallbox", s)) == (None, "coverage")
    # Two reasons: the first one of the table.
    s, energy = _full(first=start + 1, other_unit=[start])
    assert why("used", s) == "before_records"
    s, _ = _full(other_unit=[start])
    assert why("distance", but(s, 0, lo=start - 1)) == "other_unit"
    s, _ = _full()
    assert why("distance", but(s, 0, lo=start - 1)) == "boundary"
    # Energy of a parking, but no odometer value: the figure stays.
    s = source(energy=Energy(parts={start: part(3, 20)}))
    assert why("used", s) == "no_value" and Period(s, start, end)["used"].value == 3


def test_app_export_against_own_recording() -> None:
    """T-STA-01: STA-09.3: numbers of trips, and the lengths."""

    def month(share: float) -> Period:
        return Period(
            source(trip(1, "2026-05-05", 100 - share),
                   trip(2, "2026-05-06", share, source="myskoda")),
            may(2026), at("2026-06-01"),
        )  # fmt: skip

    own, app = month(5), month(95)
    long = Selection("length", "long")
    for a, b, differs in (
        (own, month(0), False),
        (app, month(100), False),
        (own, app, True),
        (own, month(5.1), True),
        (app, month(94.9), True),
        (month(50), month(50), True),
    ):
        for name in ("trips", "combined"):
            assert other_source(a, b, name) is differs
        assert not other_source(a, b, "distance")
        a, b = (replace(p, select=long) for p in (a, b))
        assert other_source(a, b, "distance") is differs
    driver = replace(own, select=Selection("driver", "x"))
    assert not other_source(driver, app, "distance")


# ------------------------------------------------- earlier years (STA-10)


def _years(*kms: float | None, energy: bool = False, last: int = 2026) -> Source:
    """100 kWh/1000 km less each year; None is a year without any value."""
    trips, stub = [], Energy()
    for back, km in enumerate(kms):
        if km is not None:
            trips.append(trip(back + 1, f"{last - back}-05-05", km))
            stub.parts[may(last - back)] = part(km / 5, km)
    return source(*reversed(trips), energy=stub if energy else None)


def test_mean_of_the_example() -> None:
    """T-STA-03: STA-10.4 to 10.6: pooled, also with less than all the distance."""
    s = _years(1500, 1000, 2000, 3000, energy=True)
    for year, kwh, km, known in ((2025, 250, 1000, 1000), (2024, 440, 2000, 2000),
                                 (2023, 630, 2700, 3000)):  # fmt: skip
        s.energy.parts[may(year)] = part(kwh, km, known, off=kwh / 10)
    distance = compared(s, "distance").mean
    assert distance.figure == Figure(2000, 2000, 2000)
    assert distance.years == (2025, 2024, 2023)
    use = compared(s, "total_consumption").mean.figure
    assert use.value == near(100 * 1320 / 5700)
    assert (use.lo, use.hi) == (near(100 * 1188 / 5700), near(100 * 1452 / 5700))
    s.energy.parts[may(2023)] = part(630, 3000, off=63)
    use = compared(s, "total_consumption")
    assert use.mean.figure.value == near(22.0)
    # `used` needs 95 %: the mean of the energies that have it.
    assert compared(s, "used").mean.figure.value == near(440)


def test_years_of_the_mean() -> None:
    """T-STA-03: STA-10.3, 10.4, 10.9: five of the last ten, never the current."""
    for kms, years in (
        ((100,), None),
        ((100, 200), (2025,)),
        ((100, 200, 300), (2025, 2024)),
        ((100, 200, 300, 400), (2025, 2024, 2023)),
        ((1, 2, 3, 4, 5, 6), (2025, 2024, 2023, 2022, 2021)),
        ((1, 2, 3, 4, 5, 6, 7), (2025, 2024, 2023, 2022, 2021)),
        ((1, None, 3, None, 5), (2024, 2022)),
        ((1, *[None] * 9, 11, 12), (2016,)),  # ten years ago, not eleven
    ):
        c = compared(_years(*kms), "distance")
        assert (c.mean and c.mean.years) == years, kms
        assert len(c.years) == 10
        for y in c.years:
            km = dict(enumerate(kms)).get(2026 - y.year)
            assert y.figure.value == km  # a gap is no 0
            assert y.reason == (None if km is not None else "no_value")
        if years:
            values = [kms[2026 - y] for y in years]
            assert c.mean.figure.value == near(sum(values) / len(values))
            assert c.to_mean.value == near(kms[0] - c.mean.figure.value)
        # Only the year before, not the latest that exists.
        assert c.previous is c.years[0] and c.previous.year == 2025
        assert (c.to_previous is None) is (len(kms) < 2 or kms[1] is None)


def test_an_earlier_year_that_cannot_be_compared() -> None:
    """T-STA-01: STA-09.3, 09.5: its value stays, the difference does not exist."""
    s = _years(100, 100, 100)
    s.first = may(2025) + 1
    c = compared(s, "distance")
    assert [y.reason for y in c.years[:2]] == ["before_records", "before_records"]
    assert (c.years[0].figure.value, c.mean, c.to_previous) == (100, None, None)
    # The current side: its reason, and the earlier years all the same.
    s = _years(100, 100)
    c = compared(but(s, -1, lo=may(2026) - 1), "distance")
    assert (c.reason, c.current.value) == ("boundary", 100)
    assert c.mean.years == (2025,) and (c.to_previous, c.to_mean) == (None, None)
    # The future, and a running period without a value yet.
    c = compared(_years(100, 100), "distance", now=may(2026) - 1)
    assert (c.reason, c.current) == ("no_value", Figure(reason="no_value"))
    assert c.years[0].figure.value == 100 and c.to_previous is None
    # A period just begun has nothing of its own, a silent one its reasons.
    for now, own in ((may(2026) - 1, False), (may(2026), False), (NOW, True)):
        s = _years(None, 100)
        of = Compared(s, plan(MAY, None, now, BERLIN), Selection())
        assert (of.own is not None) is own
        if own:
            assert of.own["distance"].reason == "no_evidence"
    # No counterpart goes before all other reasons, the other source after them.
    feb = span_of("month", D("2028-02-05")).parts("day")[28]
    s = source(trip(1, "2028-02-29T12:00", 9), newest=at("2028-03-05"))
    c = compared(s, "trips", feb, at("2028-03-05"))
    assert [y.reason for y in c.years[:4]] == ["no_counterpart"] * 3 + ["no_value"]
    s = but(_years(100, 100), 0, source="myskoda")
    assert compared(s, "trips").years[0].reason == "other_source"
    assert compared(s, "distance").years[0].reason is None
    s = but(s, 0, lo=may(2025) - 1)
    assert compared(s, "trips").years[0].reason == "boundary"


def test_only_the_same_part_of_a_running_period() -> None:
    """T-STA-03: STA-10.2: also the current figure ends with the last value."""
    trips = [trip(1, "2025-05-05", 10), trip(2, "2025-05-10T11:59", 20),
             trip(3, "2025-05-10T12:06", 40), trip(4, "2026-05-05", 80)]  # fmt: skip
    later = [Charge(1, "wallbox", at("2026-05-15"))]
    s = source(*trips, newest=at("2026-05-10T12:00"), energy=Energy(), charges=later)
    assert compared(s, "wallbox", now=at("2026-05-20")).current.reason == "no_charge"
    c = compared(s, "distance", now=at("2026-05-20"))
    assert (c.current.value, c.previous.figure.value) == (80, 30)
    assert c.to_previous.value == 50 and c.to_previous.relative == near(50 / 30)


@pytest.mark.parametrize(
    ("now", "before", "expected"),
    [
        # value, relative, lo, hi, certain
        (quantity(20), quantity(18), (2, 2 / 18, 0, 4, False)),
        (quantity(20.1), quantity(18), (2.1, 2.1 / 18, 0.1, 4.1, True)),
        (quantity(18), quantity(20), (-2, -0.1, -4, 0, False)),
        (quantity(18), quantity(20.1), (-2.1, -2.1 / 20.1, -4.1, -0.1, True)),
        (quantity(20), quantity(0), (20, None, 18, 22, True)),
        (quantity(20), quantity(-1), (21, None, 19, 23, True)),
    ],
)
def test_difference(now: Quantity, before: Quantity, expected: tuple) -> None:
    """T-STA-02: STA-10.7, 10.8: a range that contains 0 or just does not."""
    s = _years(100, 100, energy=True)
    for year, energy in ((2026, now), (2025, before)):
        s.energy.parts[may(year)] = Part(energy, Quantity(), 100, 100)
    for d in (compared(s, "used").to_previous, compared(s, "used").to_mean):
        found = (d.value, d.relative, d.lo, d.hi)
        assert found == tuple(x if x is None else near(x) for x in expected[:4])
        assert d.certain is expected[4]


def test_when_nothing_is_certain() -> None:
    """T-STA-02: STA-10.7, 10.8: numbers, open ranges and assumptions."""
    # Numbers have no range.
    s = source(trip(1, "2025-05-05", 10), trip(2, "2026-05-05", 9),
               trip(3, "2026-05-06", 9))  # fmt: skip
    d = compared(s, "trips").to_previous
    assert (d.value, d.relative, d.lo, d.hi, d.certain) == (1, 1, None, None, False)
    assert compared(s, "distance").to_previous.certain  # 8 km more
    # The rounding of 0.1 + 0.2 is no difference.
    s = source(trip(1, "2025-05-05", 0.3), trip(2, "2026-05-05", 0.1),
               trip(3, "2026-05-06", 0.2))  # fmt: skip
    d = compared(s, "distance").to_previous
    assert d.value != 0 and not d.certain
    # One side rests on the assumption that nothing was charged.
    for unsure in ((2026,), (2025,), (2024,), ()):
        s = _years(100, 100, 100, energy=True)
        for year, kwh in ((2026, 30), (2025, 20), (2024, 20)):
            flags = ("assumed_uncharged",) if year in unsure else ()
            s.energy.parts[may(year)] = part(kwh, 100, flags=flags)
        for name in ("used", "total_consumption"):
            c = compared(s, name)
            assert c.to_previous.certain is not bool({2025, 2026} & set(unsure))
            assert c.to_mean.certain is not bool(unsure)
        assert compared(s, "distance").to_previous.certain is False  # 0 km
    # For charged energy a missed charge is enough.
    for doubt in (Doubts(), Doubts(5), Doubts(0, True), Doubts(0, False, True)):
        for year in (2026, 2025):
            s = _years(100, 100, energy=True)
            for y, kwh in ((2026, 30), (2025, 20)):
                s.energy.sums[may(y)] = PeriodEnergy(
                    charging=quantity(kwh), wallbox=(kwh, kwh + 1)
                )
                s.energy.parts[may(y)] = part(kwh, 100)
            s.energy.unsure[may(year)] = doubt
            sure = not (doubt.possible or doubt.assumed)
            for name, certain in (
                ("charged", sure),
                ("wallbox", sure),
                ("used", not doubt.possible),
            ):
                assert compared(s, name).to_previous.certain is certain
                assert compared(s, name).to_mean.certain is certain


def test_parking_without_energy() -> None:
    """T-STA-02: STA-10.8: what a parking has lost is in no range."""
    for parked, certain in ((None, True), (1.0, True), (0.95, True), (0.949, False)):
        for year in (2026, 2025):
            s = _years(100, 100, energy=True)
            for y, kwh in ((2026, 30), (2025, 20)):
                s.energy.parts[may(y)] = part(kwh, 100)
                s.energy.sums[may(y)] = PeriodEnergy(
                    quantity(kwh), consumption=quantity(kwh), coverage=1.0
                )
            sums = s.energy.sums[may(year)]
            s.energy.sums[may(year)] = replace(sums, standby_coverage=parked)
            for name in ("used", "total_consumption"):
                c = compared(s, name)
                assert (c.to_previous.certain, c.to_mean.certain) == (certain, certain)
            for name in ("driving", "driving_consumption"):  # no parking in them
                assert compared(s, name).to_previous.certain


def test_records_that_end_before_an_earlier_period() -> None:
    """T-STA-03: STA-09.1, 09.2: an unfinished year is no year of the mean."""
    end = at("2026-06-01")
    later = span_of("month", D("2027-05-05"))
    for newest, reason in ((end - 2, "after_records"), (end - 1, None), (end, None)):
        s = replace(_years(100, 200), newest=newest)
        for now in (NOW, at("2027-07-01")):  # still to come, or silent since
            c = compared(s, "distance", later, now)
            assert (c.years[0].year, c.years[0].reason) == (2026, reason)
            assert c.years[0].figure.value == 100
            assert c.mean.years == ((2025,) if reason else (2026, 2025))
    # Of the asked period itself only the part up to there is compared.
    s = replace(_years(100, 200), newest=at("2026-05-20"))
    assert compared(s, "distance").reason is None


def test_sources_without_a_current_side() -> None:
    """T-STA-01: STA-09.3: the years of a mean fit each other; 0 km fits all."""
    later = span_of("month", D("2027-05-05"))
    s = but(_years(100, 100, 100), 0, source="myskoda")
    c = compared(s, "trips", later)
    assert [y.reason for y in c.years[:3]] == [None, None, "other_source"]
    assert c.mean.years == (2026, 2025)
    for kms in ((0, 100), (100, 0)):
        for index in (0, 1):
            s = but(_years(*kms), index, source="myskoda")
            c = compared(s, "trips")
            assert c.years[0].reason is None and c.to_previous is not None


# ---------------------------------------------- drivers and lengths (STA-11)


@pytest.mark.parametrize(
    ("distance", "unit", "expected"),
    [
        (9.9, "km", "short"), (10, "km", "middle"), (49.9, "km", "middle"),
        (50, "km", "long"), (6.2, "mi", "short"), (6.3, "mi", "middle"),
        (31.0, "mi", "middle"), (31.1, "mi", "long"),
    ],
)  # fmt: skip
def test_length_of_a_trip(distance: float, unit: str, expected: str) -> None:
    """T-STA-07: STA-11.1, PAR-113."""
    assert length(distance, unit) == expected


def _shared() -> Source:
    """Two drivers, a split trip, a trip by hand, an open one, a rest."""
    trips = [
        trip(1, "2026-05-02", 25),
        trip(2, "2026-05-03", 60),
        trip(3, "2026-05-04", 5),
        trip(4, "2026-05-05", 12, cls="combined_segment"),
        trip(5, "2026-05-06", 8, cls="unallocated"),
    ]
    entries = [
        Entry(1, 25, "anna", True),
        Entry(2, 40, "anna", False), Entry(2, 20, "ben", False),
        Entry(3, 5, OPEN, True),
        Entry(4, 12, "ben", True),
        Entry(5, 6, "ben", False), Entry(5, 2, None, False),
    ]  # fmt: skip
    return source(*trips, entries=entries, energy=Energy())


def test_drivers_and_lengths_of_a_period() -> None:
    """T-STA-07: STA-11.2, 11.4, 11.6 to 11.8, 06.5: all add up to the distance."""
    s = _shared()
    period = Period(s, may(2026), at("2026-06-01"))
    found, rest = groups(period, "driver")
    assert [(g.value, g.distance, g.trips) for g in found] == [
        ("anna", 65, 2), ("ben", 38, 3), (OPEN, 5, 1)
    ]  # fmt: skip
    assert rest == 2 and rest + sum(g.distance for g in found) == 110
    # Only whole trips bring energy, the others lower the share.
    assert s.energy.chosen == [{1}, {4}, {3}]
    assert [g.driving.share for g in found] == [near(25 / 65), near(25 / 38), near(5)]
    found, rest = groups(period, "length")
    assert [(g.value, g.distance, g.trips) for g in found] == [
        ("short", 5, 1), ("middle", 25, 1), ("long", 60, 1), ("combined", 12, 1)
    ]  # fmt: skip
    assert rest == 8 and rest + sum(g.distance for g in found) == 110
    # Without any row: only "open", with a reason instead of 0.
    empty, rest = groups(Period(s, may(2025), at("2025-06-01")), "driver")
    assert [(g.value, g.distance, rest) for g in empty] == [(OPEN, 0, 0)]
    bare = replace(s, energy=None, energy_state="capacity_missing")
    found, _ = groups(Period(bare, may(2026), at("2026-06-01")), "driver")
    assert {g.driving.reason for g in found} == {"capacity_missing"}
    # A driver with parts of trips only: distance, but no energy.
    bare = replace(s, entries=[Entry(2, 40, "anna", False)])
    found, _ = groups(Period(bare, may(2026), at("2026-06-01")), "driver")
    assert (found[0].distance, found[0].driving.reason) == (40, "no_energy")


def test_filters() -> None:
    """T-STA-07: STA-11.1 to 11.3, 11.5, 09.2 `unassigned`."""
    s, window = _shared(), (may(2026), at("2026-06-01"))
    for select, km, number, rest in (
        (Selection("driver", "anna"), 65, 2, 7),  # the open row and what is left
        (Selection("driver", "ben"), 38, 3, 7),
        (Selection("driver", OPEN), 5, 1, 2),
        (Selection("length", "short"), 5, 1, 20),  # combined and unexplained
        (Selection("length", "middle"), 25, 1, 20),
        (Selection("length", "long"), 60, 1, 20),
    ):
        period = Period(s, *window, select)
        assert period["distance"].value == km
        assert period["trips"].value == number
        assert period.rest(select) == rest
        for name in set(FIGURES) - set(FILTERED):
            assert period[name] == Figure(reason="filtered")
        assert period["driving"].value is not None
        unassigned = obstacle(period, "distance") == "unassigned"
        assert unassigned is (rest > 0.05 * 110)
    # The limit: 5 % of the distance of the period, not of the chosen trips.
    for km, reason in ((5.0, None), (5.1, "unassigned")):
        rows = [Entry(1, 100 - km, "anna", True), Entry(2, km, OPEN, True)]
        trips = trip(1, "2026-05-02", 100 - km), trip(2, "2026-05-03", km)
        s = source(*trips, entries=rows)
        period = Period(s, *window, Selection("driver", "anna"))
        assert obstacle(period, "distance") == reason
    # Boundaries of the chosen trips alone.
    rows = [Entry(1, 50, "anna", True), Entry(2, 50, "ben", True)]
    trips = trip(1, "2026-05-01", 50), trip(2, "2026-05-03", 50)
    s = source(*trips, entries=rows)
    for who, reason in (("anna", "boundary"), ("ben", None)):
        period = Period(s, *window, Selection("driver", who))
        assert obstacle(period, "distance") == reason
    assert Period(s, *window, Selection("driver", "ben"))["distance"] == Figure(
        50, 50, 50
    )


# ------------------------------------------------- at one speed (ENE-44, STA-13)


def test_long_trips_at_the_base_speed() -> None:
    """T-STA-10: ENE-44.3, 44.4, STA-13.1: share, reasons and limits."""
    name, window = "converted_consumption", (may(2026), at("2026-06-01"))
    app = {"source": "myskoda"}

    def of(*trips: Trip, unit: str = "km", **long: tuple) -> Figure:
        energy = Energy(long={int(k[1:]): x for k, x in long.items()})
        return Period(source(*trips, energy=energy, unit=unit), *window)[name]

    # Trips from 50 km on count for the share, also those from the app.
    trips = [trip(1, "2026-05-02", 60), trip(2, "2026-05-03", 49.9),
             trip(3, "2026-05-04", 100, **app), trip(4, "2026-05-05", 50),
             trip(5, "2026-05-06", 90, cls="combined_segment"),
             trip(6, "2026-06-02", 80)]  # fmt: skip
    found = of(*trips, i1=(60, 20), i6=(80, 10))
    assert (found.value, found.lo, found.hi) == (20, 18, 23)
    assert (found.reason, found.share, found.km) == (None, near(60 / 210), 60)
    # In miles: 31.0 are less than 50 km, 31.1 more.
    miles = [trip(1, "2026-05-02", 31.0), trip(2, "2026-05-03", 31.1)]
    assert of(*miles, unit="mi", i2=(50.05, 20)).share == near(50.05 / 50.0505984)
    for some, reason, share in (
        (trips[2:4], "not_convertible", 0),
        (trips[1:2], "no_long_trip", None),
        (trips[4:5], "no_long_trip", None),
        ((), "no_evidence", None),
    ):
        found = of(*some)
        assert (found.value, found.reason, found.share) == (None, reason, share)
    # Without energy its state comes first.
    bare = source(*trips, energy_state="capacity_missing")
    assert Period(bare, *window)[name].reason == "capacity_missing"
    assert {g.converted.reason for g in groups(Period(bare, *window), "length")[0]} == {
        "capacity_missing"
    }


def test_long_trips_of_drivers_and_lengths() -> None:
    """T-STA-10: STA-13.3, 13.4, ENE-44.3: split trips and every filter."""
    name, window = "converted_consumption", (may(2026), at("2026-06-01"))
    trips = [trip(1, "2026-05-02", 100), trip(2, "2026-05-03", 80),
             trip(3, "2026-05-04", 60), trip(4, "2026-05-05", 20)]  # fmt: skip
    entries = [
        Entry(1, 100, "anna", True),
        Entry(2, 30, "anna", False), Entry(2, 50, "ben", False),
        Entry(3, 60, OPEN, True), Entry(4, 20, "ben", True),
    ]  # fmt: skip
    long = {1: (100, 20), 2: (80, 25), 3: (60, 30)}
    s = source(*trips, entries=entries, energy=Energy(long=long))
    drivers = {g.value: g.converted for g in groups(Period(s, *window), "driver")[0]}
    assert s.energy.asked == [{1}, set(), {3}]
    lengths = {g.value: g.converted for g in groups(Period(s, *window), "length")[0]}
    for kind, value, use, share, reason in (
        ("driver", "anna", 20, 100 / 130, None),
        ("driver", "ben", None, 0, "not_convertible"),  # only a part of one
        ("driver", OPEN, 30, 1, None),
        ("length", "short", None, None, "no_long_trip"),
        ("length", "middle", None, None, "no_long_trip"),
        ("length", "long", near(5800 / 240), 1, None),
    ):
        found = Period(s, *window, Selection(kind, value))[name]
        assert (found.value, found.reason) == (use, reason), value
        assert found.share == (share and near(share))
        assert found == (drivers if kind == "driver" else lengths)[value]
    assert lengths["combined"].reason == "no_long_trip"


def test_the_base_speed_against_earlier_years() -> None:
    """T-STA-10: STA-13.2: pooled mean, coverage, nothing certain, no app year."""
    name = "converted_consumption"
    kms = {2026: 100, 2025: 60, 2024: 180}

    def years(**app: Any) -> Source:
        trips = [trip(y, f"{y}-05-05", km) for y, km in sorted(kms.items())]
        energy = Energy(long={2026: (100, 30), 2025: (60, 15), 2024: (180, 20)})
        return source(*trips, energy=energy, **app)

    s = years()
    c = compared(s, name)
    assert c.reason is None and c.mean.years == (2025, 2024)
    assert c.mean.figure.value == near(4500 / 240)
    assert (c.mean.figure.lo, c.mean.figure.hi) == (near(16.75), near(21.75))
    for d, value in ((c.to_previous, 15), (c.to_mean, 30 - 18.75)):
        assert d.value == near(value) and d.lo > 0 and d.certain is False
    # 80 % of the long trips are enough.
    for off, reason in ((0, None), (0.1, "coverage")):
        trips = [trip(1, "2026-05-05", 320), trip(2, "2026-05-08", 80 + off),
                 trip(3, "2026-05-09", 49)]  # fmt: skip
        energy = Energy(long={1: (320, 30)})
        assert compared(source(*trips, energy=energy), name).reason == reason
    # A year from the export has long trips, but no value.
    s = years()
    del s.energy.long[2025]
    c = compared(s, name)
    assert (c.years[0].reason, c.years[0].figure.reason) == (
        "no_value",
        "not_convertible",
    )
    assert c.to_previous is None and c.mean.years == (2024,)
    # What rests on an assumption is marked, as for the consumption as driven.
    s = years()
    s.energy.flags = ("assumed_uncharged",)
    assert compared(s, name).current.assumed is True
