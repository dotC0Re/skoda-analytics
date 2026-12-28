"""Import of the MyŠkoda trip export (HIS-03, HIS-06, HIS-07, HIS-08).

Parsing is pure and runs in an executor job; analysis and storage run in the
writer thread (ARC-04). Addresses are never kept; coordinates only with the
historical location consent. Nothing here logs row content or the file name.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final
from zoneinfo import ZoneInfo

from .db import now_us

if TYPE_CHECKING:
    from .db import Database

FORMAT: Final = "myskoda-trips-en-1"
HEADER: Final = (
    "Start of trip",
    "End of trip",
    "Classification",
    "Start address",
    "End address",
    "Start coordinates",
    "End coordinates",
    "Distance in km",
    "Start odometer in km",
    "End odometer in km",
    "Driving time in minutes",
    "Travel time in minutes",
    "Average speed in km/h",
    "Electricity consumption in kWh",
    "Average electricity consumption in kWh/100km",
    "Start SoC in %",
    "End SoC in %",
    "Public charging stops",
    "Public charge SoC gained in %",
    "Short trip",
)
_ADDRESS: Final = frozenset({3, 4})
_COORDINATES: Final = frozenset({5, 6})
_TIME_FORMAT: Final = "%d.%m.%Y %H:%M"

# time_flags bits
START_AMBIGUOUS: Final = 1
START_NONEXISTENT: Final = 2
END_AMBIGUOUS: Final = 4
END_NONEXISTENT: Final = 8


class TripFileError(Exception):
    """The file as a whole is rejected; `reason` is a translation key."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Trip:
    """One parsed row; coordinates are dropped later without consent."""

    start_at: int
    end_at: int
    time_flags: int
    odo_start_km: int
    odo_end_km: int
    distance_km: int
    driving_min: int
    travel_min: int
    avg_speed_kmh: int | None
    energy_kwh: float
    avg_kwh_100km: float | None
    soc_start: int | None
    soc_end: int
    public_stops: int
    public_soc_gain: int
    short_trip: int
    classification: str | None
    start: tuple[float, float] | None
    end: tuple[float, float] | None
    inconsistent: int

    def content(self, location: bool) -> dict[str, Any]:
        """Values as stored in `raw`; without coordinates unless consented."""
        values = asdict(self)
        start, end = values.pop("start"), values.pop("end")
        if location:
            values["start"] = list(start) if start else None
            values["end"] = list(end) if end else None
        return values


@dataclass(slots=True)
class ParsedFile:
    """Result of parsing; counts are safe to show and log."""

    trips: list[Trip] = field(default_factory=list)
    rejected: Counter[str] = field(default_factory=Counter)
    incomplete: int = 0
    file_hash: str = ""

    @property
    def flagged_times(self) -> int:
        return sum(1 for t in self.trips if t.time_flags)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _local(text: str, tz: ZoneInfo, ambiguous: int, nonexistent: int) -> tuple:
    try:
        naive = datetime.strptime(text.strip(), _TIME_FORMAT)
    except ValueError:
        raise ValueError("time") from None  # never the cell content (HIS-08)
    local = naive.replace(tzinfo=tz, fold=0)
    flags = 0
    if local.utcoffset() != naive.replace(tzinfo=tz, fold=1).utcoffset():
        # Either the autumn repetition or the spring gap.
        back = local.astimezone(UTC).astimezone(tz).replace(tzinfo=None)
        flags = nonexistent if back != naive else ambiguous
    return int(local.timestamp()) * 1_000_000, flags


_DIGITS: Final = 9


def _int(text: str, name: str, low: int = 0, high: int | None = None) -> int:
    text = text.strip()
    # `isdigit` alone takes other digits too, and `int` would name the text.
    if not (text.isascii() and text.isdigit() and len(text) <= _DIGITS):
        raise ValueError(name)
    value = int(text)
    if value < low or (high is not None and value > high):
        raise ValueError(name)
    return value


def _opt_int(text: str, name: str, high: int | None = None) -> int | None:
    return _int(text, name, high=high) if text.strip() else None


