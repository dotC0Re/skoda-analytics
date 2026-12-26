"""A synthetic year of recording for the load test T-TRP-08.

Writes observations directly into a data set while no hub runs (the test
unloads the hub first). Deterministic: the same seed gives the same rows.
Vehicle A drives twice a day and charges at the wallbox every third night;
vehicle B drives once a day and charges elsewhere (DC) once a week. The
vehicles poll every 301 s and every vehicle role is observed on every poll
(report policy `all`, SRC-12); the wallbox roles only on change. With
`climate`, climate control runs before every trip.
"""

from __future__ import annotations

import math
import random
import sqlite3
import uuid
from collections.abc import Generator
from dataclasses import dataclass, field
from pathlib import Path

POLL_US = 301_000_000
DAY_US = 86_400_000_000
YEAR_START_US = 1_735_689_600_000_000  # 2025-01-01T00:00:00Z


@dataclass(slots=True)
class _Writer:
    conn: sqlite3.Connection
    session_no: int
    rows: list[tuple] = field(default_factory=list)
    last: dict[int, str] = field(default_factory=dict)
    ordinal: int = 0
    skip_before: int = 0  # simulated, but not written (appending days)

    def observe(self, binding: int, at: int, value: float | str) -> None:
        """One observation; `reported` when the state did not change."""
        state = value if isinstance(value, str) else f"{value:g}"
        num = None if isinstance(value, str) else float(value)
        kind = "reported" if self.last.get(binding) == state else "changed"
        self.last[binding] = state
        if at < self.skip_before:
            return
        self.ordinal += 1
        changed_at = at if kind == "changed" else None
        self.rows.append(
            (
                self.session_no, self.ordinal, binding, kind, state, num,
                at, changed_at, at, at, at, at,
            )
        )  # fmt: skip

    def change(self, binding: int, at: int, value: float | str) -> None:
        """Only a change is recorded (roles without heartbeat)."""
        state = value if isinstance(value, str) else f"{value:g}"
        if self.last.get(binding) != state:
            self.observe(binding, at, value)

    def flush(self) -> None:
        self.conn.executemany(
            "INSERT INTO observation (session_no, ordinal, binding_id, kind, state,"
            " value_num, event_at, ha_last_changed_at, ha_last_updated_at,"
            " ha_last_reported_at, captured_at, captured_mono)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            self.rows,
        )
        self.rows.clear()


