"""Bounded evaluation runs equal a full rebuild (ANA-05, D-39, F-26).

T-TRP-08 (appended days), T-TRP-02 (an import after a publication),
T-ANA-02 (the same input state twice, a changed parameter).

Runs directly on a data set without Home Assistant: synthetic days are
appended one by one, each followed by a run; every run after the first must
read a bounded window, and the rows must equal those of a full rebuild.
"""

from __future__ import annotations

import concurrent.futures
import json
import sqlite3
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.skoda_analytics import publication
from custom_components.skoda_analytics.const import Params
from custom_components.skoda_analytics.db import Database
from custom_components.skoda_analytics.evaluation import Scope, compute
from custom_components.skoda_analytics.evaluator import async_run_once
from custom_components.skoda_analytics.evidence import (
    ENERGY_INSTALLATION_ROLES,
    ENERGY_VEHICLE_ROLES,
    INSTALLATION_ROLES,
    VEHICLE_ROLES,
    read_bindings,
    read_input_state,
    window_start,
)
from custom_components.skoda_analytics.publication import (
    config_hash,
    invalidate,
    invalidate_imports,
    read_scope,
)

from .synthetic_polls import MIN, WALLBOX, Story, data_set, store
from .synthetic_year import DAY_US, YEAR_START_US, fill_year

VEHICLES = ("vehicle-synthetic-a", "vehicle-synthetic-b")