def _float(text: str, name: str) -> float:
    try:
        value = float(text.strip())
    except ValueError:
        raise ValueError(name) from None
    if not math.isfinite(value) or value < 0:
        raise ValueError(name)
    return value


def _opt_float(text: str, name: str) -> float | None:
    return _float(text, name) if text.strip() else None


def _point(text: str, name: str) -> tuple[float, float] | None:
    if not text.strip():
        return None
    try:
        lat, lon = (float(x) for x in text.split(","))
    except ValueError:
        raise ValueError(name) from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(name)
    return lat, lon


def _row(cells: list[str], tz: ZoneInfo, tolerance: int) -> Trip:
    start_at, start_flags = _local(cells[0], tz, START_AMBIGUOUS, START_NONEXISTENT)
    end_at, end_flags = _local(cells[1], tz, END_AMBIGUOUS, END_NONEXISTENT)
    if end_at < start_at:
        raise ValueError("end_before_start")
    short = cells[19].strip().lower()
    if short not in ("true", "false"):
        raise ValueError("short_trip")
    odo_start = _int(cells[8], "odometer")
    odo_end = _int(cells[9], "odometer")
    distance = _int(cells[7], "distance")
    return Trip(
        start_at=start_at,
        end_at=end_at,
        time_flags=start_flags | end_flags,
        odo_start_km=odo_start,
        odo_end_km=odo_end,
        distance_km=distance,
        driving_min=_int(cells[10], "minutes"),
        travel_min=_int(cells[11], "minutes"),
        avg_speed_kmh=_opt_int(cells[12], "speed"),
        energy_kwh=_float(cells[13], "energy"),
        avg_kwh_100km=_opt_float(cells[14], "energy"),
        soc_start=_opt_int(cells[15], "soc", high=100),
        soc_end=_int(cells[16], "soc", high=100),
        public_stops=_int(cells[17], "public_charging"),
        public_soc_gain=_int(cells[18], "public_charging"),
        short_trip=int(short == "true"),
        classification=cells[2].strip() or None,
        start=_point(cells[5], "coordinates"),
        end=_point(cells[6], "coordinates"),
        inconsistent=int(abs(odo_end - odo_start - distance) > tolerance),
    )


def parse(data: bytes, tz: ZoneInfo, max_bytes: int, max_rows: int, tolerance: int):
    """Parse an export; raises TripFileError for a file rejected as a whole."""
    if len(data) > max_bytes:
        raise TripFileError("file_too_large")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise TripFileError("unknown_format") from None
    try:
        rows = [r for r in csv.reader(io.StringIO(text, newline="")) if any(r)]
    except csv.Error:
        raise TripFileError("unknown_format") from None
    if not rows or tuple(c.strip() for c in rows[0]) != HEADER:
        raise TripFileError("unknown_format")
    body = rows[1:]
    if len(body) > max_rows:
        raise TripFileError("file_too_large")
    result = ParsedFile()
    normalized = []
    for cells in body:
        if len(cells) != len(HEADER):
            result.rejected["columns"] += 1
            continue
        normalized.append(
            [c.strip() for i, c in enumerate(cells) if i not in _ADDRESS | _COORDINATES]
        )
        if not cells[8].strip():
            result.incomplete += 1  # D-31: identity incomplete
            continue
        try:
            result.trips.append(_row(cells, tz, tolerance))
        except ValueError as err:
            result.rejected[str(err)] += 1
    result.file_hash = hashlib.sha256(
        _canonical(sorted(normalized)).encode()
    ).hexdigest()
    return result


# -- analysis and storage in the writer thread ------------------------------
_TRIP_COLUMNS: Final = (
    "start_at, end_at, time_flags, odo_start_km, odo_end_km, distance_km,"
    " driving_min, travel_min, avg_speed_kmh, energy_kwh, avg_kwh_100km,"
    " soc_start, soc_end, public_stops, public_soc_gain, short_trip,"
    " classification, inconsistent"
)


