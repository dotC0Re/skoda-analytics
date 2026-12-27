"""The log of the commands in the database, folded over the published rows.

`corrections.py` holds the rules; this module gives it the log and the rows
and keeps the result in memory (D-73). Everything runs in the writer thread.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .corrections import Command, Item, Logbook, Segment, Target, build
from .energy_model import EnergyEntries, VehicleEntries

if TYPE_CHECKING:
    from .db import Database


def last_command(db: Database) -> int:
    """The number of the last command, 0 without one (LOG-28.2)."""
    return db.conn.execute(
        "SELECT coalesce(max(command_no), 0) FROM correction"
    ).fetchone()[0]


def _published_run(db: Database) -> int:
    row = db.conn.execute(
        "SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'eval_published_run'"
    ).fetchone()
    return row[0] if row else 0


def read_commands(db: Database, vehicle: str) -> list[Command]:
    """The log of a vehicle in its order."""
    targets: dict[int, list[Target]] = defaultdict(list)
    for no, *target in db.conn.execute(
        "SELECT t.command_no, role, unit, coalesce(odo_lo, 0.0),"
        " coalesce(odo_hi, 0.0), evidence_key, at_lo, at_hi FROM correction_target t"
        " JOIN correction c ON c.command_no = t.command_no WHERE c.vehicle_id = ?"
        " ORDER BY t.command_no, item",
        (vehicle,),
    ):
        targets[no].append(Target(*target))
    return [
        Command(no, kind, driver, concerns, json.loads(fields), tuple(targets[no]))
        for no, kind, driver, concerns, fields in db.conn.execute(
            "SELECT command_no, kind, driver_id, concerns, fields FROM correction"
            " WHERE vehicle_id = ? ORDER BY command_no",
            (vehicle,),
        )
    ]


@dataclass(frozen=True, slots=True)
class Published:
    """The published rows of a vehicle that entries can belong to."""

    segments: list[Segment]
    charges: list[Item]
    sessions: list[Item]  # of the installation


def read_published(db: Database, vehicle: str) -> Published:
    """Rows with their widest times (LOG-22.2, 22.7)."""
    segments = db.conn.execute(
        "SELECT segment_id, class, state, unit, chain, odo_start, odo_end, start_lo,"
        " start_hi, end_lo, end_hi FROM segment WHERE vehicle_id = ?",
        (vehicle,),
    )
    charges = db.conn.execute(
        "SELECT charge_id, evidence_key, coalesce(start_lo, start_hi, end_lo, end_hi),"
        " coalesce(end_hi, end_lo, start_hi, start_lo), kind = 'imported_public'"
        " FROM charging_segment WHERE vehicle_id = ?",
        (vehicle,),
    )
    sessions = db.conn.execute(
        "SELECT session_id, evidence_key, start_lo, coalesce(end_hi, end_lo, start_hi)"
        " FROM wallbox_session"
    )
    return Published(
        [Segment(*r) for r in segments],
        [Item(*r[:4], bool(r[4])) for r in charges],
        [Item(*r) for r in sessions],
    )


class Logbooks:
    """The logbook of each vehicle, folded once per run and command (D-73).

    Used in the writer thread only, and never between a command and its
    commit: a number that was rolled back is given again.
    """

    def __init__(self) -> None:
        self._kept: dict[str, tuple[tuple[int, int], Published, Logbook]] = {}

    def get(self, db: Database, vehicle: str) -> Logbook:
        """The current logbook."""
        return self.load(db, vehicle)[1]

    def load(self, db: Database, vehicle: str) -> tuple[Published, Logbook]:
        """The published rows and the logbook made of them."""
        state = _published_run(db), last_command(db)
        kept = self._kept.get(vehicle)
        if kept is None or kept[0] != state:
            if kept is not None and kept[0][0] == state[0]:
                published = kept[1]
            else:
                published = read_published(db, vehicle)
            kept = state, published, fold(read_commands(db, vehicle), published)
            self._kept[vehicle] = kept
        return kept[1:]


def fold(commands: list[Command], published: Published) -> Logbook:
    """The logbook of a log over published rows."""
    return build(commands, published.segments, published.charges, published.sessions)


def read_entries(
    db: Database, books: Logbooks, vehicles: Iterable[str]
) -> EnergyEntries:
    """The entries that change energies, of all vehicles (ENE-39 to ENE-41).

    A session belongs to one charge: a vehicle that names one goes before a
    vehicle that only says it is not its own, then the later link counts. That
    it is not its own says nothing about the charge of another one (LOG-30.8).
    """
    vehicles = list(vehicles)
    owner = {
        session: vehicle
        for session, vehicle in db.conn.execute(
            "SELECT session_id, vehicle_id FROM charging_segment"
            " WHERE session_id IS NOT NULL"
        )
        if vehicle in vehicles
    }
    entries: dict[str, VehicleEntries] = {}
    links: dict[int, tuple[bool, int, int | None]] = {}
    for vehicle in vehicles:
        book = books.get(db, vehicle)
        entries |= book.entries(vehicle).vehicles
        for session, link in book.links.items():
            if link.charge is None and owner.get(session, vehicle) != vehicle:
                continue
            mine = link.charge is not None, link.command, link.charge
            if session not in links or mine[:2] > links[session][:2]:
                links[session] = mine
    return EnergyEntries(entries, {s: link[2] for s, link in links.items()})


def counts(db: Database, books: Logbooks, vehicles: Iterable[str]) -> dict[str, int]:
    """Entries per state for the diagnostics (SEC-07.4)."""
    found = [books.get(db, v) for v in vehicles]
    return {
        "orphaned": sum(len(b.orphaned) for b in found),
        "superseded": sum(len(b.superseded) for b in found),
        "mixed": sum(r.driver_state == "mixed" for b in found for r in b.rows),
        "unused": sum(len(b.unused) for b in found),
    }
