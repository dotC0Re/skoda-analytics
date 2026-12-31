# Roadmap

`docs/specification.md` (version 3.4) is authoritative. This file only tracks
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
| 0.1.x | History import (chapter 13) | 0.1.2 released and running on R since 2026-12-12 |
| 0.2 | Trips and charging (chapter 15) | Built in place P along [`spec-0.2.md`](spec-0.2.md); check on R (T-TRP-09) passed; 0.2.0 released and running on R since 2026-12-26 |
| 0.2.x frontend | Read API and panel for trips, charging and data quality | Stage B of the plan below; [`spec-0.2.x.md`](spec-0.2.x.md) independently reviewed and approved on 2026-12-26; 0.2.1 and 0.2.2 (corrections) released on 2026-12-26, open: update and T-LOG-04 on R |
| 0.3 | Energy and SoC (chapter 16): balance first, then the learning model, each followed by its frontend | Stages C to F of the plan below: 0.3.0 (energy balance) released on 2026-12-26, 0.3.1 (energy views), 0.3.2 (learned consumption) and 0.3.3 (area "Vehicle") on 2026-12-27; 0.3.3 runs on R, energy and learned model are checked there; open: all areas on a computer and a phone (read part of T-LOG-04); along [`spec-0.3.md`](spec-0.3.md) (1.1; 1.0 reviewed by two independent reviewers and approved by the owner on 2026-12-26, F-37 to F-44) and [`spec-0.3.x.md`](spec-0.3.x.md); stage E along [`spec-0.3-model.md`](spec-0.3-model.md), approved on 2026-12-27 (F-48 to F-52) |
| 0.4 | Logbook and corrections (chapter 17), then its frontend | Stage G of the plan below built in place P along [`spec-0.4.md`](spec-0.4.md), approved on 2026-12-27 (F-57 to F-67); 0.4.0 released on 2026-12-27; on R since 2026-12-29 with 0.5.5, T-LOG-25 passed except one log entry (below). Stage H built along [`spec-0.4.x.md`](spec-0.4.x.md), approved on 2026-12-27 (F-68 to F-74); 0.4.1 and 0.4.2 (texts) released on the same day, 0.4.3 (correction) on 2026-12-28; open: T-LOG-04 (write part) on R |
| 0.5 | Statistics (chapter 18), then its frontend | Stage I built in place P along [`spec-0.5.md`](spec-0.5.md), approved on 2026-12-28 (F-75 to F-82); 0.5.0 released on 2026-12-28; T-STA-08 passed on R on 2026-12-29. Stage J built in place P along [`spec-0.5.x.md`](spec-0.5.x.md); 0.5.1 released on 2026-12-28, corrections after first use as 0.5.2 on the same day. Corrections after a full code review (0.5.3) and a restructuring (0.5.4) released together as 0.5.4, the second part of the restructuring as 0.5.5, both on 2026-12-28; 0.5.5 runs on R since 2026-12-29, 0.5.6 (module name) and 0.5.7 (hints of the statistics) released on the same day, 0.5.8 (charges at the wallbox) on 2026-12-30; T-STA-09 passed except its display, which is part of T-LOG-04; open: T-LOG-04 on a computer and a phone |
| 0.6 | Consumption converted to 110 km/h | Stage M of the plan below, built in place along [`spec-0.6.md`](spec-0.6.md), approved on 2026-12-30 (F-91 to F-97); 0.6.0 released on 2026-12-31 and on R since the same day; T-ENE-32 passed there except the slope over the speed, which needs more long trips |
| Optional | Driver assignment (chapter 19), then its frontend | Optional |
| 1.0 | Business criteria, unattended own operation (T-GRD-01) | Stage L of the plan below, in preparation: restore and corrections checked on a copy of a backup, specification 3.4; open: own operation with 0.5.5 and the R parts of the tests |

## Next step: trips and charging 0.2

The history import is done: 0.1.2 runs on R since 2026-12-12 (`user_version`
2, status `recording`, no repair issues); importing the MyŠkoda export and the
Home Assistant history through the UI is up to the owner.

0.2 follows the approved implementation specification
[`spec-0.2.md`](spec-0.2.md) with the owner decisions F-19 to F-25:

1. Done in place P: schema 3 and its migration, evidence reader, odometer
   chain and movement sections, charging segments and wallbox sessions,
   MyŠkoda link and validation rates, evaluation runs and publication,
   domain and period sensors, the rebuild option, offline deletion and
   diagnostics, bounded evaluation runs (F-26), load test T-TRP-08 (a
   synthetic year with the reporting policies of the roles, about 1.47
   million observations: rebuild 12–17 s and about 540 MiB, bounded run under 1 s).
