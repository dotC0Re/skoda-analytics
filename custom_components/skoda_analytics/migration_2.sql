-- Migration of observations.db from schema 1 to schema 2 (HIS-04).
-- Adds the tables of the history import. No table of schema 1 changes.

CREATE TABLE import_run (
  run_id      INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL CHECK (kind IN ('ha_history','myskoda_trips')),
  vehicle_id  TEXT REFERENCES vehicle,
  session_no  INTEGER NOT NULL REFERENCES session,
  started_at  INTEGER NOT NULL, finished_at INTEGER,
  status      TEXT NOT NULL CHECK (status IN ('running','done','partial','failed')),
  format      TEXT,
  source_hash TEXT,
  window_from INTEGER, window_to INTEGER,
  cursor      TEXT,
  tz          TEXT NOT NULL,
  counts      TEXT NOT NULL DEFAULT '{}',
  CHECK ((kind = 'myskoda_trips') = (vehicle_id IS NOT NULL))
) STRICT;

CREATE TABLE imported_state (
  import_id    INTEGER PRIMARY KEY,
  run_id       INTEGER NOT NULL REFERENCES import_run,
  binding_id   INTEGER NOT NULL REFERENCES binding,
  kind         TEXT NOT NULL CHECK (kind IN ('changed','boundary')),
  at           INTEGER NOT NULL,
  state        TEXT NOT NULL,
  value_num    REAL CHECK (value_num IS NULL OR abs(value_num) <= 1.7976931348623157e308),
  matches_seq  INTEGER REFERENCES observation,
  own_coverage INTEGER NOT NULL CHECK (own_coverage IN (0,1)),
  UNIQUE (binding_id, kind, at)
) STRICT;

CREATE TABLE imported_trip (
  trip_id        INTEGER PRIMARY KEY,
  vehicle_id     TEXT NOT NULL REFERENCES vehicle,
  run_id         INTEGER NOT NULL REFERENCES import_run,
  start_at       INTEGER NOT NULL, end_at INTEGER NOT NULL,
  time_flags     INTEGER NOT NULL DEFAULT 0,
  odo_start_km   INTEGER NOT NULL, odo_end_km INTEGER NOT NULL,
  distance_km    INTEGER NOT NULL,
  driving_min    INTEGER NOT NULL, travel_min INTEGER NOT NULL,
  avg_speed_kmh  INTEGER,
  energy_kwh     REAL NOT NULL,
  energy_basis   TEXT NOT NULL CHECK (energy_basis = 'soc_derived'),
  avg_kwh_100km  REAL,
  soc_start      INTEGER, soc_end INTEGER NOT NULL,
  public_stops   INTEGER NOT NULL, public_soc_gain INTEGER NOT NULL,
  short_trip     INTEGER NOT NULL CHECK (short_trip IN (0,1)),
  classification TEXT,
  start_lat REAL, start_lon REAL, end_lat REAL, end_lon REAL,
  inconsistent   INTEGER NOT NULL CHECK (inconsistent IN (0,1)),
  own_coverage   INTEGER NOT NULL CHECK (own_coverage IN (0,1)),
  raw            TEXT NOT NULL,
  UNIQUE (vehicle_id, start_at, odo_start_km)
) STRICT;

CREATE TABLE trip_conflict (
  conflict_id INTEGER PRIMARY KEY,
  trip_id     INTEGER NOT NULL REFERENCES imported_trip,
  run_id      INTEGER NOT NULL REFERENCES import_run,
  raw         TEXT NOT NULL
) STRICT;
