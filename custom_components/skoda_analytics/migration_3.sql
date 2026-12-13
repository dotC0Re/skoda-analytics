-- Migration of observations.db from schema 2 to schema 3 (TRP-06).
-- Adds the evaluation tables of trips and charging and their meta keys.
-- No table or column of schema 2 changes. The evaluation tables are
-- replaceable: a later migration may drop and rebuild them (D-34).
-- Times are microseconds UTC, a NULL bound is unknown. No semicolon in
-- comments: the script is split into statements on it.

CREATE TABLE eval_run (
  run_id        INTEGER PRIMARY KEY,
  kind          TEXT NOT NULL CHECK (kind IN ('incremental','rebuild')),
  generation    INTEGER NOT NULL,
  upper_seq     INTEGER NOT NULL,
  upper_import  INTEGER,
  config_hash   TEXT NOT NULL,
  scope_from    INTEGER,
  as_of         INTEGER NOT NULL,
  started_at    INTEGER NOT NULL,
  published_at  INTEGER NOT NULL,
  counts        TEXT NOT NULL DEFAULT '{}'
) STRICT;

CREATE TABLE segment (
  segment_id    INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  vehicle_id    TEXT NOT NULL REFERENCES vehicle,
  class         TEXT NOT NULL
                CHECK (class IN ('candidate_trip','combined_segment','unallocated')),
  state         TEXT NOT NULL
                CHECK (state IN ('open','provisional','consolidated','revised')),
  source        TEXT NOT NULL CHECK (source IN ('own','ha_history','myskoda')),
  unit          TEXT NOT NULL,
  chain         TEXT NOT NULL,
  odo_start     REAL NOT NULL,
  odo_end       REAL NOT NULL,
  start_lo      INTEGER,
  start_hi      INTEGER NOT NULL,
  start_basis   TEXT NOT NULL,
  end_lo        INTEGER,
  end_hi        INTEGER,
  end_basis     TEXT,
  soc_start     INTEGER,
  soc_end       INTEGER,
  soc_after     INTEGER,
  flags         INTEGER NOT NULL DEFAULT 0,
  evidence      TEXT NOT NULL,
  first_increase_at INTEGER NOT NULL,
  last_increase_at  INTEGER NOT NULL,
  departure_at  INTEGER,
  raw_bounds    TEXT,
  CHECK (odo_end > odo_start),
  UNIQUE (vehicle_id, unit, chain, odo_start)
) STRICT;

CREATE TABLE wallbox_session (
  session_id    INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  evidence_key  TEXT NOT NULL UNIQUE,
  state         TEXT NOT NULL
                CHECK (state IN ('open','provisional','consolidated','revised')),
  mapping_version INTEGER NOT NULL,
  connected_at  INTEGER,
  disconnected_at INTEGER,
  start_lo      INTEGER NOT NULL,
  start_hi      INTEGER NOT NULL,
  end_lo        INTEGER,
  end_hi        INTEGER,
  link          TEXT NOT NULL CHECK (link IN ('linked','ambiguous','none')),
  flags         INTEGER NOT NULL DEFAULT 0,
  evidence      TEXT NOT NULL
) STRICT;

CREATE TABLE charging_segment (
  charge_id     INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  vehicle_id    TEXT NOT NULL REFERENCES vehicle,
  evidence_key  TEXT NOT NULL,
  kind          TEXT NOT NULL CHECK (kind IN ('reported','hidden','imported_public')),
  state         TEXT NOT NULL
                CHECK (state IN ('open','provisional','consolidated','revised')),
  mapping_version INTEGER NOT NULL,
  charge_type   TEXT CHECK (charge_type IN ('ac','dc')),
  site          TEXT NOT NULL CHECK (site IN ('wallbox','elsewhere','unknown')),
  session_id    INTEGER REFERENCES wallbox_session,
  start_lo      INTEGER,
  start_hi      INTEGER,
  start_basis   TEXT NOT NULL,
  end_lo        INTEGER,
  end_hi        INTEGER,
  end_basis     TEXT,
  soc_start     INTEGER,
  soc_end       INTEGER,
  soc_gain      INTEGER,
  stop_count    INTEGER,
  peak_power_kw REAL,
  flags         INTEGER NOT NULL DEFAULT 0,
  evidence      TEXT NOT NULL,
  UNIQUE (vehicle_id, evidence_key)
) STRICT;

CREATE TABLE finding (
  finding_id    INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  vehicle_id    TEXT REFERENCES vehicle,
  kind          TEXT NOT NULL CHECK (kind IN (
                  'odometer_regression','odometer_jump','soc_spike',
                  'charging_during_movement','ambiguous_link','source_mismatch')),
  state         TEXT NOT NULL CHECK (state IN ('quarantined','resolved','conflict')),
  at_lo         INTEGER,
  at_hi         INTEGER,
  evidence      TEXT NOT NULL
) STRICT;

CREATE TABLE segment_link (
  segment_id    INTEGER NOT NULL REFERENCES segment ON DELETE CASCADE,
  trip_id       INTEGER NOT NULL REFERENCES imported_trip,
  overlap_km    REAL NOT NULL,
  PRIMARY KEY (segment_id, trip_id)
) STRICT;

-- D-35, ANA-01: the first run after the introduction is a full rebuild.
-- eval_published_run 0 means that nothing has been published yet.
INSERT INTO meta VALUES
  ('generation', '1'),
  ('eval_published_run', '0'),
  ('eval_invalid_from', 'all'),
  ('eval_invalid_count', '0');