2. Done on 2026-12-26 (result below): read-only check on R
   (T-TRP-09) against the recorded weeks and a fresh MyŠkoda export, with at
   least three home charging sessions including an unplugging (F-24).
   To check there: silence of the wallbox roles counts as an unchanged
   state (TRP-07), which makes `site = elsewhere` possible; the check
   confirms that the wallbox reports `unavailable` when it fails. Also: does
   the vehicle ever report the final SoC of a charge after its first
   observation not charging? The end SoC (TRP-11) takes the highest value up
   to and including that observation; in the two sessions observed so far the
   final value came with it. If it comes later, the window grows by
   `soc_lag`, but not up to the departure: a rise while parked without
   charging evidence is a hidden charge (TRP-10), and a drop after charging
   must not count.
   Pre-check on 2026-12-19 on a copy of a backup, read-only and aggregated:
   the required home sessions with an unplugging are recorded; charging
   segments, wallbox links and end SoC follow the rules, with no findings,
   and no final SoC came after the first observation not charging. A wallbox
   reconnect reports `unknown` and then a power of 0; the plug-in time
   (`connected_at`) took that idle power report as leaving `disconnected`
   (fixed). No wallbox failure with `unavailable` occurred yet. The default
   MyŠkoda export ended days before the export date; an export with an
   explicit period covers the own recording. TRP-14 on it: recall and
   precision 1.0, no split or merged journeys; end inside 1.0, start inside
   about 0.9 (median and p90 deviation 0 min). One start lies less than a
   minute after its departure report, so narrowing yields an
   `ambiguous_link` finding and the boundary stays. Owner decision F-31:
   a clock offset of up to `clock_offset` (1 min) is tolerated in narrowing
   and in the deviations; with it the pre-check has no finding and start
   inside rises above 0.95.
   Result of T-TRP-09 on 2026-12-26 on a copy of a backup, read-only and
   aggregated, with a fresh export covering the own recording: recall,
   precision and end inside 1.0, start inside above 0.95, median and p90
   deviation 0 min, no split or merged journeys, no findings; the import had
   no conflicts. The home sessions with an unplugging are segmented and
   linked as specified. No parameter changes. `ready_for_charging`,
   `conserving` and `completed` are confirmed as connected; `discharging`
   and a DC session at the own recording remain unobserved. The data ended
   some hours before the full `pilot_observation`; the diagnostics part of
   T-TRP-09 follows after the installation.
   Owner decision F-32: the wallbox never reports `unavailable`. The entities
   of Easee 2026.11.0 are always available by design; an outage shows only in
   its `online` binary sensor. This is now the optional hub role
   `wallbox_online`: a charge counts as `elsewhere` only while the wallbox
   was provably online, otherwise its place is `unknown`, and an outage
   raises the wallbox repair issue. After the update on R the owner adds the
   role in the options (the selection is the consent, SRC-10); it does not
   act retroactively.
3. 0.2.0 released on 2026-12-26, by the owner's decision some hours before
   the end of `pilot_observation`, and installed on R by the owner on the
   same day. Checked read-only (step 13 of the specification): status
   `recording`, `user_version` 3, no log entry, repair issue, loss or gap;
   the view is `current` and the totals equal those of T-TRP-09 on the copy;
   the `wallbox_online` role is bound; the TRP-14 rates appear in the
   diagnostics (recall, precision and end inside 1.0). Open: the period
   sensors after the next local midnight, and the rates after the owner has
   imported a current export.

Until then the Home Assistant retention on R (14 days, R-12) limits what can
still be imported; raising it is the owner's decision (HIS-01).

## Plan after 0.2: backend first, then the frontend

Each function area is built in two stages: the backend stage delivers the
evaluation, its database tables, sensors and diagnostics; the frontend stage
then shows exactly that, through a read (later a write) API, without new
evaluation logic. A stage starts only when the previous one is released and,
for backend stages, checked read-only on R; its preparation (study,
specification) may start earlier. Every backend stage begins with an
implementation specification approved by the owner (as `spec-0.2.md`), ends
with its place-P tests, a read-only check on R, a release and the update on R
with the owner's approval after a current backup (F-12, QAS-06). On
each new Home Assistant minor version T-SRC-08 runs first (R-10).

