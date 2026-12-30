# Škoda Analytics – Implementation specification 0.2 (trips and charging)

| | |
|---|---|
| **Version** | 1.0 (document version); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-12 |
| **Refines** | Chapter 15 (TRP-01 to TRP-05), ANA-01 to ANA-04 of chapter 14, STA-01 as far as the period sensors need it, and T-TRP-01 to T-TRP-04 and T-ANA-01 to T-ANA-03 of `specification.md` 3.3 |
| **Release** | 0.2.0: first evaluation; second schema change (schema 3) |
| **Status** | Approved by the owner on 2026-12-12 with the owner decisions F-19 to F-25, extended on 2026-12-13 by F-26 to F-30, on 2026-12-19 by F-31 and on 2026-12-26 by F-32 (section 2). Binding for the 0.2 implementation. Where this document and `specification.md` differ, this document wins for 0.2, and the difference is listed in section 10. |

Release 0.2 builds the first replaceable evaluation (ANA-01) on top of the
recorded observations and the imported evidence of 0.1.x: odometer segments,
movement sections, charging segments, wallbox sessions and the first domain
sensors. It computes no energy: every energy value, charging energy `L_k`,
wallbox energy `W` and its assignment, and every anchor band belongs to 0.3
(chapter 16). Requirements below continue the TRP and ANA numbering; tests
continue the T-TRP numbering.

## 1 Basis on real data

Read-only on R through the REST API (14 days of recorder history in daily
blocks, no attributes) and on a MyŠkoda trip export provided by the owner,
which overlaps the last part of that history. Raw data stayed outside the
repository (GRD-06); only aggregated statements follow. The findings of the
technical prototype (`roadmap.md`, 23.1) still hold and are not repeated.

- **Mileage during and after a trip:**
  - Over every app trip that overlaps the history, the sum of the mileage changes equalled the app's distance exactly. The mileage never decreased.
  - The mileage also changes while driving: the first change came about 10–15 minutes after the app's start time, later ones one or two polls apart (5–11 minutes). A trip with only a few minutes of driving showed its single change after its end.
  - The last change came 2–6 minutes after the app's end time, on the first poll after parking (the app truncates its times to the minute).
  - Within a movement, consecutive mileage changes were at most about 20 minutes apart; between movements the mileage stood still for at least about half an hour. Shorter stops, if any, cannot be told apart from driving.
- **Departure evidence:**
  - In nearly all movements the electric range, often together with the SoC, changed one to three polls before the first mileage change; against the app this was 2–6 minutes after its start time. This is the report the vehicle sends at departure (ENE-22: "SoC at the next departure").
  - The range also changes while parked without any movement (about a quarter of all range changes, charging included). A range or SoC change alone is therefore no evidence of movement.
- **Activity roles:**
  - Lock, doors, windows, trunk and bonnet kept their parked state on every poll around the trips and changed almost only with Home Assistant restarts. They give no departure or parking evidence.
  - The tracker has no recorder history on R (excluded); its state was not examined.
- **MyŠkoda trips are journeys:**
  - The travel time always equals end minus start; in a substantial share of the trips the driving time is shorter (stops inside the trip).
  - No parking time between consecutive app trips was shorter than about two hours, while app trips contain stops of up to about that length. The app merges legs separated by shorter stops into one trip. Own recording sees the legs.
  - A few percent of the app trips have a distance of 0 km; they cannot appear in the odometer.
- **SoC:**
  - Whole percent. In the 14 days no SoC rise occurred outside the one charging session, and no spike; each drop was 1–3 points.
  - In the export the SoC between consecutive trips was unchanged in most cases, fell by 1–3 points in about a quarter, and rose by at least 5 points in about one in eight (charging). A rise of 1 or 2 points between trips never occurred. A rise within a trip was rare and came mostly with public charging stops.
- **Charging:**
  - Only the AC session of the prototype lies in the window. The wallbox status went `disconnected` → `awaiting_authorization` → `awaiting_start` → `ready_to_charge` → `charging` within a minute and back to `awaiting_start` at the end; the change to `disconnected` (unplugging) fell into a restart and was not observed.
  - Every Home Assistant restart produced `unknown` and then `unknown 0` for milliseconds before the real wallbox status returned; `unknown 0` occurred nowhere else.
  - The vehicle reported `charging_state` `connect_cable` without a cable, `charging` while charging and `charging_interrupted` after the wallbox stopped; `charge_type` was `ac` or `not_charging`.
  - Still not observed: unplugging, a DC session, a session ending in `completed`, a second session, and the vehicle states `ready_for_charging`, `conserving` and `discharging`.
- **Sources:** Home Assistant restarted several times a day; each restart gives every bound entity an `unavailable`/`unknown` row and a snapshot. Failed polls turned all vehicle entities `unavailable` for one poll, at most about 20 minutes.

## 2 Owner decisions

| ID | Question | Decision (2026-12-12) | Affects |
|---|---|---|---|
| F-19 | Phase order: implement 0.2 before `pilot_observation` (PAR-22) has passed? | Implement in P now; re-check the parameters on R after `pilot_observation` and before the release (T-TRP-09); install only then | Roadmap, T-TRP-09 |
| F-20 | Unit of a detected trip | Leg: a movement section between two parkings of at least `park_min`. Journeys as in the app are a view for the logbook (0.4); the comparison with the app is done at journey level | TRP-09, TRP-14, ANA-06 |
| F-21 | May the times of a linked MyŠkoda trip narrow the boundaries of own movement sections? | Yes, only for an unambiguous link, marked with the basis `myskoda`; distances always from own odometer values | TRP-09, TRP-13 |
| F-22 | Do imported trips and imported history count in the known distance and the sensors? | Yes, with the source on every segment: the known distance starts at the oldest evidence of the vehicle, own or imported; gaps between the sources appear as unexplained distance | TRP-13, ANA-06, ANA-07 |
| F-23 | Which domain sensors in 0.2 (ANA-04: "per day/week/month/year/total where suitable") | Totals and the last trip, and in addition per day, week, month and year (against the recommendation to leave periods to 0.5) | ANA-06, ANA-07 |
| F-24 | Release charging segments in 0.2 although only one session has been observed? | Yes, with the unobserved values marked "unverified" in the mappings, after a read-only check on R of the home sessions recorded until then (at least three, at least one with unplugging) | TRP-11, TRP-12, T-TRP-09 |
| F-25 | Pilot reference for the validation (TRP-03) | The MyŠkoda export: the integration computes the comparison on R and shows rates in the diagnostics; the owner imports a fresh export after `pilot_observation` | TRP-14 |

Decided on 2026-12-13 after an independent review of the specification and the architecture:

| ID | Question | Decision (2026-12-13) | Affects |
|---|---|---|---|
| F-26 | Release 0.2.0 with runs that read the whole history? | No: only once a run reads a bounded range (D-39, ANA-05 scope); measured with the real reporting policy `all` (T-TRP-08) | ANA-05, T-TRP-08 |
| F-27 | Fewer than three home sessions with an unplugging by `pilot_observation`? | The check T-TRP-09 and the release wait until they are observed; charging is not released unchecked | F-24, T-TRP-09 |
| F-28 | A section whose start interval crosses a period boundary | It counts in the period of its upper start bound and is marked: its distance also appears in `uncertain_distance` and `uncertain_sections` of that period | ANA-07 |
| F-29 | A persistent odometer regression (instrument cluster replaced, another vehicle on the same entry) | A new chain of the same vehicle: the segment key contains the chain (D-38) | TRP-08, D-38 |
| F-30 | A persistently failing evaluation | A repair issue `evaluation_failed` with the reason code, removed by the next published run | ANA-05 |
| F-31 (2026-12-19) | An app time just outside the own boundary interval (pre-check of T-TRP-09: a start less than a minute after the departure report) | Allowed as a clock offset of up to `PAR-48 clock_offset`: narrowing and the boundary deviation of TRP-14 tolerate it; only beyond it a finding | TRP-13, TRP-14 |
| F-32 (2026-12-26) | The Easee wallbox never reports `unavailable`; an outage looks like an unchanged state and a home charge could get `site = elsewhere` | Solved before the release of 0.2.0: an optional role `wallbox_online`; `elsewhere` needs a provably observed wallbox, otherwise `unknown`; an outage raises the wallbox repair issue | SRC-11, OPS-02, TRP-07, TRP-11, TRP-12 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-33 | The evaluation reads only through the writer: read jobs of at most `PAR-45 eval_page_rows` rows each (`Writer.query`). It computes in an executor job and publishes through one writer transaction. No second connection | D-25 and DBS-09 allow nothing but the writer to open the file; a reader in `journal_mode=DELETE` would block commits (ARC-01: short paginated reads) |
| D-34 | Evaluation tables live in `observations.db` (schema 3); they are replaceable and may be dropped and rebuilt by a later migration | ARC-01: one primary database; no measured need for a second one (T-ARC-03 not needed) |
| D-35 | The restore generation is a counter in `meta` (`generation`), raised by the migration to schema 3, by the documented offline deletion and by a rebuild request. A restore needs no detection | The evaluation tables are restored together with their inputs, so a restored file is consistent; sensors are always derived from the published tables at start |
| D-36 | One run evaluates all vehicles and the wallbox together | Linking a wallbox session needs the charging segments of all vehicles (ENE-11) |
| D-37 | Movement evidence is the mileage alone; departure evidence is a change of range or SoC before the first mileage change; charging and a connected cable are parking evidence. Lock, doors, windows, trunk, bonnet, lights, climate and tracker are not used in 0.2 | Section 1: the activity roles showed no signal around trips; the tracker has no real data yet; zone names are sensitive |
| D-38 | A movement or unallocated segment is identified by (vehicle, unit, chain, odometer start value); a charging segment or wallbox session by its first evidence (sequence or import ID) | Odometer ranges of one chain are disjoint, so the key is stable across recalculations with unchanged evidence (T-ANA-03, later LOG-03); a persistent regression starts a new chain (F-29), imported MyŠkoda segments form the chain `myskoda` |
| D-39 | Incremental runs recompute only the tail after the consolidation point; late inputs mark a range invalid, which a rebuild recomputes in bounded read jobs. Runs pause while an import runs | TRP-03: bounded recalculation windows; an import commits window by window and would otherwise discard every run |
| D-40 | The vehicle charging state is interpreted by a versioned mapping like the wallbox status (D-23) | The enum may gain values with the Škoda integration (R-02); raw values stay unchanged |
| D-41 | 0.2 links wallbox sessions to vehicle charging segments and uses the link for boundaries only; `W` and its assignment are 0.3 | TRP-04 needs the refinement now; ENE-11 is part of the energy release |
| D-42 | The public charging stops of a MyŠkoda trip become one imported charging segment per trip, with stop count and SoC gain and the trip interval as open boundaries | The export carries only the count and the summed gain; single stops are unknown (HIS-03) |
| D-43 | Logs, diagnostics and repair issues of the evaluation contain only counts, rates, states and reason codes; no times, distances, odometer or SoC values | SEC-01; diagnostics are attached to public issues (GRD-06) |

## 4 Requirements

**TRP-06 Schema 3 and migration [DBS-06]**

- Schema 3 is schema 2 plus the tables `eval_run`, `segment`, `charging_segment`, `wallbox_session`, `finding` and `segment_link` (section 5) and the meta keys `generation`, `eval_published_run`, `eval_invalid_from` and `eval_invalid_count`; no table or column of schema 2 changes.
- Release 0.2.0 accepts `user_version` 1, 2 and 3 and migrates step by step to 3 in the startup check, in one transaction, exactly as HIS-04 (rollback on error, `integrity_check`, unchanged older rows, meta key `migrated_to_3`). It refuses every other version without writing. Releases 0.1.1 and 0.1.2 already refuse 3.
- After the migration `generation` is 1 and `eval_invalid_from` is `all`: the first run is a full rebuild (ANA-01: "on introduction, recalculate completely").
- The backup reminder of HIS-04 applies (QAS-06).

**TRP-07 Evidence and coverage**

- **Roles read** per vehicle: `sensor.mileage`, `sensor.battery_percentage`, `sensor.remaining_electric_range`, `sensor.charging_state`, `binary_sensor.charging_cable`, `sensor.charging_power`, `sensor.charge_type`; at the hub: `wallbox_power`, `wallbox_status`, `wallbox_session_energy`, `wallbox_online`. All bindings of a role are read in order of `valid_from`; a role without a binding is simply missing.
- **Evidence time** of an own observation: `ha_last_reported_at` for `reported`, otherwise `ha_last_updated_at`; `captured_at` only if both are missing. Values come from `value_num`, never from raw text (Easee `0`/`0.0`). `unavailable`, `unknown` and non-numeric states are no values.
- **Continuous observation** of a role: consecutive observations with a value, within one recording session and at most `PAR-30 obs_max_interval` apart. Roles reported on change only (`changes_heartbeat`, the wallbox) are silent while nothing changes, so for them silence within one recording session is an unchanged state, without an upper limit (a long silence raises the `silence` issue). Everything else is a coverage gap of that role, including session gaps (COV-02) and `unavailable` periods. Imported history has no continuous observation.
- **Observed wallbox (F-32):** a source may keep its last values during an outage. The wallbox counts as observed only while its values are known and `wallbox_online` is `on`, within one recording session and up to the session's last evidence. An outage shows late, so the last `PAR-49 outage_lag` before `wallbox_online` leaves `on`, or before the end of the session, is not observed. Without this role the wallbox is never proven to be observed. A wallbox report during an outage, or up to `outage_lag` after its end, does not continue the observation before the outage (plug-in and unplugging times stay unknown).
- **Precedence** for the same odometer range or time: own recording, then imported Home Assistant history (`imported_state` with `own_coverage = 0`), then imported MyŠkoda trips (HIS-03). Lower-ranked evidence never adds distance where higher-ranked evidence exists; it is linked or used under F-21.
- **Quantization:** odometer values are integers in the binding unit; a single segment's distance is uncertain by ±1 unit, sums of adjacent segments telescope exactly.
- A unit change of the mileage binding starts a new odometer epoch. Continuity across it only with a converted value within 1 unit of the last value; otherwise the epochs stay apart and no distance spans them.

