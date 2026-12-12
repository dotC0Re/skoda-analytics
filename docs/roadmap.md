# Roadmap

`docs/specification.md` (version 3.3) is authoritative. This file only tracks
where the project stands and what comes next; it repeats no requirements.

## Phases

| Phase | Scope | Status |
|---|---|---|
| 0 Repository setup | Repository, licence, tooling, CI, integration skeleton with a hub config flow that creates no database, private-data check (SEC-06, T-SEC-04) | Done |
| Technical prototype | Chapter 12, procedure: in place P events, binding by role key, SQLite, writer and backup hooks with synthetic data; on R read-only through the API the role inventory (T-SRC-03), report intervals and peak rates, behaviour during charging, SoC lag after parking, Easee cadence and counter behaviour | Done |
| Recorder 0.1 | Vertical slice config flow → capture → writer → database → status → backup hooks; all 0.1 tests of place P (chapter 20) | Done |
| First installation on R | Only after all 0.1 tests of place P and T-SRC-03, with the owner's approval (F-12, F-13, QAS-06); T-BAK-01 and the R parts of the 0.1 tests | Done on 2026-12-12 except T-BAK-01 |
| Own operation | At least `pilot_observation` (PAR-22); T-QAS-02 | Running since 2026-12-12 |
| General release of 0.1 | Only if needed (QAS-05) | Optional |
| 0.1.x | History import (chapter 13) | 0.1.2 released (0.1.1 plus a privacy fix); update on R **next** |
| 0.2 | Trips and charging (chapter 15) | Draft implementation specification [`spec-0.2.md`](spec-0.2.md); waiting for the owner decisions F-19 to F-25 |
| 0.3 | Energy and SoC (chapter 16); decide R-09 first | Later |
| 0.4 | Logbook and corrections (chapter 17) | Later |
| 0.5 | Statistics (chapter 18) | Later |
| 1.0 | Business criteria, unattended own operation (T-GRD-01) | Later |

## Next step: history import 0.1.x

Pulled forward by the owner on 2026-12-12; own operation continues in
parallel (see deviations). Part B requires an implementation specification
refined on real data before any code (chapter 0), so the order is:

1. Done: real data, read-only and aggregated: the Home Assistant history of the
   bound roles on R (coverage, rates per window, attributes, truncation
   risk), and the format of a MyŠkoda trip export provided by the owner.
   Raw data and the export stay outside the repository.
2. Implementation specification [`spec-0.1.x.md`](spec-0.1.x.md), draft of
   2026-12-12 with the owner decisions F-15 to F-18: schema 2 and its
   migration (DBS-06), storage of imported history and trips, upload of the
   MyŠkoda export, windows and limits (HIS-02), tests T-HIS-01..06.
   Approved by the owner on 2026-12-12.
3. Done: implementation in small steps; all T-HIS tests of place P pass,
   including the migration of a schema-1 data set written by the 0.1.0 code
   path (T-HIS-04). Release 0.1.1.
4. Next: update on R with the owner's approval (QAS-06), after a current
   backup, outside the nightly backup window and charging sessions; then
   read-only on R: status `recording`, `user_version` 2, no new repair
   issues. Then the owner imports the MyŠkoda export and the Home Assistant
   history through the UI.

Until then the Home Assistant retention on R (14 days, R-12) limits what can
still be imported; raising it is the owner's decision (HIS-01).

## First installation on R

Release 0.1.0 was installed on R on 2026-12-12 through the built-in
marketplace, with the owner's approval (F-12). The R parts of the 0.1 tests,
checked read-only through the API and the downloaded diagnostics:

- T-ARC-01: no blocking-call report and no log entry of the integration.
- T-ARC-02: restarts of the deployment ended every session `clean`.
- T-SRC-03: the real vehicle binds every role of the role table; no missing,
  disabled, unknown or suspended role.
- T-SRC-09: the Easee proposals were accepted unchanged; all four wallbox
  roles and the outdoor temperature are bound.
- T-DBS-01: path, file and directory permissions, PRAGMAs,
  `application_id` and `user_version` as specified.
