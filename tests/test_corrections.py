"""Entries over the published rows: T-LOG-01, T-LOG-23 and the pure parts of
T-LOG-02, T-ANA-09 and T-ENE-29 (LOG-22 to LOG-27, ANA-11).

All trips are invented (GRD-06). Times are hours, distances whole km.
"""

from __future__ import annotations

from random import Random
from typing import Any

import pytest

from custom_components.skoda_analytics.corrections import (
    MANUAL,
    Command,
    Item,
    Link,
    Logbook,
    Receipt,
    Row,
    Segment,
    Target,
    build,
    shares,
)

HOUR = 3_600_000_000
MIN = HOUR // 60
INF = float("inf")


def h(hours: float) -> int:
    return round(hours * HOUR)


def seg(lo: float, hi: float, t0: float, t1: float | None = None, **k: Any) -> Segment:
    """A trip; without an end it drives 60 km an hour."""
    t1 = t0 + (hi - lo) / 60 if t1 is None else t1
    row = {
        "segment_id": round(lo), "cls": "candidate_trip", "state": "consolidated",
        "unit": "km", "chain": "x", "lo": float(lo), "hi": float(hi),
        "start_lo": h(t0) - 5 * MIN, "start_hi": h(t0), "end_lo": h(t1) - MIN,
        "end_hi": h(t1),
    }  # fmt: skip
    return Segment(**row | k)


def gap(lo: float, hi: float, t0: float, t1: float, **k: Any) -> Segment:
    """Unexplained distance."""
    return seg(lo, hi, t0, t1, cls="unallocated", **k)


def on(s: Segment | Row) -> Target:
    """What an entry for a trip stores."""
    if isinstance(s, Row):
        return s.target()
    return Target("row", s.unit, s.lo, s.hi, None, s.start_hi, s.end_hi or s.start_hi)


class Log:
    """Commands with rising numbers."""

    def __init__(self) -> None:
        self.commands: list[Command] = []

    def add(self, kind: str, *targets: Any, **k: Any) -> int:
        about = {x: k.pop(x) for x in ("driver", "concerns") if x in k}
        placed = tuple(t if isinstance(t, Target) else on(t) for t in targets)
        no = 1 + (self.commands[-1].no if self.commands else 0)
        self.commands.append(Command(no, kind, fields=k, targets=placed, **about))
        return no

    def assign(self, driver: str | None, *targets: Any) -> int:
        return self.add("assign", *targets, driver=driver)

    def undo(self, no: int) -> int:
        return self.add("undo", concerns=no)

    def book(self, *segments: Segment, **k: Any) -> Logbook:
        return build(self.commands, segments, **k)


def drivers(book: Logbook) -> list[str]:
    """The driver of each trip, or the state."""
    trips = [r for r in book.rows if r.explained]
    for r in trips:
        assert (r.driver is not None) == (r.driver_state == "assigned")
    return [r.driver or r.driver_state for r in trips]


T1, T2 = seg(90, 100, 10), seg(100, 120, 20)
WIDE = seg(90, 120, 10, 20.4, chain="y")

