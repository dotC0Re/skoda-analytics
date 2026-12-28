"""Bounded evaluation runs equal a full rebuild (ANA-05, D-39, F-26).

T-TRP-08 (appended days), T-TRP-02 (an import after a publication),
T-ANA-02 (the same input state twice, a changed parameter).

Runs directly on a data set without Home Assistant: synthetic days are
appended one by one, each followed by a run; every run after the first must
read a bounded window, and the rows must equal those of a full rebuild.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from custom_components.skoda_analytics import segments
from custom_components.skoda_analytics.const import Params
from custom_components.skoda_analytics.db import Database
from custom_components.skoda_analytics.evaluation import (
    Evaluator,
    Scope,
    compute,
    config_hash,
    invalidate,
    invalidate_imports,
    publish,
    read_scope,
)
from custom_components.skoda_analytics.evidence import (
    ENERGY_INSTALLATION_ROLES,
    ENERGY_VEHICLE_ROLES,
    INSTALLATION_ROLES,
    VEHICLE_ROLES,
    async_read_trips,
    read_bindings,
    read_input_state,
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
    """One evaluation run as `Evaluator._async_run` does it."""
    db = rt.db
    state = read_input_state(db)
    bindings = read_bindings(db)
    chash = config_hash(bindings)
    scope = read_scope(db, state, chash, segments.Params().consolidate_after)
    reader = Evaluator.__new__(Evaluator)
    reader.runtime = rt
    evidence = await reader._async_read(state, bindings, scope)
    trips = await async_read_trips(rt, state, rt.params.eval_page_rows)
    outcome = compute(bindings, evidence, trips, scope, state.clock)
    kind = "rebuild" if scope is None else "incremental"
    assert await rt.async_transaction(
        lambda d, _s: publish(d, state, kind, chash, 0, outcome)
    )
    return scope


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

    await rt.async_transaction(lambda d, _s: invalidate(d))
    assert await _run(rt) is None
    assert _rows(db) == bounded
    db.close()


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
    bounded = _rows(db)
    trips = db.conn.execute(
        "SELECT sum(odo_end - odo_start), count(*) FROM segment"
        " WHERE class = 'candidate_trip'"
    ).fetchone()
    assert trips == (9 * 20, 9) or (days < -1 and trips[0] > 9 * 20)
    await rt.async_transaction(lambda d, _s: invalidate(d))
    await _run(rt)
    if days > -1:
        assert _rows(db) == bounded
    db.close()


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
    assert (
        scope is not None and scope.cutoff <= YEAR_START_US - DAY_US + 8 * 3_600_000_000
    )
    imported = _rows(db)
    assert any(row[3] == "ha_history" for row in imported["segment"])
    await rt.async_transaction(lambda d, _s: invalidate(d))
    assert await _run(rt) is None
    assert _rows(db) == imported

    # Later runs begin at the last own value, not at an older imported one, and
    # a rebuild takes the temperature from both in the order of time.
    await _run(rt)
    for day in range(3, 9):
        fill_year(path, days=day + 1, start_day=day)
        assert await _run(rt) is not None
    bounded = _rows(db)
    evidence = [json.loads(row[18]) for row in bounded["segment"] if row[3] == "own"]
    assert evidence and all(e["energy"]["temp"] for e in evidence)
    await rt.async_transaction(lambda d, _s: invalidate(d))
    assert await _run(rt) is None
    assert _rows(db) == bounded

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
    await rt.async_transaction(lambda d, _s: invalidate(d))
    assert await _run(rt) is None
    assert _rows(db) == bounded
    db.close()