**TRP-08 Odometer chain and quarantine [TRP-01]**

- Per vehicle and epoch the accepted values form a non-decreasing chain. Every increase between consecutive accepted values belongs to exactly one segment (TRP-09); segments are disjoint and cover the chain from its first to its last value without a hole.
- **Regression:** a value below the last accepted one goes into quarantine (finding `odometer_regression`, state `quarantined`). If a later value returns to at least the accepted level, the lower values are outliers (state `resolved`). If the lower level persists for `PAR-31 quarantine_confirm`, the finding becomes a `conflict`, and a new chain of the same vehicle starts at the new level without negative distance (F-29). A chain is named by the evidence key of its first value (`chain`).
- **Implausible jump:** an increase greater than `PAR-32 max_speed` times the time since the previous value was first observed plus `PAR-36 boundary_lag` (the vehicle reports with a lag, so one poll may carry the distance of a longer time), plus one unit, goes into quarantine (`odometer_jump`). If later values continue from the higher level, the increase is accepted as an `unallocated` segment (distance known, time not placeable). If they return to the old level, it is an outlier.
- Quarantined values are re-evaluated on every run; they are never deleted and never produce a trip.
- **Known distance** = last minus first accepted value, summed over epochs = assigned distance (`candidate_trip` and `combined_segment`) + unexplained distance (`unallocated`). Manual corrections do not exist before 0.4.

**TRP-09 Movement sections and their boundaries [TRP-01, TRP-02, TRP-03; F-20]**

- **Parking proof:** an interval of at least `PAR-33 park_min` in which the mileage is continuously observed and does not increase, or in which the vehicle reports charging or a connected cable.
- **Section:** consecutive increases not separated by a parking proof form one movement section. No artificial splitting: stops shorter than `park_min` stay inside the section.
- **Classification:**
  - `candidate_trip`: the section contains no coverage gap of the mileage of at least `park_min`.
  - `combined_segment`: it contains such a gap (a parking could hide in it); the number of trips is unknown.
  - `unallocated`: the gap is at least `PAR-34 unallocated_after`, or the increase lies between two sources without time evidence (for example between the last imported value and the first own value), or TRP-08 accepted a jump.
  - `confirmed_manual` arrives with the corrections of 0.4.
- **Departure evidence:** a change of range or SoC while the mileage stands still, within `PAR-35 departure_window` before the first increase of a section and after the previous parking proof. Without a following increase it is nothing (no artificial trip).
- **Boundaries** are intervals with a basis:

  | Boundary | Interval | Basis |
  |---|---|---|
  | Start with departure evidence | [departure report − `PAR-36 boundary_lag`, departure report] | `departure_report` (assumption, validated by TRP-14) |
  | Start without departure evidence | [end of the previous section (upper bound), first increase] | `open` |
  | End | [last increase − `boundary_lag`, last increase] | `first_poll` (assumption, validated by TRP-14) |
  | End after a coverage gap | [start of the gap, last increase] | `open` |
  | Linked MyŠkoda trip (F-21) | [app time, app time + 1 min) for the first leg's start and the last leg's end of the app trip | `myskoda` |

  The evidence time itself is never claimed as the trip time (TRP-03); a timer only triggers processing.
- **State:** `open` while the last increase is younger than `park_min` and no parking proof exists, or while the end lies in an ongoing coverage gap; `provisional` from the parking proof until `PAR-37 consolidate_after` after the end; `consolidated` after it; `revised` when a run replaces a consolidated segment by one that differs in class, boundaries, odometer values or flags.
- **Flags:** `coverage_gap`, `reconstructed` (from imported history, TRP-13), `contains_stops` (app journey with travel time above driving time), `myskoda_bounds`, `charging_conflict`.

**TRP-10 SoC preparation [TRP-05, ENE-22]**

- **Spike:** a SoC value that differs from both neighbouring values by at least `PAR-38 soc_spike_jump` in opposite directions, within `PAR-39 soc_spike_max`, without a charging segment in between, is quarantined (`soc_spike`); the raw value stays (GRD-05) and the value is used nowhere.
- **Per movement section:** `soc_start` is the SoC valid at the departure report, or before the first increase without one; `soc_end` the SoC reported with the last increase; `soc_after` the end anchor of ENE-22: the first SoC at least `PAR-40 soc_lag` after the end, or the SoC at the next departure report or charging start if that comes earlier. Until then the flag `soc_provisional` is set.
- **Rises:** a rise below `PAR-41 hidden_charge_min_rise` without a charging segment is ignored: neither recuperation nor charging. A larger rise between two consecutive valid SoC values without any charging evidence between them (no vehicle charging, no linked wallbox session, no imported public stop) becomes a charging segment of kind `hidden` (ENE-08) with both boundaries open between the two SoC observations and `soc_gain` as the difference.

**TRP-11 Vehicle charging segments [TRP-04; F-24]**