# name, entries (driver, trip), rows after the recalculation, drivers
PLACES: list[tuple[str, list, list, list[str]]] = [
    ("unchanged", [("A", T1), ("B", T2)], [T1, T2], ["A", "B"]),
    ("no entry", [("A", T1)], [T1, T2], ["A", "open"]),
    ("older history: new chain", [("A", T1), ("B", T2)],
     [seg(90, 100, 10, chain="y"), seg(100, 120, 20, chain="y")], ["A", "B"]),
    ("boundary moved by 0.9", [("A", T1), ("B", T2)],
     [seg(90, 100.9, 10), seg(100.9, 120, 20)], ["A", "B"]),
    ("by 1", [("A", T1), ("B", T2)], [seg(90, 101, 10), seg(101, 120, 20)], ["A", "B"]),
    ("by 1.1", [("A", T1), ("B", T2)],
     [seg(90, 101.1, 10), seg(101.1, 120, 20)], ["mixed", "B"]),
    ("by 1.1, neighbour open", [("A", T1)],
     [seg(90, 101.1, 10), seg(101.1, 120, 20)], ["mixed", "open"]),
    ("divided", [("A", T2)], [seg(100, 110, 20), seg(110, 120, 21)], ["A", "A"]),
    ("divided 1 km from the end", [("A", T2)],
     [seg(100, 101, 20), seg(101, 120, 20.1)], ["A", "A"]),
    ("merged, same", [("A", T1), ("A", T2)], [WIDE], ["A"]),
    ("merged, different", [("A", T1), ("B", T2)], [WIDE], ["mixed"]),
    ("merged, 10 km open", [("B", T2)], [WIDE], ["mixed"]),
    ("merged, 1 km open", [("B", T2)], [seg(99, 120, 19, 20.4)], ["B"]),
    ("merged, 1 km open at the end", [("B", T2)], [seg(100, 121, 20, 22)], ["B"]),
    ("merged, 1.1 km open", [("B", T2)], [seg(98.9, 120, 19, 20.4)], ["mixed"]),
    ("merged, 1.1 km at the end", [("B", T2)], [seg(100, 121.1, 20, 22)], ["mixed"]),
    ("merged, 1 km of another", [("A", seg(99, 100, 19)), ("B", T2)],
     [seg(99, 120, 19, 20.4)], ["mixed"]),
    ("merged over days", [("A", T1), ("B", seg(100, 120, 399))],
     [seg(90, 120, 10, 400)], ["mixed"]),
    ("gap of 1 km inside", [("A", T1), ("A", seg(101, 120, 21))],
     [seg(90, 120, 10, 22)], ["A"]),
    ("two gaps of 1 km", [("A", T1), ("A", seg(101, 110, 21)),
     ("A", seg(111, 120, 22))], [seg(90, 120, 10, 23)], ["mixed"]),
    ("1 km open at each end and inside", [("A", seg(91, 100, 10)),
     ("A", seg(101, 119, 21))], [seg(90, 120, 10, 22)], ["A"]),
    ("gap of 1.1 km inside", [("A", T1), ("A", seg(101.1, 120, 21))],
     [seg(90, 120, 10, 22)], ["mixed"]),
    ("1 km trip, both ends moved", [("A", T1), ("B", seg(100, 101, 15)),
     ("C", seg(101, 110, 20))],
     [seg(90, 101, 10), seg(101, 102, 15), seg(102, 110, 20)], ["A", "B", "C"]),
    ("the same, seen in one report, narrower times", [("A", T1),
     ("B", seg(100, 101, 15, 15)), ("C", seg(101, 110, 20))],
     [seg(90, 101, 10), seg(101, 102, 14.9, 14.9), seg(102, 110, 20)],
     ["A", "B", "C"]),
    ("1 km trip beside an assigned one", [("B", T2)],
     [seg(100, 119, 20), seg(119, 121, 25)], ["B", "open"]),
    ("later entry on one part", [("A", T2), ("B", seg(110, 120, 21))],
     [seg(100, 110, 20), seg(110, 120, 21)], ["A", "B"]),
    ("... merged again", [("A", T2), ("B", seg(110, 120, 21))], [T2], ["mixed"]),
    ("reassigned after a moved boundary",
     [("A", T1), ("B", T2), ("C", seg(101, 120, 20))],
     [seg(90, 101, 10), seg(101, 120, 20)], ["A", "C"]),
    ("... and moved back", [("A", T1), ("B", T2), ("C", seg(101, 120, 20))],
     [T1, T2], ["A", "C"]),
    ("... of a 1 km trip without a common km", [("B", seg(100, 101, 15)),
     ("D", seg(101, 102, 15))], [seg(101, 102, 15), seg(102, 110, 20)], ["D", "open"]),
    ("none", [("A", T2), (None, T2)], [T2], ["open"]),
    ("none on a part", [("A", T2), (None, seg(110, 120, 21))], [T2], ["mixed"]),
    ("other unit", [("A", T2)], [seg(100, 120, 20, unit="mi")], ["open"]),
    ("24 h later", [("A", T2)], [seg(100, 120, 20 + 1 / 3 + 24, 45)], ["A"]),
    ("more than 24 h later", [("A", T2)], [seg(100, 120, 44.4, 45)], ["open"]),
    ("24 h earlier", [("A", T2)], [seg(100, 120, -5, -4)], ["A"]),
    ("more than 24 h earlier", [("A", T2)], [seg(100, 120, -5, -4.1)], ["open"]),
    ("24 h and 1 µs later", [("A", T2)],
     [T2._replace(start_hi=h(20 + 1 / 3 + 24) + 1, end_hi=h(45))], ["open"]),
    ("another chain with 1 km in common", [("A", seg(105, 106, 2.3))],
     [seg(105, 110, 2.28, chain="z"), seg(105, 106, 2.3)], ["open", "A"]),
    ("two chains equally near", [("A", seg(100, 120, 20))],
     [seg(100, 110, 20), seg(109, 120, 20, chain="z")], ["A", "A"]),
    ("the row nearer in time, not in its start", [("A", seg(100, 101, 15))],
     [seg(80, 101, 5, 14.9), seg(101, 102, 16)], ["mixed", "open"]),
    ("equally near in time, the larger overlap", [("A", seg(100, 101, 15, 15))],
     [seg(90, 101, 10, 14), seg(101, 102, 16)], ["mixed", "open"]),
    ("1 km in common, times touch", [("A", seg(100, 102, 15, 16))],
     [seg(90, 101, 10, 15), seg(101, 120, 17)], ["mixed", "open"]),
    ("... just not", [("A", seg(100, 102, 15, 16))],
     [seg(90, 101, 10, 15)._replace(end_hi=h(15) - 1), seg(101, 120, 17)],
     ["open", "open"]),
    ("last km merged, times moved away", [("B", T2), ("A", seg(119, 120, 25))],
     [T2], ["mixed"]),
    ("no common km, entered later", [("A", seg(101, 102, 15)),
     ("B", seg(100, 101, 15))], [seg(101, 102, 15)], ["B"]),
    ("no common km, entered again", [("A", seg(100, 101, 15)),
     ("B", seg(100, 101, 15))], [seg(101, 102, 15)], ["B"]),
    ("regression: values again in a new chain", [("A", seg(100, 106, 2.3))],
     [seg(100, 106, 2.3), seg(100, 104, 4, chain="z")], ["A", "open"]),
    ("... both", [("A", seg(100, 106, 2.3)), ("B", seg(100, 104, 4))],
     [seg(100, 106, 2.3), seg(100, 104, 4, chain="z")], ["A", "B"]),
    ("app journey, later history for a part of it", [("A", seg(100, 150, 20, 21))],
     [seg(100, 120, 20, 20.4, chain="myskoda"), seg(120, 150, 20.4, 21, chain="h")],
     ["A", "A"]),
    ("neighbour of another chain nearer in time", [("B", seg(100, 130, 20, 20.5))],
     [seg(50, 100, 18, 19, chain="myskoda"), seg(100, 130, 23, 23.5, chain="h")],
     ["open", "B"]),
    ("became unexplained beside another trip", [("A", T1), ("B", T2)],
     [T1, gap(100, 120, 15, 25)], ["A"]),
    ("... which took 1 km of it", [("A", T1), ("B", T2)],
     [seg(90, 101, 10), gap(101, 120, 15, 25)], ["A"]),
    ("1 km merged, times moved away", [("A", seg(99, 100, 19)), ("B", T2)],
     [seg(99, 120, 19.5, 20.4)], ["mixed"]),
    ("2 km trip, both ends moved, later", [("A", seg(100, 102, 15))],
     [seg(101, 103, 15.2)], ["A"]),
    ("... by 1.1", [("A", seg(100, 102, 15))], [seg(101.1, 103, 15.2)], ["open"]),
    ("end before the start", [("A", seg(100, 101, 20, 19.5))],
     [seg(100, 101, 20, 19.5)], ["A"]),
]  # fmt: skip