| Stage | Release | Content | Builds on | Tests |
|---|---|---|---|---|
| A Trips and charging, backend | 0.2.0 | Released and running on R since 2026-12-26 | – | T-TRP-01 to T-TRP-09, T-ANA-01 to T-ANA-03 |
| B Frontend foundation and trips/charging views | 0.2.x | See B1–B4 | A | T-LOG-03, T-LOG-04 (read part), SEC-05 checks |
| C Energy balance, backend | 0.3.0 | See C1–C6 | A | T-ENE-01, T-ENE-02, T-ENE-05 to T-ENE-09, T-ENE-12, T-ENE-16 to T-ENE-21, T-QAS-04 |
| D Energy views | 0.3.x | Energy per trip and charge with provenance and range, unassigned wallbox energy, energy coverage | B, C | T-LOG-04 (energy part) |
| E Learning vehicle model, backend | 0.3.x | See E1–E5 | C | T-ENE-03, T-ENE-04, T-ENE-10, T-ENE-11, T-ENE-13 to T-ENE-15 |
| F Vehicle model views | 0.3.x | Vehicle profile, coefficients with uncertainty and history, curves over temperature, drift notices | D, E | T-LOG-04 (model part) |
| G Logbook and corrections, backend | 0.4.0 | See G1–G5 | C (E optional) | T-LOG-01, T-LOG-02, SEC tests |
| H Logbook views | 0.4.x | Logbook with assignment, bulk assignment, undo, note, manual trip, split/merge, hide/restore, conflict preview; drivers; event markers; manual charging entry | B, G | T-LOG-04 |
| I Statistics, backend | 0.5.0 | See I1–I4 | C, G | T-STA-01 to T-STA-03, T-ANA-03 |
| J Statistics views | 0.5.x | Filters, periods, metrics with coverage, the two views of STA-03, previous-year and long-term comparison as bars and line, data table. Specification: [`spec-0.5.x.md`](spec-0.5.x.md), approved on 2026-12-28 (F-83 to F-89) | H, I | T-STA-04 |
| K Driver assignment, backend and views (optional) | later | Rule- and frequency-based suggestions (DRV-01, DRV-02), then suggestions in the logbook; Ollama only with proven added value (DRV-03) | G, H | T-DRV-01, T-DRV-02 |
| L Release 1.0 | 1.0 | Unattended own operation with representative use; restore of the database copy and correction path verified; decisions, parameters and differences of all releases in the specification | all required stages | T-GRD-01 |

### B Frontend foundation and trips/charging views (after 0.2.0)

Details in [`spec-0.2.x.md`](spec-0.2.x.md); usability and feasibility test done
on 2026-12-26: a page of its own in the sidebar (F-33).

1. Decisions before code: panel or card after a small usability and
   feasibility test (LOG-01); the technique for a frontend without external
   assets and without a build on the user's side (plain modules in the
   integration, D-44); admin-only by default (SEC-05).
2. Backend: a read API over the Home Assistant WebSocket, authorized per
   action and vehicle on the server, with paginated lists bound to the
   published evaluation run (`eval_run`): movement sections, charging
   segments, wallbox sessions, findings, coverage and the TRP-14 rates.
   No new evaluation logic.
3. Frontend: a panel shell with the areas overview, trips, charging and data
   quality; recording and source status, findings and validation rates in
   the data quality area. English and German, light and dark, responsive,
   charts with a data table; uncertain boundaries shown as intervals, missing
   values never as zero.
4. Setup, unload and frontend lifecycle tested; the R part of T-LOG-04 (read
   only) with the owner's approval.

* 2026-12-26, corrections after 0.2.1, released as 0.2.2:
  * `soc_after` (TRP-10) ignored its limit and could take the SoC of a later
    trip or charge. Now it ends at the next departure or charging start; the
    algorithm version is 3, so the first start evaluates everything again.
  * The distance sensors showed 0 without a unit between their first start and
    the first evaluation. Home Assistant's statistics kept "no unit" and raised
    a repair per sensor (observed on R). Now there is no number before the
    first evaluation, and never one without its unit. Existing statistics are
    not repaired by the update: the repair is done once in Home Assistant.
  * The first evaluation after a start could miss a part of the start snapshot
    until the next run, at most 15 minutes later. A second run follows.

### C Energy balance, backend (0.3.0)

Details in [`spec-0.3.md`](spec-0.3.md) (1.1; 1.0 approved on
2026-12-26 after two independent reviews, standby energy added by the owner
the same day).

1. Developer decision R-09, made on 2026-12-26: closed-form interval
   arithmetic in pure Python, no solver and no `numpy` (D-51, D-52), tried against
   an enumeration of random cases and the examples of ENE-05, ENE-10 and
   ENE-14. Then the implementation specification with the owner decisions
   F-37 to F-44 (approved on 2026-12-26).
