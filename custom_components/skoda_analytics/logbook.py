"""Read functions of the logbook (LOG-28), like those of `views.py`.

The rows come from `entries.py`; this module names them for commands and turns
them into plain values.
"""

from __future__ import annotations

import hmac
import json
from collections import defaultdict
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Final

from . import views
from .entries import read_entries
from .periods import split_period

COMMANDS_PER_PAGE: Final = 50  # PAR-107
NO_DRIVER: Final = "open"  # filter: rows without a driver, `mixed` included

if TYPE_CHECKING:
    from .corrections import Logbook, Row
    from .db import Database
    from .views import Context, Request

COMMANDS_PER_PAGE: Final = 50  # PAR-107
NO_DRIVER: Final = "open"  # filter: rows without a driver, `mixed` included


# --------------------------------------------------------- names of the rows


def row_target(ctx: Context, vehicle: str, row: Row) -> str:
    """The name of a row in commands (LOG-24.1), valid until a restart."""
    ends = (row.unit, row.lo, row.hi, *row.start, *row.end)
    text = "|".join("" if x is None else str(x) for x in ends)
    return f"{text}|{ctx.digest('row', vehicle, text)}"


def item_target(ctx: Context, role: str, vehicle: str, key: str) -> str:
    """The name of a charge or wallbox session; a charge has that of `charges`."""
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
    groups: dict[int, list[Row]] = defaultdict(list)
    for r in book.rows:
        if r.segment_id in recorded:
            groups[r.segment_id].append(r)
    return [
        _row_json(ctx, vehicle, r, recorded[r.segment_id], groups[r.segment_id], energy)
        for r in rows
    ]


