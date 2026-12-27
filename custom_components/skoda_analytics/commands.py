"""Commands of the interface that store an entry (LOG-20 to LOG-27, SEC-07).

`check` looks at the form before the transaction, `execute` does everything
else inside it: rights, repetition, expected state, rules, storage. What a
command would lead to is decided by folding the log with it (`corrections.py`),
so a command and an undo obey the same rules. Errors have fixed texts and
never repeat the input.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import blake2b
from typing import TYPE_CHECKING, Any, Final

import voluptuous as vol

from .charging import ChargingParams
from .corrections import FIELDS, Command, Logbook, Row, Target
from .entries import Published, fold
from .logbook import item_target, overlapping, row_target, rows_json
from .views import Context, ReadError

if TYPE_CHECKING:
    from .db import Database

COMMAND_ITEMS: Final = 500  # PAR-101
NAME_MAX: Final = 50  # PAR-102
NOTE_MAX: Final = 500  # PAR-103
RECEIPT_MAX: Final = 300.0  # PAR-105, kWh
MARKERS: Final = ("tyres_summer", "tyres_winter", "software", "workshop")
ENERGY_FIELDS: Final = ("receipt", "link", "marker")  # ENE-39 to ENE-41
_CAN_COLLIDE: Final = ("manual_trip", "link", "marker", "change_marker", "undo")
_BIG: Final = 1 << 62  # no time or number is larger


# ------------------------------------------------------------------ the form


def _is(ok: bool) -> None:
    if not ok:
        raise vol.Invalid("invalid")


def _integer(value: Any) -> int:
    _is(type(value) is int and 0 <= value < _BIG)
    return int(value)


def _whole(value: Any) -> float:
    """A whole number of km or mi."""
    _is(type(value) in (int, float) and math.isfinite(value) and abs(value) < _BIG)
    _is(value == int(value))
    return float(value)


def _energy(value: Any) -> float:
    _is(type(value) in (int, float) and 0 < value <= RECEIPT_MAX)
    return float(value)


def _flag(value: Any) -> bool:
    _is(type(value) is bool)
    return bool(value)


def _name(value: Any) -> str:
    """An identifier that this integration or the client made."""
    _is(type(value) is str and 0 < len(value) <= 200)
    return str(value)


def _command_id(value: Any) -> str:
    _is(type(value) is str and re.fullmatch(r"[0-9a-f-]{36}", value) is not None)
    try:
        _is(str(uuid.UUID(value)) == value)
    except ValueError:
        raise vol.Invalid("invalid") from None
    return str(value)


def _clean(value: Any, longest: int, allowed: str = "") -> str:
    """Text without control characters, except those allowed."""
    _is(type(value) is str and len(value) <= longest)
    _is(
        not any(
            unicodedata.category(c) in ("Cc", "Cs") and c not in allowed for c in value
        )
    )
    return str(value)


def _note(value: Any) -> str:
    return _clean(value, NOTE_MAX, "\n\r")


def _driver_name(value: Any) -> str:
    _is(bool(value) and _clean(value, NAME_MAX).strip() == value)
    return str(value)


_TARGET: Final = {vol.Required("target"): _name, vol.Required("expected"): _integer}


def _targets(most: int) -> dict[Any, Any]:
    return {vol.Required("targets"): vol.All([_TARGET], vol.Length(1, most), _distinct)}


def _distinct(value: list[dict[str, Any]]) -> list[dict[str, Any]]:
    _is(len({t["target"] for t in value}) == len(value))
    return value


_MARKER: Final = {
    vol.Required("marker"): vol.In(MARKERS),
    vol.Required("at"): _integer,
    vol.Optional("note", default=""): _note,
}
_CONCERNS: Final = {vol.Required("concerns"): _integer}
_NUMBERED: Final = _CONCERNS | {vol.Required("expected"): _integer}
_DRIVER: Final = {vol.Required("driver"): _name, vol.Required("expected"): _integer}

_KINDS: Final[dict[str, dict[Any, Any]]] = {
    "assign": _targets(COMMAND_ITEMS) | {vol.Required("driver"): vol.Any(None, _name)},
    "hide": _targets(COMMAND_ITEMS),
    "restore": _targets(COMMAND_ITEMS),
    "note": _targets(1) | {vol.Required("note"): _note},
    "split": _targets(1)
    | {
        vol.Required("at"): _whole,
        vol.Optional("time", default=None): vol.Any(None, _integer),
    },
    "manual_trip": _targets(1)
    | {
        vol.Required("lo"): _whole,
        vol.Required("hi"): _whole,
        vol.Required("start"): _integer,
        vol.Required("end"): _integer,
    },
    "remove_split": _CONCERNS,
    "remove_manual_trip": _CONCERNS,
    "receipt": _targets(1) | {vol.Required("kwh"): vol.Any(None, _energy)},
    "link": _targets(1)
    | {
        vol.Required("to"): vol.In(("charge", "other", "automatic")),
        vol.Optional("charge"): _TARGET,
    },
    "marker": _MARKER,
    "change_marker": _NUMBERED | _MARKER,
    "remove_marker": _NUMBERED,
    "undo": _CONCERNS,
}
_DRIVER_KINDS: Final[dict[str, dict[Any, Any]]] = {
    "create_driver": {vol.Required("name"): _driver_name},
    "rename_driver": _DRIVER | {vol.Required("name"): _driver_name},
    "set_driver_active": _DRIVER | {vol.Required("active"): _flag},
}
_COMMON: Final = {vol.Required("command_id"): _command_id, vol.Required("kind"): str}
_SCHEMAS: Final = {
    kind: vol.Schema(_COMMON | {vol.Required("vehicle"): _name} | schema)
    for kind, schema in _KINDS.items()
} | {kind: vol.Schema(_COMMON | schema) for kind, schema in _DRIVER_KINDS.items()}


def check(content: Mapping[str, Any]) -> dict[str, Any]:
    """The checked fields of a command, or `invalid_format` (SEC-07.3)."""
    kind = content.get("kind")
    schema = _SCHEMAS.get(kind) if isinstance(kind, str) else None
    if schema is None:
        raise ReadError("invalid_format")
    try:
        fields = schema(dict(content))
    except vol.Invalid:
        raise ReadError("invalid_format") from None
    if kind == "link" and (fields["to"] == "charge") != ("charge" in fields):
        raise ReadError("invalid_format")
    return fields


# ----------------------------------------------------------- the transaction


@dataclass(frozen=True, slots=True)
class Done:
    """The answer to a command and what follows from it."""

    answer: dict[str, Any]
    number: int = 0  # 0 if nothing was stored now
    energy: bool = False  # energies have to be computed again


@dataclass(slots=True)
class _New:
    """What a command stores."""

    driver: str | None = None
    concerns: int | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    targets: list[Target] = field(default_factory=list)


class _Differs(Exception):
    """`outdated` or `conflict`: an ordinary answer (LOG-24.4)."""

    def __init__(
        self,
        code: str,
        targets: Sequence[str] = (),
        rows: Sequence[Row] = (),
        **more: Any,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.targets = list(targets)
        self.rows = list(rows)
        self.more = more


def execute(
    db: Database,
    ctx: Context,
    user: str,
    allowed: Callable[[], bool],
    content: Mapping[str, Any],
    msg: dict[str, Any],
) -> Done:
    """Carry out a checked command in the transaction of the caller.

    `content` is the message as it came, `msg` its checked fields.
    """
    if not allowed():
        raise ReadError("unauthorized")
    digest = _digest(db, content)
    known = db.conn.execute(
        "SELECT command_no, kind, driver_id, digest FROM correction"
        " WHERE command_id = ?",
        (msg["command_id"],),
    ).fetchone()
    if known is not None:  # before everything else (LOG-20.3)
        if known[3] != digest:
            raise ReadError("command_reused")
        # Announced only if the answer to the first one got lost with an error.
        return Done(_stored(*known[:3]), known[0], energy=True)
    kind = msg["kind"]
    if kind in _DRIVER_KINDS:
        return _driver_command(db, user, digest, ctx.now, msg)
    vehicle = msg["vehicle"]
    if vehicle not in ctx.vehicles:
        raise ReadError("not_found")
    published, book = ctx.books.load(db, vehicle)
    try:
        new = _Entry(db, ctx, vehicle, published, book, msg).new()
        _check_result(published, book, kind, new)
    except _Differs as err:
        return Done(
            {
                "stored": False,
                "code": err.code,
                "targets": err.targets,
                "rows": rows_json(db, ctx, vehicle, err.rows) if err.rows else [],
                **err.more,
            }
        )
    first = book.commands.get(new.concerns or 0)
    while first is not None and first.concerns is not None:
        first = book.commands.get(first.concerns)
    no = _store(db, msg, vehicle, user, ctx.now, digest, new)
    concerned = FIELDS.get(kind if first is None else first.kind)
    return Done(_stored(no, kind, None), no, concerned in ENERGY_FIELDS)


def _stored(no: int, kind: str, driver: str | None) -> dict[str, Any]:
    """The same answer for a command and its repetition (D-80)."""
    answer: dict[str, Any] = {"stored": True, "command": no}
    if kind == "create_driver":
        answer["driver"] = driver
    return answer


def _digest(db: Database, content: Mapping[str, Any]) -> str:
    """Keyed, because a plain hash of a name could be guessed (DBS-10.3)."""
    (key,) = db.conn.execute(
        "SELECT value FROM meta WHERE key = 'digest_key'"
    ).fetchone()
    text = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return blake2b(text.encode(), key=bytes.fromhex(key), digest_size=32).hexdigest()


def _store(
    db: Database,
    msg: dict[str, Any],
    vehicle: str | None,
    user: str,
    now: int,
    digest: str,
    new: _New,
) -> int:
    no = db.conn.execute(
        "INSERT INTO correction (command_id, kind, vehicle_id, driver_id, concerns,"
        " user_id, at, digest, fields) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            msg["command_id"], msg["kind"], vehicle, new.driver, new.concerns, user,
            now, digest, json.dumps(new.fields, ensure_ascii=False),
        ),
    ).lastrowid  # fmt: skip
    assert no is not None
    db.conn.executemany(
        "INSERT INTO correction_target (command_no, item, role, unit, odo_lo, odo_hi,"
        " evidence_key, at_lo, at_hi) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (no, i, t.role, t.unit, t.lo, t.hi, t.key, t.at_lo, t.at_hi)
            if t.role == "row"
            else (no, i, t.role, None, None, None, t.key, t.at_lo, t.at_hi)
            for i, t in enumerate(new.targets)
        ],
    )
    return no


# ------------------------------------------------------------------- drivers


def _driver_command(
    db: Database, user: str, digest: str, now: int, msg: dict[str, Any]
) -> Done:
    """LOG-21: the name is only in the table, never in the log (D-77)."""
    kind = msg["kind"]
    new = _New(driver=msg.get("driver") or uuid.uuid4().hex)
    drivers = {
        d: (name, bool(active), no)
        for d, name, active, no in db.conn.execute(
            "SELECT driver_id, name, active, change_no FROM driver"
        )
    }
    if kind == "create_driver":
        name, active = msg["name"], True
    else:
        if new.driver not in drivers:
            raise ReadError("not_found")
        name, active, number = drivers[new.driver]
        if number != msg["expected"]:
            present = {"driver": new.driver, "name": name, "active": active}
            present["number"] = number
            return Done(
                {
                    "stored": False,
                    "code": "conflict",
                    "targets": [new.driver],
                    "rows": [],
                    "driver": present,
                }
            )
        name = msg.get("name", name)
        active = msg.get("active", active)
    if active and any(
        d != new.driver and other and same.casefold() == name.casefold()
        for d, (same, other, _) in drivers.items()
    ):
        raise ReadError("name_taken")
    if kind == "set_driver_active":
        new.fields["active"] = active
    no = _store(db, msg, None, user, now, digest, new)
    db.conn.execute(
        "INSERT INTO driver (driver_id, name, active, change_no) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (driver_id) DO UPDATE SET name = excluded.name,"
        " active = excluded.active, change_no = excluded.change_no",
        (new.driver, name, int(active), no),
    )
    return Done(_stored(no, kind, new.driver), no)


# --------------------------------------------------------- entries of a vehicle


class _Entry:
    """One command of a vehicle against the present state."""

    def __init__(
        self,
        db: Database,
        ctx: Context,
        vehicle: str,
        published: Published,
        book: Logbook,
        msg: dict[str, Any],
    ) -> None:
        self.db = db
        self.ctx = ctx
        self.vehicle = vehicle
        self.published = published
        self.book = book
        self.msg = msg

    def new(self) -> _New:
        """What to store, or the reason why not."""
        kind = self.msg["kind"]
        maker = {
            "assign": self._assign,
            "hide": self._mark,
            "restore": self._mark,
            "note": self._note,
            "split": self._split,
            "manual_trip": self._manual_trip,
            "remove_split": self._remove,
            "remove_manual_trip": self._remove,
            "receipt": self._receipt,
            "link": self._link,
            "marker": self._marker,
            "change_marker": self._marker,
            "remove_marker": self._marker,
            "undo": self._undo,
        }[kind]
        return maker()

    # -- rows ---------------------------------------------------------------
    def _rows(self, name: str) -> list[Row]:
        """The rows of the targets, checked for `name` (LOG-23.5, 24.2, 24.3)."""
        wanted = {t["target"]: t["expected"] for t in self.msg["targets"]}
        found = {}
        for r in self.book.rows:
            target = row_target(self.ctx, self.vehicle, r)
            if target in wanted:
                found[target] = r
        if gone := [t for t in wanted if t not in found]:
            now = {
                id(r): r
                for t in gone
                for r in overlapping(self.ctx, self.vehicle, self.book, t)
            }
            raise _Differs("outdated", gone, list(now.values()))
        rows = [found[t] for t in wanted]
        if any(r.explained == (name == "manual") for r in rows):
            raise ReadError("not_allowed")
        if not all(r.ended for r in rows):
            raise ReadError("not_ended")
        if differs := [t for t, no in wanted.items() if found[t].numbers[name] != no]:
            raise _Differs("conflict", differs, [found[t] for t in differs])
        return rows

    def _assign(self) -> _New:
        rows = self._rows("driver")
        driver = self.msg["driver"]
        if driver is not None:
            known = self.db.conn.execute(
                "SELECT active FROM driver WHERE driver_id = ?", (driver,)
            ).fetchone()
            if known is None:
                raise ReadError("not_found")
            if not known[0]:
                raise ReadError("driver_inactive")
        return _New(driver=driver, targets=[r.target() for r in rows])

    def _mark(self) -> _New:
        return _New(targets=[r.target() for r in self._rows("hidden")])

    def _note(self) -> _New:
        rows = self._rows("note")
        return _New(
            fields={"note": self.msg["note"]}, targets=[r.target() for r in rows]
        )

    def _split(self) -> _New:
        (row,) = self._rows("split")
        at, time = self.msg["at"], self.msg["time"]
        if not row.lo < at < row.hi or not (
            time is None or row.earliest <= time <= row.end[1]
        ):
            raise ReadError("outside")
        return _New(fields={"at": at, "time": time}, targets=[row.target()])

    def _manual_trip(self) -> _New:
        (row,) = self._rows("manual")
        lo, hi, start, end = (self.msg[k] for k in ("lo", "hi", "start", "end"))
        earliest = row.start[0]
        if earliest is None:  # LOG-26.1: the end of the segment before
            earliest = max(
                (
                    r.end[1]
                    for r in self.book.rows
                    if r.unit == row.unit
                    and r.segment_id != row.segment_id
                    and r.start[1] <= row.start[1]
                ),
                default=0,
            )
        if not (row.lo <= lo and lo + 1 <= hi <= row.hi):
            raise ReadError("outside")
        if not earliest <= start < end <= row.end[1]:
            raise ReadError("outside")
        return _New(
            fields={"lo": lo, "hi": hi, "start": start, "end": end},
            targets=[row.target()],
        )

    # -- by the number of a command -------------------------------------------
    def _made_by(self, *kinds: str) -> Command:
        """The effective command that made a split, manual trip or marker."""
        made = self.book.commands.get(self.msg["concerns"])
        if made is None or made.kind not in kinds or not self.book.effective(made.no):
            raise ReadError("not_found")
        return made

    def _remove(self) -> _New:
        kind = self.msg["kind"].removeprefix("remove_")
        return _New(concerns=self._made_by(kind).no)

    def _undo(self) -> _New:
        no = self.msg["concerns"]
        if (code := self.book.undo_refused(no)) == "conflict":
            raise _Differs("conflict")
        if code is not None:
            raise ReadError(code)
        return _New(concerns=no)

    def _marker(self) -> _New:
        new = _New()
        if self.msg["kind"] != "marker":
            new.concerns = self._made_by("marker").no
            (present,) = (m for m in self.book.markers if m.no == new.concerns)
            if present.number != self.msg["expected"]:
                raise _Differs("conflict", number=present.number)
        if self.msg["kind"] != "remove_marker":
            if self.msg["at"] > self.ctx.now:
                raise ReadError("outside")
            new.fields = {k: self.msg[k] for k in ("marker", "at", "note")}
        return new

    # -- charges and sessions -------------------------------------------------
    def _item(self, role: str, wanted: dict[str, Any], name: str) -> dict[str, Any]:
        """The published charge or session of a target."""
        found = next(
            (
                x
                for x in _items(self.db, self.vehicle, role)
                if item_target(self.ctx, role, self.vehicle, x["key"])
                == wanted["target"]
            ),
            None,
        )
        if found is None:
            raise _Differs("outdated", [wanted["target"]])
        if role == "charge" and name == "link" and found["kind"] == "imported_public":
            raise ReadError("not_allowed")
        if found["state"] == "open":
            raise ReadError("not_ended")
        number = self.book.charge_numbers.get((role, found["id"], name), 0)
        if number != wanted["expected"]:
            raise _Differs("conflict", [wanted["target"]], number=number)
        return found

    def _on_item(self, name: str, role: str, found: dict[str, Any]) -> _New:
        """The entry with the ones that it replaces (LOG-22.7, ENE-41.1)."""
        old = self.book.landed(name, role, found["id"])
        return _New(fields={"replaces": old} if old else {}, targets=[found["place"]])

    def _receipt(self) -> _New:
        (target,) = self.msg["targets"]
        new = self._on_item(
            "receipt", "charge", self._item("charge", target, "receipt")
        )
        new.fields["kwh"] = self.msg["kwh"]
        return new

    def _link(self) -> _New:
        (target,) = self.msg["targets"]
        session = self._item("session", target, "link")
        new = self._on_item("link", "session", session)
        new.fields["to"] = self.msg["to"]
        if self.msg["to"] == "charge":
            charge = self._item("charge", self.msg["charge"], "link")
            a, b = session["place"], charge["place"]
            tolerance = ChargingParams().link_tolerance
            if min(a.at_hi, b.at_hi) + tolerance < max(a.at_lo, b.at_lo):
                raise ReadError("outside")
            new.targets.append(b)
        return new


def _items(db: Database, vehicle: str, role: str) -> list[dict[str, Any]]:
    """Charges of a vehicle or all wallbox sessions, with their widest times."""
    if role == "charge":
        rows = db.conn.execute(
            "SELECT charge_id, evidence_key, state, kind,"
            " coalesce(start_lo, start_hi, end_lo, end_hi),"
            " coalesce(end_hi, end_lo, start_hi, start_lo)"
            " FROM charging_segment WHERE vehicle_id = ?",
            (vehicle,),
        )
    else:
        rows = db.conn.execute(
            "SELECT session_id, evidence_key, state, NULL, start_lo,"
            " coalesce(end_hi, end_lo, start_hi) FROM wallbox_session"
        )
    return [
        {
            "id": i,
            "key": key,
            "state": state,
            "kind": kind,
            "place": Target(role, None, 0.0, 0.0, key, lo, hi),
        }
        for i, key, state, kind, lo, hi in rows
    ]


def _check_result(published: Published, book: Logbook, kind: str, new: _New) -> None:
    """Whether the state after the command obeys the rules (LOG-24.7)."""
    if kind not in _CAN_COLLIDE:
        return
    commands = list(book.commands.values())
    no = 1 + max(book.commands, default=0)
    commands.append(
        Command(no, kind, new.driver, new.concerns, new.fields, tuple(new.targets))
    )
    for collision in fold(commands, published).collisions:
        if collision not in book.collisions:
            raise ReadError(collision[0])
