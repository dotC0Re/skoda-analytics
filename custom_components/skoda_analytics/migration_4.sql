-- Migration of observations.db from schema 3 to schema 4 (DBS-10).
-- Adds the permanent tables of the logbook. No older table changes.
-- They hold what a person has entered and cannot be rebuilt: no run, import
-- or algorithm version touches them (DBS-10.2). The log of the commands is
-- the only truth, the state is folded from it (D-73). Names of drivers are
-- only in the table driver (D-77). No semicolon in comments: the script is
-- split into statements on it.

CREATE TABLE correction (
  command_no INTEGER PRIMARY KEY AUTOINCREMENT,
  command_id TEXT NOT NULL UNIQUE,
  kind       TEXT NOT NULL,
  vehicle_id TEXT REFERENCES vehicle,
  driver_id  TEXT,
  concerns   INTEGER REFERENCES correction,
  user_id    TEXT NOT NULL,
  at         INTEGER NOT NULL,
  digest     TEXT NOT NULL,
  fields     TEXT NOT NULL
) STRICT;

CREATE TABLE driver (
  driver_id  TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  active     INTEGER NOT NULL CHECK (active IN (0,1)),
  change_no  INTEGER NOT NULL REFERENCES correction
) STRICT;

CREATE TABLE correction_target (
  command_no   INTEGER NOT NULL REFERENCES correction,
  item         INTEGER NOT NULL,
  role         TEXT NOT NULL CHECK (role IN ('row','charge','session')),
  unit         TEXT,
  odo_lo       REAL,
  odo_hi       REAL,
  evidence_key TEXT,
  at_lo        INTEGER,
  at_hi        INTEGER,
  PRIMARY KEY (command_no, item)
) STRICT;

-- DBS-10.3: a plain hash of a name could be guessed.
INSERT INTO meta VALUES ('digest_key', lower(hex(randomblob(32))));
