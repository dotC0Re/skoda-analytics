# Škoda Analytics – Implementation specification 0.1.x (history import)

| | |
|---|---|
| **Version** | 1.0 (document version); merged into `specification.md` 3.3, which is authoritative from now on |
| **Date** | 2026-12-12 |
| **Refines** | Chapter 13 (HIS-01 to HIS-03), DBS-06 and T-HIS-01 to T-HIS-03 of `specification.md` 3.2 |
| **Release** | 0.1.1: first schema change (schema 2) |
| **Status** | Binding for the 0.1.x implementation once the owner has reviewed it. Where this document and `specification.md` differ, this document wins for 0.1.x, and the difference is listed in section 10. |

The history import is optional (HIS-01). Recording runs independently of any
import and keeps running while an import runs. Nothing in this release
interprets data: trips, energy and positions are stored as evidence for later
releases (GRD-05). Requirements below continue the HIS numbering; tests
continue the T-HIS numbering.

## 1 Basis on real data

Read-only on R and on a MyŠkoda export provided by the owner (raw data stays
outside the repository, GRD-06). Only aggregated statements:

- **Home Assistant history (R):**
  - It reaches back about 14 days (R-12).
  - No bound role comes near the 1,000-states limit of `recorder.get_history` in a daily window; the busiest bound role stays about an order of magnitude below it.
  - Only state changes are kept; the five-minute repetitions (`last_reported`) are missing.
  - Part of the Škoda entities were created only a few days before the inventory; earlier history does not exist for them.
  - The tracker `device_tracker.parking_position` is excluded from the recorder on R, so it has no history at all.
- **`recorder.get_history` in Core 2026.12.2** (source review):
  - It is an admin service with a response only.
  - Per entity it returns a list of intervals `{start, end, state}`, where `start` is the `last_updated` of a state change, with microseconds.
  - Changes of attributes only are not included (`last_changed == last_updated`), and there are no attributes at all.
  - Consecutive identical states are merged (restarts).
  - The first interval of a window starts at the window start if the state was set before it (boundary).
  - More than 1,000 states of one entity in the window raise `max_records_exceeded` unless truncation is allowed; at most 100 entities per call.
- **MyŠkoda trip export:**
  - Format:
    - CSV with a header row of 20 English column names, comma-separated, double quotes, UTF-8 without BOM, CRLF.
    - Newest trip first.
    - Times as `DD.MM.YYYY hh:mm` without seconds and time zone.
    - Integer kilometres and minutes; energy with one or two decimals.
  - Consistency:
    - Every trip ends at the odometer value at which the next one starts.
    - End minus start odometer equals the distance exactly.
  - Fields that may be empty:
    - Start odometer and start SoC in single rows.
    - Average speed and average consumption.
    - The classification (otherwise `PERSONAL`).
  - Other value properties:
    - The public-charging SoC gain is a sum over the stops and can exceed 100.
    - The short-trip flag is `true`/`false`.
  - Every row contains start and end addresses and coordinates.
  - The file name contains the VIN.

## 2 Owner decisions

| ID | Question | Decision (2026-12-12) | Affects |
|---|---|---|---|
| F-15 | Phase order | 0.1.x starts during own operation, before `pilot_observation` has passed | Roadmap |
| F-16 | Historical positions from the MyŠkoda export | Start and end coordinates are kept with a consent of their own ("location including historical data"); addresses are always discarded | HIS-07 |
| F-17 | Import path for the MyŠkoda export | Upload in the UI with a preview and confirmation; no action with a file path | HIS-06 |
| F-18 | Scope and trigger of the Home Assistant history import | All bound roles within their consents; once on request in the hub options, repeatable without duplicates | HIS-05 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-28 | Home Assistant history is read only through the service `recorder.get_history`, called by the integration with `return_response` | Named in HIS-01 and documented; truncation is detected by Home Assistant itself. It is not a call to a vehicle or wallbox entity (GRD-03). The Python history functions of the recorder are not a documented interface. |
| D-29 | Imported Home Assistant states go into a table of their own (`imported_state`), not into `observation` | An observation is identified by its capture ID (session, ordinal; CAP-06), which an imported state does not have; the provenance stays visible in the table itself (HIS-02) |
| D-30 | The binding epoch of a historical state is proven by the entity registry entry of the binding: only states not older than the entry's `created_at` are imported | The recorder follows registry renames of an entity ID, but a deleted and recreated entity may leave history of another entity under the same ID (alias only with a proven epoch, HIS-02) |
| D-31 | A MyŠkoda row without a start odometer value is not imported and is counted as incomplete | The trip identity (vehicle, start time, start odometer) is not complete; deriving the value from end odometer and distance would be an interpretation |
| D-32 | Release 0.1.1, not 0.2.0 | Chapter 20 names the history import 0.1.x; the schema change is recorded by `user_version`, not by the version number |