@pytest.mark.parametrize("case", PLACES, ids=lambda c: c[0])
def test_drivers_after_a_recalculation(case: tuple) -> None:
    """T-LOG-01: LOG-22.2 to 22.5, LOG-23.1, 23.3."""
    _, entries, rows, want = case
    log = Log()
    for driver, trip in entries:
        log.assign(driver, trip)
    book = log.book(*rows)
    assert drivers(book) == want
    # Without the entries' effect nothing is lost: each is somewhere or listed.
    for c in log.commands:
        assert book.places(c) or c.driver is None or c.no in book.orphaned


def test_a_wider_entry_is_named() -> None:
    """LOG-22: one entry over the parts of a divided trip."""
    log = Log()
    log.assign("A", T2)
    for rows, want in (
        ([T2], [False]),
        ([seg(100, 119, 20)], [False]),
        ([seg(100, 118.9, 20)], [True]),
        ([seg(101, 120, 20)], [False]),
        ([seg(101.1, 120, 20)], [True]),
    ):
        assert [r.wider_entry for r in log.book(*rows).rows] == want


def test_orphaned_and_back() -> None:
    """LOG-22.1, 22.6: unexplained distance takes no driver; the entry waits."""
    log = Log()
    no = log.assign("A", T1, T2)
    lost = log.book(T1, gap(100, 120, 15, 30))
    assert (drivers(lost), lost.orphaned) == (["A"], {no: {1}})
    assert [r.numbers for r in lost.rows if not r.explained] == [{"manual": 0}]
    again = log.book(T1, T2)
    assert (drivers(again), again.orphaned) == (["A", "A"], {})
    log.assign("B", T2)
    assert log.book(T1, gap(100, 120, 15, 30)).orphaned == {no + 1: {0}}
    log.assign(None, T2)
    assert not log.book(T1, gap(100, 120, 15, 30)).orphaned  # nothing to lose


def _recalculated(r: Random, times: str, merge: float) -> tuple[list, list, list]:
    """Invented trips, their borders moved by up to 1 km, some of them merged."""
    lo, t, trips = 0, 0.0, []
    for _ in range(12):
        km = r.choice((1, 1, 2, 3, 5, 8, 20, 60))
        t += r.uniform(0.6, 30)
        trips.append(seg(lo, lo + km, t, t if times == "one report" else None))
        lo, t = lo + km, t + km / 60
    keep = [0, *(i for i in range(1, 12) if r.random() >= merge), 12]
    edges = [0, *(trips[i].lo + r.choice((-1, 0, 0, 1)) for i in keep[1:-1]), lo]
    early = 0.15 if times == "narrower" else 0
    rows = [
        seg(a, b, trips[i].start_hi / HOUR - early, trips[j - 1].end_hi / HOUR - early,
            chain="y")
        for a, b, i, j in zip(edges, edges[1:], keep, keep[1:], strict=False) if b > a
    ]  # fmt: skip
    return trips, rows, edges


@pytest.mark.parametrize("times", ["same", "one report", "narrower"])
def test_moved_borders_keep_every_driver(times: str) -> None:
    """T-LOG-01: LOG-22.4 with a known true driver of each trip."""
    seen = 0
    for number in range(150):
        r = Random(number)
        trips, rows, edges = _recalculated(r, times, 0)
        if any(b <= a for a, b in zip(edges, edges[1:], strict=False)):
            continue
        truth = [r.choice(("A", "B", None)) for _ in trips]
        log = Log()
        for driver, trip in zip(truth, trips, strict=True):
            if driver:
                log.assign(driver, trip)
        assert drivers(log.book(*rows)) == [d or "open" for d in truth], number
        seen += len(rows)
    assert seen > 600


def test_merged_trips_never_get_a_wrong_driver() -> None:
    """T-LOG-01: LOG-22.5, 23.3; a new entry changes its own trip only."""
    assigned = 0
    for number in range(300):
        r = Random(number)
        trips, rows, edges = _recalculated(r, "same", 0.2)
        if any(b <= a for a, b in zip(edges, edges[1:], strict=False)):
            continue
        log, truth = Log(), {}
        for trip in trips:
            if r.random() < 0.8:
                driver = r.choice("AB")
                log.assign(driver, trip)
                truth |= dict.fromkeys(range(int(trip.lo), int(trip.hi)), driver)
        before = log.book(*rows)
        # Only a trip of 1 km whose kilometre now belongs to the next one.
        lost = [before.commands[no].targets[0] for no in before.orphaned]
        assert all(x.hi - x.lo == 1 for x in lost)
        for row, driver in zip(before.rows, drivers(before), strict=True):
            if row.driver:
                own = [truth.get(km) for km in range(int(row.lo), int(row.hi))]
                assert sum(d != driver for d in own) <= 3
                assigned += 1
        changed = r.randrange(len(rows))
        log.assign("C", before.rows[changed])
        want = drivers(before)
        want[changed] = "C"
        assert drivers(log.book(*rows)) == want, number
    assert assigned > 300