def _values(trip: Trip) -> tuple:
    return (
        trip.start_at,
        trip.end_at,
        trip.time_flags,
        trip.odo_start_km,
        trip.odo_end_km,
        trip.distance_km,
        trip.driving_min,
        trip.travel_min,
        trip.avg_speed_kmh,
        trip.energy_kwh,
        trip.avg_kwh_100km,
        trip.soc_start,
        trip.soc_end,
        trip.public_stops,
        trip.public_soc_gain,
        trip.short_trip,
        trip.classification,
        trip.inconsistent,
    )


def _from_values(row: tuple) -> Trip:
    names = [n.strip() for n in _TRIP_COLUMNS.split(",")]
    values = dict(zip(names, row, strict=True))
    return Trip(**values, start=None, end=None)


@dataclass(slots=True)
class Analysis:
    """Preview of an import; only counts, dates and codes (HIS-08)."""

    new: int = 0
    duplicate: int = 0
    conflict: int = 0
    plausibility: str = "unchecked"  # ok, unchecked, odometer_mismatch
    already_imported: bool = False
    first_day: str = ""
    last_day: str = ""


def _mileage(db: Database, vehicle_id: str) -> list[tuple[int, float]]:
    return sorted(
        db.conn.execute(
            "SELECT coalesce(o.ha_last_updated_at, o.captured_at), o.value_num"
            " FROM observation o JOIN binding b ON b.binding_id = o.binding_id"
            " WHERE b.vehicle_id = ? AND b.role = 'sensor.mileage'"
            " AND b.unit = 'km' AND o.value_num IS NOT NULL",
            (vehicle_id,),
        )
    )


def _overlaps(intervals: list[tuple[int, int]], starts: list[int], lo, hi) -> bool:
    """Disjoint sorted intervals: only the last one starting before hi counts."""
    i = bisect_left(starts, hi)
    return i > 0 and intervals[i - 1][1] > lo


def _plausible(
    trips: list[Trip],
    mileage: list[tuple[int, float]],
    others: list[Trip],
    tolerance: int,
) -> bool:
    """HIS-06: recorded mileage and other imported trips must fit."""
    by_end = sorted(trips, key=lambda t: t.end_at)
    end_times = [t.end_at for t in by_end]
    max_end: list[int] = []
    for t in by_end:
        max_end.append(max(t.odo_end_km, max_end[-1] if max_end else 0))
    by_start = sorted(trips, key=lambda t: t.start_at)
    start_times = [t.start_at for t in by_start]
    min_start: list[int] = [0] * len(by_start)
    low = math.inf
    for i in range(len(by_start) - 1, -1, -1):
        low = min(low, by_start[i].odo_start_km)
        min_start[i] = int(low)
    for at, value in mileage:
        i = bisect_right(end_times, at)
        if i and max_end[i - 1] > value + tolerance:
            return False
        j = bisect_left(start_times, at)
        if j < len(by_start) and min_start[j] < value - tolerance:
            return False
    known = {(o.start_at, o.odo_start_km) for o in others}
    odo = sorted((o.odo_start_km, o.odo_end_km) for o in others)
    times = sorted((o.start_at, o.end_at) for o in others)
    odo_starts, time_starts = [r[0] for r in odo], [r[0] for r in times]
    for t in trips:
        if (t.start_at, t.odo_start_km) in known:
            continue  # duplicate or conflict, not a foreign trip
        if _overlaps(odo, odo_starts, t.odo_start_km, t.odo_end_km - tolerance):
            return False
        if _overlaps(times, time_starts, t.start_at, t.end_at):
            return False
    return True