## 4 Requirements

**HIS-04 Schema 2 and migration [DBS-06]**

- Schema 2 is schema 1 plus the tables `import_run`, `imported_state`, `imported_trip` and `trip_conflict` (section 5); no table or column of schema 1 changes.
- Release 0.1.1 accepts `user_version` 1 and 2:
  - It migrates 1 to 2 in the startup check (DBS-07) before the first write. Messages are buffered meanwhile.
  - It refuses every other version without writing (data set class, WRT-04).
  - Release 0.1.0 already refuses 2.
- The migration is one transaction (`BEGIN IMMEDIATE` … `COMMIT`) with:
  - the `CREATE TABLE` statements;
  - `PRAGMA user_version = 2`;
  - the meta key `migrated_to_2` (UTC timestamp and integration version).

  On any error it rolls back. The file is then unchanged with `user_version` 1, the error is a data set error, and the file is never re-initialized.
- After the migration `PRAGMA integrity_check` must return `ok`, and the rows of schema 1 must be unchanged; the migration test checks both.
- Before the update the owner is reminded to take a current Home Assistant backup: in the release notes and when the deployment is announced (QAS-06). A rollback to 0.1.0 needs the restore of that backup.

**HIS-05 Import of the Home Assistant history**

- **Trigger:** the hub options become a menu: "Context sources" (as before) and "Import Home Assistant history".
- **Input:** start date and end date in the Home Assistant time zone.
  - The default start is 30 days ago; Home Assistant simply returns nothing for purged days.
  - The default end is the activation of the first recording session (start of own recording).
  - The end is at most now minus `PAR-26 import_lag`.
- **Roles:** every binding active at the start of the import:
  - vehicle roles within the vehicle's current consents;
  - context roles as selected at the hub.

  For the tracker, only its state is imported, with activity consent. Coordinates are never imported from the history, and no coordinates are derived from `home`, `not_home` or a zone (HIS-01).
- **Epoch (D-30):**
  - The window per role starts no earlier than the `created_at` of the binding's registry entry.
  - A role whose registry unit differs from the binding's unit is skipped with the reason `unit_mismatch`.
- **Preview:** per role group (vehicle, context) the number of roles and of roles skipped with their reasons, then the start. No values, no entity IDs.
- **Windows:**
  - Calls per role in windows of `PAR-24 import_window`, oldest first. Each call starts 1 µs before the window, because the service treats a change exactly at its start time as the clamped start state.
  - On `max_records_exceeded` the window is halved down to `PAR-25 import_window_min`.
  - If it is still exceeded there, the window is imported with `allow_truncation` and recorded as partial coverage, with its cut-off time in the run.
- **Storage per interval:**
  - Each returned interval becomes an `imported_state` with `kind = 'changed'`, `at` = `start`.
  - The clamped first interval of the first window of a role becomes `kind = 'boundary'` (its own provenance; never a change, T-HIS-02). If the role's window starts at its registry `created_at` instead of the requested start, no boundary is stored: the state before belongs to an earlier entity (D-30).
  - Clamped first intervals of later windows repeat a known state and are dropped.
- **Cursor:** the import cursor (role, end of the last committed window) is committed with the data of the window in one transaction (HIS-02). An interrupted run continues after its cursor on the next request; it does not start again.
- **Idempotence:**
  - `UNIQUE (binding_id, kind, at)`; an identical row is skipped and counted as a duplicate.
  - The same identity with another state is not stored; it is counted as a conflict and kept in the run (first data stays).