# ------------------------------------------------------ note, hide, undo


def test_notes() -> None:
    """LOG-23.2, 23.4: replaced, removed, and in the order of the kilometres."""
    log = Log()
    log.add("note", T2, note="second")
    log.add("note", T1, note="old")
    log.add("note", T1, note="first")
    rows = log.book(T1, T2).rows
    assert [r.notes for r in rows] == [["first"], ["second"]]
    assert rows[0].numbers == {"driver": 0, "note": 3, "hidden": 0, "split": 0}
    assert [r.notes for r in log.book(WIDE).rows] == [["first", "second"]]
    log.add("note", T2, note="")
    assert [r.notes for r in log.book(T1, T2).rows] == [["first"], []]
    log.add("note", T1)  # its text was deleted offline
    assert [r.notes for r in log.book(T1, T2).rows] == [[], []]


def test_hidden() -> None:
    """LOG-27.1, 27.2: hidden only if hiding covers the whole trip."""
    log = Log()
    log.add("hide", T2)
    for rows, want in (
        ([T1, T2], [False, True]),
        ([seg(100, 110, 20), seg(110, 120, 21)], [True, True]),
        ([WIDE], [False]),
        ([seg(100, 119, 20), seg(119, 121, 25)], [True, False]),
    ):
        assert [r.hidden for r in log.book(*rows).rows] == want
    log.add("restore", T2)
    assert [r.hidden for r in log.book(T1, T2).rows] == [False, False]


def test_undo_restores_the_state_before() -> None:
    """T-LOG-02: LOG-24.6; an undo can be undone; numbers never fall (24.1)."""
    log = Log()
    states, numbers = [drivers(log.book(T1, T2))], [0]

    def step(no: int) -> None:
        book = log.book(T1, T2)
        states.append(drivers(book))
        numbers.append(book.rows[1].numbers["driver"])
        assert book.rows[1].numbers == {
            "driver": no,
            "note": 0,
            "hidden": 0,
            "split": 0,
        }

    step(log.assign("A", T1, T2))
    step(log.assign("B", T2))
    step(log.undo(2))
    step(log.undo(3))
    step(log.undo(4))
    step(log.undo(1))
    assert states == [
        ["open", "open"], ["A", "A"], ["A", "B"], ["A", "A"], ["A", "B"], ["A", "A"],
        ["open", "open"],
    ]  # fmt: skip
    book = log.book(T1, T2)
    assert [n for n in range(1, 7) if book.effective(n)] == [3, 5, 6]
    assert not book.effective(7)


def test_what_forbids_an_undo() -> None:
    """T-LOG-02: LOG-24.6, 24.8."""
    log = Log()
    both = log.assign("A", T1, T2)
    note = log.add("note", T2, note="x")
    assert log.book(T1, T2).undo_refused(both) is None  # another field
    later = log.assign("B", T2)
    book = log.book(T1, T2)
    assert (book.undo_refused(both), book.undo_refused(later)) == ("conflict", None)
    back = log.undo(later)
    book = log.book(T1, T2)
    assert book.undo_refused(both) is None  # an undo does not block
    assert book.undo_refused(back) is None
    assert book.undo_refused(later) == "not_found"  # has no effect any more
    log.assign("C", T1)
    book = log.book(T1, T2)
    assert book.undo_refused(back) is None  # T1 is no target of `later`
    assert book.undo_refused(both) == "conflict"
    log.assign("C", T2)
    assert log.book(T1, T2).undo_refused(back) == "conflict"
    assert log.book(T1, T2).undo_refused(note) is None
    assert log.book(T1, T2).undo_refused(99) == "not_found"
    driver = log.add("rename_driver")
    assert log.book(T1, T2).undo_refused(driver) == "not_found"

    log = Log()
    split = log.add("split", T2, at=110)
    log.add("split", T2, at=105)
    parts = log.book(T2).rows
    log.assign("A", parts[2])
    assert log.book(T2).undo_refused(split) is None  # drivers do not hold it
    remove = log.add("remove_split", concerns=split)
    assert log.book(T2).undo_refused(split) == "conflict"
    assert log.book(T2).undo_refused(remove) is None
    assert log.book(T2).rows[0].numbers["split"] == remove


# ------------------------------------------------------------------ split


def spans(book: Logbook) -> list[tuple]:
    return [(r.lo, r.hi, r.origin) for r in book.rows]


def test_split_and_its_times() -> None:
    """T-LOG-23: LOG-25.1, 25.2, 25.4."""
    log = Log()
    trip = seg(100, 120, 20, 21, start_lo=h(19.9))
    first = log.add("split", trip, at=110, time=h(20.5))
    a, b = log.book(trip).rows
    assert (a.start, a.end) == ((h(19.9), h(20)), (h(20.5), h(20.5)))
    assert (b.start, b.end) == ((h(20.5), h(20.5)), (h(21) - MIN, h(21)))
    assert (a.segment_id, a.split_lo, a.split_hi) == (100, None, first)
    assert (b.split_lo, b.split_hi) == (first, None)
    for time, inside in (
        (h(19.9), True), (h(19.9) - 1, False), (h(21), True), (h(21) + 1, False),
        (None, False),
    ):  # fmt: skip
        log = Log()
        log.add("split", trip, at=110, time=time)
        a, b = log.book(trip).rows
        assert a.end == ((time, time) if inside else (h(19.9), h(21)))
        want = (max(time, h(20)),) * 2 if inside else (h(19.9), h(21))
        assert b.start == want
        assert a.distance + b.distance == 20
    log = Log()
    log.add("split", seg(100, 120, 20, 21, start_lo=None), at=110, time=h(20) - 1)
    a, _ = log.book(seg(100, 120, 20, 21, start_lo=None)).rows
    assert a.end == (None, h(21))
    # In any order, also of a part that is whole again.
    log = Log()
    one = log.add("split", T2, at=110, time=h(20.1))
    part = log.book(T2).rows[1]
    log.add("split", part, at=115, time=h(20.2))
    log.add("split", T2, at=101, time=h(20.01))
    assert [r[0] for r in spans(log.book(T1, T2))] == [90, 100, 101, 110, 115]
    log.add("remove_split", concerns=one)
    assert [r[0] for r in spans(log.book(T1, T2))] == [90, 100, 101, 115]


