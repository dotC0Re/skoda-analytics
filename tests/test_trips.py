"""MyŠkoda trip import: parsing and storage (HIS-06, HIS-07, HIS-08): T-HIS-03.

The upload flow is tested in test_import_flows.py; here the parser and the
storage in the writer thread are driven directly.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant

from custom_components.skoda_analytics.runtime import db_path
from custom_components.skoda_analytics.trips import (
    END_AMBIGUOUS,
    HEADER,
    START_NONEXISTENT,
    ParsedFile,
    TripFileError,
    parse,
    store,
)

from .conftest import flushed, rows, setup_hub, vehicle
from .synthetic import add_skoda_vehicle
from .synthetic_trips import ADDRESS, COORDINATES, to_csv, trip_rows

TZ = ZoneInfo("Europe/Berlin")
VEHICLE = "vehicle-synthetic-a"
JUNE = datetime(2026, 6, 1, 8, 0)


def _parse(data: bytes, max_bytes: int = 1 << 20) -> ParsedFile:
    return parse(data, TZ, max_bytes, 1000, 1)


def test_parse_format() -> None:
    """T-HIS-03: format, rejection as a whole, marked times, row reasons, hash."""
    rows_ = trip_rows(JUNE, 6)
    rows_[1][8] = ""  # no start odometer: incomplete (D-31)
    rows_[2][16] = "101"  # SoC out of range
    rows_[5][0] = "2026-06-01 08:00 private"  # unreadable time
    rows_[3][0], rows_[3][1] = "29.03.2026 02:30", "29.03.2026 03:40"  # gap
    rows_[4][1] = "25.10.2026 02:30"  # repeated hour
    rows_[4][0] = "25.10.2026 01:50"
    parsed = _parse(to_csv(rows_))
    assert len(parsed.trips) == 3
    assert parsed.incomplete == 1
    assert parsed.rejected == {"soc": 1, "time": 1}  # reason codes only
    flags = sorted(t.time_flags for t in parsed.trips)
    assert flags == [0, START_NONEXISTENT, END_AMBIGUOUS]
    assert all(t.energy_kwh > 0 and t.inconsistent == 0 for t in parsed.trips)

    # Other digits and endless numbers are no odometer, nor do they show up.
    known = rows_[0][9]
    for text in ("²", "٣", "9" * 30):
        rows_[0][9] = text
        assert _parse(to_csv(rows_)).rejected == {"soc": 1, "time": 1, "odometer": 1}
    rows_[0][9] = known

    same = _parse(to_csv(list(reversed(rows_))))
    moved = [r[:3] + ["2 Other Road", "", "1.0,1.0", ""] + r[7:] for r in rows_]
    assert same.file_hash == parsed.file_hash == _parse(to_csv(moved)).file_hash

    german = ("Beginn der Fahrt", *HEADER[1:])
    for data, reason in (
        (to_csv(rows_, german), "unknown_format"),
        (to_csv(rows_, HEADER[:-1]), "unknown_format"),
        (b"\xff\xfe" + to_csv(rows_), "unknown_format"),
        (to_csv(trip_rows(JUNE, 200)), "file_too_large"),
    ):
        with pytest.raises(TripFileError, match=reason):
            _parse(data, max_bytes=20_000)


async def _store(hass: HomeAssistant, entry, data: bytes, location: bool = False):
    parsed = await hass.async_add_executor_job(_parse, data)
    return await entry.runtime_data.async_transaction(
        lambda db, session_no: store(db, session_no, VEHICLE, parsed, TZ, 1, location)
    )


async def test_import_and_privacy(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """T-HIS-03: no duplicates, conflicts kept apart, nothing private stored."""
    caplog.set_level(logging.DEBUG, logger="custom_components.skoda_analytics")
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    first = trip_rows(JUNE, 10)

    result = await _store(hass, entry, to_csv(first))
    assert (result.new, result.duplicate, result.plausibility) == (10, 0, "ok")
    again = await _store(hass, entry, to_csv(first))
    assert (again.new, again.duplicate, again.already_imported) == (0, 10, True)

    overlapping = trip_rows(JUNE, 14)  # 10 known, 4 new
    overlapping[2][13] = "9.99"  # same identity, other content
    result = await _store(hass, entry, to_csv(overlapping))
    assert (result.new, result.duplicate, result.conflict) == (4, 9, 1)

    trips = await rows(
        hass,
        entry,
        "SELECT energy_basis, start_lat, end_lon, own_coverage, raw FROM imported_trip",
    )
    assert len(trips) == 14
    assert {t[:4] for t in trips} == {("soc_derived", None, None, 0)}
    assert all('"start"' not in t[4] for t in trips)
    conflict = await rows(hass, entry, "SELECT raw FROM trip_conflict")
    assert len(conflict) == 1 and '"energy_kwh":9.99' in conflict[0][0]
    runs = await rows(hass, entry, "SELECT status, format FROM import_run")
    assert runs == [("done", "myskoda-trips-en-1")] * 3

    await flushed(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    content = await hass.async_add_executor_job(db_path(hass).read_bytes)
    for private in (ADDRESS, COORDINATES, "12.345", "tripStatistics"):
        assert private.encode() not in content
        assert private not in caplog.text


async def test_location_and_foreign_files(hass: HomeAssistant) -> None:
    """T-HIS-03, HIS-07: coordinates only with consent; foreign files rejected."""
    car = add_skoda_vehicle(hass)  # records a mileage of 12345 km now
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    await _store(hass, entry, to_csv(trip_rows(JUNE, 3)), location=True)
    stored = await rows(
        hass, entry, "SELECT start_lat, end_lon, raw FROM imported_trip"
    )
    assert {s[:2] for s in stored} == {(12.345, -1.234)}
    assert all('"start":[12.345,-1.234]' in s[2] for s in stored)

    higher = trip_rows(JUNE.replace(month=9), 3, odo=20_000)  # beyond the mileage
    same_time = trip_rows(JUNE, 2, odo=5_000)  # overlaps imported trips in time
    for data in (to_csv(higher), to_csv(same_time)):
        with pytest.raises(TripFileError, match="odometer_mismatch"):
            await _store(hass, entry, data)
    assert len(await rows(hass, entry, "SELECT 1 FROM imported_trip")) == 3
    assert len(await rows(hass, entry, "SELECT 1 FROM import_run")) == 1
    await flushed(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    conn = sqlite3.connect(db_path(hass))
    assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    conn.close()