2. Quantization model and balance windows with anchors (ENE-02, ENE-03,
   ENE-22; level B0).
3. Charging in the balance: bracket anchors, bridging and abstention
   (ENE-08), charging energy sources and their intersection (ENE-09),
   assignment of wallbox energy (ENE-11).
4. Compatibility range and distance-proportional allocation (ENE-13, ENE-04
   B1) with the start distance of F-43, and the estimate from the vehicle's
   own trips (B2).
5. Output with provenance, coverage and quality flags (ENE-06, ENE-18); the
   0.3 domain sensors (ANA-04).
6. Read API extended for stage D; read-only check on R, release.

Status 2026-12-26: released as 0.3.0 with the tests of section 7 of the
specification; T-ENE-18 passed on a copy of a backup. The energy of a
synthetic year takes 0.15 s, the longest read job 17 ms (T-ANA-06); a rebuild
of that year takes 16 s and about 660 MiB with the roles added in 0.3. On the
copy, runs of half a day each first gave other rows than a rebuild: older
imported history moved the start of the window (since 0.2.0, only the earliest
start of a trip) and hid the outdoor temperature. Both are fixed, the rows are
equal, and T-TRP-02 covers it. The update to 0.3.0 rebuilds all rows. Three
independent code reviews found faults with charges next to and inside trips,
climate control before a departure and wallbox energy across an outage; they
are fixed, and simulated weeks with known energy are now a test
(`tests/test_energy_truth.py`). Known limits: a trip with a charge inside has
a range and an estimate, but no value; if a long outage ends just before a
departure at the edge of a bounded run, that run can miss the departure report
that a rebuild finds; climate control that ran only during an outage of up to
30 min is not seen, so a trip or parking next to it can use slightly more or
less than its range says (1 of 380 simulated weeks); climate control while
parked gets hardly any energy of its own, because its power is not known yet
(stage E). On R since 2026-12-27, installed with 0.3.1: no conflict, every
value inside its range (T-ENE-18).

### D Energy views (0.3.x)

Specification [`spec-0.3.x.md`](spec-0.3.x.md), reviewed by an independent
reviewer and approved by the owner on 2026-12-26 (F-45 to F-47). Released as
0.3.1 on 2026-12-27, tested in the places P, N and B, the code reviewed by an
independent reviewer. The stage started
before the check of 0.3.0 on R (section 7 of the specification). On R since
2026-12-27: the energy part of T-LOG-04 passed, page and sensors are equal;
open from its read part: all areas on a computer and a phone.

### E Learning vehicle model, backend (0.3.x)

Specification [`spec-0.3-model.md`](spec-0.3-model.md) (1.0), reviewed twice by
an independent reviewer and approved on 2026-12-27. Released as 0.3.2 on the
same day, tested in the places P and N, the code reviewed by an independent
reviewer. On R since 2026-12-27, installed with 0.3.3: the base consumption is
learned and plausible, every value lies inside its range (T-ENE-27; the hidden
readings were compared on a copy of a backup, the API cannot hide any). It
narrows the list below: no data sheet values, no learned standby loss, one
relation a(T) + b · distance fitted over the sections between two charges.

1. Vehicle profile as a prior in the vehicle settings (ENE-19), versioned
   (ANA-02).
2. Parameter learning in SoC percent from single-trip, standby (over the
   temperature, with the power of climate control while parked) and
   multi-trip windows, including imported trips (ENE-15). It replaces the
   start distance of stage C (ENE-33).
3. Pseudo-window validation and the activation rule for B3 (ENE-16, ENE-14).
4. Adaptation over time and drift detection (ENE-20); charging diagnosis C/η
   (ENE-17).
5. Selected coefficients as sensors (ENE-21); read API extended for stage F.

### F Vehicle model views (0.3.x)

Specification [`spec-0.3-model-views.md`](spec-0.3-model-views.md), reviewed
twice by an independent reviewer and approved by the owner on 2026-12-27
(F-53 to F-56). By decision of the owner it was built before 0.3.2 had been
checked on R (T-ENE-27). Released as 0.3.3 on the same day.

Built on 2026-12-27: read API (LOG-17), area "Vehicle" (LOG-18), trips and
overview (LOG-19); T-LOG-18 to T-LOG-20 passed (P, N and B). An independent
review of the code found no wrong number or text; its seven findings, among
them a page that hung with the answers of 0.3.2, are corrected.