def test_the_same_split_twice() -> None:
    """T-LOG-02: LOG-24.7, 25.1: undone, made again, and the undo undone."""
    log = Log()
    log.undo(log.add("split", T2, at=110))
    again = log.add("split", T2, at=110)
    assert not log.book(T1, T2).collisions
    log.undo(2)
    assert log.book(T1, T2).collisions == [("outside", again)]
    log = Log()
    log.add("split", T2, at=110)
    log.add("split", T2, at=115)
    assert not log.book(T1, T2).collisions


def test_split_with_drivers() -> None:
    """T-LOG-23: LOG-22.1, 24.8; the parts keep apart with and without a time."""
    for time in (None, h(20.1)):
        log = Log()
        split = log.add("split", T2, at=110, time=time)
        a, b = log.book(T2).rows
        log.assign("A", a)
        assert drivers(log.book(T2)) == ["A", "open"]
        log.assign("B", b)
        assert drivers(log.book(T2)) == ["A", "B"]
        log.undo(split)
        assert drivers(log.book(T2)) == ["mixed"]


def test_split_after_a_recalculation() -> None:
    """T-LOG-23: LOG-25.5."""
    for rows, want in (
        ([seg(100, 120, 20, chain="y")], [100, 110]),
        ([seg(100, 111, 20), seg(111, 120, 21)], [100, 111]),
        ([seg(100, 111.1, 20), seg(111.1, 120, 21)], [100, 110, 111.1]),
        ([seg(100, 109, 20), seg(109, 120, 21)], [100, 109]),
        ([seg(100, 110, 20), seg(110, 120, 21)], [100, 110]),
        ([seg(100, 106, 2, 3), seg(100, 120, 20)], [100, 100, 110]),
        ([gap(100, 120, 10, 30)], [100]),
    ):
        log = Log()
        no = log.add("split", T2, at=110)
        book = log.book(*rows)
        assert [r.lo for r in book.rows] == want
        assert book.orphaned == ({no: {0}} if not book.rows[0].explained else {})
    # 1 km from an end: that end is no division, wherever it moves by 1 km.
    log = Log()
    log.add("split", T2, at=101)
    assert [r.lo for r in log.book(T1, T2).rows] == [90, 100, 101]
    moved = [seg(90, 99, 10), seg(99, 120, 20)]
    assert [r.lo for r in log.book(*moved).rows] == [90, 99, 101]
    log = Log()
    log.add("split", T2, at=119)
    assert [r.lo for r in log.book(seg(100, 121, 20)).rows] == [100, 119]
    assert [r.lo for r in log.book(T2).rows] == [100, 119]
    # A border that the boundary has reached divides nothing.
    for at, rows in (
        (101, [seg(90, 101, 10), seg(101, 120, 20)]),
        (119, [seg(100, 119, 20), seg(119, 130, 25)]),
    ):
        log = Log()
        log.add("split", T2, at=at)
        assert len(log.book(*rows).rows) == 2
    log = Log()
    log.add("split", seg(100, 103, 20), at=102)
    rows = log.book(seg(100, 101, 20), seg(101, 103, 20.1)).rows
    assert [r.lo for r in rows] == [100, 101, 102]
    # After an odometer regression only the trip it was made for.
    log = Log()
    old = seg(100, 106, 2.3)
    log.add("split", old, at=103)
    rows = log.book(old, seg(100, 104, 4, chain="z")).rows
    assert [(r.lo, r.hi) for r in rows] == [(100, 103), (103, 106), (100, 104)]


# ------------------------------------------------------------ manual trip


def test_manual_trip() -> None:
    """T-LOG-23: LOG-26.3, 26.5; driver and split like any other trip."""
    empty = gap(100, 150, 10, 40)
    log = Log()
    no = log.add("manual_trip", empty, lo=110, hi=130, start=h(20), end=h(21))
    log.add("manual_trip", empty, lo=130, hi=150, start=h(21), end=h(22))
    book = log.book(empty)
    assert not book.collisions and not book.superseded
    rows = sorted(book.rows, key=lambda r: r.lo)
    assert [(r.lo, r.hi, r.cls) for r in rows] == [
        (100, 110, "unallocated"), (110, 130, MANUAL), (130, 150, MANUAL),
    ]  # fmt: skip
    trip = rows[1]
    assert (trip.start, trip.end, trip.command) == ((h(20),) * 2, (h(21),) * 2, no)
    assert trip.origin == "manual" and trip.explained
    log.assign("A", trip)
    assert drivers(log.book(empty)) == ["A", "open"]
    log.add("split", trip, at=120)
    assert drivers(log.book(empty)) == ["A", "A", "open"]