- T-SEC-02: the diagnostics contain no VIN, registry ID, entity ID or
  coordinates; the only identifier is the config entry ID in the header that
  Home Assistant adds to every diagnostics file.

Open: T-BAK-01 with the next automatic backup; T-QAS-02 during own operation
(at least `pilot_observation`).

## Findings of the technical prototype

Done on 2026-12-12. Place P with synthetic data only; place R read-only through
the API, aggregated and anonymous (GRD-06). Raw data stays outside the
repository.

### Place P (prototype code, removed with Recorder 0.1)

- Binding by role key works on the real registries of 2026.12.2: two
  vehicles stay apart, `lock` and `parking_position` bind without a
  `translation_key`, both `air_conditioning` entities bind separately, and
  neither the VIN nor the Easee product ID appears in a binding. An
  unexpected `unique_id` form suspends only that role.
- Listeners: every kind of CAP-02 arises from the real state machine.
  `state_reported` passes the same `State` object that Home Assistant
  mutates later (`last_reported`), so the copy in the callback is required.
  A force update moves `last_changed`. Time fields match independently
  computed values.
- Copy: a non-serializable attribute value drops only that value
  (`copy_error`); oversized attributes are dropped as a whole
  (`attrs_oversize`); mutations after the callback do not reach the queue.
- SQLite: STRICT tables, CHECK, FK and UNIQUE constraints and
  `AUTOINCREMENT` behave as DBS-03/05 expect. SQLite stores NaN as NULL but
  keeps ±Inf, so schema 1 gets a CHECK for finite numbers in addition to the
  filter in the callback.
- Writer, synthetic load on a Linux file system in the container, batches of
  256 with `synchronous=EXTRA`: about 12,500 observations per second, commit
  time median 19 ms, p95 27 ms, maximum 38 ms; 121 bytes per observation
  including the index. Indicative only; the reference hardware may be slower.
- Backup hooks through the real backup manager of 2026.12.2: the pause holds
  at a transaction boundary, messages stay buffered, repeated or late
  `async_post_backup` calls are harmless, a missing one ends after
  `backup_pause_max`; a timeout or an error in the hook raises a repair issue
  and no exception; cancellation propagates.

### Place R, role inventory and recorder history

- T-SRC-03: the key set of the real vehicle matches SRC-05 exactly (plus the
  known exclusion `licence_plate`); the roles marked "not on reference
  vehicle" are absent; no key is unknown to the role table. Every Škoda and
  Easee `unique_id` has the form `<device identifier>_<key>`; all four Easee
  profile roles are present with the classes of SRC-11. Easee attributes
  contain site, circuit and network identifiers, which confirms that no
  wallbox attributes are stored.
- The registry has no state class for `battery_percentage` and
  `remaining_electric_range`; a state class can appear in the state
  attributes through a local customization. The role table fixes the
  semantics; binding checks compare device class, unit and state class with
  the registry, never with the state attributes (SRC-02).
- The Škoda integration provides no outdoor temperature and no ready-to-drive
  state; the climate attribute `current_temperature` can be null. A tracker
  excluded from the recorder has no history, so the history import (chapter
  13) cannot recover it.

### Place R, report cadence (live)

- Every Škoda entity is written on every poll, parked, driving and charging:
  interval 301 s with jitter below a second; all entities of a poll arrive
  within about 50 ms. Unchanged values arrive as `reported`; the tracker
  arrives as `forced` on every poll (force update), so its `last_changed`
  moves without a state change. This confirms SRC-12 and the volume of
  R-05: about 12 observations per hour per bound vehicle entity, most of
  them `reported` while parked.
- `state_reported` cannot be subscribed over the WebSocket API without an
  event filter, and the state API returns a stale `last_reported` for
  unchanged states. Report cadence is therefore never inferred from the
  REST or WebSocket state API; the recorder's own filtered listener (CAP-01)
  is unaffected.
- Easee idle: power, status and both energy counters are silent; only
  connectivity, cost and temperature entities report. Easee charging: power
  only on change, every 5–15 minutes; `session_energy` in steps of about
  5–6 minutes.
- Peak rates of one vehicle, the wallbox and several context sources:
  a few dozen messages per minute and a few hundred per hour; restarts write
  one message per entity within a second.