On R since 2026-12-27: the model part of T-LOG-04 passed, page and sensors are
equal. Most trips there were driven before an outdoor temperature was
recorded, so the energy per start, the usual consumption by temperature and
the search for changes are still unknown; the text for this was made clearer
after the release. Until then the usual energy of a trip is one of the whole
year: in the cold season most trips lie above it. Open from the read part: all
areas on a computer and a phone.

### G Logbook and corrections, backend (0.4.0)

Implementation specification: `docs/spec-0.4.md`, approved by the owner on
2026-12-27. Deviations and what was found while building stand in its section
9. Released as 0.4.0 on 2026-12-27 after an independent review of the code;
open: the update on R after a current backup, with the owner's approval.

1. Drivers with stable IDs (create, rename, deactivate).
2. Correction commands with `command_id`, expected revision, conflict, undo
   as a counter-command; lineage over recalculation (LOG-03).
3. Manual trip, split/merge, hide/restore, assignment and note as commands;
   no raw data rewritten.
4. Event markers for the model (ENE-20), manual charging entries (ENE-09
   class F), manual correction of the wallbox assignment (ENE-11).
5. Write API with server-side authorization (SEC-05); 0.4 domain sensors
   (driver coverage, open assignments).

### H Logbook views (0.4.1)

Implementation specification: `docs/spec-0.4.x.md`, approved by the owner on
2026-12-27 (F-68 to F-74). Built on the same day: the API of the page
(LOG-30), entering (LOG-31), the logbook with drivers, notes, splits and trips
by hand (LOG-32 to LOG-34), receipts and wallbox links (LOG-35), the area
"Entries" (LOG-36) and events (LOG-37); T-LOG-26 to T-LOG-29 passed (P, N
and B). Released as 0.4.1 on 2026-12-27 after an independent review of the code;
its findings stand in section 9 of the document. Open: the update on R with the
owner's approval, then the write part of T-LOG-04.

Texts (0.4.2): all texts of the page, the sensors, the setup dialogs and the
repair issues are rewritten in both languages, shorter and in everyday words, at
the owner's request of 2026-12-27. Keys, unique IDs and existing entity IDs stay;
only new installations get entity IDs from the new names. Released as 0.4.2 on
2026-12-27.

Correction (0.4.3, 2026-12-28): if the wallbox started less than a second after a
poll at which the vehicle was not yet charging, the value of that poll was taken
as the first SoC during the charge (against ENE-23.4), and the lower bound of the
charging start was too high. That poll now gives the last SoC before the charge.
The version of the evaluation rises to 5, so the first start evaluates everything
again.

Open, found in the same check with simulated weeks and older than 0.4.3: in about
1.5 % of the weeks one value lies slightly outside its range. The causes are rare
coincidences: a late change of the displayed SoC or climate control within the
departure window, a charge of a few minutes right after climate control, climate
control hidden by an outage below PAR-59, and a charge of a few minutes inside a
trip.

Examined on 2026-12-28 for 0.5.0, because the statistics sum these values: with
simulated vehicles over two months the sums of weeks, months, random periods and
drivers contained the true energy in every case, and none of more than 300
certain differences between years had the wrong sign. The deviations of single
values disappear in the ranges of the sums; nothing is changed.

### I Statistics, backend (0.5.0)

Implementation specification: [`docs/spec-0.5.md`](spec-0.5.md), draft of
2026-12-28, reviewed twice independently and approved by the owner on the same
day with F-75 to F-82 as recommended. Its first step, the correction of a fault
against ENE-23.4 in the released evaluation, went out as 0.4.3.

1. Filters and periods with time zone, DST, ISO weeks, seasons and partial
   periods (STA-01).
2. Metrics with coverage, pooled consumption and separate evidence classes
   (STA-02, STA-03).
3. Previous-year and long-term comparison with comparability rules (STA-04,
   STA-05).
4. Read API for stage J; suitability thresholds from own operation before
   the release.

Built in place P on 2026-12-28: `spans.py` (calendar), `used`, `selected` and
`doubts` in `balance.py`, `comparison.py` (figures and comparison),
`statistics.py` (the two commands). With ten years of three trips a day the job
in the writer thread stays below a third of PAR-51 and an answer below 0.3 s.
On a copy of a backup PAR-108 to PAR-110 exclude no week of the own recording;
in the older history imported from Home Assistant, where the battery level has
gaps, they leave out a part of the weeks, as intended. Simulated vehicles that
often leave within minutes after charging have energy for only two thirds of
their distance, so that their months cannot be compared: a trip right after a
charge cannot be separated from it (ENE-26.5).

