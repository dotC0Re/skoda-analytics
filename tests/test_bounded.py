"""Bounded evaluation runs equal a full rebuild (ANA-05, D-39, F-26).

Runs directly on a data set without Home Assistant: synthetic days are
appended one by one, each followed by a run; every run after the first must
read a bounded window, and the rows must equal those of a full rebuild.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from custom_components.skoda_analytics import segments
from custom_components.skoda_analytics.const import Params
from custom_components.skoda_analytics.db import Database
from custom_components.skoda_analytics.evaluation import (
    Evaluator,
    Scope,
    compute,
    config_hash,
    invalidate,
    publish,
    read_scope,
)
from custom_components.skoda_analytics.evidence import (
    INSTALLATION_ROLES,
    VEHICLE_ROLES,
    async_read_trips,
    read_bindings,
    read_input_state,
)

from .synthetic_year import fill_year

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
        for role in VEHICLE_ROLES:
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
    for role in INSTALLATION_ROLES:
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
    outcome = compute(bindings, evidence, trips, scope)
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
    fill_year(path, days=4)
    assert await _run(rt) is None  # nothing published: a full rebuild
    full_rows = rt.rows_read
    for day in range(4, 12):
        fill_year(path, days=day + 1, start_day=day)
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