- **Mapping version 1** of `charging_state` (D-40): `charging` → charging; `charging_interrupted`, `ready_for_charging`, `conserving` → connected; `connect_cable` → disconnected; `discharging` and every other value → unknown. `ready_for_charging` and `conserving` were observed with the cable connected and no charging power (T-TRP-09, 2026-12-26); `discharging` stays marked unverified until observed. A `charging_power` above 0 also counts as charging; `charging_cable` on counts as at least connected.
- **Segment:** a maximal run of observations mapped to charging. Two runs separated only by connected observations, shorter than `PAR-42 charge_merge_gap` and without disconnected in between, are merged with the flag `interrupted`; otherwise they stay apart (documented rule of TRP-04). `coverage_gap` is set only if nothing was observed between them for longer than `PAR-30 obs_max_interval`; a failed poll or a restart in less than that hides nothing.
- **Boundaries:** start in [last observation not charging, first observation charging], end in [last observation charging, first observation not charging], basis `poll`; across a coverage gap the bound is `open`. A wallbox link (TRP-12) narrows them.
- **Content:** `charge_type` `ac` or `dc` only as reported (both reported: flag `mixed_type`); peak `charging_power` as reported; SoC valid at the start; at the end the highest SoC valid at the last charging observation or reported up to and including the first observation not charging (no anchors; ENE-08 is 0.3); `site` `wallbox` if linked, `elsewhere` if a wallbox is bound and was observed over the whole segment (TRP-07, F-32) but no session overlaps, otherwise `unknown`.
- **Conflict:** an odometer increase observed strictly inside the segment (after its start interval and before its end interval) is a finding `charging_during_movement`; both segments get the flag `charging_conflict`. An increase reported at most `PAR-36 boundary_lag` after the start interval is the late report of the first poll after parking (TRP-09 `first_poll`) and no conflict. Refined on 2026-12-12 after a read-only dry run on R: the only observed home session started right after parking, and the final increase was reported about a minute after the charging start.
- **End SoC:** the vehicle reports the final SoC with the poll after the charge, not with the last charging observation; a drive in between could only lower it. Refined on 2026-12-13 after a read-only check on R: in imported history, which keeps only changes, the last charging observation lay about 20 minutes before the end, and the final value came with the next poll.
- Imported public stops (D-42) become charging segments of kind `imported_public`, site `elsewhere`, inside their app trip; this overlap is no conflict.

**TRP-12 Wallbox sessions and link [TRP-04, D-23, D-41]**

- **Status mapping version 1** (values of the Easee integration 2026.11.0): `disconnected` → disconnected; `charging` → charging; `awaiting_*`, `ready_to_charge`, `completed` → connected; `offline`, `error*` → unknown; `unknown`, `unknown 0`, `unavailable` and every unlisted value → unknown. An unknown value never starts or ends a session (restart artefact, section 1). Within one poll the last known value of a role counts: at the end of a charge the wallbox can repeat `charging` a few milliseconds before `completed` (seen on R, 2026-12-30). `completed` was observed after the end of a charge with the cable still connected (T-TRP-09, 2026-12-26).
- **Session:** a maximal interval with `wallbox_power` above 0 or the status mapped to charging. Its boundaries are [previous wallbox observation, first charging evidence] and [last charging evidence, first evidence of no charging]. Plug-in (`connected_at`: the status leaves disconnected, or the session energy resets) and unplugging (`disconnected_at`) are kept when observed, otherwise unknown. While the cable stays connected, a report of charging whose power stays below `PAR-114 idle_power_max`, without a vehicle that reports charging, counts as connected: it is no session, and its energy belongs to the charge before.
- **After a charge** (0.5.8): a session with the link `none` belongs to the parked vehicle of the linked session before it, for example its heating before a departure, if the cable provably stayed connected: no report `disconnected` between them, the wallbox observed (F-32) except for at most `PAR-30 obs_max_interval` plus `PAR-49 outage_lag`, which every observation ends too early, and at most `PAR-37 consolidate_after` between the end of the one and the start of the other. No hidden charge of a vehicle may overlap it, and it must have ended. The link stays `none`; the evidence names the session of the charge as `after`, also over several such sessions. It is no charge; its energy follows ENE-28.5 and 28.6. A bounded run computes a session together with those before it that it can depend on.
- **Link:** a session is `linked` to a vehicle charging segment if exactly one charging segment of all vehicles overlaps it within `PAR-43 link_tolerance` and no other vehicle reports charging in that time; `ambiguous` with a finding if several do; `none` otherwise (guest vehicle, idle consumption, undetected charging; shown as unlinked).
- **Refinement:** a linked vehicle segment takes the intersection of its own boundaries and the session's as its boundaries, basis `wallbox`. An empty intersection is a finding `ambiguous_link`, and the link is not made.
- Wallbox energy is not evaluated in 0.2 (D-41).

**TRP-13 Imported evidence [HIS-02, HIS-03; F-21, F-22]**

- **Home Assistant history** (`imported_state` with `own_coverage = 0`): its states of every read role enter the evaluation like own observations, but without continuous observation. Sections are separated by `park_min` without an increase as an assumption; segments and charging segments built from it get the flag `reconstructed` (TRP-05). Boundary states (`kind = 'boundary'`) are values, never changes.
- **MyŠkoda trips** (`imported_trip`): for an odometer range without own or imported history evidence, a trip becomes a `candidate_trip` with source `myskoda`, its odometer values, boundaries [app time, app time + 1 min) with basis `myskoda`, and `contains_stops` if the travel time exceeds the driving time. Inconsistent rows (HIS-06) keep their flag; rows of 0 km produce no segment.
- **Links:** an app trip that overlaps a higher-ranked segment by odometer range is linked to it in `segment_link` (overlap in km) and adds no distance. Under F-21 an unambiguous link narrows the start of the first and the end of the last linked own section (TRP-09). Narrowing takes the intersection with [app time, app time + 1 min); if that is empty, with that interval widened by `PAR-48 clock_offset` on both sides (F-31); only if that is empty too, it is a finding `ambiguous_link` and the boundary stays.
- **Mismatch:** an app trip whose odometer range contradicts own values at its times by more than `PAR-29 odometer_tolerance` is a finding `source_mismatch`; own values win.
- Running the evaluation again over the same inputs changes nothing (TRP-05: idempotent fill-in).

**TRP-14 Validation against the pilot reference [TRP-03; F-25]**

- After every run the evaluation compares own sections with linked app trips at journey level: own sections are merged where the parking between them is shorter than `PAR-46 journey_gap` (validation only, F-20), then matched by odometer overlap of at least half.
- Rates per vehicle: matched one to one (recall), split, merged, own journeys without an app trip (precision), app distance falling into `combined_segment` or `unallocated` (abstention), and the median and 90th percentile of the start and end deviation against the boundary intervals (inside, before, after), measured beyond `PAR-48 clock_offset` (F-31).
- Only rates and the number of compared trips appear, in the diagnostics; no list, no times. Accuracy is claimed only with these figures.

**TRP-15 Privacy and deletion [SEC-01, SEC-04; D-43]**

- Segments contain no coordinates, zone names or addresses; the tracker is not read (D-37).
- `docs/offline-deletion.md`: every deletion path (vehicle, whole data set, location) also empties the six evaluation tables and raises `generation`; the next start rebuilds everything (D-35).

**ANA-05 Evaluation runs and publication [ANA-01, ANA-02, ANA-03; D-33, D-35, D-36, D-39]**