class _Runtime:
    """The writer interface of the evaluation, run inline."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.params = Params()
        self.rows_read = 0
        self.computed: list[int] = []  # evidence of each computation

    async def async_query(self, fn: Any, wait: float = 30) -> Any:
        result = fn(self.db)
        if isinstance(result, list):
            self.rows_read += len(result)
        return result

    async def async_transaction(self, fn: Any, wait: float = 300) -> Any:
        self.db.begin()
        try:
            result = fn(self.db, 1)
        except BaseException:
            self.db.rollback()
            raise
        self.db.commit()
        return result


def _data_set(path: Path) -> Database:
    db, _ = Database.open(path, create=True, busy_timeout=5.0, version="test")
    binding_id = 0
    for vehicle_id in VEHICLES:
        db.conn.execute("INSERT INTO vehicle VALUES (?, ?, 0)", (vehicle_id, "x"))
        for role in (*VEHICLE_ROLES, *ENERGY_VEHICLE_ROLES):
            binding_id += 1
            db.conn.execute(
                "INSERT INTO binding (binding_id, scope, vehicle_id, role,"
                " roles_version, entity_reg_id, entity_id, unit, semantics, consent,"
                " report_policy, valid_from) VALUES (?, 'vehicle', ?, ?, 1, ?, ?, ?,"
                " '{}', 'standard', 'all', 0)",
                (
                    binding_id,
                    vehicle_id,
                    role,
                    f"r{binding_id}",
                    f"sensor.x{binding_id}",
                    "km" if role == "sensor.mileage" else None,
                ),
            )
    for role in (*INSTALLATION_ROLES, *ENERGY_INSTALLATION_ROLES):
        binding_id += 1
        db.conn.execute(
            "INSERT INTO binding (binding_id, scope, role, roles_version,"
            " entity_reg_id, entity_id, semantics, consent, report_policy,"
            " valid_from) VALUES (?, 'installation', ?, 1, ?, ?, '{}', 'standard',"
            " 'changes_heartbeat', 0)",
            (binding_id, role, f"r{binding_id}", f"sensor.x{binding_id}"),
        )
    return db


async def _run(rt: _Runtime) -> Scope | None:
    """One evaluation run; its scope, None for a rebuild."""

    async def inline(fn: Any, *args: Any) -> Any:
        if fn is compute:
            rt.computed.append(sum(map(len, args[1].values())))
        return fn(*args)

    run = await async_run_once(rt, inline)
    assert run is not None and run.run_id
    return run.scope


async def _same_rebuilt(rt: _Runtime, expected: dict[str, list]) -> None:
    """A rebuild gives these rows, at once and in parts (PAR-116)."""
    params, upper = rt.params, read_input_state(rt.db).upper_seq
    for rows in (upper, upper // 2, upper // 5):
        rt.params = replace(params, eval_part_rows=rows)
        rt.computed.clear()
        await rt.async_transaction(lambda db, _s: invalidate(db))
        assert await _run(rt) is None
        assert _rows(rt.db) == expected, rows
        assert len(rt.computed) == -(-upper // rows)
    rt.params = params


def _rows(db: Database) -> dict[str, list]:
    """Every published row without row and run IDs."""
    queries = {
        "segment": "SELECT vehicle_id, class, state, source, unit, chain, odo_start,"
        " odo_end, start_lo, start_hi, start_basis, end_lo, end_hi, end_basis,"
        " soc_start, soc_end, soc_after, flags, evidence, first_increase_at,"
        " last_increase_at, departure_at, raw_bounds FROM segment",
        "charging": "SELECT c.vehicle_id, c.evidence_key, c.kind, c.state,"
        " c.charge_type, c.site, s.evidence_key, c.start_lo, c.start_hi,"
        " c.start_basis, c.end_lo, c.end_hi, c.end_basis, c.soc_start, c.soc_end,"
        " c.soc_gain, c.stop_count, c.peak_power_kw, c.flags, c.evidence"
        " FROM charging_segment c LEFT JOIN wallbox_session s"
        " ON s.session_id = c.session_id",
        "session": "SELECT evidence_key, state, connected_at, disconnected_at,"
        " start_lo, start_hi, end_lo, end_hi, link, flags, evidence"
        " FROM wallbox_session",
        "finding": "SELECT vehicle_id, kind, state, at_lo, at_hi, evidence"
        " FROM finding",
    }
    return {
        name: sorted(db.conn.execute(sql).fetchall(), key=repr)
        for name, sql in queries.items()
    }


async def test_bounded_runs_equal_a_rebuild(tmp_path: Path) -> None:
    """T-TRP-08: windows of about a day, the same rows as a full rebuild."""
    path = tmp_path / "observations.db"
    db = _data_set(path)
    rt = _Runtime(db)
    fill_year(path, days=4, climate=True)
    assert await _run(rt) is None  # nothing published: a full rebuild
    full_rows = rt.rows_read
    for day in range(4, 12):
        fill_year(path, days=day + 1, start_day=day, climate=True)
        rt.rows_read = 0
        assert await _run(rt) is not None
        # about two days of rows, never the whole history
        assert rt.rows_read < full_rows * 3 // 4, day
    bounded = _rows(db)
    assert bounded["segment"] and bounded["charging"] and bounded["session"]

    await _same_rebuilt(rt, bounded)
    db.close()


async def test_cable_that_stays_connected(tmp_path: Path) -> None:
    """TRP-12, ANA-05: heating belongs to the charge days ago, also in a window
    that begins between them."""
    story = Story(5 * 24 * 60, step=10, **WALLBOX).drive(60, 60, 20, 20)
    story.charge(120, 70)
    story.changes = [
        c for c in story.changes if c[2] not in ("disconnected", "off") or c[0] < 1
    ]
    heated = [120 + 100 + h * 60 for h in (20, 42, 64)]
    for at in heated:
        story.at(at, box="charging", box_power=2.0)
        story.at(at + 20, box="completed", box_power=0.0)
    rows = story.observations()
    rt = _Runtime(data_set(tmp_path / "observations.db"))
    for part in range(20):
        a, b = part * DAY_US // 4, (part + 1) * DAY_US // 4
        store(rt.db.conn, [r for r in rows if a <= r[1] < b])
        await _run(rt)
    bounded = _rows(rt.db)
    keys = [(r[0], json.loads(r[-1]).get("after")) for r in bounded["session"]]
    (charge,) = (key for key, after in keys if after is None)
    assert sorted(a for _, a in keys if a) == [charge] * len(heated)
    await _same_rebuilt(rt, bounded)
    rt.db.close()


@pytest.mark.parametrize("days", [30, 2, 0.25, -0.25, -2])
async def test_wrong_clock(tmp_path: Path, days: float) -> None:
    """ANA-05: 20 minutes with a wrong clock cost no trip of the days after.

    A bounded run after them still equals a rebuild, and both show every
    kilometre that was driven. Set back far, the clock puts values among much
    older ones: they look like a regression of the odometer, which may add a
    segment and begin a chain, but none is lost.
    """
    story = Story(9 * 24 * 60, step=10)
    for day in range(9):
        story.drive(day * 24 * 60 + 60, 75 - day, 20, 60)
    rows = story.observations()
    db = data_set(tmp_path / "observations.db")
    rt = _Runtime(db)
    kinds = []
    for day in range(9):
        end = (day + 1) * DAY_US
        part = [r for r in rows if end - DAY_US <= r[1] < end]
        if day == 3:
            shift = int(days * DAY_US)
            part = [
                (name, at + shift if at >= end - 20 * MIN else at, value, session)
                for name, at, value, session in part
            ]
        store(db.conn, part)
        kinds.append(await _run(rt) is None)
    assert kinds.count(True) <= 3  # not every run anew while the clock is off
    if days > -1:
        await _same_rebuilt(rt, _rows(db))
    for part_rows in (10**6, len(rows) // 5):
        trips = db.conn.execute(
            "SELECT sum(odo_end - odo_start), count(*) FROM segment"
            " WHERE class = 'candidate_trip'"
        ).fetchone()
        assert trips == (9 * 20, 9) or (days < -1 and trips[0] > 9 * 20)
        rt.params = replace(rt.params, eval_part_rows=part_rows)
        await rt.async_transaction(lambda d, _s: invalidate(d))
        await _run(rt)
    db.close()


async def test_spike_does_not_hold_the_window(tmp_path: Path) -> None:
    """ANA-05, PAR-116, TRP-10: a spike of the SoC is never resolved; the
    window leaves it behind, and the next runs stay bounded."""
    story = Story(12 * 24 * 60, step=10)
    for day in range(12):
        story.drive(day * 24 * 60 + 600, 78 - day, 20, 20)
    story.at(24 * 60, soc=40).at(24 * 60 + 10, soc=78)
    rows = story.observations()
    rt = _Runtime(data_set(tmp_path / "o.db"))
    n = sum(at < 10 * DAY_US for _, at, *_ in rows)
    store(rt.db.conn, rows[:n])
    rt.params = replace(rt.params, eval_part_rows=n // 5)
    assert await _run(rt) is None
    assert len(rt.computed) == 5 and max(rt.computed) < n // 2
    store(rt.db.conn, rows[n:])
    scope = await _run(rt)
    assert scope is not None and scope.since > 7 * DAY_US
    bounded = _rows(rt.db)
    assert [row[1] for row in bounded["finding"]] == ["soc_spike"]
    await _same_rebuilt(rt, bounded)
    rt.db.close()


@pytest.mark.parametrize(
    ("outage", "imported"),
    [(40, False), (125, False), (600, False), (2000, False), (3000, True)],
)
async def test_departure_after_an_outage(
    tmp_path: Path, outage: int, imported: bool
) -> None:
    """TRP-09, ANA-05: the parking proof before an outage keeps the departure
    of a trip right after it, in every later run and in a rebuild; so does one
    from the imported history of the time without recording."""
    at = 2 * 24 * 60 + 600
    story = Story(5 * 24 * 60, step=5, **WALLBOX)
    story.drive(600, 75, 20, 30).drive(at, 70, 20, 30)
    story.down(at - 5 - outage, at - 5)
    rows = story.observations()
    rt = _Runtime(data_set(tmp_path / "o.db"))
    if imported:
        rows = [r for r in rows if r[1] >= (at - 5) * MIN]
        store(rt.db.conn, rows[:1])
        rt.db.conn.execute(
            "INSERT INTO import_run (run_id, kind, session_no, started_at, status, tz)"
            " SELECT 1, 'ha_history', min(session_no), 0, 'done', 'UTC' FROM session"
        )
        rt.db.conn.executemany(
            "INSERT INTO imported_state (run_id, binding_id, kind, at, state,"
            " value_num, own_coverage) SELECT 1, binding_id, 'changed', ?, ?, ?, 0"
            " FROM binding WHERE role = 'sensor.mileage'",
            [((at - m) * MIN, "1020", 1020.0) for m in (3000, 2800, 200)],
        )
        rows = rows[1:]
    found, after = [], 0
    for end in range(at + 60, 5 * 24 * 60, 60):
        part = [r for r in rows if after <= r[1] < end * MIN]
        store(rt.db.conn, part)
        after = end * MIN
        await _run(rt)
        found += rt.db.conn.execute(
            "SELECT start_basis, start_hi FROM segment ORDER BY start_hi DESC LIMIT 1"
        ).fetchall()
    assert found[0][0] == "departure_report"
    assert set(found) == {found[0]}
    await _same_rebuilt(rt, _rows(rt.db))
    rt.db.close()


async def test_odometer_replaced(tmp_path: Path) -> None:
    """TRP-08, ANA-05: a rebuild in parts names the chain by the first value of
    all, also when it came from an entity that is no longer used."""
    story = Story(6 * 24 * 60, step=10).drive(5 * 24 * 60, 70)
    db = data_set(tmp_path / "o.db")
    store(db.conn, story.observations())
    columns = [row[1] for row in db.conn.execute("PRAGMA table_info(binding)")]
    changed = {"binding_id": "99", "valid_from": str(2 * DAY_US)}
    (old,) = db.conn.execute(
        "SELECT binding_id FROM binding WHERE role = 'sensor.mileage'"
    ).fetchone()
    db.conn.execute(
        f"INSERT INTO binding ({', '.join(columns)})"  # noqa: S608
        f" SELECT {', '.join(changed.get(c, c) for c in columns)}"
        " FROM binding WHERE binding_id = ?",
        (old,),
    )
    db.conn.execute(
        "UPDATE binding SET valid_to = ? WHERE binding_id = ?", (2 * DAY_US, old)
    )
    db.conn.execute(
        "UPDATE observation SET binding_id = 99 WHERE binding_id = ?"
        " AND captured_at >= ?",
        (old, 2 * DAY_US),
    )
    rt = _Runtime(db)
    await _run(rt)
    rows = _rows(db)
    assert [row[5] for row in rows["segment"]]
    await _same_rebuilt(rt, rows)
    db.close()


def test_parts_are_closed_after_their_job(tmp_path: Path) -> None:
    """ANA-05, PAR-116: a run that is cancelled while a thread still works on
    its rows frees them only after it: closing them earlier ends the process."""
    db = _data_set(tmp_path / "o.db")
    bindings = read_bindings(db)
    state = read_input_state(db)
    chash = config_hash(bindings)
    empty = compute(bindings, {}, [], None, None)
    parts = publication.Parts(bindings)
    entered, go_on = threading.Event(), threading.Event()
    finish = publication._finish

    def held(*args: Any) -> None:
        entered.set()
        assert go_on.wait(10)
        finish(*args)

    with (
        patch.object(publication, "_finish", held),
        concurrent.futures.ThreadPoolExecutor(1) as pool,
    ):
        job = pool.submit(parts.add, state, chash, empty)
        assert entered.wait(10)
        parts.close()
        assert parts._db.conn.execute("SELECT 1").fetchone() == (1,)
        go_on.set()
        job.result(10)
    with pytest.raises(sqlite3.ProgrammingError):
        parts._db.conn.execute("SELECT 1")
    with pytest.raises(RuntimeError):
        parts.scope(state, chash, 0)
    idle = publication.Parts(bindings)
    idle.close()
    with pytest.raises(sqlite3.ProgrammingError):
        idle._db.conn.execute("SELECT 1")
    db.close()


async def test_window_too_large_for_the_memory(tmp_path: Path) -> None:
    """ANA-05, PAR-116: an old invalid range is not read at once."""
    path = tmp_path / "observations.db"
    rt = _Runtime(_data_set(path))
    fill_year(path, days=6)
    await _run(rt)
    expected = _rows(rt.db)
    params, at = rt.params, YEAR_START_US + DAY_US

    async def again(part_rows: int) -> Scope | None:
        rt.params = replace(params, eval_part_rows=part_rows)
        rt.computed.clear()
        await rt.async_transaction(lambda db, _s: publication._mark_invalid(db, at))
        scope = await _run(rt)
        assert _rows(rt.db) == expected
        return scope

    scope = await again(10**6)
    assert scope is not None and scope.cutoff <= at
    upper = read_input_state(rt.db).upper_seq
    window = upper - window_start(rt.db, scope.since)
    assert await again(window + 1) is not None and len(rt.computed) == 1
    assert await again(window) is None and len(rt.computed) == 2
    assert await again(upper) is not None
    assert await again(upper // 6) is None
    assert max(rt.computed) < upper // 2  # a part and the day before it
    rt.db.close()


async def test_import_after_publication_and_same_input(tmp_path: Path) -> None:
    """T-TRP-02, T-ANA-02: an import invalidates from its time; same rows."""
    path = tmp_path / "observations.db"
    db = _data_set(path)
    rt = _Runtime(db)
    fill_year(path, days=3)
    await _run(rt)
    await _run(rt)  # the same input state: a bounded run that changes nothing
    before = _rows(db)
    assert await _run(rt) is not None and _rows(db) == before  # ANA-05

    # History of the day before own recording, imported after the publication.
    (mileage,) = db.conn.execute(
        "SELECT binding_id FROM binding WHERE vehicle_id = ?"
        " AND role = 'sensor.mileage'",
        (VEHICLES[0],),
    ).fetchone()
    (outside,) = db.conn.execute(
        "SELECT binding_id FROM binding WHERE role = 'outdoor_temperature'"
    ).fetchone()
    db.conn.execute(
        "INSERT INTO import_run (run_id, kind, session_no, started_at,"
        " finished_at, status, tz) VALUES (1, 'ha_history', 1, 0, 0, 'done', 'UTC')"
    )
    db.conn.executemany(
        "INSERT INTO imported_state (run_id, binding_id, kind, at, state,"
        " value_num, own_coverage) VALUES (1, ?, 'changed', ?, ?, ?, 0)",
        [
            (binding, YEAR_START_US - DAY_US + int(h * 3.6e9), f"{v:g}", v)
            for binding, h, v in (
                (mileage, 8, 9_950.0),
                (mileage, 9, 9_970.0),
                (mileage, 18, 9_990.0),
                *((outside, n / 12, 4.0) for n in range(288)),
            )
        ],
    )
    await rt.async_transaction(lambda d, _s: invalidate_imports(d))
    scope = await _run(rt)
    assert scope is not None and scope.cutoff <= YEAR_START_US - DAY_US + 480 * MIN
    imported = _rows(db)
    assert any(row[3] == "ha_history" for row in imported["segment"])
    await _same_rebuilt(rt, imported)

    # Later runs begin at the last own value, not at an older imported one, and
    # a rebuild takes the temperature from both in the order of time.
    await _run(rt)
    for day in range(3, 9):
        fill_year(path, days=day + 1, start_day=day)
        assert await _run(rt) is not None
    bounded = _rows(db)
    evidence = [json.loads(row[18]) for row in bounded["segment"] if row[3] == "own"]
    assert evidence and all(e["energy"]["temp"] for e in evidence)
    await _same_rebuilt(rt, bounded)

    # T-ANA-02: another parameter value is another configuration hash.
    state = read_input_state(db)
    chash = config_hash(read_bindings(db))
    assert read_scope(db, state, chash, 0) is not None
    assert read_scope(db, state, chash + "x", 0) is None  # a full rebuild
    db.close()


END = 5 * 24 * 60


def _driven(**odometer: float) -> Story:
    """Two trips to km 1120, a new odometer value at 900 min, one on day 4."""
    story = Story(END, step=10).drive(60, 75, 60, 60).drive(600, 70, 60, 60)
    if odometer:
        story.at(900, km=odometer["km"]).at(910, km=odometer.get("back", 1120.0))
    return story.drive(4 * 24 * 60, 65)


def _plugged(hours: float) -> Story:
    """A charge that ends at 260 min and is unplugged `hours` later."""
    story = Story(END, step=10, **WALLBOX)
    story.at(200, box="charging", box_power=11.0)
    story.at(260, box="completed", box_power=0.0)
    return story.at(260 + hours * 60, box="disconnected")


@pytest.mark.parametrize(
    ("story", "first", "chains", "unplugged"),
    [
        (_driven(), 2190, 1, None),  # a settled trip is under way
        (_driven(km=900.0), 2470, 1, None),  # at an outlier
        (_driven(km=9000.0), 2470, 1, None),
        (_driven(km=500.0, back=500.0), 2500, 2, None),  # after a regression
        (_plugged(24), 1770, 0, 260 + 24 * 60),
        (_plugged(24.5), 1770, 0, None),  # known only once it is settled
    ],
)
async def test_window_that_begins_anywhere(
    tmp_path: Path, story: Story, first: int, chains: int, unplugged: int | None
) -> None:
    """T-TRP-08: TRP-08, ANA-05; a second run whose window begins at a value
    that says nothing by itself, and an unplugging long after the charge."""
    db = data_set(tmp_path / "o.db")
    rt, rows = _Runtime(db), story.observations()
    n = sum(at <= first * MIN for _, at, *_ in rows)
    store(db.conn, rows[:n])
    await _run(rt)
    store(db.conn, rows[n:])
    assert await _run(rt) is not None
    bounded = _rows(db)
    assert len({row[5] for row in bounded["segment"]}) == chains
    expected = None if unplugged is None else unplugged * MIN
    assert all(row[3] == expected for row in bounded["session"])
    assert len(bounded["session"]) == (chains == 0)
    await _same_rebuilt(rt, bounded)
    db.close()