def test_manual_trip_beside_recorded_ones() -> None:
    """T-LOG-01, T-LOG-23: LOG-26.4; no kilometre counts twice."""
    empty = gap(100, 150, 10, 40)
    for lo, hi, rows, want in (
        (110, 130, [seg(100, 150, 20)], None),  # recorded over all of it
        (110, 130, [seg(100, 150, 30)], None),  # whatever the times
        (110, 130, [seg(100, 111, 12), gap(111, 150, 13, 40)], (111, 130)),
        (110, 130, [gap(100, 129, 10, 30), seg(129, 150, 35)], (110, 129)),
        (110, 130, [gap(100, 114, 10, 15), seg(114, 118, 16), gap(118, 150, 17, 40)],
         (118, 130)),
        (110, 130, [gap(100, 111, 10, 12), seg(111, 150, 30)], (110, 111)),
        (110, 130, [gap(100, 110.9, 10, 12), seg(110.9, 150, 30)], None),
        (110, 111, [empty], (110, 111)),
        (110, 111, [gap(100, 110, 10, 12), seg(110, 150, 20)], None),
        (110, 130, [gap(100, 119, 10, 15), seg(119, 121, 16), gap(121, 150, 17, 40)],
         (110, 119)),
        (110, 130, [gap(100, 125, 10, 15), seg(125, 127, 16), gap(127, 150, 17, 40)],
         (110, 125)),
        (110, 130, [empty, seg(100, 150, 45, chain="z")], (110, 130)),
    ):  # fmt: skip
        log = Log()
        no = log.add("manual_trip", empty, lo=lo, hi=hi, start=h(20), end=h(21))
        log.assign("A", Target("row", "km", lo, hi, None, h(20), h(21)))
        book = log.book(*rows)
        trips = [(r.lo, r.hi) for r in book.rows if r.cls == MANUAL]
        assert trips == ([want] if want else []), rows
        assert book.superseded == (set() if want else {no})
        chain = [r for r in book.rows if r.chain == "x"]
        assert sum(r.distance for r in chain) == 50
        edges = sorted((r.lo, r.hi) for r in chain)
        assert all(a[1] == b[0] for a, b in zip(edges, edges[1:], strict=False))
    # Its driver passes to the recorded trip.
    log = Log()
    log.add("manual_trip", empty, lo=100, hi=150, start=h(20), end=h(21))
    log.assign("A", Target("row", "km", 100, 150, None, h(20), h(21)))
    assert drivers(log.book(seg(100, 150, 19))) == ["A"]
    # Nothing there at all.
    book = log.book(seg(500, 510, 20))
    assert (book.orphaned, book.superseded) == ({1: {0}, 2: {0}}, set())
    log = Log()
    log.add("manual_trip", empty, lo=110, hi=130, start=h(20), end=h(21))
    assert log.book(seg(80, 110, 20)).orphaned == {1: {0}}


def test_entries_of_a_trip_that_is_unexplained_again() -> None:
    """T-LOG-01: LOG-22.4, 22.6, 24.8: never those of the trip beside it."""
    for km in (1, 2):
        a, b = seg(100 - km, 100, 10), seg(100, 100 + km, 12)
        log = Log()
        log.assign("A", a)
        log.assign("B", b)
        log.add("hide", b)
        log.add("note", b, note="b")
        log.add("split", b, at=100.5)
        for rows in ([a, gap(100, 100 + km, 11, 12)], [gap(100 - km, 100, 9, 10), b]):
            book = log.book(*rows)
            (trip, *more) = [r for r in book.rows if r.explained]
            if rows[0] is a:
                assert (trip.driver, trip.hidden, trip.notes) == ("A", False, [])
                assert (more, book.orphaned) == ([], dict.fromkeys((2, 3, 4, 5), {0}))
            else:
                assert {r.driver for r in (trip, *more)} == {"B"}
                assert book.orphaned == {1: {0}}
    # Unexplained distance beside it, or in a part of it, takes nothing away.
    for rows in (
        [gap(99, 100, 9, 10), seg(101, 102, 10)],
        [seg(100, 100.5, 12), gap(100.5, 101, 12.1, 13)],
    ):
        log = Log()
        log.assign("A", seg(100, 101, 10))
        assert drivers(log.book(*rows)) == ["A"]
    # Only its times are others: still the same trip.
    log = Log()
    log.assign("A", T := seg(100, 101, 10))
    later = seg(101, 102, 11, start_lo=T.start_lo)
    assert drivers(log.book(later)) == ["A"]


def test_manual_trip_after_a_long_outage() -> None:
    """T-LOG-23: LOG-26.4: the times entered count, not the end of the outage."""
    empty = gap(100, 200, 120, 120, start_lo=0)
    log = Log()
    no = log.add("manual_trip", empty, lo=150, hi=180, start=h(50), end=h(51))
    rows = [seg(100, 140, 20), gap(140, 200, 72, 72, start_lo=h(21))]
    book = log.book(*rows)
    assert not book.superseded
    (trip,) = [r for r in book.rows if r.cls == MANUAL]
    assert (trip.lo, trip.hi, trip.command) == (150, 180, no)
    left = [r for r in book.rows if not r.explained]
    assert [r.numbers["manual"] for r in left] == [no, no]


def test_places_offered() -> None:
    """LOG-30.2: the whole numbers a split and a manual trip can use."""
    for make, lo, hi, want in (
        (seg, 100, 101, None), (seg, 100, 102, (101, 101)), (seg, 100, 103, (101, 102)),
        (seg, 100.4, 101, None), (seg, 100.4, 101.2, (101, 101)),
        (seg, 100.4, 103.2, (101, 103)),
        (gap, 100, 101, (100, 101)), (gap, 100.4, 101.9, None),
        (gap, 100.4, 102, (101, 102)), (gap, 100.4, 103.2, (101, 103)),
    ):  # fmt: skip
        (row,) = Log().book(make(lo, hi, 10, 11)).rows
        assert row.places == want, (make.__name__, lo, hi)