### J Statistics views (0.5.1)

Implementation specification: [`docs/spec-0.5.x.md`](spec-0.5.x.md), reviewed
independently and approved by the owner on 2026-12-28 with F-83 to F-89 as
recommended.

1. API: dates of the periods before and after, drivers, distance that cannot
   be assigned (T-LOG-30).
2. Area, period, filter, loading (T-LOG-31).
3. Tiles, chart with table, all figures, groups (T-STA-04).
4. Browser check (T-LOG-32), independent review of the code.

Built in place P on 2026-12-28: `frontend/stats.js` and additions to the page.
Its tests use answers that the program computes from a simulated history of
three and a half years (`tests/test_examples.py`), not invented ones.
The independent review of the code found three faults (a share of the whole
period beside a filter, the name of a mean of one year, "No data" beside a
value) and five smaller points; all are corrected. Of 32 faults put into the
page on trial its tests find 31, the last one only changes the rounding of very
low bars.

### Corrections after first use (0.5.2)

Feedback of the owner on 2026-12-28 on the running page, checked read-only on a
copy of a backup:

| Finding | Change |
|---|---|
| The range of a trip began below 0 kWh | A trip never gains energy: ENE-24.1, PAR-54 dropped. On the copy no value changes and no conflict arises, only ranges get narrower |
| Charging efficiency above 100 % | Upper bound 100 % (ENE-28.7, ENE-38.2) |
| Wallbox charges "without a vehicle" that were none: the wallbox reported charging once more with far less than a charge needs | They count as connected (TRP-12, PAR-114). The final energy of the wallbox then also reaches the charge before, whose range it narrows |
| "Recording gap" on a charge because of a short restart | Only if longer than between two polls (TRP-11) |
| "Before" did not say which period | "Previous week", "Previous month" and so on, also in the sensors |
| "As of" in several tiles, "energy per start" not understood | Once below the tiles; "Extra per trip" (LOG-18.3, 18.4) |
| "Battery almost full" also at a charge limit of 80 % | "Full or at charge limit" |

Accepted: a trip whose display rises by two points or more, on a very long
descent, has no value but a conflict. The versions of the evaluation (6) and of
the energy (5) rise, so the first start evaluates everything again.

### Corrections after the code review (0.5.3)

Two independent reviews of 0.5.2 (reliability, security, stability, usability,
structure) found 30 faults, one of them serious, and none that speaks against
an update. All are corrected; the memory need of a full rebuild came with the
restructuring in 0.5.4.

| Area | Corrected |
|---|---|
| History import | Closing the dialog or stopping Home Assistant left the run open, and the evaluation never read what it had stored. A continued run was not read either. Matching with own recording read all observations for each value |
| Start | A full or locked disk at the start ended the recording until the next restart; a failed attempt could leave a transaction open, which blocked the next one. An error of a later setup step left the writer running |
| Clock | A clock that was wrong for a while could cost trips of the days after in bounded runs, or settle rows too early (ANA-05) |
| Context sources | A temperature or wallbox entity that was disabled and enabled again stayed unbound until a restart |
| Notices | Issues that only inform set `action_needed` and kept the notification blueprint silent for real faults; two of them never went away (OPS-02, OPS-07) |
| Dialogs | Optional wallbox values could not be cleared; the default import period was invalid a month after the installation; "Start over" renamed the data set before the last step; an entity could be chosen twice; codes instead of texts |
| Page | An open list closed with every update; no second try for the texts; 12-hour times with a leading zero, split at the end of a line; "yesterday" wrong on the day of a clock change; light form elements in the dark theme |
| Other | Digits of other scripts in an export, names typed in another Unicode form, diagnostics as a whole missing after one error, place of an error in the log |

### Restructuring (0.5.4)

No visible change, for maintenance and for long recordings:

- A rebuild reads the recording in parts (ANA-05, PAR-116). Its memory no
  longer grows with the recording: 72 MiB instead of 657 MiB for the synthetic
  year with two vehicles, 79 MiB for two years, in the same time.
- `evaluation.py` only computes; `publication.py` holds the published rows and
  `evaluator.py` the runs. Production and tests use the same run.
- `balance.py` gave its input to `balance_rows.py` and its chain to
  `balance_chain.py`.
- `panel.js` gave reading to `reading.js`, the lower bar to `bar.js`, header and
  messages to `frame.js`.
- Units, times and texts that several modules need stand in `units.py`; tests
  compare what page and program both state, and that a parameter has one value.