def _day(at: int, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(at / 1e6, tz).date().isoformat()


def analyse(
    db: Database, vehicle_id: str, parsed: ParsedFile, tz: ZoneInfo, tolerance: int
) -> Analysis:
    """Preview without writing (HIS-06); also used again before storing."""
    result = Analysis()
    if parsed.trips:
        result.first_day = _day(min(t.start_at for t in parsed.trips), tz)
        result.last_day = _day(max(t.end_at for t in parsed.trips), tz)
    result.already_imported = (
        db.conn.execute(
            "SELECT 1 FROM import_run WHERE kind = 'myskoda_trips' AND vehicle_id = ?"
            " AND source_hash = ? AND status = 'done'",
            (vehicle_id, parsed.file_hash),
        ).fetchone()
        is not None
    )
    existing: dict[tuple[int, int], tuple] = {
        (row[0], row[3]): tuple(row)
        for row in db.conn.execute(
            f"SELECT {_TRIP_COLUMNS} FROM imported_trip WHERE vehicle_id = ?",
            (vehicle_id,),
        )
    }
    for trip in parsed.trips:
        row = existing.get((trip.start_at, trip.odo_start_km))
        if row is None:
            result.new += 1
        elif row == _values(trip):
            result.duplicate += 1
        else:
            result.conflict += 1
    mileage = _mileage(db, vehicle_id)
    others = [_from_values(r) for r in existing.values()]
    if mileage or others:
        ok = _plausible(parsed.trips, mileage, others, tolerance)
        result.plausibility = "ok" if ok else "odometer_mismatch"
    return result


def _own_coverage(db: Database, start_at: int, end_at: int) -> int:
    row = db.conn.execute(
        "SELECT 1 FROM session WHERE activated_at IS NOT NULL"
        " AND activated_at <= ? AND coalesce(ended_at, last_commit_at, ?) >= ?"
        " LIMIT 1",
        (end_at, now_us(), start_at),
    ).fetchone()
    return int(row is not None)


def store(
    db: Database,
    session_no: int,
    vehicle_id: str,
    parsed: ParsedFile,
    tz: ZoneInfo,
    tolerance: int,
    location: bool,
) -> Analysis:
    """Write one file in the caller's transaction; nothing on a mismatch."""
    result = analyse(db, vehicle_id, parsed, tz, tolerance)
    if result.plausibility == "odometer_mismatch":
        raise TripFileError("odometer_mismatch")
    counts = {
        "new": result.new,
        "duplicate": result.duplicate,
        "conflict": result.conflict,
        "incomplete": parsed.incomplete,
        "rejected": dict(parsed.rejected),
        "flagged_times": parsed.flagged_times,
        "plausibility": result.plausibility,
    }
    run_id = db.conn.execute(
        "INSERT INTO import_run (kind, vehicle_id, session_no, started_at,"
        " finished_at, status, format, source_hash, tz, counts)"
        " VALUES ('myskoda_trips', ?, ?, ?, ?, 'done', ?, ?, ?, ?)",
        (
            vehicle_id,
            session_no,
            now_us(),
            now_us(),
            FORMAT,
            parsed.file_hash,
            str(tz),
            _canonical(counts),
        ),
    ).lastrowid
    for trip in parsed.trips:
        raw = _canonical(trip.content(location))
        found = db.conn.execute(
            f"SELECT trip_id, {_TRIP_COLUMNS} FROM imported_trip"
            " WHERE vehicle_id = ? AND start_at = ? AND odo_start_km = ?",
            (vehicle_id, trip.start_at, trip.odo_start_km),
        ).fetchone()
        if found is not None:
            if tuple(found[1:]) != _values(trip):
                db.conn.execute(
                    "INSERT INTO trip_conflict (trip_id, run_id, raw) VALUES (?,?,?)",
                    (found[0], run_id, raw),
                )
            continue
        start = trip.start if location else None
        end = trip.end if location else None
        db.conn.execute(
            f"INSERT INTO imported_trip (vehicle_id, run_id, {_TRIP_COLUMNS},"
            " energy_basis, start_lat, start_lon, end_lat, end_lon, own_coverage,"
            " raw) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
            " 'soc_derived',?,?,?,?,?,?)",
            (
                vehicle_id,
                run_id,
                *_values(trip),
                *(start or (None, None)),
                *(end or (None, None)),
                _own_coverage(db, trip.start_at, trip.end_at),
                raw,
            ),
        )
    return result