def test_times_offered() -> None:
    """LOG-30.2: beside a manual trip less time is left; LOG-30.4: the day."""
    before, empty = seg(90, 100, 5, 6), gap(100, 150, 10, 40, start_lo=None)
    late = gap(200, 210, 60, 70, start_lo=h(55))
    log = Log()
    book = log.book(before, empty, late)
    times = {r.lo: book.times(r) for r in book.rows}
    assert times == {
        90: (h(5) - 5 * MIN, h(6)),
        100: (h(6), h(40)),  # not before the end of the trip before it
        200: (h(55), h(70)),
    }
    miles = seg(50, 60, 7, 8, unit="mi")  # says nothing about kilometres
    beside = seg(80, 90, 10, 12)  # began in the same instant
    for more, first in ((miles, h(6)), (beside, h(12))):
        book = log.book(before, more, empty)
        (row,) = (r for r in book.rows if r.lo == 100)
        assert book.times(row)[0] == first
    alone = log.book(empty)
    assert alone.times(alone.rows[0]) == (None, h(40))
    log.add("manual_trip", empty, lo=110, hi=130, start=h(20), end=h(21))
    log.add("manual_trip", empty, lo=130, hi=140, start=h(25), end=h(26))
    for rows, first in (([before, empty, late], h(6)), ([empty], None)):
        book = log.book(*rows)
        times = {r.lo: book.times(r) for r in book.rows if 100 <= r.lo < 200}
        assert times == {
            100: (first, h(20)), 110: (h(20), h(21)), 130: (h(25), h(26)),
            140: (h(26), h(40)),
        }  # fmt: skip
    log.add("split", before, at=95, time=h(5.5))
    parts = log.book(before, empty).rows[:2]
    assert [(r.start[1], r.begin) for r in parts] == [(h(5), h(5)), (h(5.5), h(5))]


def test_nothing_left_of_an_entry() -> None:
    """LOG-30.9: only an entry without any row is gone."""
    log = Log()
    no = log.assign("A", T1, T2)
    lost = gap(90, 100, 5, 14), gap(100, 120, 15, 30)
    for rows, gone in (((T1, T2), False), ((T1, lost[1]), False), (lost, True)):
        assert log.book(*rows).gone(no) == gone


def test_manual_trips_do_not_overlap() -> None:
    """LOG-26.2: neither in distance nor in time, which rise together."""
    empty = gap(100, 150, 10, 40)
    for lo, hi, start, end, collides in (
        (130, 140, 21, 22, False), (129, 140, 21, 22, True), (100, 110, 19, 20, False),
        (100, 111, 19, 20, True), (130, 140, 20.9, 22, True),
        (100, 110, 19, 20.1, True), (130, 140, 18, 19, True),
        (100, 110, 22, 23, True),
    ):  # fmt: skip
        log = Log()
        log.add("manual_trip", empty, lo=110, hi=130, start=h(20), end=h(21))
        no = log.add("manual_trip", empty, lo=lo, hi=hi, start=h(start), end=h(end))
        book = log.book(empty)
        assert book.collisions == ([("overlap", no)] if collides else []), (lo, start)
        assert sum(r.cls == MANUAL for r in book.rows) == 2 - collides
        assert sum(r.distance for r in book.rows) == 50
        log.undo(1)
        assert not log.book(empty).collisions
        log.undo(3)  # LOG-24.7: the first one comes back
        assert bool(log.book(empty).collisions) == collides


# ------------------------------------------- markers, receipts and links


def test_markers() -> None:
    """ENE-39.1: changed, removed, undone; in the order of their time."""
    log = Log()
    late = log.add("marker", marker="tyres_winter", at=h(200), note="n")
    log.add("marker", marker="software", at=h(100))
    summer = log.add("marker", marker="tyres_summer", at=h(50))
    assert [(m.no, m.note) for m in log.book().markers] == [(3, ""), (2, ""), (1, "n")]
    assert log.book().entries("v").vehicles["v"].tyres == (
        (h(50), False),
        (h(200), True),
    )
    change = log.add("change_marker", concerns=late, at=h(50))
    book = log.book()
    assert book.collisions == [("overlap", change)]
    assert [m.number for m in book.markers] == [change, summer, 2]
    assert book.undo_refused(late) == "conflict" and book.undo_refused(change) is None
    log.undo(change)
    gone = log.add("remove_marker", concerns=summer)
    book = log.book()
    assert (len(book.markers), book.collisions) == (2, [])
    log.undo(gone)
    assert len(log.book().markers) == 3


def item(role: str, x: Item) -> Target:
    return Target(role, None, 0, 0, x.key, x.lo, x.hi)


C1, C2 = Item(1, "s:1", h(10), h(12)), Item(2, "s:2", h(20), h(22))
S1, S2 = Item(7, "s:7", h(10), h(13)), Item(8, "s:8", h(20), h(23))