- Failed Škoda polls turn all vehicle entities `unavailable` at once; such
  episodes lasted one poll, the longest about 20 minutes. `source_grace`
  (PAR-13, 30 min) covers them. Home Assistant restarts can occur several
  times a day during reconfiguration; each gives a new session and one
  snapshot per bound entity (COV-01, CAP-04), orderly restarts create no
  gaps.

### Place R, trips and charging

- SoC after parking (ENE-22): at most trip ends the SoC changes in the same
  poll as the mileage; a later change while parked was rare and came one poll
  later. Other later changes came with the next departure. A lag of about two
  polls suffices for ENE-22 (operation parameter, Part B).
- Charging start: the wallbox reports plug-in and `charging` within a
  minute; the vehicle shows cable, charging state, charge type and charging
  power together on its next poll (latency up to one poll). Charging end:
  the vehicle follows on its next poll.
- While charging the SoC is reported on every poll and changes in whole
  percent at most once per poll.
- Vehicle `charging_power` was a few percent below the wallbox power during
  the observed AC session (one session; a range, not a calibration).
- `session_energy` resets at plug-in, before charging starts, and keeps its
  value after the end. Its last step can miss the final minutes, so it is a
  lower bound of the session energy, short by up to one step.
- `lifetime_energy` updates about hourly, independently of session start and
  end; it never decreased. It stays the sum and epoch anchor (SRC-11); its
  lag after a session end is up to about an hour.
- Raw texts: Easee `power` alternates between `0` and `0.0` (a change under
  SRC-12, since the recorder compares raw text; evaluations compare
  `value_num`); `status` reports `unknown 0` during start-up, a value outside
  the listed ones. Both are stored unchanged (D-23).
- Not observed: unplugging, a DC session, a session ending in `completed`,
  a second charging session, and the vehicle states `ready_for_charging`,
  `conserving` and `discharging`. None of them is needed for Recorder 0.1;
  Part B (0.2, 0.3) checks them in own operation before relying on them.

### Fixed for Recorder 0.1

- **Schema 1** = the draft of DBS-03 as exercised in the prototype,
  plus `CHECK (value_num IS NULL OR abs(value_num) <= 1.7976931348623157e308)`
  on `observation.value_num`. Indexes stay as in DBS-03; `session_no` as a
  compact key also suits many short sessions. `ha_last_reported_at` stays:
  `reported` is the most frequent kind.
- Silence (OPS-02) applies only to the core roles; idle wallbox roles are
  legitimately silent for days.

| Parameter | Value | Basis |
|---|---|---|
| PAR-03 `queue_max` | 10,000 items (unchanged) | Measured worst case over a 60-minute pause (`backup_pause_max`) for one vehicle, the wallbox and many context sources is below 1,000 including restart bursts; two vehicles stay well below. More than ten times reserve; `queue_bytes_max` (16 MiB) is ample |
| PAR-14 `silence_default` | 12 h (unchanged) | Fallback while regular reports are not demonstrated |
| PAR-15 `silence_regular` | 30 min (unchanged) | Regular reports demonstrated for every Škoda role on every 5-minute poll; 30 min are six missed polls, above the observed outages |
| PAR-23 `report_heartbeat` | 5 min (unchanged) | Easee profile roles hardly ever send unchanged reports; for context sources reporting every 1–15 minutes, 5 min removes most duplicates. No vehicle role needs `changes_heartbeat` |

## Deviations from the specification

| Topic | Deviation | Reason |
|---|---|---|
| Phase order | 0.1.x (history import) starts during own operation, before `pilot_observation` has passed | Owner decision of 2026-12-12: history that Home Assistant purges cannot be recovered later; own operation is not affected because recording runs independently of any import (HIS-01) |
| Evaluation scope (0.2, D-39) | Every evaluation run reads all evidence and replaces all evaluation rows; bounded incremental reads are not built | The stable segment keys (D-38) make the result equal to an incremental run. T-TRP-08 (place P, 2026-12-12): a synthetic year for two vehicles and a wallbox, about 235,000 observations, rebuilds in about 4 s with 59 read jobs of at most 5,000 rows, during a burst and a backup pause, without stall or loss |
