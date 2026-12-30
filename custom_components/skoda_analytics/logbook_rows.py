"""Read functions of the logbook (LOG-28), like those of `views.py`.

The rows come from `entries.py`; this module names them for commands and turns
them into plain values.
"""

from __future__ import annotations

import hmac
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any, Final

from . import views
from .charging import ChargingParams
from .corrections import Target, root
from .entries import read_entries
from .periods import split_period
from .published import CHARGE_BEGIN, CHARGE_FIRST, CHARGE_LAST, SESSION_LAST

if TYPE_CHECKING:
    from .corrections import Command, Logbook, Row
    from .db import Database
    from .views import Context, Request

COMMANDS_PER_PAGE: Final = 50  # PAR-107
NO_DRIVER: Final = "open"  # filter: rows without a driver, `mixed` included
_TOLERANCE: Final = ChargingParams().link_tolerance


# --------------------------------------------------------- names of the rows


def row_target(ctx: Context, vehicle: str, row: Row) -> str:
    """The name of a row in commands (LOG-24.1), valid until a restart."""
    ends = (row.unit, row.lo, row.hi, *row.start, *row.end)
    text = "|".join("" if x is None else str(x) for x in ends)
    return f"{text}|{ctx.digest('row', vehicle, text)}"


def item_target(ctx: Context, role: str, vehicle: str, key: str) -> str:
    """The name of a charge or wallbox session; a charge has its key."""
    parts = (role, vehicle, key) if role == "charge" else (role, key)
    return ctx.digest(*parts)


def overlapping(ctx: Context, vehicle: str, book: Logbook, target: str) -> list[Row]:
    """The rows on the kilometres of a target that is gone (LOG-24.4).

    Only for a target of this vehicle that was given since the last start.
    """
    text, _, digest = target.rpartition("|")
    if not hmac.compare_digest(
        digest.encode(), ctx.digest("row", vehicle, text).encode()
    ):
        return []
    unit, lo, hi = text.split("|")[:3]
    return [
        r for r in book.rows if r.unit == unit and r.lo < float(hi) and float(lo) < r.hi
    ]