An independent review of all changes since 0.5.2 found seven faults, all
corrected before the release:

- Ending Home Assistant during a rebuild in parts could crash its process.
- A SoC spike held the window of every later run, which made each a rebuild in
  long recordings.
- A trip right after an outage of two hours or more lost its departure report a
  day later (already in 0.5.2).
- Another chain name after a change of the odometer entity, form fields light in
  the dark theme, the page waiting for a list closed without a choice, and a
  failed migration reported as a damaged database.

320 random synthetic recordings with outages, spikes, imports and changed
entities give the same rows at once and in parts.

### Restructuring, second part (0.5.5)

What the reviews of 0.5.2 had left open of the structure; no change of values:

- The energy balance is solved first (`balance_solve.py`, steps in one named
  order) and answered from the solution (`balance.py`), which nothing changes
  any more. Tests read the solution instead of private fields.
- The expressions for begin and end of the published rows stand in
  `published.py` only; a test forbids others. The queries themselves stay with
  their readers: each asks for other columns.
- `panel.js` gave the texts to `texts.js`, the subscription to
  `subscription.js`, focus and open lists to `focus.js`, showing the lower bar
  to `bar.js` and the tooltips to `frame.js`. Inputs, loading and storing stay
  together, because each of them decides whether the others may go on.
- `scripts/copy_texts.py` writes `translations/en.json` and names German texts
  that are missing.
- A page without a vehicle no longer counts as loading for screen readers.
- An independent review found no difference in values and none of weight on the
  page: 865 balances and a scripted story of the page gave the same as 0.5.4.

### K Driver assignment (optional)

Not started. DRV-02 allows only entries of the owner as training data and asks
for a validation separated in time. Such entries exist only after the logbook
has been in use on R for some time; a study before that could only examine
invented patterns.

### L Release 1.0

What T-GRD-01 asks for, and where it stands on 2026-12-28:

| Part | State |
|---|---|
| Restore of the database copy | Passed in place P on a copy of a regular backup with 0.5.5: the data set of 0.3.3 is recognized and migrated to schema 4, all bindings and observations are kept, a new session begins. The copy taken afterwards, put back after the loss of the file, starts without a repair issue, and `integrity_check` and `foreign_key_check` pass |
| Correction path | Passed on the same copy through the write API: drivers, assignment of all trips, change, undo, hide, note and marker. After the restore and after a rebuild every trip has its driver, the log is unchanged and the statistics are the same |
| Update | From 0.3.3 to 0.5.5 with synthetic data, on the copy and on R (2026-12-29, after a backup): schema 4, status `recording`, no repair issue |
| Missing driver, AI or cloud does not stop capture | Outages of the source are covered by T-OPS and seen in own operation; no driver and no AI is needed anywhere |
| No personal data in the repository | Checked before every commit and in CI (T-SEC-04) |
| Unattended own operation with representative use | Open: recording runs since 2026-12-12, the current functions since 2026-12-29. Open R part: T-LOG-04 |
| Specification up to date | Done with version 3.4: decisions, parameters and differences. The numbered rules, schemas and test cases stay in `spec-0.*.md` (F-90) |

The harness of the check on the copy stays outside the repository (real data).

Check on R after the update to 0.5.5 (2026-12-29, read-only): the distances and
energies of the sensors, the overview and the statistics are equal for week,
month and year, also their ranges; the sums of the logbook equal the overview;
every settled trip from before the update is unchanged; no negative energy, no
efficiency above 100 %, no conflicts; the files of the page are those of the
release. One fault: Home Assistant loads a module named `logbook` of every
integration as its platform for the logbook of Home Assistant and logged an
error at the start, without any other effect. The module is now called
`logbook_rows.py`, and a test forbids such names; released as 0.5.6 on the same day.

Check on R after the update to 0.5.7 (2026-12-30, read-only): no log entry of
the integration, no repair issue, files of the page as released, the same
equalities as above. One fault: a wallbox session took in the idle power of the
parked car hours after the charge and lost its vehicle, so its energy counted
as unassigned. The wallbox had repeated `charging` a few milliseconds before
`completed`, and the older value won within the poll. Now the last known value
of a role counts (TRP-12, algorithm version 7). Replayed with the reports of
that night, the charge has its session again.

Two more changes for 0.5.8, ordered by the owner on the same day:

- Power that the wallbox delivers to the parked car after its charge, such as
  heating before a departure, no longer counts as a session without a vehicle.
  It stands with the charge (TRP-12, ENE-28.5, 28.6; energy version 6).