- **Input state** of a run: (`generation`, upper sequence, highest import run, configuration hash). The configuration hash covers the algorithm version, the parameter values of section 6, both mapping versions and the set of bindings read. A change of the hash marks everything invalid (full rebuild); the time zone is not part of it, because segments are stored in UTC and periods are formed only for the sensors (ANA-07).
- **Triggers:** a `changed` observation of a read role (after `PAR-44 eval_debounce`), a periodic tick every `PAR-47 eval_interval`, the end of an import run, a binding change, the start of the hub after the start snapshot, and "Rebuild evaluation" in the hub options (raises `generation`). The timer only triggers processing.
- **Scope:**
  - Bounded run: from a cutoff `C`, at most `PAR-37 consolidate_after` before the newest evidence of the published run and not after `eval_invalid_from`, moved back before the upper start bound of every published row that is not consolidated (or carries `soc_provisional`), that begins before `C` and ends at or after it, and of every quarantined finding (a `soc_spike` is never resolved: it counts only while it lies less than 2 h plus `PAR-39 soc_spike_max` before `C`); a charging segment and its wallbox session move together. Each published row thus either ends before `C` and stays, or begins at or after `C` and is computed again. The run reads raw evidence from `C − 2 h` (covering the departure window, the merge gap and the spike span), or from the last parking proof of the odometer before `C` if that is earlier (an outage before a departure, TRP-09), plus, per binding, the last row and the last row with a value before it; it takes the settled movement sections from the published rows (with their raw bounds before a narrowing) and reads the MyŠkoda trips in full. The result equals that of a run over all evidence (T-TRP-08).
  - Rebuild: everything, when nothing is published, `eval_invalid_from` is `all`, or the generation or the configuration hash differs from the published run; also when an observation captured since then has a capture time before `C` (the clock was set back far).
  - A rebuild reads at most `PAR-116 eval_part_rows` observations at once. With more, it runs in parts: each part is a bounded run over the next observations after the part before, with the horizon of its last one; its rows stay in memory outside the data set, and all are published in one transaction at the end. The result equals that of a rebuild at once (T-TRP-08), except after a clock set back by more than a day. A bounded run whose window would be larger because old history was imported becomes a rebuild. Ending a run while a thread still works on a part frees its rows only after that work.
  - Wrong clock: the newest evidence of a run is never later than the capture time of the last observation, so that a clock that was ahead does not settle rows too early. A window begins at the first observation that belongs to it, also if the clock was set back before it. Values stored with a clock set back by more than a day stand among older ones and look like a regression of the odometer: no distance is lost, but a segment may be added.
- **Reads:** only rows with `seq` ≤ upper sequence and import runs ≤ the highest included and not `running`; in read jobs of at most `eval_page_rows` rows through the writer (D-33), each its own short read, by the index (`binding_id`, `seq`). No read transaction spans two jobs.
- **Exclusion:** at most one run at a time; no run starts while an import runs (it is triggered at its end); read jobs and the publication wait during a confirmed backup pause (BAK-02). Recording keeps priority: the writer runs a read job only between batches.
- **Publication:** one writer transaction that checks that `generation`, `eval_published_run` and `eval_invalid_count` are unchanged since the run read them. Then it replaces all evaluation rows of the scope, inserts the run, sets `eval_published_run` and clears `eval_invalid_from` if the scope covered it. On a mismatch the result is discarded and the run is scheduled again; an old generation is never published.
- **Invalidation:** an import run, a binding change or a rebuild request sets `eval_invalid_from` to the earliest affected time (an import: its earliest imported state or trip start not yet included; a rebuild request: `all`) and raises `eval_invalid_count`, in the same transaction as its own data where it writes any.
- **View state** per installation: `current`, `outdated` (relevant inputs beyond the published run for longer than two `eval_interval`, or an invalid range pending), `rebuilding` or `failed`. A failed run logs only its reason code, retries with `PAR-07 retry_backoff` and leaves the published view and the recording untouched. After three failed runs in a row the repair issue `evaluation_failed` names the reason code; the next published run removes it (F-30).
- **Reproducibility:** the same input state gives identical rows (deterministic order, no wall clock in the results). The one exception is the state `revised`: it records that a consolidated row changed its class, odometer range, bounds or flags since the previous publication (ANA-01, TRP-09), so it depends on what was published before; a rebuild that changes nothing marks nothing as revised.

**ANA-06 Domain sensors [ANA-04; F-22, F-23]**

- Per vehicle device, only once the vehicle has odometer evidence; otherwise no state (no zero placeholder). All quantities include own and imported evidence (F-22).

  | Sensor | State | Device class, state class |
  |---|---|---|
  | `known_distance` | Known distance (TRP-08) in the binding unit | distance, `total` |
  | `unexplained_distance` | Distance of the `unallocated` segments | distance, `total` |
  | `detected_sections` | Number of `candidate_trip` and `combined_segment` segments | none, `total` |
  | `last_trip` | Upper end bound of the newest movement section that is not `open` | timestamp, none |
  | `<quantity>_<period>` | The first three quantities per period `day`, `week`, `month`, `year` (ANA-07), twelve sensors | as the quantity, `total` with `last_reset` |

- `last_trip` attributes: distance, classification, state, source, both boundary intervals with their basis, `soc_start`, `soc_end`, `soc_after`. No coordinates or zones.
- All sensors carry the view state (ANA-05) as an attribute and update on publication; the period sensors also at every period boundary (ANA-07). No `total_increasing`: revisions may lower a value; Home Assistant statistics are not authoritative.
- Unique IDs `<vehicle UUID>_<key>`, for period sensors `<vehicle UUID>_<quantity>_<period>`; names translated (English, German), for example "Known distance this month".

**ANA-07 Period sensors [STA-01; F-23]**

- **Periods:** calendar day, ISO week (Monday to Sunday), calendar month and calendar year in the IANA time zone of Home Assistant (`hass.config.time_zone`), as half-open intervals [start, next start). Quarters, rolling periods, seasons and free periods are 0.5.
- **Boundaries:** local midnight of the first day, converted to UTC with `zoneinfo` for that date. A DST day therefore has 23 or 25 hours, a leap year 366 days. If local midnight does not exist (a zone that switches at midnight), the period starts at the first existing local time after it; if it is ambiguous, the earlier instant applies (`fold = 0`), as in HIS-06.
- **Allocation by start (STA-01, F-28):** a segment belongs to the period that contains the upper bound `start_hi` of its start interval, with its full distance, also if it ends in the next period. There is no split at a boundary: an odometer value near midnight is a poll of an earlier vehicle report (section 1), so a split would invent precision.
- **Uncertain transitions** are marked (F-28): an allocated segment whose start interval begins before the period (or has no lower bound) also counts in the attributes `uncertain_distance` and `uncertain_sections` of that period. The test is made per granularity: a section whose start interval crosses midnight is uncertain in its day, but not in the week, month and year if the interval lies inside them. The totals of ANA-06 contain every segment.
- **Quantities per period:** `known_distance` = distance of all segments allocated to the period; `unexplained_distance` = distance of the allocated `unallocated` segments; `detected_sections` = number of allocated `candidate_trip` and `combined_segment` segments. An `open` section counts with its current distance.
- **Current period:** each sensor shows the running period (today, this week, this month, this year). Its state is known once the vehicle has an accepted odometer value with an evidence time in the period or a segment allocated to it; before that it has no state. A period with evidence and no movement shows 0.
- **Rollover:** at the period start the sensor switches to the new period: `last_reset` becomes the new start (UTC), the state is recomputed (no state until evidence, usually the first poll after midnight), and the attribute `previous` carries the value of the completed period. Late data or imports may revise `previous` and past periods; Home Assistant statistics of closed periods are not rewritten (they are not authoritative).
- **Attributes:** `period_start`, `period_end`, `time_zone`, `previous`, `uncertain_distance`, `uncertain_sections`, `imported_distance` (the part of the state from `ha_history` or `myskoda`), the view state.
- **Imported data in past periods:** imported segments fill their periods in the published data and the totals. The sensors show only the current and the previous period, so older imported periods appear in the totals but are not backfilled into the Home Assistant statistics; their period values follow with the statistics of 0.5.
- **Computation:** a pure function of the published segments, the first odometer evidence in each current and previous period, the time zone and the current time, run on every publication, at the start of the hub, on a timer at the next period boundary and on a change of the time zone. The runtime reads the published segments of the vehicle and those evidence times through the writer in read jobs of at most `eval_page_rows` rows, so the sensors show the published values also after a restart and independently of the scope of the last run. It needs no table of its own and no rebuild.