- **Overlap with own recording:**
  - If an observation of the same binding has `ha_last_updated_at = at` and the same state, `matches_seq` points to it.
  - If `at` lies inside a recording session (`activated_at` … `ended_at` or `last_commit_at`), `own_coverage = 1`.

  Imported states never close a gap and are never counted as a second change (HIS-02, COV-03).
- **Execution:**
  - The service is called on the event loop in a background task of the hub.
  - Each window is written through the writer thread as a job of its own (ARC-04).
  - Writing waits during a confirmed backup pause (BAK-02).
  - Live recording keeps priority: a job never holds a transaction longer than one window.
- **Result:** the flow shows a progress step and ends with the counts per status (imported, duplicates, conflicts, skipped roles, partial windows). A failed run keeps its committed windows and its cursor.

**HIS-06 Import of the MyŠkoda trip export [F-17]**

- **Trigger:**
  - The vehicle's reconfiguration becomes a menu: "Label and consents" (as before) and "Import MyŠkoda trips".
  - The upload uses the file selector (`accept: .csv`) and `file_upload.process_uploaded_file` in an executor job. Home Assistant deletes the uploaded file at the end of the step.
  - The file name is never read beyond its extension, stored or logged (VIN).
- **Limits:** at most `PAR-27 csv_max_bytes` and `PAR-28 csv_max_rows`; otherwise rejected before parsing.
- **Format `myskoda-trips-en-1`:**
  - The header must equal the 20 known column names in their order, after trimming and removing a BOM.
  - Comma, double quotes, CRLF or LF; empty rows are ignored.
  - Any other header (column set, order or language) is rejected with the notice `unknown_format`, with no partial import.
  - New variants get a new format version.
- **Parsing per row:**
  - **Times:** `DD.MM.YYYY hh:mm` in the Home Assistant time zone.
    - An ambiguous time (autumn change) is read with `fold = 0` and marked `ambiguous`.
    - A non-existent time (spring change) is normalized by `zoneinfo` and marked `nonexistent`.
  - **Numbers:** decimal point. Distance, odometer and minutes are integers ≥ 0; energy is ≥ 0; SoC is 0–100; the SoC gain is ≥ 0 and is not capped at 100. Average values may be empty.
  - **Short trip:** `true`/`false`.
  - **Classification:** raw text or empty.
  - **Coordinates:** `lat,lon` within ±90/±180, used only under HIS-07.
  - **Rejected rows:** a row with an invalid value is rejected with a reason code; a row without a start odometer value is counted as `incomplete` (D-31). Neither is stored.
  - **Consistency flag:** `end odometer − start odometer ≠ distance` (more than `PAR-29 odometer_tolerance`) marks the row as `inconsistent`; it is still stored.
- **Identity:**
  - A trip is (vehicle, start time UTC, start odometer), `UNIQUE` in `imported_trip`.
  - The same identity with the same content is a duplicate and is skipped.
  - The same identity with other content is a conflict: the first data stays, and the new row goes into `trip_conflict`.
- **Plausibility against the vehicle:** the file is rejected as a whole (`odometer_mismatch`) if either check fails. Both use own `sensor.mileage` observations (numeric, km) and already imported trips of the same vehicle, with tolerance `PAR-29`.
  - Recorded mileage: any trip ending before a recorded mileage value has a higher end odometer than that value, or any trip starting after it has a lower start odometer.
  - Imported trips: odometer ranges of the new trips overlap those of other imported trips of the vehicle with a different identity.

  A file with no reference data is accepted; the preview says that no plausibility check was possible.
- **File identity:**
  - SHA-256 over the normalized rows: parsed values in a canonical order, without addresses and coordinates.
  - The hash is stored in the run.
  - The same hash again is reported in the preview as "already imported" and still imports nothing twice.
- **Preview:** before writing, the flow shows:
  - the number of trips: new, duplicate, conflict, rejected, incomplete, ambiguous;
  - the period as two dates;
  - the plausibility result;
  - whether coordinates will be kept (HIS-07).

  Writing starts only on confirmation.
