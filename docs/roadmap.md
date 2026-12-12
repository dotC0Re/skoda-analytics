# Roadmap

`docs/specification.md` (version 3.1) is authoritative. This file only tracks
where the project stands and what comes next; it repeats no requirements.

## Phases

| Phase | Scope | Status |
|---|---|---|
| 0 Repository setup | Repository, licence, tooling, CI, integration skeleton with a hub config flow that creates no database, private-data check (SEC-06, T-SEC-04) | Done |
| Technical prototype | Chapter 12, procedure: in place P events, binding by role key, SQLite, writer and backup hooks with synthetic data; on R read-only through the API the role inventory (T-SRC-03), report intervals and peak rates, behaviour during charging, SoC lag after parking, Easee cadence and counter behaviour | **In progress:** P done; R history done, live part running |
| Recorder 0.1 | Vertical slice config flow → capture → writer → database → status → backup hooks; all 0.1 tests of place P (chapter 20) | Planned |
| First installation on R | Only after all 0.1 tests of place P and T-SRC-03, with the owner's approval (F-12, F-13, QAS-06); T-BAK-01 and the R parts of the 0.1 tests | Planned |
| Own operation | At least `pilot_observation` (PAR-22); T-QAS-02 | Planned |
| General release of 0.1 | Only if needed (QAS-05) | Optional |
| 0.1.x | History import (chapter 13) | Optional |
| 0.2 | Trips and charging (chapter 15) | Later |
| 0.3 | Energy and SoC (chapter 16); decide R-09 first | Later |
| 0.4 | Logbook and corrections (chapter 17) | Later |
| 0.5 | Statistics (chapter 18) | Later |
| 1.0 | Business criteria, unattended own operation (T-GRD-01) | Later |

## Next step: technical prototype

1. In place P: synthetic Škoda and Easee registry fixtures with the verified
   role keys (SRC-05, SRC-11), listeners (CAP-01), a throwaway writer and the
   schema draft (DBS-03), backup hooks (BAK-02 to BAK-04).
2. On R, read-only through the API: role inventory of the real vehicle
   (T-SRC-03), report intervals and peak rates from the recorder history (in
   daily blocks) and a live subscription, charging behaviour, Easee behaviour.
   Raw measurements stay outside the repository (GRD-06); only aggregated,
   anonymous findings enter it.
3. Fix PAR-03, PAR-14/15 and the schema of Recorder 0.1 from the findings.

## Findings of the technical prototype

Status 2026-12-12. Place P with synthetic data only; place R read-only through
the API, aggregated and anonymous (GRD-06). Raw data stays outside the
repository.

### Place P (`prototype/`, `tests/prototype/`)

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
  vehicle" are absent. Every Škoda and Easee `unique_id` has the form
  `<device identifier>_<key>`.
- The registry has no state class for `battery_percentage` and
  `remaining_electric_range`; a state class can appear in the state
  attributes through a local customization. Recorder 0.1 takes device class,
  unit and state class for binding checks from the registry and records the
  values seen in the state attributes only as information in the binding
  semantics.
- The Škoda integration provides no outdoor temperature and no ready-to-drive
  state; the climate attribute `current_temperature` can be null.
- A failed Škoda poll turns all vehicle entities `unavailable` at once; such
  episodes lasted one poll, the longest about 20 minutes. `source_grace`
  (PAR-13, 30 min) covers them.
- Home Assistant restarts can occur several times a day during
  reconfiguration. Each restart gives a new session and one snapshot per
  bound entity (COV-01, CAP-04); the volume is negligible, orderly restarts
  create no gaps.
- SoC after parking (ENE-22): at most trip ends the SoC changes in the same
  poll as the mileage; a later change while parked was rare and came one poll
  later. Other later changes coincided with the next departure.
- Easee: the raw text of `power` alternates between `0` and `0.0`, which
  counts as a change under SRC-12 (raw text; no numeric comparison in the
  recorder); `status` reports the raw text `unknown 0` during start-up. Both
  are stored unchanged (D-23).
- The recorder history contains no unchanged repetitions (`state_reported`)
  and no charging session in the observed window; both come from the live
  part.

### Fixed for Recorder 0.1

- **Schema 1** = the draft of DBS-03 as exercised in `prototype/schema.sql`,
  plus `CHECK (value_num IS NULL OR abs(value_num) <= 1.7976931348623157e308)`
  on `observation.value_num`. Indexes stay as in DBS-03; `session_no` as a
  compact key also suits many short sessions.
- **PAR-14 `silence_default`: 12 h** (unchanged). Real value changes of the
  core roles occur only around trips and charging; outages lasted minutes.

| Parameter | Value | Status |
|---|---|---|
| PAR-03 `queue_max` | 10,000 items (unchanged) | Provisional. Estimate: one vehicle reports about 22 entities × 12 polls per hour; the wallbox is throttled to changes plus a heartbeat. 10,000 items cover a 60-minute pause unless the wallbox pushes changes faster than about two per second while charging. To be confirmed with the live peak rates |
| PAR-14 `silence_default` | 12 h (unchanged) | Fixed |
| PAR-15 `silence_regular` | 30 min (unchanged) | Provisional. Applies only if the live part shows an unchanged report (`state_reported`) per Škoda entity on every 5-minute poll |
| PAR-23 `report_heartbeat` | 5 min (unchanged) | Provisional, together with the Easee cadence |

### Open until the final report of the live part

Report cadence of unchanged Škoda messages, peak rates per minute, 5 minutes
and hour, Easee cadence idle and while charging, latency between wallbox and
vehicle at charging start and end, SoC cadence while charging, ratio of
`charging_power` to wallbox power, reset point of `session_energy` and lag of
`lifetime_energy`.

## Deviations from the specification

| Topic | Deviation | Reason |
|---|---|---|
| – | None at present. The use of `pytest-homeassistant` instead of a generator script, recorded here during phase 0, is covered by D-21 since specification 3.1. | – |
