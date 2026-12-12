"""Prototype: writer and schema draft (DBS-01 to DBS-07, WRT-02, WRT-06)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from prototype.binding import bind_vehicle, bind_wallbox, propose_easee
from prototype.capture import Capture, ObsQueue
from prototype.roles import Consent
from prototype.writer import Writer, connect, startup_check

from ..synthetic import VIN_B, add_easee_charger, add_skoda_vehicle

INSERT = (
    "INSERT INTO observation (session_no, ordinal, binding_id, kind, value_num,"
    " captured_at, captured_mono) VALUES (1, ?, ?, ?, ?, 0, 0)"
)


def _bindings(hass: HomeAssistant) -> dict:
    standard = {Consent.STANDARD}
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    charger = add_easee_charger(hass)
    bindings = bind_vehicle(hass, "veh-a", a.device_id, standard).bindings
    bindings += bind_vehicle(hass, "veh-b", b.device_id, standard).bindings
    bindings += bind_wallbox(hass, propose_easee(hass, charger.device_id))
    return dict(enumerate(bindings, 1))


async def _run(hass: HomeAssistant, writer: Writer) -> None:
    writer.start()
    await hass.async_block_till_done()
    writer.stop()
    await hass.async_add_executor_job(writer.join, 10)  # never in the loop
    assert not writer.is_alive() and writer.error is None


async def test_database_and_constraints(hass: HomeAssistant, tmp_path: Path) -> None:
    """T-DBS-01/02/03: new file, PRAGMAs, constraints, no sequence reuse."""
    path = tmp_path / "skoda_analytics" / "observations.db"
    await _run(hass, Writer(path, ObsQueue(10, 1 << 20), _bindings(hass)))

    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    conn = connect(path)
    startup_check(conn)
    assert conn.execute("SELECT end_status FROM session").fetchall() == [("clean",)]
    conn.execute(INSERT, (1, 1, "changed", float("nan")))  # NaN -> NULL
    conn.execute(INSERT, (2, 1, "changed", 1.0))
    assert conn.execute("SELECT value_num FROM observation").fetchall() == [
        (None,),
        (1.0,),
    ]
    for args in (
        (3, 1, "guessed", 1.0),
        (4, 999, "changed", 1.0),
        (2, 1, "changed", 1),
        (6, 1, "changed", float("inf")),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(INSERT, args)  # kind, FK, UNIQUE capture ID, finite
    conn.execute("DELETE FROM observation WHERE seq = 2")
    conn.execute(INSERT, (5, 1, "changed", 1.0))
    assert conn.execute("SELECT max(seq) FROM observation").fetchone() == (3,)
    conn.close()

    foreign = tmp_path / "foreign.db"
    sqlite3.connect(foreign).execute("CREATE TABLE t (x)").connection.close()
    with pytest.raises(RuntimeError, match="startup check"):
        startup_check(connect(foreign))


async def test_capture_to_database(hass: HomeAssistant, tmp_path: Path) -> None:
    """T-QAS-01 (short): burst of two vehicles and a wallbox, clean stop."""
    bindings = _bindings(hass)
    obs_queue = ObsQueue(10_000, 16 << 20)
    capture = Capture(hass, bindings, obs_queue)
    capture.async_start()
    path = tmp_path / "observations.db"
    writer = Writer(path, obs_queue, bindings, batch_max=256, batch_wait=0.05)
    writer.start()

    for i in range(40):  # 40 polls of every entity, all at once
        for b in bindings.values():
            state = hass.states.get(b.entity_id)
            hass.states.async_set(b.entity_id, str(i), state.attributes)
    await hass.async_block_till_done()
    writer.stop()
    await hass.async_add_executor_job(writer.join, 30)

    assert writer.error is None and not capture.dropped
    assert obs_queue.qsize() == 0 and writer.stored == capture.received
    assert max(writer.batch_sizes) <= 256
    conn = connect(path)
    rows = conn.execute("SELECT count(*), count(DISTINCT ordinal) FROM observation")
    assert rows.fetchone() == (capture.received, capture.received)
    conn.close()