- **Storage:** one transaction per file through the writer thread, with the run. Addresses are always discarded (F-16), and coordinates are discarded without HIS-07. `raw` keeps the parsed row minus all discarded fields (GRD-05).
- **Semantics:** these labels are stored as columns; their evaluation is later work (ENE, TRP).
  - The energy is stored with `energy_basis = 'soc_derived'` (never a measurement, ENE-07).
  - Start and end SoC are SoC observations of evidence class A, and the end SoC is provisional (ENE-22).
  - Public charging stops are stored as count and SoC gain without energy.
- **Overlap with own recording:** `own_coverage = 1` if the trip interval overlaps a recording session. The own recording takes precedence in every later evaluation, and no trip is counted twice (HIS-03).

**HIS-07 Consent "location including historical data" [F-16]**

- A new per-vehicle toggle in the vehicle consents. It requires the location consent: setting it without location is a form error, and revoking location revokes it too.
- It does not change any binding and causes no reload: it is stored in the subentry as `history_location: true`.
- Effect: only with it does a MyŠkoda import keep the start and end coordinates. Revoking it affects later imports; stored coordinates stay until the offline deletion (SEC-03, SEC-04).
- `docs/offline-deletion.md`:
  - The location block also clears the coordinates in `imported_trip` and the coordinate fields in `raw`.
  - The vehicle block also deletes its runs, trips and conflicts.

**HIS-08 Privacy of the import [SEC-01]**

- Logs, diagnostics, flow texts and repair issues contain only counts, status, reason codes and dates of whole days. They never contain addresses, coordinates, file names, VINs, raw rows or entity IDs.
- The uploaded file is never copied into the configuration directory.
- Diagnostics show the import runs with kind, status, format and counts.

## 5 Schema 2 (informative; HIS-04 to HIS-07 are binding)

```sql
CREATE TABLE import_run (
  run_id       INTEGER PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('ha_history','myskoda_trips')),
  vehicle_id   TEXT REFERENCES vehicle,      -- NULL for ha_history
  session_no   INTEGER NOT NULL REFERENCES session,
  started_at   INTEGER NOT NULL, finished_at INTEGER,
  status       TEXT NOT NULL CHECK (status IN ('running','done','partial','failed')),
  format       TEXT,                         -- 'myskoda-trips-en-1'
  source_hash  TEXT,                         -- normalized rows, HIS-06
  window_from  INTEGER, window_to INTEGER,
  cursor       TEXT,                         -- canonical JSON, HIS-05
  tz           TEXT NOT NULL,
  counts       TEXT NOT NULL DEFAULT '{}',   -- canonical JSON
  CHECK ((kind = 'myskoda_trips') = (vehicle_id IS NOT NULL))
) STRICT;

CREATE TABLE imported_state (
  import_id    INTEGER PRIMARY KEY,
  run_id       INTEGER NOT NULL REFERENCES import_run,
  binding_id   INTEGER NOT NULL REFERENCES binding,
  kind         TEXT NOT NULL CHECK (kind IN ('changed','boundary')),
  at           INTEGER NOT NULL,             -- µs UTC: last_updated or window start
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
  time_flags     INTEGER NOT NULL DEFAULT 0, -- start: 1 ambiguous, 2 nonexistent; end: 4, 8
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
  start_lat REAL, start_lon REAL, end_lat REAL, end_lon REAL,  -- HIS-07 only
  inconsistent   INTEGER NOT NULL CHECK (inconsistent IN (0,1)),
  own_coverage   INTEGER NOT NULL CHECK (own_coverage IN (0,1)),
  raw            TEXT NOT NULL,              -- canonical JSON minus discarded fields
  UNIQUE (vehicle_id, start_at, odo_start_km)
) STRICT;

CREATE TABLE trip_conflict (
  conflict_id INTEGER PRIMARY KEY,
  trip_id     INTEGER NOT NULL REFERENCES imported_trip,
  run_id      INTEGER NOT NULL REFERENCES import_run,
  raw         TEXT NOT NULL
) STRICT;
```

Value representation as DBS-04. `value_num` is set like in `observation`.

## 6 Parameters

These values move into chapter 11 of `specification.md` with the next document version.

| ID | Name | Initial value | Used in |
|---|---|---|---|
| PAR-24 | `import_window` | 1 day | HIS-05 |
| PAR-25 | `import_window_min` | 1 h | HIS-05 |
| PAR-26 | `import_lag` | 2 min | HIS-05 |
| PAR-27 | `csv_max_bytes` | 5 MiB | HIS-06 |
| PAR-28 | `csv_max_rows` | 20,000 | HIS-06 |
| PAR-29 | `odometer_tolerance` | 1 km | HIS-06 |

