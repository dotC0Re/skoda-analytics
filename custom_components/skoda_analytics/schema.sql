-- Schema 1 of observations.db (DBS-03). Frozen with the first installation on R.
PRAGMA application_id = 0x534B4F41;  -- 'SKOA'
PRAGMA user_version = 1;

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;

CREATE TABLE vehicle (
  vehicle_id TEXT PRIMARY KEY,
  label      TEXT NOT NULL,
  created_at INTEGER NOT NULL
) STRICT;

CREATE TABLE binding (
  binding_id    INTEGER PRIMARY KEY,
  scope         TEXT NOT NULL CHECK (scope IN ('vehicle','installation')),
  vehicle_id    TEXT REFERENCES vehicle,
  role          TEXT NOT NULL,
  roles_version INTEGER NOT NULL,
  entity_reg_id TEXT NOT NULL,
  device_id     TEXT, entry_id TEXT,
  entity_id     TEXT NOT NULL,
  unit          TEXT,
  semantics     TEXT NOT NULL,
  consent       TEXT NOT NULL CHECK (consent IN ('standard','optional','activity','location')),
  report_policy TEXT NOT NULL CHECK (report_policy IN ('all','changes_heartbeat')),
  valid_from    INTEGER NOT NULL,
  valid_to      INTEGER,
  end_reason    TEXT,
  CHECK ((scope = 'vehicle') = (vehicle_id IS NOT NULL))
) STRICT;

CREATE TABLE session (
  session_no     INTEGER PRIMARY KEY,
  session_uuid   TEXT NOT NULL UNIQUE,
  started_at     INTEGER NOT NULL, activated_at INTEGER,
  last_commit_at INTEGER, ended_at INTEGER,
  end_status     TEXT CHECK (end_status IN ('clean','unclean')),
  ha_version TEXT NOT NULL, integration_version TEXT NOT NULL,
  python_version TEXT NOT NULL, sqlite_version TEXT NOT NULL, tz TEXT NOT NULL,
  n_received INTEGER NOT NULL DEFAULT 0,
  n_stored   INTEGER NOT NULL DEFAULT 0,
  n_dropped  INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE observation (
  seq        INTEGER PRIMARY KEY AUTOINCREMENT,
  session_no INTEGER NOT NULL REFERENCES session,
  ordinal    INTEGER NOT NULL,
  binding_id INTEGER NOT NULL REFERENCES binding,
  kind       TEXT NOT NULL CHECK (kind IN
             ('changed','attributes','forced','reported','removed','snapshot','absent')),
  state      TEXT,
  value_num  REAL CHECK (value_num IS NULL OR abs(value_num) <= 1.7976931348623157e308),
  attrs      TEXT,
  flags      INTEGER NOT NULL DEFAULT 0,
  event_at INTEGER, ha_last_changed_at INTEGER,
  ha_last_updated_at INTEGER, ha_last_reported_at INTEGER,
  captured_at INTEGER NOT NULL, captured_mono INTEGER NOT NULL,
  UNIQUE (session_no, ordinal)
) STRICT;
CREATE INDEX observation_binding_seq ON observation (binding_id, seq);

CREATE TABLE gap (
  gap_id     INTEGER PRIMARY KEY,
  session_no INTEGER REFERENCES session,
  binding_id INTEGER REFERENCES binding,
  cause      TEXT NOT NULL CHECK (cause IN ('unclean_end','overflow','copy_error',
             'write_error','source_outage','backup_pause_overrun')),
  start_at INTEGER, end_at INTEGER,
  lost_count INTEGER
) STRICT;