def _vehicle(
    w: _Writer,
    roles: dict[str, int],
    rng: random.Random,
    days: int,
    trips_per_day: int,
    charge: str,
    wallbox: dict[str, int] | None,
    climate: bool,
) -> Generator[None, None, float]:
    """Simulate one vehicle poll by poll; return the driven distance in km.

    Yields after every poll, so that several vehicles are written in the
    order of time, as the recording does (`seq` rises with capture time).
    """
    mileage, soc, driven = 10_000.0, 80.0, 0.0
    state = {
        "binary_sensor.charging_cable": "off",
        "sensor.charging_state": "connect_cable",
        "sensor.charging_power": 0.0,
        "sensor.charge_type": charge,
        "climate.air_conditioning": "off",
        "number.charge_limit": 80.0,
    }
    total = 1000.0
    trips: set[int] = set()
    for day in range(days):
        for n in range(trips_per_day):
            start = day * DAY_US + (7 + 9 * n) * 3_600_000_000
            start += rng.randrange(0, 3_600_000_000)
            trips.update(range(start // POLL_US, start // POLL_US + rng.randint(4, 12)))
    charge_nights = {d for d in range(days) if d % (3 if charge == "ac" else 7) == 2}
    connected = charging = False
    session_energy = 0.0
    for poll in range(days * DAY_US // POLL_US):
        at = YEAR_START_US + poll * POLL_US
        local = poll * POLL_US
        day, hour = divmod(local // 3_600_000_000, 24)
        if wallbox:
            if at - POLL_US < w.skip_before <= at:  # snapshot of a new session
                w.last.pop(wallbox["wallbox_online"], None)
            w.change(wallbox["wallbox_online"], at, "off" if hour == 12 else "on")
            celsius = 10 - 12 * math.cos(day / 58) - 4 * math.cos(hour / 3.82)
            context = {"wallbox_energy_total": total, "outdoor_temperature": celsius}
            for role, value in context.items():
                if role in wallbox:
                    w.change(wallbox[role], at, round(value, 1))
        # while driving, the mileage changes every other poll
        if poll in trips and not connected and poll % 2 == 0:
            mileage += 4
            driven += 4
            soc = max(soc - 1, 5)
        plug = (day in charge_nights and hour >= 22) or (
            day - 1 in charge_nights and hour < 6
        )
        if plug != connected:
            connected = plug
            state["binary_sensor.charging_cable"] = "on" if plug else "off"
            if wallbox and charge == "ac":
                status = "awaiting_start" if plug else "disconnected"
                w.change(wallbox["wallbox_status"], at, status)
                session_energy = 0.0 if plug else session_energy
        now_charging = connected and soc < 80
        if now_charging != charging:
            charging = now_charging
            cs = "charging" if charging else "ready_for_charging"
            if not connected:
                cs = "connect_cable"
            state["sensor.charging_state"] = cs
            state["sensor.charging_power"] = 11.0 if charging else 0.0
            if wallbox and charge == "ac" and connected:
                status = "charging" if charging else "completed"
                w.change(wallbox["wallbox_status"], at, status)
        if charging:
            soc = min(soc + 1, 80)
            if wallbox and charge == "ac":
                session_energy += 0.8
                total += 0.8
                w.observe(wallbox["wallbox_power"], at, 11.0)
                w.change(wallbox["wallbox_session_energy"], at, session_energy)
        elif wallbox and charge == "ac" and poll % 12 == 0:
            w.change(wallbox["wallbox_power"], at, 0.0)
        state["sensor.battery_percentage"] = soc
        state["sensor.remaining_electric_range"] = soc * 4
        state["sensor.mileage"] = mileage
        ahead = climate and poll + 2 in trips and poll not in trips
        state["climate.air_conditioning"] = "heat_cool" if ahead else "off"
        for role, value in state.items():  # policy `all`: every role every poll
            if role in roles:
                w.observe(roles[role], at, value)
        yield
    return driven


def fill_year(
    path: Path,
    days: int = 365,
    seed: int = 1,
    start_day: int = 0,
    climate: bool = False,
) -> dict[str, float]:
    """Add days `start_day` to `days` of recording for every bound vehicle.

    The simulation always starts at day 0, so appending the next days with
    the same seed continues the same vehicles. Returns km per vehicle driven
    since day 0.
    """
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN")
        session_no = conn.execute(
            "INSERT INTO session (session_uuid, started_at, activated_at, ended_at,"
            " end_status, ha_version, integration_version, python_version,"
            " sqlite_version, tz) VALUES (?, ?, ?, ?, 'clean', 'synthetic',"
            " 'synthetic', 'synthetic', 'synthetic', 'UTC')",
            (
                str(uuid.UUID(int=seed << 32 | start_day)),
                YEAR_START_US + start_day * DAY_US,
                YEAR_START_US + start_day * DAY_US,
                YEAR_START_US + days * DAY_US,
            ),
        ).lastrowid
        bindings = conn.execute(
            "SELECT vehicle_id, role, binding_id FROM binding WHERE valid_to IS NULL"
        ).fetchall()
        roles: dict[str | None, dict[str, int]] = {}
        for vehicle_id, role, binding_id in bindings:
            roles.setdefault(vehicle_id, {})[role] = binding_id
        writer = _Writer(
            conn, session_no, skip_before=YEAR_START_US + start_day * DAY_US
        )
        rng = random.Random(seed)
        driven = {}
        vehicles = sorted(v for v in roles if v)
        running = {
            vehicle_id: _vehicle(
                writer,
                roles[vehicle_id],
                rng,
                days,
                trips_per_day=2 - number,
                charge="ac" if number == 0 else "dc",
                wallbox=roles.get(None) if number == 0 else None,
                climate=climate,
            )
            for number, vehicle_id in enumerate(vehicles)
        }
        while running:
            for vehicle_id, poll in list(running.items()):
                try:
                    next(poll)
                except StopIteration as done:
                    driven[vehicle_id] = done.value
                    del running[vehicle_id]
            if len(writer.rows) > 50_000:
                writer.flush()
        writer.flush()
        conn.execute("COMMIT")
        return driven
    finally:
        conn.close()
