"""A simulated recording for the evidence of the energy balance (T-ENE-01,
T-ENE-07, T-ENE-08, T-ENE-16, T-ANA-07). Everything is invented (GRD-06).

A `Story` is a list of changes in minutes. The vehicle is polled: every poll
reports each vehicle role, the SoC a moment after the others. The roles of the
installation are reported on change only. While Home Assistant is down nothing
is reported; afterwards a new recording session starts with all states.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from custom_components.skoda_analytics.db import Database
from custom_components.skoda_analytics.evaluation import Outcome, compute
from custom_components.skoda_analytics.evidence import Evidence, RoleBinding
from custom_components.skoda_analytics.validation import Trip

MIN = 60_000_000
MS = 1_000
CAR = "vehicle-synthetic-a"

VEHICLE = {
    "km": ("sensor.mileage", "km"),
    "range": ("sensor.remaining_electric_range", "km"),
    "state": ("sensor.charging_state", None),
    "power": ("sensor.charging_power", "kW"),
    "cable": ("binary_sensor.charging_cable", None),
    "type": ("sensor.charge_type", None),
    "climate": ("climate.air_conditioning", None),
    "limit": ("number.charge_limit", "%"),
    "soc": ("sensor.battery_percentage", "%"),
}
INSTALLATION = {
    "box": ("wallbox_status", None),
    "box_power": ("wallbox_power", "kW"),
    "box_energy": ("wallbox_session_energy", "kWh"),
    "online": ("wallbox_online", None),
    "meter": ("wallbox_energy_total", "kWh"),
    "outside": ("outdoor_temperature", "°C"),
}
ROLES = VEHICLE | INSTALLATION
PARKED = {
    "km": 1000.0,
    "range": 320.0,
    "state": "connect_cable",
    "power": 0.0,
    "cable": "off",
    "type": "ac",
    "climate": "off",
    "limit": 80.0,
    "soc": 80.0,
}
WALLBOX = {
    "box": "disconnected",
    "box_power": 0.0,
    "box_energy": 0.0,
    "online": "on",
    "meter": 500.0,
}


class Story:
    """Changes in minutes; None stands for `unavailable`."""

    def __init__(
        self, end: float, step: int = 5, units: dict | None = None, **states: Any
    ) -> None:
        self.end, self.step = end, step
        self.units = units or {}
        self.changes: list[tuple[float, str, Any]] = []
        self.pauses: list[tuple[float, float]] = []
        self.trips: list[Trip] = []
        self.at(0, **(PARKED | states))

    def at(self, minute: float, **states: Any) -> Story:
        """New states from `minute` on."""
        self.changes += [(minute, name, value) for name, value in states.items()]
        return self

    def down(self, start: float, end: float) -> Story:
        """Nothing is recorded in [start, end); then a new session starts."""
        self.pauses.append((start, end))
        return self

    def drive(self, start: int, soc: float, km: int = 20, minutes: int = 20) -> Story:
        """A trip that ends at `soc`; range and SoC change at the departure."""
        states = self.states(start - 1)
        self.at(start, range=states["range"] - 1)
        for i in range(self.step, minutes + 1, self.step):
            part = i / minutes
            self.at(
                start + i,
                km=states["km"] + round(km * part),
                soc=round(states["soc"] + (soc - states["soc"]) * part),
            )
        return self

    def charge(
        self, start: int, soc: float, kw: float = 11.0, *, box: bool = True
    ) -> Story:
        """Plug in and charge to `soc`, a point every step."""
        states = self.states(start - 1)
        n = max(1, round(soc - states["soc"]))
        self.at(start, state="charging", power=kw, cable="on")
        for i in range(1, n + 1):
            self.at(start + i * self.step, soc=states["soc"] + i)
        end = start + n * self.step
        self.at(end, state="ready_for_charging", power=0.0)
        self.at(end + 30, state="connect_cable", cable="off")
        if box:
            self.at(start, box="charging", box_power=kw, box_energy=0.0)
            for i in range(1, n + 1):
                self.at(start + i * self.step - 1, box_energy=0.8 * i)
            self.at(end, box="completed", box_power=0.0)
            self.at(end + 30, box="disconnected")
            self.at(end + 40, meter=states["meter"] + 0.8 * n)
        return self

    def states(self, minute: float) -> dict[str, Any]:
        """The states valid at `minute`."""
        found = sorted((c for c in self.changes if c[0] <= minute), key=lambda c: c[0])
        return {name: value for _, name, value in found}

    def observations(self) -> list[tuple[str, int, Any, int]]:
        """(role, µs, value, recording session) in the order of time."""
        changes = sorted(self.changes, key=lambda c: c[0])
        now: dict[str, Any] = {}
        result = []
        session, i, minute, snapshot = 1, 0, 0.0, True
        times = {c[0] for c in changes} | set(range(0, int(self.end) + 1, self.step))
        for minute in sorted(t for t in times if t <= self.end):
            changed = set()
            while i < len(changes) and changes[i][0] <= minute:
                now[changes[i][1]] = changes[i][2]
                changed.add(changes[i][1])
                i += 1
            if any(a <= minute < b for a, b in self.pauses):
                if not snapshot:
                    session, snapshot = session + 1, True
                continue
            poll = minute % self.step == 0
            for name, value in now.items():
                if (name in VEHICLE and poll) or (
                    name in INSTALLATION and (name in changed or snapshot)
                ):
                    delay = 40 * MS if name == "soc" else 0
                    result.append((name, round(minute * MIN) + delay, value, session))
            if poll:
                snapshot = False
        return sorted(result, key=lambda r: r[1])


def bindings(names: Any, units: dict[str, str] | None = None) -> list[RoleBinding]:
    """One binding per role, numbered in the order of `ROLES`."""
    result = []
    for n, (name, (role, unit)) in enumerate(ROLES.items(), 1):
        if name in names:
            vehicle = name in VEHICLE
            result.append(
                RoleBinding(
                    n,
                    "vehicle" if vehicle else "installation",
                    CAR if vehicle else None,
                    role,
                    (units or {}).get(name, unit),
                    -(2**60),
                    None,
                )
            )
    return result


def evaluate(story: Story, *extra: tuple[str, int, Any]) -> Outcome:
    """The evaluation of a story, with single reports (role, µs, value) added."""
    rows = story.observations() + [(name, at, value, 1) for name, at, value in extra]
    rows.sort(key=lambda r: r[1])
    known = bindings({r[0] for r in rows}, story.units)
    ids = {b.role: b.binding_id for b in known}
    evidence: dict[int, list[Evidence]] = {b.binding_id: [] for b in known}
    for seq, (name, at, value, session) in enumerate(rows, 1):
        number = value if isinstance(value, int | float) else None
        text = value if isinstance(value, str) else None
        bid = ids[ROLES[name][0]]
        evidence[bid].append(
            Evidence(bid, at, number, text, "own", f"s:{seq}", session)
        )
    return compute(known, evidence, {CAR: story.trips})


def data_set(path: Path, units: dict | None = None) -> Database:
    """An empty data set with every role bound."""
    db, _ = Database.open(path, create=True, busy_timeout=5.0, version="test")
    db.conn.execute("PRAGMA synchronous=OFF")
    db.conn.execute("INSERT INTO vehicle VALUES (?, 'x', 0)", (CAR,))
    for b in bindings(ROLES, units):
        db.conn.execute(
            "INSERT INTO binding (binding_id, scope, vehicle_id, role, roles_version,"
            " entity_reg_id, entity_id, unit, semantics, consent, report_policy,"
            " valid_from) VALUES (?, ?, ?, ?, 1, ?, ?, ?, '{}', 'standard', 'all', ?)",
            (b.binding_id, b.scope, b.vehicle_id, b.role, f"r{b.binding_id}",
             f"sensor.x{b.binding_id}", b.unit, b.valid_from),
        )  # fmt: skip
    return db


def store(conn: sqlite3.Connection, rows: list[tuple[str, int, Any, int]]) -> None:
    """Append observations to a data set whose bindings are those of `bindings`."""
    ids = {name: n for n, name in enumerate(ROLES, 1)}
    conn.execute("BEGIN")
    conn.executemany(
        "INSERT OR IGNORE INTO session (session_no, session_uuid, started_at,"
        " ha_version, integration_version, python_version, sqlite_version, tz)"
        " VALUES (?, ?, 0, 'x', 'x', 'x', 'x', 'UTC')",
        [(s, f"session-{s}") for s in {r[3] for r in rows}],
    )
    (ordinal,) = conn.execute(
        "SELECT coalesce(max(ordinal), 0) FROM observation"
    ).fetchone()
    conn.executemany(
        "INSERT INTO observation (session_no, ordinal, binding_id, kind, state,"
        " value_num, ha_last_updated_at, ha_last_reported_at, captured_at,"
        " captured_mono) VALUES (?, ?, ?, 'reported', ?, ?, ?, ?, ?, ?)",
        [
            (
                session, ordinal + i, ids[name],
                "unavailable" if value is None else str(value),
                float(value) if isinstance(value, int | float) else None,
                at, at, at, at,
            )
            for i, (name, at, value, session) in enumerate(rows, 1)
        ],
    )  # fmt: skip
    conn.execute("COMMIT")