## 5 Schema 3 (informative; TRP-06 to TRP-15 and ANA-05 are binding)

```sql
CREATE TABLE eval_run (
  run_id        INTEGER PRIMARY KEY,
  kind          TEXT NOT NULL CHECK (kind IN ('incremental','rebuild')),
  generation    INTEGER NOT NULL,
  upper_seq     INTEGER NOT NULL,
  upper_import  INTEGER,                      -- highest import_run included
  config_hash   TEXT NOT NULL,
  scope_from    INTEGER,                      -- µs UTC: cutoff C; NULL = everything
  as_of         INTEGER NOT NULL,             -- newest evidence time read
  started_at    INTEGER NOT NULL, published_at INTEGER NOT NULL,
  counts        TEXT NOT NULL DEFAULT '{}'    -- canonical JSON, incl. TRP-14 rates
) STRICT;

CREATE TABLE segment (                        -- odometer segments (TRP-08, TRP-09)
  segment_id    INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  vehicle_id    TEXT NOT NULL REFERENCES vehicle,
  class         TEXT NOT NULL CHECK (class IN ('candidate_trip','combined_segment','unallocated')),
  state         TEXT NOT NULL CHECK (state IN ('open','provisional','consolidated','revised')),
  source        TEXT NOT NULL CHECK (source IN ('own','ha_history','myskoda')),
  unit          TEXT NOT NULL,
  chain         TEXT NOT NULL,                -- F-29: evidence key of the chain's first value
  odo_start     REAL NOT NULL, odo_end REAL NOT NULL,
  start_lo      INTEGER, start_hi INTEGER NOT NULL, start_basis TEXT NOT NULL,
  end_lo        INTEGER, end_hi   INTEGER,        end_basis   TEXT,
  soc_start     INTEGER, soc_end INTEGER, soc_after INTEGER,
  flags         INTEGER NOT NULL DEFAULT 0,
  evidence      TEXT NOT NULL,                -- canonical JSON: seq and import IDs of the boundaries
  first_increase_at INTEGER NOT NULL, last_increase_at INTEGER NOT NULL,
  departure_at  INTEGER,
  raw_bounds    TEXT,                         -- bounds before a MyŠkoda narrowing (bounded runs)
  CHECK (odo_end > odo_start),
  UNIQUE (vehicle_id, unit, chain, odo_start) -- D-38
) STRICT;

CREATE TABLE wallbox_session (
  session_id    INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  evidence_key  TEXT NOT NULL UNIQUE,         -- 's:<seq>' or 'i:<import_id>' (D-38)
  state         TEXT NOT NULL CHECK (state IN ('open','provisional','consolidated','revised')),
  mapping_version INTEGER NOT NULL,
  connected_at  INTEGER, disconnected_at INTEGER,
  start_lo INTEGER NOT NULL, start_hi INTEGER NOT NULL, end_lo INTEGER, end_hi INTEGER,
  link          TEXT NOT NULL CHECK (link IN ('linked','ambiguous','none')),
  flags         INTEGER NOT NULL DEFAULT 0,
  evidence      TEXT NOT NULL
) STRICT;

CREATE TABLE charging_segment (
  charge_id     INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  vehicle_id    TEXT NOT NULL REFERENCES vehicle,
  evidence_key  TEXT NOT NULL,                -- 's:<seq>' or 'i:<trip_id>' (D-38)
  kind          TEXT NOT NULL CHECK (kind IN ('reported','hidden','imported_public')),
  state         TEXT NOT NULL CHECK (state IN ('open','provisional','consolidated','revised')),
  mapping_version INTEGER NOT NULL,
  charge_type   TEXT CHECK (charge_type IN ('ac','dc')),
  site          TEXT NOT NULL CHECK (site IN ('wallbox','elsewhere','unknown')),
  session_id    INTEGER REFERENCES wallbox_session,
  start_lo INTEGER, start_hi INTEGER, start_basis TEXT NOT NULL,
  end_lo   INTEGER, end_hi   INTEGER, end_basis   TEXT,
  soc_start INTEGER, soc_end INTEGER, soc_gain INTEGER, stop_count INTEGER,
  peak_power_kw REAL,
  flags         INTEGER NOT NULL DEFAULT 0,
  evidence      TEXT NOT NULL,
  UNIQUE (vehicle_id, evidence_key)
) STRICT;

CREATE TABLE finding (
  finding_id    INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES eval_run,
  vehicle_id    TEXT REFERENCES vehicle,      -- NULL = installation (wallbox)
  kind          TEXT NOT NULL CHECK (kind IN ('odometer_regression','odometer_jump','soc_spike',
                'charging_during_movement','ambiguous_link','source_mismatch')),
  state         TEXT NOT NULL CHECK (state IN ('quarantined','resolved','conflict')),
  at_lo INTEGER, at_hi INTEGER,
  evidence      TEXT NOT NULL
) STRICT;

CREATE TABLE segment_link (                   -- own or history segment ↔ MyŠkoda trip
  segment_id    INTEGER NOT NULL REFERENCES segment ON DELETE CASCADE,
  trip_id       INTEGER NOT NULL REFERENCES imported_trip,
  overlap_km    REAL NOT NULL,
  PRIMARY KEY (segment_id, trip_id)
) STRICT;
```