def read_items(db: Database, vehicle: str, role: str) -> list[dict[str, Any]]:
    """Charges of a vehicle or all wallbox sessions, with their widest times."""
    if role == "charge":
        rows = db.conn.execute(
            f"SELECT charge_id, evidence_key, state, kind, {CHARGE_FIRST},"
            f" {CHARGE_LAST}"
            " FROM charging_segment WHERE vehicle_id = ?",
            (vehicle,),
        )
    else:
        rows = db.conn.execute(
            "SELECT session_id, evidence_key, state, NULL, start_lo,"
            f" {SESSION_LAST} FROM wallbox_session"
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


def in_reach(session: dict[str, Any], charge: dict[str, Any]) -> bool:
    """Whether a session can belong to a charge by their times (ENE-41.2)."""
    a, b = session["place"], charge["place"]
    return min(a.at_hi, b.at_hi) + _TOLERANCE >= max(a.at_lo, b.at_lo)


# ---------------------------------------------------------------- the views


def rows_json(
    db: Database, ctx: Context, vehicle: str, rows: Iterable[Row]
) -> list[dict[str, Any]]:
    """Rows of the logbook as the interface gets them (LOG-28.1)."""
    rows = list(rows)
    book = ctx.books.get(db, vehicle)
    ids = json.dumps(sorted({r.segment_id for r in rows}))
    recorded = {
        t["id"]: t
        for t in views.read_segments(
            db,
            ctx,
            vehicle,
            "segment_id IN (SELECT value FROM json_each(:ids))",
            ids=ids,
        )
    }
    _, energy = views.vehicle_energy(db, ctx, vehicle)
    shared = {r.segment_id for r in book.rows if r.command}  # with a manual trip
    return [
        _row_json(
            ctx,
            vehicle,
            r,
            recorded[r.segment_id],
            None if r.segment_id in shared else views.trip_energy(energy, r.segment_id),
            r.segment_id in shared or r.whole is not None,
            book.times(r),
        )
        for r in rows
    ]


def _row_json(
    ctx: Context,
    vehicle: str,
    row: Row,
    recorded: dict[str, Any],
    energy: dict[str, Any] | None,
    part: bool,
    times: tuple[int | None, int],
) -> dict[str, Any]:
    """A row; `part` if it is not the whole recorded segment."""

    def key(r: Row) -> str:
        return ctx.digest("trip", vehicle, r.unit, r.chain, r.lo)

    bounds = {
        side: {"lo": lo, "hi": hi, "basis": None if part else recorded[side]["basis"]}
        for side, (lo, hi) in (("start", row.start), ("end", row.end))
    }
    # Neither a split nor a manual trip fits where nothing is left (LOG-30.2).
    room = row.ended and (row.explained or (times[0] or 0) < times[1])
    places = row.places if room else None
    return {
        "key": key(row),
        "target": row_target(ctx, vehicle, row),
        "class": row.cls,
        "state": row.state,
        "origin": row.origin,
        "source": None if row.command else recorded["source"],
        "unit": row.unit,
        "odometer": {"start": row.lo, "end": row.hi},
        "distance": round(row.distance, 3),
        **bounds,
        "soc_start": None if part else recorded["soc_start"],
        "soc_end": None if part else recorded["soc_end"],
        "marks": [] if row.command else recorded["marks"],
        "energy": None if part else energy,
        "group": row.whole
        and {
            "key": key(row.whole),
            "distance": round(row.whole.distance, 3),
            "energy": energy,
        },
        "driver": row.driver,
        "driver_state": row.driver_state if row.explained else None,
        "wider_entry": row.wider_entry,
        "notes": row.notes,
        "hidden": row.hidden,
        "manual": row.command,
        "splits": {"start": row.split_lo, "end": row.split_hi},
        "places": places and {"lo": places[0], "hi": places[1]},
        "times": {"lo": times[0], "hi": times[1]},
        "numbers": row.numbers,
    }


def _shown(row: Row, driver: str | None, hidden: bool) -> bool:
    if row.hidden and not hidden:
        return False
    if driver is None:
        return True
    if driver == NO_DRIVER:
        return row.explained and row.driver_state != "assigned"
    return row.driver == driver


def read_logbook(
    db: Database,
    ctx: Context,
    req: Request,
    limit: int,
    driver: str | None,
    hidden: bool,
) -> dict[str, Any]:
    """`logbook`: whole days with their rows, newest first (LOG-28.1, 30.1)."""
    head = views.read_head(db, ctx)
    unit = views.newest_unit(db, req.vehicle)
    period = views.read_period(db, ctx, req, unit)
    start, end = period["start"], period["end"]
    windows = split_period("day", start, end, ctx.tz)
    days, strip = views.Days(windows), views.Days(windows)
    book = ctx.books.get(db, req.vehicle)
    # All rows of a day count for its distance, the shown ones are listed.
    whole: dict[int, list[Row]] = defaultdict(list)
    for r in book.rows:
        if r.unit != unit or not start <= r.begin < end:
            continue
        whole[days.day(r.begin)].append(r)
        if _shown(r, driver, hidden) or (r.hidden and driver is None):
            days.add({"begin": r.begin, "until": r.begin, "row": r}, True)
    visible = {r.segment_id for r in book.rows if hidden or not r.hidden}
    for item in views.read_strip(db, ctx, req.vehicle, unit, start, end):
        if item.get("class") is None or item["id"] in visible:
            strip.add(item, False)
        if driver is None:  # also a day that a trip only reaches into
            days.add(item, False)
    page, cursor = views.page(ctx, req, head, days, limit)
    listed = {
        i: [
            r["row"] for r in reversed(days.rows[i]) if _shown(r["row"], driver, hidden)
        ]
        for i, _ in page
    }
    shown = [r for i, _ in page for r in listed[i]]
    texts = dict(
        zip(map(id, shown), rows_json(db, ctx, req.vehicle, shown), strict=True)
    )
    empty = [i for i, _ in page if not whole[i]]
    known = views.has_evidence(db, ctx, req.vehicle, [windows[i] for i in empty])
    nothing = {i for i, evidence in zip(empty, known, strict=True) if not evidence}

    def distance(rows: Iterable[Row]) -> float:
        return round(sum(r.distance for r in rows), 3)

    return {
        **head,
        "period": period,
        "energy_state": views.vehicle_energy(db, ctx, req.vehicle)[0],
        "hidden": sum(r.hidden for rows in whole.values() for r in rows),
        **read_drivers(db, ctx),
        "days": [
            {
                "date": day,
                "start": windows[i][0],
                "end": windows[i][1],
                "distance": None if i in nothing else distance(whole[i]),
                "listed": distance(listed[i]),
                "hidden": {
                    "rows": sum(r.hidden for r in whole[i]),
                    "distance": distance(r for r in whole[i] if r.hidden),
                },
                "rows": [texts[id(r)] for r in listed[i]],
                "strip": [views.strip(item) for item in strip.items[i]],
            }
            for i, day in page
        ],
        "cursor": cursor,
    }


def read_corrections(
    db: Database, ctx: Context, vehicle: str, revision: str | None, cursor: int | None
) -> dict[str, Any]:
    """`corrections`: the log, latest first, and what needs a look (LOG-28.3, 28.4).

    `user` is an ID here; the API replaces it by the name.
    """
    head = views.read_head(db, ctx)
    if cursor is not None and revision != head["revision"]:
        raise views.ReadError("revision_changed")
    book = ctx.books.get(db, vehicle)
    before = cursor or 1 << 62
    page = _command_rows(
        db, book, vehicle, "command_no < :before", COMMANDS_PER_PAGE + 1, before=before
    )
    more = len(page) > COMMANDS_PER_PAGE
    page = page[:COMMANDS_PER_PAGE]
    answer = {**head, "commands": page, "cursor": page[-1]["command"] if more else None}
    if cursor is None:
        answer["attention"] = _attention(db, ctx, vehicle, book)
    return answer


def _command_rows(
    db: Database, book: Logbook, vehicle: str, where: str, limit: int, **args: Any
) -> list[dict[str, Any]]:
    out = []
    for no, kind, driver, concerns, user, at, fields in db.conn.execute(
        "SELECT command_no, kind, driver_id, concerns, user_id, at, fields"
        f" FROM correction WHERE vehicle_id = :vehicle AND {where}"
        " ORDER BY command_no DESC LIMIT :limit",
        {"vehicle": vehicle, "limit": limit} | args,
    ):
        shown = json.loads(fields)
        shown.pop("replaces", None)
        c = book.commands[no]
        about, undos = book.commands.get(concerns), kind == "undo"
        while about and about.kind == "undo":  # an undo of an undo (LOG-36.4)
            about, undos = book.commands.get(about.concerns), not undos
        out.append(
            {
                "command": no,
                "kind": kind,
                "at": at,
                "user": user,
                "driver": driver,
                "concerns": concerns,
                "concerned": about and about.kind,
                "redone": kind == "undo" and not undos,
                "fields": shown,
                **_extent(_counted(root(c, book.commands))),
                "effective": book.effective(no),
                "undone": no in book.ineffective,
                "undo": book.undo_refused(no) is None,
            }
        )
    return out


def _counted(c: Command) -> Sequence[Target]:
    """What a command is about; the charge of a link does not count (LOG-30.5)."""
    return c.targets[:1] if c.kind == "link" else c.targets


def _extent(targets: Sequence[Target]) -> dict[str, Any]:
    """Number, distance and time of targets together."""
    rows = [t.hi - t.lo for t in targets if t.role == "row"]
    return {
        "count": len(targets),
        "distance": round(sum(rows), 3) if rows else None,
        "unit": next((t.unit for t in targets if t.role == "row"), None),
        "start": min((t.at_lo for t in targets), default=None),
        "end": max((t.at_hi for t in targets), default=None),
    }


def _attention(
    db: Database, ctx: Context, vehicle: str, book: Logbook
) -> dict[str, Any]:
    _, energy = views.vehicle_energy(db, ctx, vehicle)
    unused = dict.fromkeys(book.unused, "several")
    for charge, receipt in book.receipts.items():
        known = energy and energy.charges.get(charge)
        state = known.receipt if known else None
        if state not in (None, "used"):
            unused[receipt.command] = state

    def listed(numbers: Iterable[int]) -> list[dict[str, Any]]:
        wanted = "command_no IN (SELECT value FROM json_each(:numbers))"
        found = json.dumps(sorted(numbers))
        return _command_rows(db, book, vehicle, wanted, -1, numbers=found)

    def orphaned(c: dict[str, Any]) -> dict[str, Any]:
        """Only what belongs nowhere, and undo only if that is all (LOG-30.9)."""
        no = c["command"]
        targets = _counted(book.commands[no])
        lost = [targets[i] for i in sorted(book.orphaned[no])]
        undo = c["undo"] and book.gone(no)
        return c | _extent(lost) | {"of": len(targets), "undo": undo}

    return {
        "orphaned": [orphaned(c) for c in listed(book.orphaned)],
        "superseded": listed(book.superseded),
        "unused": [c | {"reason": unused[c["command"]]} for c in listed(unused)],
        "mixed": rows_json(
            db,
            ctx,
            vehicle,
            [r for r in reversed(book.rows) if r.driver_state == "mixed"],
        ),
    }


def read_charge_entries(
    db: Database, ctx: Context, req: Request, limit: int, sessions: bool
) -> dict[str, Any]:
    """`charge_entries`: charges with their entries, and on request the sessions
    of the wallbox without a charge (LOG-28.5, 30.6)."""
    head = views.read_head(db, ctx)
    vehicle = req.vehicle
    period = views.read_period(db, ctx, req, views.newest_unit(db, vehicle))
    state, energy = views.vehicle_energy(db, ctx, vehicle)
    book = ctx.books.get(db, vehicle)
    days = views.Days(split_period("day", period["start"], period["end"], ctx.tz))
    bounds = {"a": period["start"], "b": period["end"]}
    found = _sessions(db, ctx, vehicle)
    of_charge = {s["on"]: s for s in found if s["on"] is not None}
    wanted = [
        s
        for s in found
        if sessions
        and s["on"] is None
        and period["start"] <= s["start"]["hi"] < period["end"]
    ]

    begin = CHARGE_BEGIN
    rows = views.read_charge_rows(
        db, ctx, vehicle, f"{begin} >= :a AND {begin} < :b", **bounds
    )
    offers = _offers(
        db,
        ctx,
        vehicle,
        wanted + [of_charge[r["id"]] for r in rows if r["id"] in of_charge],
    )

    def session(s: dict[str, Any]) -> dict[str, Any]:
        shown = {k: v for k, v in s.items() if k not in ("id", "on", "place")}
        return shown | {"candidates": offers[s["id"]]}

    for row in rows:
        charge = row["id"]
        receipt = book.receipts.get(charge)
        own = of_charge.get(charge)
        days.add(
            {
                "begin": row["begin"],
                "until": row["begin"],
                "type": "charge",
                **views.public(row),
                "target": row["key"],
                "energy": views.charge_energy(energy, charge),
                "receipt": receipt and {"command": receipt.command, "kwh": receipt.kwh},
                "session": own and session(own),
                "numbers": {
                    name: book.charge_numbers.get(("charge", charge, name), 0)
                    for name in ("receipt", "link")
                },
            },
            True,
        )
    for s in wanted:
        at = s["start"]["hi"]
        days.add({"begin": at, "until": at, "type": "session", **session(s)}, True)
    page, cursor = views.page(ctx, req, head, days, limit)
    return {
        **head,
        "period": period,
        "energy_state": state,
        "days": [
            {
                "date": day,
                "rows": [
                    {k: v for k, v in r.items() if k not in ("begin", "until")}
                    for r in sorted(
                        days.rows[i], key=lambda r: r["begin"], reverse=True
                    )
                ],
            }
            for i, day in page
        ],
        "cursor": cursor,
    }


def _sessions(db: Database, ctx: Context, vehicle: str) -> list[dict[str, Any]]:
    """The wallbox sessions that are not another vehicle's (LOG-30.8).

    `on` is the charge that a session belongs to, by hand or automatically.
    What a parked car draws after its charge is no row of its own (TRP-12).
    """
    book = ctx.books.get(db, vehicle)
    links = read_entries(db, ctx.books, ctx.vehicles).links
    owner, automatic = {}, {}
    for charge, session, of in db.conn.execute(
        "SELECT charge_id, session_id, vehicle_id FROM charging_segment"
    ):
        owner[charge] = of
        if session is not None and of in ctx.vehicles:
            automatic[session] = charge
    by_hand = set(links.values()) - {None}
    places = {x["id"]: x["place"] for x in read_items(db, vehicle, "session")}
    out = []
    on: dict[str, int | None] = {}
    for s, key, state, *bounds, auto, after in db.conn.execute(
        "SELECT session_id, evidence_key, state, start_lo, start_hi, end_lo, end_hi,"
        " link, json_extract(evidence, '$.after') FROM wallbox_session"
        " ORDER BY start_hi"
    ):
        start_lo, start_hi, end_lo, end_hi = bounds
        charge = links[s] if s in links else automatic.get(s)
        if s not in links and charge in by_hand:  # another session was linked to it
            charge = None
        on[key] = charge
        if s not in links and charge is None and on.get(after) is not None:
            continue
        if charge is not None and owner.get(charge) != vehicle:
            continue
        manual = book.links.get(s)
        out.append(
            {
                "id": s,
                "on": charge,
                "place": places[s],
                "target": item_target(ctx, "session", vehicle, key),
                "state": state,
                "start": {"lo": start_lo, "hi": start_hi},
                "end": {"lo": end_lo, "hi": end_hi},
                "automatic": auto,
                "link": manual
                and {
                    "command": manual.command,
                    "to": "other" if manual.charge is None else "charge",
                },
                "numbers": {"link": book.charge_numbers.get(("session", s, "link"), 0)},
            }
        )
    return out


def _offers(
    db: Database, ctx: Context, vehicle: str, sessions: list[dict[str, Any]]
) -> dict[int, list[dict[str, Any]]]:
    """The charges that `link` accepts for each session now (LOG-30.7)."""
    if not sessions:
        return {}
    book = ctx.books.get(db, vehicle)
    taken = {link.charge: s for s, link in book.links.items()}
    items = {
        x["id"]: x
        for x in read_items(db, vehicle, "charge")
        if x["kind"] != "imported_public" and x["state"] != "open"
    }
    out = {}
    for s in sessions:
        ids = [
            i
            for i, x in items.items()
            if s["state"] != "open"
            and taken.get(i, s["id"]) == s["id"]
            and in_reach(s, x)
        ]
        rows = views.read_charge_rows(
            db,
            ctx,
            vehicle,
            "charge_id IN (SELECT value FROM json_each(:ids))",
            ids=json.dumps(ids),
        )
        out[s["id"]] = [
            {
                "target": r["key"],
                "start": r["start"],
                "soc_gain": r["soc_gain"],
                "number": book.charge_numbers.get(("charge", r["id"], "link"), 0),
            }
            for r in rows
        ]
    return out


def read_drivers(db: Database, _ctx: Context) -> dict[str, Any]:
    """`drivers`: all of them, by name (LOG-28.6)."""
    rows = db.conn.execute(
        "SELECT driver_id, name, active, change_no FROM driver"
    ).fetchall()
    return {
        "drivers": [
            {"driver": d, "name": name, "active": bool(active), "number": no}
            for d, name, active, no in sorted(rows, key=lambda r: r[1].casefold())
        ]
    }


def read_markers(db: Database, ctx: Context, vehicle: str) -> dict[str, Any]:
    """`markers`: the event markers of a vehicle in their order (LOG-28.6)."""
    return {
        "markers": [
            {
                "command": m.no,
                "marker": m.kind,
                "at": m.at,
                "note": m.note,
                "number": m.number,
            }
            for m in ctx.books.get(db, vehicle).markers
        ]
    }