## 7 Tests (place P unless stated)

All test data is synthetic (GRD-06). The MyŠkoda fixtures are generated files in the format of section 1, with invented addresses and coordinates; the generator lives in `tests/`.

| ID | Refines | Case | Expected |
|---|---|---|---|
| T-HIS-01 | HIS-01, HIS-02, HIS-05, CAP-06 | Live, history and snapshot observation with the same value and time; repeated import of the same period; import across a period with own recording; wall clock stepped back during the import | Imported states are linked by `matches_seq` and `own_coverage`, never written to `observation`; a repeated import adds no row; identity uses Home Assistant times only |
| T-HIS-02 | HIS-01, HIS-02, HIS-05 | `recorder.get_history` with the recorder in-process: tracker with coordinates; state set before the window (boundary); more than 1,000 states in a window; purged period; entity recreated with the same ID; unit mismatch. R: read-only inventory (section 1) | No coordinates stored; one boundary per role and run, never a change; the window is halved, then partial and recorded; the old entity's history is not imported; role skipped with its reason |
| T-HIS-03 | HIS-03, HIS-06, HIS-08 | Synthetic export; the same file again; an overlapping file; a conflicting row; a file of another vehicle (mileages do not fit); unknown header; German header; ambiguous and non-existent local times; row without start odometer; oversized file | No addresses, coordinates (without HIS-07), file name or VIN stored or logged; no duplicates; conflict in `trip_conflict`; foreign and unknown files rejected as a whole; times marked; `energy_basis = 'soc_derived'` |
| T-HIS-04 | HIS-04, DBS-06 | Data set of schema 1 produced by the 0.1.0 writer path with sessions, gaps, bindings and observations; migration; fault injected inside the migration; `user_version` 3 | Schema-1 rows identical before and after; `integrity_check` ok; after a fault the file is unchanged at version 1 and a data set error is reported; version 3 refused without writing; the 0.1.0 startup check refuses version 2 |
| T-HIS-05 | HIS-07, SEC-03 | Toggle without location consent; import with and without the toggle; revocation of location | Form error; coordinates only with the toggle; revocation clears the toggle and keeps stored data |
| T-HIS-06 | HIS-05, HIS-06 | Both flows through the frontend HTTP API, including the upload and the progress step | Preview, confirmation and result as specified; no service call other than `recorder.get_history` (T-SRC-06 spy) |

## 8 Implementation steps

Each step ends with `scripts/check.ps1`, a commit and a push.

1. Schema 2 and the migration with T-HIS-04.
2. MyŠkoda parser and import (module `trips.py`) with T-HIS-03 and the consent with T-HIS-05.
3. Vehicle menu, upload and preview.
4. Home Assistant history import (module `history.py`) with T-HIS-01 and T-HIS-02.
5. Hub menu, progress and result; T-HIS-06.
6. Offline deletion, diagnostics, translations.
7. Release 0.1.1 and the support matrix.
8. Update on R with the owner's approval after a current backup, outside the nightly backup window and charging sessions (QAS-06).
9. On R, read-only: status `recording`, no new repair issues, diagnostics of the runs.

## 9 Out of scope for 0.1.x

- Trip detection, linking imported trips to own observations beyond the `own_coverage` flag, and charging segments: TRP, release 0.3.
- Energy evaluation: ENE.
- Statistics and every display of imported data.
- Raising or changing the Home Assistant retention or recorder excludes (HIS-02).
- Other export formats or languages, which get a new format version when a real file exists.

## 10 Differences from `specification.md` 3.2

| Topic | Specification 3.2 | This document | Reason |
|---|---|---|---|
| Import path HIS-03 | Upload step or action; "confirmed in the prototype of this release" | Upload step only | F-17 |
| Addresses HIS-03 | Kept with a historical location consent | Always discarded | F-16 |
| Storage of imported Home Assistant history | Not stated | Table `imported_state` | D-29 |
| Rows without start odometer | Not stated | Not imported, counted | D-31 |
