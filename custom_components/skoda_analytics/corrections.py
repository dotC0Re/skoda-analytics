"""Entries of a person over the published rows (LOG-22 to LOG-27, D-73 to D-75).

The log of the commands and the published rows of one vehicle give the rows of
the logbook with their drivers, notes and marks, and the entries for the
energy. The module is pure: no Home Assistant, no SQLite, no I/O. Nothing here
is stored; the same log and rows always give the same result.

An entry belongs to kilometres and times, never to a row or its key: a later
run can move, divide and merge the rows. Times are µs UTC.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, NamedTuple

from .energy_model import EnergyEntries, VehicleEntries
from .segments import OPEN, UNALLOCATED

HOUR: Final = 3_600_000_000
ANCHOR_SHIFT: Final = 1.0  # PAR-99, km or mi
ANCHOR_TIME: Final = 24 * HOUR  # PAR-100
MANUAL: Final = "confirmed_manual"  # class of a manual trip (LOG-26.3)

FIELDS: Final = {
    "assign": "driver", "note": "note", "hide": "hidden", "restore": "hidden",
    "split": "split", "remove_split": "split",
    "manual_trip": "manual", "remove_manual_trip": "manual",
    "receipt": "receipt", "link": "link",
    "marker": "marker", "change_marker": "marker", "remove_marker": "marker",
}  # fmt: skip
"""The field that a kind of command concerns (LOG-20.6)."""

type Pieces = list[tuple[float, float]]


class Target(NamedTuple):
    """What a command was made for (LOG-22.2, 22.7)."""

    role: str  # row, charge or session
    unit: str | None
    lo: float
    hi: float
    key: str | None
    at_lo: int
    at_hi: int


@dataclass(frozen=True, slots=True)
class Command:
    """One command of the log."""

    no: int
    kind: str
    driver: str | None = None
    concerns: int | None = None
    fields: Mapping[str, Any] = field(default_factory=dict)
    targets: tuple[Target, ...] = ()


class Segment(NamedTuple):
    """A published segment (LOG-22.1)."""

    segment_id: int
    cls: str
    state: str
    unit: str
    chain: str
    lo: float
    hi: float
    start_lo: int | None
    start_hi: int
    end_lo: int | None
    end_hi: int | None


class Item(NamedTuple):
    """A published charge or wallbox session with its widest times."""

    id: int
    key: str
    lo: int
    hi: int
    imported: bool = False  # cannot be linked (ENE-41.1)


@dataclass(slots=True, eq=False)
class Row:
    """One row of the logbook."""

    segment_id: int
    cls: str
    state: str
    unit: str
    chain: str
    lo: float
    hi: float
    start: tuple[int | None, int]
    end: tuple[int | None, int]
    origin: str = "recorded"  # split, manual
    command: int | None = None  # of the manual trip
    whole: Row | None = None  # the row that was split
    split_lo: int | None = None  # the split that made its start
    split_hi: int | None = None  # and its end
    driver: str | None = None
    driver_state: str = "open"  # assigned, mixed (LOG-23.3)
    wider_entry: bool = False
    notes: list[str] = field(default_factory=list)
    hidden: bool = False
    numbers: dict[str, int] = field(default_factory=dict)  # LOG-24.1

    @property
    def distance(self) -> float:
        """Its distance in the unit."""
        return self.hi - self.lo

    @property
    def begin(self) -> int:
        """Its start for days and periods; parts stay together (LOG-30.4)."""
        return (self.whole or self).start[1]

    @property
    def time(self) -> tuple[int, int]:
        """From the start to the end (LOG-22.2), at least an instant."""
        return self.start[1], max(self.start[1], self.end[1])

    @property
    def earliest(self) -> int:
        """Its earliest possible start."""
        return self.start[1] if self.start[0] is None else self.start[0]

    @property
    def explained(self) -> bool:
        """Whether it is a trip and not unexplained distance."""
        return self.cls != UNALLOCATED

    @property
    def ended(self) -> bool:
        """LOG-23.5."""
        return self.state != OPEN

    @property
    def places(self) -> tuple[int, int] | None:
        """Lowest and highest whole number for a split or manual trip (LOG-30.2)."""
        if self.explained:
            lo, hi = math.floor(self.lo) + 1, math.ceil(self.hi) - 1
        else:
            lo, hi = math.ceil(self.lo), math.floor(self.hi)
        return (lo, hi) if hi - lo >= (0 if self.explained else 1) else None

    def target(self) -> Target:
        """What an entry made for this row stores (LOG-22.2)."""
        return Target("row", self.unit, self.lo, self.hi, None, *self.time)


class Marker(NamedTuple):
    """An event marker (ENE-39.1), named by the command that made it."""

    no: int
    kind: str
    at: int
    note: str
    number: int  # of the last command that concerns it


class Receipt(NamedTuple):
    """The receipt that applies to a charge."""

    command: int
    kwh: float


class Link(NamedTuple):
    """The manual link of a session; `charge` None is another vehicle."""

    command: int
    charge: int | None


# ------------------------------------------------------------------ the log


def undone(commands: Sequence[Command]) -> set[int]:
    """The commands without effect: an undo that is undone has none itself."""
    out: set[int] = set()
    for c in reversed(commands):
        if c.kind == "undo" and c.no not in out and c.concerns is not None:
            out.add(c.concerns)
    return out


def root(c: Command, by_no: Mapping[int, Command]) -> Command:
    """The command that a chain of undos, changes and removals is about."""
    while c.concerns in by_no:
        c = by_no[c.concerns]
    return c


# ------------------------------------------------------- place of an entry


class _Index:
    """The rows by unit and odometer value; `gaps` are the unexplained ones."""

    _WIDTH: Final = 50.0

    def __init__(self, rows: Iterable[Row], gaps: _Index | None = None) -> None:
        self._cells: dict[tuple[str | None, int], list[Row]] = defaultdict(list)
        self._gaps = gaps
        for r in rows:
            self.add(r)

    def add(self, row: Row) -> None:
        """Enter a row."""
        for cell in self._range(row.unit, row.lo, row.hi):
            self._cells[cell].append(row)

    def remove(self, row: Row) -> None:
        """Take a row out again."""
        for cell in self._range(row.unit, row.lo, row.hi):
            self._cells[cell] = [r for r in self._cells[cell] if r is not row]

    def _range(
        self, unit: str | None, lo: float, hi: float
    ) -> Iterable[tuple[str | None, int]]:
        first, last = int(lo // self._WIDTH), int(hi // self._WIDTH)
        return ((unit, i) for i in range(first, last + 1))

    def near(self, t: Target) -> list[Row]:
        """The rows that come into question for an entry (LOG-22.3)."""
        found = {
            id(r): r
            for cell in self._range(t.unit, t.lo, t.hi)
            for r in self._cells.get(cell, ())
            if _overlap(t.lo, t.hi, r.lo, r.hi) >= 0
            and _overlap(t.at_lo - ANCHOR_TIME, t.at_hi + ANCHOR_TIME, *r.time) >= 0
        }
        rows = sorted(found.values(), key=lambda r: (r.start[1], r.lo))
        if len({r.chain for r in rows}) < 2:
            return rows
        return [
            r
            for r in rows
            if not any(
                q.chain != r.chain
                and _overlap(q.lo, q.hi, r.lo, r.hi) > 0
                and _away(t, q) < _away(t, r)
                for q in rows
            )
        ]

    def place(self, t: Target) -> list[Row]:
        """The rows that an entry belongs to (LOG-22.4)."""
        near = self.near(t)
        rows = [r for r in near if _belongs(t, r)]
        if rows:
            return rows
        near = [r for r in near if _same_trip(t, r)]
        if self._gaps and any(
            _overlap(t.lo, t.hi, g.lo, g.hi) > 0 for g in self._gaps.near(t)
        ):  # its kilometres are unexplained now, not those of the trip beside it
            near = [r for r in near if _overlap(t.lo, t.hi, r.lo, r.hi) > 0]
        if not near:
            return []
        return [
            min(
                near,
                key=lambda r: (
                    _away(t, r)[0],
                    -_overlap(t.lo, t.hi, r.lo, r.hi),
                    _away(t, r)[1],
                ),
            )
        ]


def _overlap(a: float, b: float, c: float, d: float) -> float:
    """How far [a, b] and [c, d] overlap; negative is their distance."""
    return min(b, d) - max(a, c)


def _away(t: Target, r: Row) -> tuple[float, int]:
    """Distance in time of a row from an entry, then between the starts."""
    return max(0, -_overlap(t.at_lo, t.at_hi, *r.time)), abs(r.start[1] - t.at_lo)


def _belongs(t: Target, r: Row) -> bool:
    common = _overlap(t.lo, t.hi, r.lo, r.hi)
    return common > ANCHOR_SHIFT or (
        common > 0 and _overlap(t.at_lo, t.at_hi, *r.time) >= 0
    )


def _same_trip(t: Target, r: Row) -> bool:
    """Whether a row can hold a short trip whose times have changed."""
    moved = max(abs(t.lo - r.lo), abs(t.hi - r.hi)) <= ANCHOR_SHIFT
    return moved or (r.lo <= t.lo and t.hi <= r.hi)


def _reach(t: Target, r: Row) -> tuple[float, float]:
    """The part of a row that an entry reaches (LOG-22.5)."""
    lo, hi = max(t.lo, r.lo), min(t.hi, r.hi)
    return (lo, hi) if lo < hi else (r.lo, r.hi)  # then a row of 1 km (LOG-22.4)


def _without(pieces: Pieces, lo: float, hi: float) -> Pieces:
    return [
        (a, b)
        for x, y in pieces
        for a, b in ((x, min(y, lo)), (max(x, hi), y))
        if a < b
    ]


@dataclass(frozen=True, slots=True)
class _Entry:
    no: int
    value: Any  # None removes
    target: Target


def _counting(row: Row, entries: Sequence[_Entry]) -> list[tuple[_Entry, Pieces]]:
    """The entries of a row that are not replaced, with what is left of them."""
    reach = [_reach(e.target, row) for e in entries]
    out = []
    for i, e in enumerate(entries):
        left: Pieces = [reach[i]]
        for lo, hi in reach[i + 1 :]:
            left = _without(left, lo, hi)
        rest = sum(b - a for a, b in left)
        if not left or (rest <= ANCHOR_SHIFT and rest < reach[i][1] - reach[i][0]):
            continue
        if e.value is not None:
            out.append((e, left))
    return out


def _covers(row: Row, counting: Sequence[tuple[_Entry, Pieces]]) -> bool:
    """Whether the entries cover a row (LOG-23.3)."""
    at, inside = row.lo, 0.0
    for lo, hi in sorted(p for _, pieces in counting for p in pieces):
        if lo > at:
            if at > row.lo:
                inside += lo - at
            elif lo - at > ANCHOR_SHIFT:
                return False
        at = max(at, hi)
    return inside <= ANCHOR_SHIFT and row.hi - at <= ANCHOR_SHIFT


# ------------------------------------------------------------- the logbook


@dataclass(slots=True)
class Logbook:
    """The logbook of one vehicle; built once per run and command."""

    rows: list[Row]
    commands: dict[int, Command]
    ineffective: set[int]  # undone
    removed: set[int]  # splits, manual trips and markers
    orphaned: dict[int, set[int]]  # command: its targets that belong nowhere
    superseded: set[int]  # manual trips over distance that is recorded now
    collisions: list[tuple[str, int]]  # rule broken (code), command
    markers: list[Marker]
    receipts: dict[int, Receipt]  # by charge_id
    links: dict[int, Link]  # by session_id
    unused: set[int]  # receipts and links that land on one charge (LOG-22.7)
    charge_numbers: dict[tuple[str, int, str], int]  # role, id, field
    _places: dict[tuple[int, int], tuple[Any, ...]]

    def effective(self, no: int) -> bool:
        """Whether a command has an effect."""
        return no in self.commands and no not in self.ineffective | self.removed

    def places(self, c: Command) -> set[Any]:
        """What the targets of a command are now: rows, or role and ID."""
        return {
            p for i in range(len(c.targets)) for p in self._places.get((c.no, i), ())
        }

    def earliest(self, row: Row) -> int | None:
        """The earliest start in unexplained distance (LOG-26.1), if limited."""
        if row.start[0] is not None:
            return row.start[0]
        return max(  # the end of the segment before
            (
                r.end[1]
                for r in self.rows
                if r.unit == row.unit
                and r.segment_id != row.segment_id
                and r.start[1] <= row.start[1]
            ),
            default=None,
        )

    def times(self, row: Row) -> tuple[int | None, int]:
        """The times that a split or manual trip in a row can have (LOG-30.2)."""
        if row.explained:
            return row.earliest, row.end[1]
        lo, hi = self.earliest(row), row.end[1]
        for r in self.rows:  # manual trips beside it
            if r.segment_id != row.segment_id or r.command is None:
                continue
            if r.hi <= row.lo:
                lo = r.end[1] if lo is None else max(lo, r.end[1])
            else:
                hi = min(hi, r.start[1])
        return lo, hi

    def gone(self, no: int) -> bool:
        """Whether no target of a command has a place (LOG-30.9)."""
        c = self.commands[no]
        return not any(self._places.get((no, i)) for i in range(len(c.targets)))

    def landed(self, name: str, role: str, item: int) -> list[int]:
        """The effective commands of a field on a charge or session."""
        return [
            c.no
            for c in self.commands.values()
            if FIELDS.get(c.kind) == name
            and self.effective(c.no)
            and (role, item) in self.places(c)
        ]

    def undo_refused(self, no: int) -> str | None:
        """The code that forbids to undo a command (LOG-24.6), or None."""
        c = self.commands.get(no)
        if (
            c is None
            or no in self.ineffective
            or root(c, self.commands).kind not in FIELDS
        ):
            return "not_found"
        first = root(c, self.commands)
        name = FIELDS[first.kind]
        mine = self.places(first)
        for d in self.commands.values():
            if d.no <= no or d.kind == "undo" or d.no in self.ineffective:
                continue
            if FIELDS.get(d.kind) != name:
                continue
            if name in ("split", "manual", "marker"):
                same = root(d, self.commands) is first
            else:
                same = bool(mine & self.places(d))
            if same:
                return "conflict"
        return None

    def entries(self, vehicle: str) -> EnergyEntries:
        """What the energy balance needs (ENE-39 to ENE-41)."""
        tyres = tuple(
            (m.at, m.kind == "tyres_winter")
            for m in self.markers
            if m.kind.startswith("tyres_")
        )
        receipts = {charge: r.kwh for charge, r in self.receipts.items()}
        return EnergyEntries(
            {vehicle: VehicleEntries(tyres, receipts)},
            {session: link.charge for session, link in self.links.items()},
        )


def build(
    commands: Sequence[Command],
    segments: Iterable[Segment],
    charges: Sequence[Item] = (),
    sessions: Sequence[Item] = (),
) -> Logbook:
    """Fold the log over the published rows; `commands` in their order."""
    out = undone(commands)
    book = Logbook(
        [], {c.no: c for c in commands}, out, set(), {}, set(), [], [], {}, {},
        set(), {}, {},
    )  # fmt: skip
    active = [c for c in commands if c.no not in out]
    book.removed = {
        c.concerns
        for c in active
        if c.kind.startswith("remove_") and c.concerns is not None
    }
    active = [c for c in active if c.no not in book.removed]
    rows = [_row(s) for s in segments]
    rows = _manual_trips(book, active, rows)
    rows = _split(book, active, rows)
    rows.sort(key=lambda r: (r.begin, r.lo))
    book.rows = rows
    _fields(book, commands, rows)
    _markers(book, active, commands)
    _items(book, commands, charges, sessions)
    return book


def _row(s: Segment) -> Row:
    end = (s.end_lo, s.start_hi if s.end_hi is None else s.end_hi)
    return Row(
        s.segment_id, s.cls, s.state, s.unit, s.chain, s.lo, s.hi,
        (s.start_lo, s.start_hi), end,
    )  # fmt: skip


def _made_for(c: Command) -> Target:
    """The unexplained distance of a manual trip, from its start on.

    After an outage a segment has only its last time, the trip may be days older.
    """
    t = c.targets[0]
    return t._replace(at_lo=min(t.at_lo, c.fields["start"]))


def _manual_trips(
    book: Logbook, active: Sequence[Command], rows: list[Row]
) -> list[Row]:
    """Manual trips take what is still unexplained (LOG-26.3, 26.4)."""
    made = [c for c in active if c.kind == "manual_trip"]
    if not made:
        return rows
    index = _Index(rows)
    taken: dict[int, list[Row]] = defaultdict(list)  # by id() of the segment's row
    for c in made:
        lo, hi = c.fields["lo"], c.fields["hi"]
        start, end = c.fields["start"], c.fields["end"]
        near = [r for r in index.near(_made_for(c)) if _overlap(lo, hi, r.lo, r.hi) > 0]
        best: tuple[float, Row, float, float] | None = None
        for r in near:
            if r.explained:
                continue
            a, b = max(lo, r.lo), min(hi, r.hi)
            for other in taken[id(r)]:
                if _overlap(a, b, other.lo, other.hi) > 0 or not (
                    end <= other.start[1] if b <= other.lo else start >= other.end[1]
                ):
                    book.collisions.append(("overlap", c.no))
                    a = b
                    break
            if b - a >= 1 and (best is None or b - a > best[0]):
                best = b - a, r, a, b
        if best is None:
            if near:
                book.superseded.add(c.no)
            else:
                book.orphaned[c.no] = {0}
            continue
        _, r, a, b = best
        taken[id(r)].append(
            replace(
                r, cls=MANUAL, lo=a, hi=b, start=(start, start), end=(end, end),
                origin="manual", command=c.no, notes=[], numbers={},
            )
        )  # fmt: skip
    out = []
    for r in rows:
        pieces: Pieces = [(r.lo, r.hi)]
        for trip in taken.get(id(r), ()):
            out.append(trip)
            pieces = _without(pieces, trip.lo, trip.hi)
        if pieces == [(r.lo, r.hi)]:
            out.append(r)
        else:
            out += [replace(r, lo=a, hi=b, notes=[], numbers={}) for a, b in pieces]
    return out


def _split(book: Logbook, active: Sequence[Command], rows: list[Row]) -> list[Row]:
    """Divide rows where a person has (LOG-25)."""
    made = [c for c in active if c.kind == "split"]
    if not made:
        return rows
    borders = defaultdict(set)
    for r in rows:
        borders[r.unit, r.chain] |= {r.lo, r.hi}
    index = _trips(rows)
    left = {id(r): r for r in rows}
    for c in made:
        target, at = c.targets[0], c.fields["at"]
        found = index.place(target)
        if not found:
            book.orphaned[c.no] = {0}
        if any(
            (r.split_lo and at == r.lo) or (r.split_hi and at == r.hi) for r in found
        ):
            book.collisions.append(("outside", c.no))  # divided there already
        for r in found:
            divided = any(  # by the evaluation itself (LOG-25.5)
                abs(x - at) <= ANCHOR_SHIFT
                and min(abs(x - target.lo), abs(x - target.hi)) > ANCHOR_SHIFT
                for x in borders[r.unit, r.chain]
            )
            if divided or not r.lo < at < r.hi:
                continue
            time = c.fields.get("time")
            if time is not None and r.earliest <= time <= r.end[1]:
                end = (time, time)
                start: tuple[int | None, int] = (max(time, r.start[1]),) * 2
            else:
                end = start = (r.start[0], r.end[1])
            part = replace(r, origin="split", whole=r.whole or r)
            parts = [
                replace(part, hi=at, end=end, split_hi=c.no),
                replace(part, lo=at, start=start, split_lo=c.no),
            ]
            index.remove(r)
            del left[id(r)]
            for part in parts:
                index.add(part)
                left[id(part)] = part
    return list(left.values())


def _trips(rows: Sequence[Row]) -> _Index:
    gaps = _Index([r for r in rows if not r.explained])
    return _Index([r for r in rows if r.explained], gaps)


def _fields(book: Logbook, commands: Sequence[Command], rows: list[Row]) -> None:
    """Driver, notes and hiding of the rows, and their numbers (LOG-23, 24.1)."""
    trips = _trips(rows)
    every = _Index(rows)
    values = {
        "assign": lambda c: c.driver,
        "note": lambda c: c.fields.get("note") or None,
        "hide": lambda _: True,
        "restore": lambda _: None,
    }
    found: dict[tuple[int, str], list[_Entry]] = defaultdict(list)
    lost: dict[tuple[str, Target], tuple[int, int] | None] = {}
    by_row = {id(r): r for r in rows}
    for r in rows:
        r.numbers = (
            {"driver": 0, "note": 0, "hidden": 0, "split": 0}
            if r.explained
            else {"manual": 0}
        )
    for c in commands:
        first = root(c, book.commands)
        name = FIELDS.get(first.kind)
        if name not in ("driver", "note", "hidden", "split", "manual"):
            continue
        for i, t in enumerate(first.targets):
            if t.role != "row":
                continue
            if name == "manual":
                places = [r for r in every.near(_made_for(first)) if not r.explained]
            else:
                places = trips.place(t)
            book._places[c.no, i] = tuple(places)
            for r in places:
                r.numbers[name] = max(r.numbers[name], c.no)
            if c.kind not in values or c.no in book.ineffective:
                continue
            value = values[c.kind](c)
            lost[name, t] = (c.no, i) if value is not None and not places else None
            for r in places:
                found[id(r), name].append(_Entry(c.no, value, t))
    for nowhere in lost.values():
        if nowhere is not None:
            book.orphaned.setdefault(nowhere[0], set()).add(nowhere[1])
    for (key, name), entries in found.items():
        row = by_row[key]
        counting = _counting(row, entries)
        if not counting:
            continue
        if name == "note":
            row.notes = [
                e.value
                for e, pieces in sorted(counting, key=lambda x: (x[1][0], x[0].no))
            ]
        elif name == "hidden":
            row.hidden = _covers(row, counting)
        elif len({e.value for e, _ in counting}) == 1 and _covers(row, counting):
            row.driver, row.driver_state = counting[0][0].value, "assigned"
            row.wider_entry = any(
                row.lo - e.target.lo > ANCHOR_SHIFT
                or e.target.hi - row.hi > ANCHOR_SHIFT
                for e, _ in counting
            )
        else:
            row.driver_state = "mixed"


def _markers(
    book: Logbook, active: Sequence[Command], commands: Sequence[Command]
) -> None:
    """Event markers with their latest contents (ENE-39.1)."""
    numbers: dict[int, int] = {}
    for c in commands:
        first = root(c, book.commands)
        if FIELDS.get(first.kind) == "marker":
            numbers[first.no] = c.no
    for c in active:
        if c.kind != "marker":
            continue
        fields = dict(c.fields)
        for d in active:
            if d.kind == "change_marker" and d.concerns == c.no:
                fields |= d.fields
        book.markers.append(
            Marker(
                c.no, fields["marker"], fields["at"], fields.get("note", ""),
                numbers[c.no],
            )
        )  # fmt: skip
    book.markers.sort(key=lambda m: (m.at, m.no))
    tyres = [m for m in book.markers if m.kind.startswith("tyres_")]
    for a, b in zip(tyres, tyres[1:], strict=False):
        if a.at == b.at:
            book.collisions.append(("overlap", max(a.number, b.number)))


def _says(c: Command) -> bool:
    """Whether a receipt or link says something and does not only remove."""
    if c.kind == "receipt":
        return c.fields["kwh"] is not None
    return c.fields["to"] != "automatic"


def _items(
    book: Logbook,
    commands: Sequence[Command],
    charges: Sequence[Item],
    sessions: Sequence[Item],
) -> None:
    """Receipts and links on the published charges and sessions (LOG-22.7)."""
    lists = {"charge": charges, "session": sessions}
    keys = {role: {x.key: x for x in items} for role, items in lists.items()}

    imported = {x.id for x in charges if x.imported}

    def place(t: Target) -> int | None:
        if (item := keys[t.role].get(t.key)) is not None:
            return item.id
        near = [
            x.id for x in lists[t.role] if _overlap(t.at_lo, t.at_hi, x.lo, x.hi) > 0
        ]
        return near[0] if len(near) == 1 else None

    landed: dict[str, dict[int, dict[int, Command]]] = {
        "receipt": defaultdict(dict), "link": defaultdict(dict),
    }  # fmt: skip
    charge_of: dict[int, int | None] = {}
    lost: dict[tuple[str, str | None], int | None] = {}
    for c in commands:
        first = root(c, book.commands)
        name = FIELDS.get(first.kind)
        if name not in landed:
            continue
        ids = [place(t) for t in first.targets]
        if len(ids) > 1 and ids[1] in imported:
            ids[1] = None
        for i, (t, item) in enumerate(zip(first.targets, ids, strict=True)):
            book._places[c.no, i] = () if item is None else ((t.role, item),)
            if item is not None:
                book.charge_numbers[t.role, item, name] = c.no
        if c.kind == "undo" or c.no in book.ineffective:
            continue
        nowhere = None in ids and _says(c)
        lost[name, c.targets[0].key] = c.no if nowhere else None
        if ids[0] is None:
            continue
        here = landed[name][ids[0]]
        for old in c.fields.get("replaces", ()):
            here.pop(old, None)
        for no, other in list(here.items()):
            if other.targets[0].key == c.targets[0].key:
                del here[no]
        if None in ids:  # replaces the link before, but its charge is gone
            continue
        here[c.no] = c
        if name == "link":
            charge_of[c.no] = ids[1] if len(ids) > 1 else None
    book.orphaned |= {no: {0} for no in lost.values() if no is not None}
    for charge, found in landed["receipt"].items():
        found = {n: c for n, c in found.items() if _says(c)}
        if len(found) == 1:
            ((no, c),) = found.items()
            book.receipts[charge] = Receipt(no, c.fields["kwh"])
        else:
            book.unused |= set(found)
    taken: dict[int, list[int]] = defaultdict(list)
    for session, found in landed["link"].items():
        found = {n: c for n, c in found.items() if _says(c)}
        if len(found) != 1:
            book.unused |= set(found)
            continue
        (no,) = found
        book.links[session] = Link(no, charge_of[no])
        if (charge := charge_of[no]) is not None:
            taken[charge].append(session)
    for found_sessions in taken.values():
        if len(found_sessions) > 1:
            for session in found_sessions:
                no = book.links.pop(session).command
                book.unused.add(no)
                book.collisions.append(("overlap", no))


# ------------------------------------------------------------- the sensors


class Shares(NamedTuple):
    """The logbook in numbers (ANA-11)."""

    assigned: tuple[float | None, ...]  # percent, one per window
    without_driver: int | None


def shares(
    rows: Iterable[Row], unit: str | None, windows: Sequence[tuple[float, float]]
) -> Shares:
    """Assigned distance per window [start, end) and trips without a driver."""
    mine = [r for r in rows if r.unit == unit]
    begins = [r.begin for r in mine if r.driver_state == "assigned"]
    if not begins:
        return Shares((None,) * len(windows), None)
    first = min(begins)
    mine = [r for r in mine if r.begin >= first]
    out: list[float | None] = []
    for start, end in windows:
        inside = [r for r in mine if start <= r.begin < end]
        total = sum(r.distance for r in inside)
        part = sum(r.distance for r in inside if r.driver_state == "assigned")
        out.append(100 * part / total if total else None)
    return Shares(
        tuple(out),
        sum(r.explained and r.ended and r.driver_state != "assigned" for r in mine),
    )