def test_receipts_and_their_charges() -> None:
    """T-ENE-29: ENE-40.1, LOG-22.7: by the key, else the only one at that time."""
    log = Log()
    log.add("receipt", item("charge", C1), kwh=30.0)
    no = log.add("receipt", item("charge", C1), kwh=31.0)
    book = log.book(charges=[C1, C2])
    assert book.receipts == {1: Receipt(no, 31.0)}
    assert book.entries("v").vehicles["v"].receipts == {1: 31.0}
    assert book.charge_numbers["charge", 1, "receipt"] == no
    assert not book.orphaned
    assert ("charge", 2, "receipt") not in book.charge_numbers
    # An import puts another charge in its place.
    other = Item(5, "i:5", h(11), h(14))
    assert log.book(charges=[other, C2]).receipts == {5: Receipt(no, 31.0)}
    twice = [other, Item(6, "i:6", h(9), h(10.5))]
    book = log.book(charges=twice)
    assert (book.receipts, book.orphaned) == ({}, {no: {0}})
    assert log.book(charges=[C2]).orphaned == {no: {0}}
    for lo, found in ((h(12), False), (h(12) - 1, True)):
        assert bool(log.book(charges=[Item(5, "i:5", lo, h(14))]).receipts) == found
    # The key decides, wherever its times are now.
    moved = [Item(1, "s:1", h(30), h(31)), other]
    assert log.book(charges=moved).receipts == {1: Receipt(no, 31.0)}
    assert book.undo_refused(1) is None
    assert log.book(charges=[C1]).undo_refused(1) == "conflict"
    assert log.book(charges=[C1]).undo_refused(no) is None
    # A receipt for a charge that lies where two were: none is used.
    second = log.add("receipt", item("charge", C2), kwh=5.0)
    merged = Item(9, "i:9", h(9), h(23))
    book = log.book(charges=[merged])
    assert (book.receipts, book.unused) == ({}, {no, second})
    log.add("link", item("session", S1), item("charge", merged), to="charge")
    log.undo(log.add("receipt", item("charge", merged), kwh=1.0))
    book = log.book(charges=[merged, C2], sessions=[S1])
    assert book.landed("receipt", "charge", 9) == [1, no]
    assert book.landed("receipt", "charge", 2) == [second]
    # A new one for it names those that it replaces.
    new = log.add(
        "receipt", item("charge", merged), kwh=36.0, replaces=[no, second]
    )  # fmt: skip
    book = log.book(charges=[merged])
    assert (book.receipts, book.unused) == ({9: Receipt(new, 36.0)}, set())
    log.add("receipt", item("charge", merged), kwh=None)
    book = log.book(charges=[merged])
    assert (book.receipts, book.unused) == ({}, set())
    assert not log.book(charges=[C2]).orphaned.keys() & {new, new + 1}
    log.undo(new + 1)
    assert log.book(charges=[merged]).receipts == {9: Receipt(new, 36.0)}


def test_links_of_the_wallbox() -> None:
    """T-ENE-29: ENE-41.1, 41.2."""
    world: dict[str, Any] = {"charges": [C1, C2], "sessions": [S1, S2]}
    log = Log()
    first = log.add("link", item("session", S1), item("charge", C1), to="charge")
    log.add("link", item("session", S2), to="other")
    book = log.book(**world)
    assert book.links == {7: Link(first, 1), 8: Link(2, None)}
    assert book.entries("v").links == {7: 1, 8: None}
    assert book.charge_numbers["charge", 1, "link"] == first
    # Changed, and taken by a second session.
    log.add("link", item("session", S1), item("charge", C2), to="charge")
    book = log.book(**world)
    assert (book.links[7], book.collisions) == (Link(3, 2), [])
    log.add("link", item("session", S2), item("charge", C2), to="charge")
    book = log.book(**world)
    assert (book.links, book.unused) == ({}, {3, 4})
    assert {code for code, _ in book.collisions} == {"overlap"}
    log.add("link", item("session", S1), to="automatic")
    book = log.book(**world)
    assert (book.links, book.collisions) == ({8: Link(4, 2)}, [])
    book = log.book(charges=[C1], sessions=[S1, S2])
    # The newer link has replaced "another vehicle", also without its charge.
    assert (book.links, book.orphaned) == ({}, {4: {0}})

    # An import in the place of the charge: a receipt fits it, a link never.
    log = Log()
    link = log.add("link", item("session", S1), item("charge", C1), to="charge")
    log.add("receipt", item("charge", C1), kwh=30.0)
    for imported, links in ((False, {7: Link(link, 5)}), (True, {})):
        other = Item(5, "i:5", h(11), h(14), imported=imported)
        book = log.book(charges=[other], sessions=[S1])
        assert (book.links, set(book.receipts)) == (links, {5})
        assert book.orphaned == ({link: {0}} if imported else {})


# --------------------------------------------------------------- sensors


def test_shares() -> None:
    """T-ANA-09: ANA-11.1 to 11.3."""
    trips = [
        seg(0, 10, 1), T1, gap(120, 130, 30, 40), T2, seg(130, 170, 50),
        seg(0, 99, 60, unit="mi"), seg(170, 180, 70, state="open"),
    ]  # fmt: skip
    windows = [(-INF, INF), (h(0), h(20)), (h(20), h(45)), (h(100), h(200))]
    log = Log()
    log.add("note", T1, note="x")
    assert shares(log.book(*trips).rows, "km", windows) == ((None,) * 4, None)
    log.assign("A", T2)
    # From the earliest assigned trip on: 20 of 80 km, 20 of 30 km.
    want = (25.0, None, 100 * 20 / 30, None)
    assert shares(log.book(*trips).rows, "km", windows) == (want, 1)
    log.add("hide", trips[4])
    log.add("split", trips[4], at=140)
    assert shares(log.book(*trips).rows, "km", windows) == (want, 2)
    log.assign("A", T1)
    assert shares(log.book(*trips).rows, "km", windows)[0][:2] == (
        pytest.approx(100 * 30 / 90), 100.0,
    )  # fmt: skip
    assert shares(log.book(*trips).rows, None, windows) == ((None,) * 4, None)
    # LOG-30.4: both parts count in the period in which the whole trip begins.
    log = Log()
    log.assign("A", trips[4])
    log.add("split", trips[4], at=150, time=h(50.4))
    windows = [(h(0), h(50.3)), (h(50.3), h(60))]
    assert shares(log.book(*trips).rows, "km", windows) == ((100.0, None), 0)