- Times are µs UTC (D-01); a NULL bound is unknown. The distance of a segment is `odo_end − odo_start`.
- Rows of an earlier run outside the scope of a new run stay and keep their `run_id`; `eval_run` rows that no row references any more may be removed in the publication.
- Flag bits are defined once in the code and documented in the module; the order of the CHECK values is no API.

## 6 Parameters

These values move into chapter 11 of `specification.md` with the next document version. Initial values come from section 1 and are re-checked by T-TRP-09.

| ID | Name | Initial value | Basis | Used in |
|---|---|---|---|---|
| PAR-30 | `obs_max_interval` | 20 min | Three polls of 301 s plus jitter (15 min would miss three polls by seconds) | TRP-07 |
| PAR-31 | `quarantine_confirm` | 24 h | Regressions never observed; long enough for several polls and restarts | TRP-08 |
| PAR-32 | `max_speed` | 250 km/h | Physical upper bound | TRP-08 |
| PAR-33 | `park_min` | 30 min | Changes within a movement at most about 20 min apart, parking at least about half an hour | TRP-09 |
| PAR-34 | `unallocated_after` | 24 h | A combined segment longer than a day cannot be placed on a day (TRP-03) | TRP-09 |
| PAR-35 | `departure_window` | 20 min | Departure reports came one to three polls before the first increase; three polls of 301 s exceed 15 min | TRP-09 |
| PAR-36 | `boundary_lag` | 10 min | Reports 2–6 min after the app's start and end, at most about one poll | TRP-09 |
| PAR-37 | `consolidate_after` | 24 h | Own late data arrives within a poll; imports invalidate explicitly | TRP-09, ANA-05 |
| PAR-38 | `soc_spike_jump` | 10 points | No spike observed; drops of at most 3 points per change | TRP-10 |
| PAR-39 | `soc_spike_max` | 30 min | Six polls | TRP-10 |
| PAR-40 | `soc_lag` | 10 min | Prototype: about two polls (ENE-22) | TRP-10 |
| PAR-41 | `hidden_charge_min_rise` | 2 points | Beyond the quantization band (ENE-08); rises of 1–2 points between trips never occurred | TRP-10 |
| PAR-42 | `charge_merge_gap` | 30 min | Not observed yet; above a vehicle poll and the wallbox power cadence | TRP-11 |
| PAR-43 | `link_tolerance` | 10 min | Vehicle side lags the wallbox by up to one poll | TRP-12 |
| PAR-44 | `eval_debounce` | 1 min | All vehicle entities of a poll arrive within 50 ms; restarts come in bursts | ANA-05 |
| PAR-45 | `eval_page_rows` | 5,000 rows | Short reads between writer batches | ANA-05 |
| PAR-46 | `journey_gap` | 2 h | The app's merging of stops (section 1); validation only | TRP-14 |
| PAR-47 | `eval_interval` | 15 min | Advances `open` and `provisional` without new changes | ANA-05 |
| PAR-116 | `eval_part_rows` | 250,000 rows | About three months of one vehicle and a wallbox; bounds the memory of a rebuild (measured on the synthetic year with two vehicles: 72 MiB instead of 657 MiB, two years 79 MiB) | ANA-05 |
| PAR-48 | `clock_offset` | 1 min | Pre-check of T-TRP-09: one app start less than a minute after the departure report (F-31) | TRP-13, TRP-14 |
| PAR-49 | `outage_lag` | 20 min | Easee marks the wallbox offline after 17 min without contact, checked once a minute (F-32) | TRP-07, TRP-11, TRP-12 |
| PAR-114 | `idle_power_max` | 1.0 kW | Below the least power of a charge at a wallbox (6 A on one phase, 1.4 kW); seen on R after the end of a charge and while unplugging | TRP-12 |

## 7 Tests (place P unless stated)

All test data is synthetic (GRD-06). A generator in `tests/` drives simulated vehicles (polls every 301 s, mileage changes while driving and on the first poll after parking, departure reports, restarts, failed polls) and a simulated wallbox with the status sequence of section 1.

| ID | Refines | Case | Expected |
|---|---|---|---|
| T-TRP-01 | TRP-01, TRP-02, TRP-07, TRP-08, TRP-09 | Round trip vs several short trips with identical end points; stop shorter than `park_min`; restart and failed poll while driving; coverage gap longer than `park_min` and longer than `unallocated_after` during movement; parking with a connected cable | No trip count where none is provable; one section for an indistinguishable stop; `candidate_trip`, `combined_segment`, `unallocated` as specified; known distance = assigned + unexplained exactly; every increase in exactly one segment |
| T-TRP-02 | TRP-03, TRP-09, ANA-01, ANA-05 | Late mileage and SoC report across midnight and the consolidation point; history import of an older period after a publication; departure report without a following increase | No boundary from a timer; boundaries and bases as in the table of TRP-09; the import makes the view `outdated`, a rebuild publishes it; no artificial trip; unexplained distance in the sum |
| T-TRP-03 | TRP-04, TRP-07, TRP-11, TRP-12 | AC charging at the wallbox; DC charging away; interruption shorter and longer than `charge_merge_gap`; charging without SoC message; odometer increase inside a charging segment; unknown wallbox status, `unknown 0` during a restart, `completed`; two vehicles charging overlapping; guest vehicle; unplugging inside a restart; vehicle charging state `discharging`; wallbox offline, `online` missing or reported late | Segments with boundaries and bases; linked AC segment narrowed to the wallbox, site `elsewhere` for DC only with a provably observed wallbox, otherwise `unknown`; merge rule as specified; conflict found; unknown values neither start nor end anything; ambiguous and unlinked sessions not assigned; `discharging` unknown |
| T-TRP-04 | TRP-05, TRP-08, TRP-10, TRP-13 | SoC spike 67 % → 100 % → 54 %; rise of 1 point while parked; rise of 3 points without charging; sections rebuilt from imported history; the same run twice; odometer dip that returns and one that persists; implausible jump that persists | Spike quarantined, raw value kept; no recuperation or charging for 1 point; `hidden` segment with open bounds for 3 points; flag `reconstructed`; the second run changes nothing; outlier `resolved`, persistent regression `conflict` without negative distance; jump `unallocated` |
| T-TRP-05 | TRP-06, DBS-06 | Data sets of schema 1 and 2 produced by the 0.1.0 and 0.1.x code paths; migration; fault injected inside it; `user_version` 4 | Older rows identical, `integrity_check` ok, first run is a full rebuild; after a fault the file is unchanged; version 4 refused without writing; the 0.1.x startup check refuses 3 |
| T-TRP-06 | TRP-13, TRP-14 | MyŠkoda journeys with stops over own recording, before own recording and overlapping imported history; 0 km trip; app trip contradicting own odometer values; synthetic reference with known splits and merges | Precedence as in TRP-07; links without double counting; narrowing only for unambiguous links (F-21); `source_mismatch`; validation rates equal the known ones |
| T-TRP-07 | TRP-15, D-43 | Runs with all paths; diagnostics; the offline deletion paths on a schema-3 data set | No time, distance, odometer or SoC value in logs, diagnostics or repair issues; deletion leaves `integrity_check` and `foreign_key_check` passing and the next start rebuilds |
| T-TRP-08 | ANA-05, QAS-03 | Full rebuild of a synthetic year for two vehicles and a wallbox with the reporting policies of the roles while a burst is recorded and a backup pause occurs; then a bounded run; days appended one by one with a bounded run each | No stall (`write_stall`), no loss; each read job within `eval_page_rows`; one publication transaction; no blocking-call report; the bounded run reads days, not the year; the appended runs give the same rows as a rebuild |
| T-TRP-09 | F-19, F-24, F-25, section 6 | R, read-only, after `pilot_observation` and before the release: the rules of TRP-09 to TRP-12 against the recorder history and a fresh export (aggregated, in the scratchpad), including at least three home sessions with an unplugging. After the installation: diagnostics | Parameters confirmed or changed with a note in this document; after installation view `current` and the TRP-14 rates in the diagnostics |
| T-ANA-01 | ANA-01, ANA-05 | Recalculation during recording, during an import and during a backup pause; generation, published run or invalidation changed while a run computes; restart in the middle of a rebuild | Consistent publication or a discarded run that is scheduled again; recording unaffected; no publication from an old generation |
| T-ANA-02 | ANA-02, ANA-03, ANA-05 | The same input state twice; changed parameter value or mapping version; changed time zone | Identical rows; a new configuration hash triggers a full rebuild; the time zone changes no row, only the period sensors are recomputed |
| T-ANA-03 | ANA-04, ANA-06 | Historical downward correction by a later import; start on a restored older copy of the data set; vehicle without odometer evidence | Correct sensors; no `total_increasing`; stable unique IDs; sensors consistent with the restored copy; no state instead of 0 |
| T-ANA-04 | ANA-07, STA-01 | Time zone with DST: spring and autumn day, section across the switch; section starting before midnight and ending after it; start interval crossing midnight inside one week, and crossing the boundary of a week, a month and a year; rollover Sunday → Monday, month end, 31 December → 1 January with ISO week 53 and week 1, 29 February; imported MyŠkoda trips and history in past periods and in the previous period; open section across midnight; changed time zone; downward revision after the rollover | Day boundaries at local midnight (23 h and 25 h days); allocation to the period of the upper start bound without split; a crossing start interval also in `uncertain_*` of that period, not uncertain in the coarser periods that contain it; `last_reset` and `previous` correct at every rollover; ISO weeks from Monday; past imported periods in the totals and `previous`, not backfilled; no state before evidence in a new period, 0 with evidence and no movement; time zone change recomputes without a rebuild; revision lowers `previous` and the totals, never `total_increasing` |