- The standby energy of a period and its range do not fall below 0 (ENE-34.3).

### M Consumption at 110 km/h (0.6.0)

Wish of the owner of 2026-12-30: compare trips at different speeds, as ABRP
does. Strategy in [`base-speed.md`](base-speed.md), rules in
[`spec-0.6.md`](spec-0.6.md), approved on 2026-12-30 with F-91 to F-97; what
was found while building stands in its section 10. Backend and page are built
and come in one release. All recorded data is evaluated once more at the first
start, because the mileage readings of a trip are new in the evidence. On a copy
of a backup every trip, charge, energy and sum is the same as with 0.5.8
(T-ENE-32). Learning the additional consumption by speed per vehicle follows
once enough long trips are recorded.

Check on R after the update from 0.5.7 to 0.6.0 (2026-12-31, read-only): no log
entry of the integration, no repair issue, files of the page as released,
sensors, overview and logbook equal, no trip lost and every energy of a trip
unchanged. The corrections of 0.5.8 work there: the charge that had lost its
wallbox session has it again, the power for the parked car stands with that
charge, and no session is left without a vehicle because of it. The
conversion gives plausible values on real trips. Whether it removes the
influence of the speed can only be judged with long trips at clearly different
speeds; this part of T-ENE-32 stays open.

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
- T-OPS-04 (2026-12-13): the notification blueprint of OPS-07 imports by URL
  and its automation loads with all inputs; after a restart the start path
  ran and, with no fault, ended without a notification. Note for users: an
  automation saved in the editor goes to `automations.yaml`, which a
  configuration that keeps its automations elsewhere must include.
- T-BAK-01 (2026-12-13): a regular automatic backup taken during recording
  (its unencrypted copy on a network storage) contains `observations.db`
  without a journal file. On a local copy: `integrity_check` and
  `foreign_key_check` pass; the startup check passes with 0.1.2 and with the
  0.2 code on `main`, which migrates schema 2 to 3 without error. Started
  in-process as after a restore, with the hub entry and the registries from
  the same backup, under 0.1.2 and under 0.2: the data set is recognized as
  the expected one, all bindings stay unchanged, the session that was open in
  the backup ends `unclean`, a new session begins and records, and no repair
  issue arises. The test harness stays outside the repository (real data).

T-QAS-02 on 2026-12-26, on the data some hours before the full
`pilot_observation`: no dropped observations, no recorded gaps, all closed
sessions ended `clean`, integrity and foreign keys intact, database growth
within the estimate of R-05 (about 0.3 GB per year), status `recording`
without repair issues. One false `write_stall` for about a minute after a long
backup pause is fixed in 0.2.0. The last look at the status right before the
release was unchanged. T-SRC-08
runs on each new Home Assistant minor version (`support-matrix.md`).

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
| Phase order of the interface (LOG-01, SEC-05) | The interface no longer comes as a whole in 0.4/0.5: each function area gets its frontend stage right after its backend stage, starting with the trips and charging views after 0.2.0; the read API and its authorization (SEC-05) therefore come with stage B | Owner request of 2026-12-20: results become visible and usable as soon as they exist, and the frontend follows a released, checked backend. Adopted with version 3.4 (notes "As released") |
| Manifest (ARC-05) | `after_dependencies` lists `file_upload` and `recorder` besides `skoda` | The history import of 0.1.1 reads the Home Assistant recorder and the MyŠkoda import receives its file through `file_upload`; both must be set up first when they are used. Neither is a hard dependency, so recording starts without them |
| Short trips with a charge at once (ENE-23.5, T-ENE-02) | If a charge starts right after a trip and power is lost on the way to the battery, the energy of the trip is off by the lost power times the time to the first settled SoC. The 8 % of T-ENE-02 hold with 5 % loss if that SoC comes about 8 minutes after the start; at 12 minutes a trip of 5 km is about 10 % off | The vehicle reports no power at the battery. The trips concerned carry `start_unsettled`; sums over longer distances are hardly affected |
| Unplugging (TRP-12, ANA-05) | `disconnected_at` is kept only up to PAR-37 `consolidate_after` (24 h) after the end of the session, otherwise it is unknown | A later one is known only after the session is settled: a rebuild would give another row than the runs before. No view, sensor or balance uses the field yet |
| Unit of the odometer changed (TRP-07, F-29) | If the vehicle then stands for more than a day, the next bounded run names the chain differently from a rebuild | Not solved: no wrong distance or energy, only a run of the balance that ends there anyway (ENE-25.6) |