def _row_json(
    ctx: Context,
    vehicle: str,
    row: Row,
    recorded: dict[str, Any],
    group: list[Row],
    energy: Any,
) -> dict[str, Any]:
    whole = views.trip_energy(energy, row.segment_id)
    alone = len(group) == 1
    bounds = {
        side: {"lo": lo, "hi": hi, "basis": recorded[side]["basis"] if alone else None}
        for side, (lo, hi) in (("start", row.start), ("end", row.end))
    }
    return {
        "key": ctx.digest("trip", vehicle, row.unit, row.chain, row.lo),
        "target": row_target(ctx, vehicle, row),
        "class": row.cls,
        "state": row.state,
        "origin": row.origin,
        "source": None if row.command else recorded["source"],
        "odometer": {"start": row.lo, "end": row.hi},
        "distance": round(row.distance, 3),
        **bounds,
        "soc_start": recorded["soc_start"] if alone else None,
        "soc_end": recorded["soc_end"] if alone else None,
        "marks": [] if row.command else recorded["marks"],
        "energy": whole if alone else {"value": None, "reason": "split"},
        "group": None
        if alone
        else {
            "key": recorded["key"],
            "distance": recorded["distance"],
            # Once per group, so that a sum counts it once (LOG-25.3).
            "energy": whole if row is min(group, key=lambda r: r.lo) else None,
        },
        "driver": row.driver,
        "driver_state": row.driver_state if row.explained else None,
        "wider_entry": row.wider_entry,
        "notes": row.notes,
        "hidden": row.hidden,
        "manual": row.command,
        "splits": list(row.splits),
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
    """`logbook`: whole days with their rows, newest first (LOG-28.1, 28.2)."""
    head = views.read_head(db, ctx)
    unit = views.newest_unit(db, req.vehicle)
    period = views.read_period(db, ctx, req, unit)
    days = views.Days(split_period("day", period["start"], period["end"], ctx.tz))
    # All rows of a day count for its distance, the shown ones are listed.
    whole: dict[int, list[Row]] = defaultdict(list)
    for r in ctx.books.get(db, req.vehicle).rows:
        begin = r.start[1]
        if r.unit != unit or not period["start"] <= begin < period["end"]:
            continue
        whole[days.day(begin)].append(r)
        if _shown(r, driver, hidden) or (r.hidden and driver is None):
            days.add({"begin": begin, "until": begin, "row": r}, True)
    page, cursor = views.page(ctx, req, head, days, limit)
    listed = {
        i: [r["row"] for r in reversed(days.rows[i])]
        for i, _ in page
    }  # fmt: skip
    shown = [r for i, _ in page for r in listed[i] if _shown(r, driver, hidden)]
    texts = dict(
        zip(map(id, shown), rows_json(db, ctx, req.vehicle, shown), strict=True)
    )
    return {
        **head,
        "period": period,
        "energy_state": views.vehicle_energy(db, ctx, req.vehicle)[0],
        "days": [
            {
                "date": day,
                "start": days.windows[i][0],
                "end": days.windows[i][1],
                "distance": round(sum(r.distance for r in whole[i]), 3),
                "hidden": {
                    "rows": sum(r.hidden for r in whole[i]),
                    "distance": round(sum(r.distance for r in whole[i] if r.hidden), 3),
                },
                "rows": [texts[id(r)] for r in listed[i] if id(r) in texts],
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
        out.append(
            {
                "command": no,
                "kind": kind,
                "at": at,
                "user": user,
                "driver": driver,
                "concerns": concerns,
                "fields": shown,
                "targets": [
                    {
                        "role": t.role,
                        "unit": t.unit,
                        "distance": round(t.hi - t.lo, 3) if t.role == "row" else None,
                        "start": t.at_lo,
                        "end": t.at_hi,
                    }
                    for t in book.commands[no].targets
                ],
                "effective": book.effective(no),
                "undo": book.undo_refused(no) is None,
            }
        )
    return out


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

    return {
        "orphaned": listed(book.orphaned),
        "superseded": listed(book.superseded),
        "unused": [c | {"reason": unused[c["command"]]} for c in listed(unused)],
        "mixed": rows_json(
            db,
            ctx,
            vehicle,
            [r for r in reversed(book.rows) if r.driver_state == "mixed"],
        ),
    }


def _energy(energy: Any, charge: int) -> dict[str, Any] | None:
    """The energy of a charge with the part of its receipt."""
    known = views.charge_energy(energy, charge)
    if known is None:
        return None
    e = energy.charges[charge]
    return known | {"source": e.source, "receipt": e.receipt}


def read_charge_entries(
    db: Database, ctx: Context, req: Request, limit: int
) -> dict[str, Any]:
    """`charge_entries`: charges and wallbox sessions with their entries (LOG-28.5)."""
    head = views.read_head(db, ctx)
    vehicle = req.vehicle
    period = views.read_period(db, ctx, req, views.newest_unit(db, vehicle))
    state, energy = views.vehicle_energy(db, ctx, vehicle)
    book = ctx.books.get(db, vehicle)
    links = read_entries(db, ctx.books, ctx.vehicles).links
    days = views.Days(split_period("day", period["start"], period["end"], ctx.tz))
    bounds = {"a": period["start"], "b": period["end"]}
    session_names = {
        i: item_target(ctx, "session", vehicle, key)
        for i, key in db.conn.execute(
            "SELECT session_id, evidence_key FROM wallbox_session"
        )
    }
    charge_names = {
        c.id: item_target(ctx, "charge", vehicle, c.key)
        for c in ctx.books.load(db, vehicle)[0].charges
    }
    automatic: dict[int, int] = dict(
        db.conn.execute(
            "SELECT charge_id, session_id FROM charging_segment"
            " WHERE vehicle_id = ? AND session_id IS NOT NULL",
            (vehicle,),
        ).fetchall()
    )
    by_charge = {c: s for s, c in links.items() if c is not None}

    def number(role: str, item: int, name: str) -> int:
        return book.charge_numbers.get((role, item, name), 0)

    begin = views.CHARGE_BEGIN
    for row in views.read_charge_rows(
        db, ctx, vehicle, f"{begin} >= :a AND {begin} < :b", **bounds
    ):
        charge = row["id"]
        receipt = book.receipts.get(charge)
        session = by_charge.get(charge)
        if session is None and automatic.get(charge) not in links:
            session = automatic.get(charge)
        days.add(
            {
                "begin": row["begin"],
                "until": row["begin"],
                "type": "charge",
                **views.public(row),
                "target": row["key"],
                "energy": _energy(energy, charge),
                "receipt": receipt and {"command": receipt.command, "kwh": receipt.kwh},
                "session": None if session is None else session_names[session],
                "numbers": {
                    name: number("charge", charge, name) for name in ("receipt", "link")
                },
            },
            True,
        )
    linked = {s: c for c, s in automatic.items()}
    for s, state_, start_lo, start_hi, end_lo, end_hi, auto in db.conn.execute(
        "SELECT session_id, state, start_lo, start_hi, end_lo, end_hi, link"
        " FROM wallbox_session WHERE start_hi >= :a AND start_hi < :b",
        bounds,
    ).fetchall():
        manual = book.links.get(s)
        charge = links[s] if s in links else linked.get(s)
        if by_charge.get(charge, s) != s:  # another session was linked to it
            charge = None
        days.add(
            {
                "begin": start_hi,
                "until": start_hi,
                "type": "session",
                "target": session_names[s],
                "state": state_,
                "start": {"lo": start_lo, "hi": start_hi},
                "end": {"lo": end_lo, "hi": end_hi},
                "automatic": auto,
                # Of another vehicle it only says that there is a charge.
                "charge": charge_names.get(charge) if charge is not None else None,
                "link": manual
                and {
                    "command": manual.command,
                    "to": "other" if manual.charge is None else "charge",
                },
                "numbers": {"link": number("session", s, "link")},
            },
            True,
        )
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