## 8 Implementation steps

Each step ends with `scripts/check.ps1`, a commit and a push.

1. Schema 3 and the migration with T-TRP-05.
2. Evidence reader through the writer, input state and pagination (module `evidence.py`).
3. Odometer chain, quarantine and movement sections (module `segments.py`) with T-TRP-01 and the odometer part of T-TRP-04.
4. SoC preparation; vehicle charging segments, wallbox sessions and the link (module `charging.py`) with T-TRP-03 and T-TRP-04.
5. Imported evidence and validation with T-TRP-06.
6. Scheduler, incremental runs, rebuild and publication (module `evaluation.py`) with T-TRP-02, T-ANA-01, T-ANA-02 and T-TRP-08.
7. Domain sensors (totals and last trip) with T-ANA-03; hub option "Rebuild evaluation"; translations.
8. Period sensors (module `periods.py`) with T-ANA-04; translations.
9. Diagnostics, offline deletion with T-TRP-07.
10. Read-only check on R (T-TRP-09, before the release); parameters adjusted here if needed.
11. Release 0.2.0 and the support matrix.
12. Update on R with the owner's approval after a current backup, outside the nightly backup window and charging sessions (QAS-06).
13. On R, read-only: status `recording`, `user_version` 3, view `current`, the period sensors rolled over at local midnight, no new repair issues, the TRP-14 rates in the diagnostics.

## 9 Out of scope for 0.2

- Energy of any kind: SoC anchors with bands, `L_k`, wallbox energy `W` and its assignment, consumption, the energy model (chapter 16, 0.3).
- Journeys, logbook, manual trips and corrections, `confirmed_manual` (0.4).
- Quarters, rolling periods, seasons, free periods, statistics, comparisons and backfilled period values (0.5).
- Routes and places (TRP-04 MAY); the tracker state and coordinates; driver assignment.
- V2X and the vehicle state `discharging` beyond "unknown".
- Incremental checkpoints, shadow revisions and a second database (ANA-01, T-ARC-03).

## 10 Differences from `specification.md` 3.3

| Topic | Specification 3.3 | This document | Reason |
|---|---|---|---|
| Restore generation (ANA-01, glossary) | Identity of the restored data set | A counter raised by migration, offline deletion and rebuild requests; no restore detection | D-35 |
| Evidence for segmentation (TRP-02) | Parking, charging and climate evidence | Mileage, departure reports, charging and cable; no climate, lock, doors or tracker in 0.2 | D-37, section 1 |
| MyŠkoda trips (HIS-03) | Trips | Journeys that may contain stops; compared at journey level | Section 1, F-20 |
| Domain sensors (ANA-04) | Per day/week/month/year/total where suitable | Totals, last trip, and known distance, unexplained distance and detected sections per day, ISO week, month and year | F-23 |
| Periods (STA-01) | Free, day, ISO week, month, quarter, year, rolling, seasons; in 0.5 | Day, ISO week, month and year already in 0.2, only for the period sensors; the rest stays in 0.5 | F-23 |
| Allocation to periods (STA-01) | Trips with a proven time to the start period; uncertain transitions separate | The period of the upper start bound; a start interval crossing the boundary is marked in the `uncertain_*` attributes, tested per granularity; no split at boundaries | ANA-07, F-28: boundaries are intervals (TRP-09) |
| Past periods in Home Assistant | Not stated | Only the current and the previous period as sensor values; older periods (also imported ones) not backfilled into the statistics | ANA-07, ANA-04: statistics are not authoritative |
| Wallbox in TRP-04 and ENE-11 | Assignment of `W` in 0.3 | Link for boundaries in 0.2, `W` in 0.3 | D-41 |
| Interrupted charging (TRP-04) | "Documented rule" | Merge below `charge_merge_gap` without unplugging | TRP-11 |
| Trip boundaries (TRP-03) | Open boundaries or a marked assumption | Intervals with a basis; `departure_report` and `first_poll` are assumptions validated by TRP-14 | Section 1 |
