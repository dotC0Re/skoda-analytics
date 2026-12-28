# Škoda Analytics – Implementation specification 0.4.0 (logbook and corrections, backend)

| | |
|---|---|
| **Version** | 1.0 (approved by the owner on 2026-12-27; reviewed twice by an independent reviewer, section 10); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-27 |
| **Refines** | Stage G of `roadmap.md`: LOG-02, LOG-03, SEC-05 (write part), ENE-09 class F, ENE-11 (manual link), ENE-20 (event markers), ANA-04 for the logbook, T-LOG-01, T-LOG-02 of `specification.md` 3.3 |
| **Release** | 0.4.0: schema 4, write API, two kinds of sensors. The page stays as it is; the logbook on the page is stage H |
| **Status** | Binding. Earlier stage specifications stay in force; this document adds to them and replaces only what section 9 lists. |

Until now everything the integration shows is derived from recorded evidence.
This stage lets the owner add what no sensor knows: who drove, what a trip was
for, where one recorded trip was really two, what a charging station has
billed. None of it is mandatory, all of it can be undone, and no recorded
value is ever changed (GRD-02, GRD-05).

Every rule of section 4 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Basis

- **The key of a trip is not stable enough for a permanent entry.** D-38 names
  a chain by the evidence of its first odometer value. An import of older
  history puts an earlier value in front, and the key of every trip changes.
  The odometer values and the times of a trip stay. The key of a charge
  changes, too, when an import replaces a charge that was only inferred.
- **A later import can move the boundary between two trips** by the
  resolution of the odometer, normally 1 km, and can replace unexplained
  distance by trips. The rules of LOG-22 and LOG-23.3 were tried on simulated
  trips, many of them 1 km long: with boundaries moved by at most 1 km every
  trip kept exactly its own driver, also with times that a later import made
  narrower and for trips seen in a single report. With merged trips as well,
  at most 2 km of a trip belonged to somebody else or to nobody.
- **Tyre change (simulated**, 100 vehicles per case, each case with 1 and with
  2 trips a day, 60 and 120 days after a change). Compared is the error of the expected
  energy of all trips of the following 30 days together:

  | True behaviour of the vehicle | Marker ignored | Basis begins anew | One more coefficient for winter tyres |
  |---|---|---|---|
  | Winter tyres 5 % more | 1.3–3.4 % | 0.9–3.0 % | 0.7–2.7 % |
  | The same, and more per km in the cold | 2.9–5.5 % | 0.9–3.3 % | 1.0–2.8 % |
  | No effect of the tyres | 0.5–1.5 % | 1.0–3.4 % | 0.7–2.2 % |
  | No effect, but more per km in the cold | 1.1–3.0 % | 1.0–3.2 % | 0.8–2.7 % |

  If the basis begins anew, the energy per start or the influence of the cold
  is unknown for months, with one trip a day mostly longer than four.
- **A change of tyres looks like a changed consumption (simulated**, 200
  vehicles per case, two years). Reported as a change (ENE-36) without a
  marker: 2 to 9 % of the vehicles with 5 % more energy per km, up to 46 %
  if the cold adds to it, 9 to 77 % with 10 % more. With the additional
  coefficient: at most 5 %. A real increase of 15 % soon after the change of
  tyres was found all the same (tried with 2 trips a day only).
- **What needs correcting (observed, aggregated):** imported app journeys
  often contain stops, so a split is useful. Neighbouring trips with a short
  pause between them, which one would want to join, practically do not occur.
  Unexplained distance is an exception. Charges away from home from the
  import have only a SoC gain and no energy value.
- **Not observed:** two people correcting at the same time, a receipt of a
  charging station, a tyre change.

## 2 Owner decisions

Decided by the owner on 2026-12-27, each as recommended.

| ID | Question | Recommendation | Affects |
|---|---|---|---|
| F-57 | Who may enter and correct? | **Administrators only**, as for reading. This narrows F-34, which announced rights for other users with 0.4. **Consequence:** another person cannot assign their own trips. **Alternative:** selected users per vehicle; needs rights for reading as well | SEC-07 |
| F-58 | What is a driver? | **A name of its own, entered in the integration**, without a link to a Home Assistant person or user. **Consequence:** nobody is assigned automatically. The name appears only in the logbook, never in sensors or diagnostics. **Alternative:** choose from the persons of Home Assistant, which ties the logbook to their tracking | LOG-21 |
| F-59 | Default driver and reminders? | **Neither.** A trip without an entry stays "not assigned"; many trips can be assigned in one step. **Consequence:** such a step can only be undone as a whole, and no longer once one of its trips was changed. Suggestions are the optional stage K. **Alternative:** a default driver per vehicle, shown as a guess and never counted | LOG-23 |
| F-60 | Split and join trips? | **Split only.** The parts have distance and driver; the energy stays with the whole trip. **Consequence:** two recorded trips cannot be shown as one. **Alternative:** joining as well, for a case that has practically not been observed | LOG-25 |
| F-61 | What can a manual trip be? | **An explanation of unexplained distance**: part or all of it, with times. **Consequence:** the known distance never changes and nothing counts twice, but a trip outside the recorded odometer values cannot be entered. If the trip is recorded later after all, for example by an import, the recorded one replaces it. **Alternative:** free trips, which then need sums of their own | LOG-26 |
| F-62 | Do corrections change existing sensors and sums? | **No**, except energy after a receipt, a wallbox link or a tyre change. Splitting, hiding and manual trips change only the logbook. **Consequence:** the number of trips in the logbook can differ from the sensor. **Alternative:** corrected values everywhere; long-term statistics of Home Assistant would then jump | LOG-20.5, ANA-11 |
| F-63 | What does a tyre change do? | **Winter tyres get a consumption of their own** (section 1). **Consequence:** every change must be entered, otherwise the model mixes both, as today, and can report a changed consumption. The base consumption jumps on the day of the change. After the very first change it is unknown for one to two months, until enough trips on the new tyres exist; from the second year on both are known. Software update and workshop visit are only notes beside a detected change. **Alternative:** all markers only as notes | ENE-39 |
| F-64 | What does the energy from a receipt do? | **It narrows the energy of a charge that was found**, like the wallbox. If it contradicts the SoC, it is shown but not used. **Consequence:** a charge that was not found cannot be entered, and for several stops inside one app journey the sum of all receipts is needed. **Alternative:** only as a note | ENE-40 |
| F-65 | From when do trips count as "not assigned"? | **From the earliest trip with a driver on.** Without an entry the sensors stay unknown. **Consequence:** whoever assigns one trip from years ago gets all later ones as open. **Alternative:** a start date as a setting | ANA-11 |
| F-66 | What happens if a new evaluation merges trips of different drivers? | **The merged trip shows "several drivers" and counts as not assigned**; all entries are kept, and a split settles it. This happens only when an import adds or replaces evidence. **Alternative:** the driver of the longer part | LOG-23.3 |
| F-67 | Show several trips as one journey, as the app does? | **Not now.** F-20 planned this view for the logbook; own trips end at every parking of half an hour, and shorter pauses do not separate them. **Alternative:** a view that groups the trips of a day | – |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-73 | The log of the commands is the only stored truth. The state of the corrections is folded from it and kept in memory | A stored state could contradict the log. ANA-02 asks for versions with entry time; the log has them by itself |
| D-74 | Corrections lie over the published rows when these are read or the energy is computed. The evaluation does not know them | The evaluation stays replaceable (D-34) and gives the same rows with and without corrections. An energy entry needs only the recomputation that a new capacity already uses (ENE-31.3) |
| D-75 | An entry for a trip belongs to an interval of the odometer with its times, not to a row or a key as D-38 intended for LOG-03 | Section 1. Split and merge on recalculation need no special case: the entry stays on its kilometres |
| D-76 | The expected state is the number of the last command on the same field of the same row, not the revision of the read API | The revision changes with every run, at least every PAR-47; every entry would then fail for no reason |
| D-77 | Names of drivers are not in the log and have no history | A name is the only personal data here that can be renamed or deleted; one place is enough to do it (SEC-04) |
| D-78 | The logbook is a new read command; `trips` and `charges` keep their answers | The page of 0.3.3 keeps working unchanged until stage H |
| D-79 | The energy of a split trip is not distributed to its parts | A distribution would be an estimate beside a value (ENE-27). For statistics per driver, stage I decides |
| D-80 | The answer to a repeated command contains only what is stored: its number and new IDs, not the state of the rows | The rows can have changed since, and their opaque names do not survive a restart. The page reads them again anyway |
| D-81 | A receipt is always energy delivered by the station. "Battery" as a place of measurement (ENE-09) is not offered | Receipts show nothing else, and a value from the car's display uses the car's own capacity |
| D-82 | Whether an entry belongs to a row is decided by distance first and by time where at most 1 km is in question | Distance alone gives the driver of a trip of 1 km to its neighbour as soon as a boundary moves; time alone fails with uncertain times |

## 4 Requirements

### LOG-20 Commands [LOG-03, ANA-02, GRD-05; D-73, D-74, D-80]

1. **LOG-20.1** Every entry is a command with `command_id` (UUID chosen by the client), kind, vehicle, targets with expected states, and fields. Stored with it: a rising number, the time of entry (UTC) and the ID of the user.
2. **LOG-20.2** A command is stored completely in one transaction or not at all. Success is reported only after the commit.
3. **LOG-20.3 Repetition:** the first check of a command is its `command_id`. If it is known with the same content (the message without the number of the connection), nothing is stored and the answer is the number and the new IDs of the first time, also after a restart and also if the state has changed since. With other content it fails with `command_reused`.
4. **LOG-20.4** No command changes or deletes an observation, an imported row, a row of the evaluation or an earlier command.
5. **LOG-20.5** The published rows are identical with and without corrections. The values of all sensors that existed before 0.4.0 are identical, too, except the energies named in ENE-39 to ENE-41.
6. **LOG-20.6** Kinds and targets, all of one vehicle:

   | Kind | Target | Number |
   |---|---|---|
   | `assign`, `hide`, `restore` | Row of the logbook | 1 to PAR-101 `command_items`, no row twice |
   | `note`, `split` | Row of the logbook | 1 |
   | `manual_trip` | Unexplained distance | 1 |
   | `remove_split`, `remove_manual_trip` | The split or the manual trip, by the number of the command that made it | 1 |
   | `receipt` | Charge; an energy of none removes it | 1 |
   | `link` | Wallbox session, and a charge or none, or "automatic" to remove it | 1 |
   | `marker`, `change_marker`, `remove_marker` | None, or the marker by the number of the command that made it | 0 or 1 |
   | `undo` | A command | 1 |
   | `create_driver`, `rename_driver`, `set_driver_active` | None, or a driver; no vehicle | 0 or 1 |

7. **LOG-20.7** After `timeout`, `paused`, `no_writer`, `failed` (the database refused) or a lost connection, the client cannot know whether the command was stored. Repeating it with the same `command_id` gives the answer (20.3) and never stores it twice.

### LOG-21 Drivers [LOG-02; F-58, D-77]

1. **LOG-21.1** A driver has a random, permanent ID, a name of 1 to PAR-102 `name_max` characters without surrounding spaces, and is active or inactive.
2. **LOG-21.2** Two active drivers cannot have the same name, compared without regard to case (`name_taken`).
3. **LOG-21.3** Create, rename, deactivate and reactivate carry a `command_id` (20.3) and the expected change number of the driver; another number fails with `conflict`.
4. **LOG-21.4** An inactive driver keeps all trips and cannot be assigned to further ones (`driver_inactive`). There is no deletion; `offline-deletion.md` describes it.

### LOG-22 Place of an entry [LOG-03; D-75]

1. **LOG-22.1 Rows of the logbook** are made in this order: published trips and combined segments; manual trips in the unexplained segments (LOG-26); splits of both (LOG-25, applied by LOG-25.5). Drivers, notes and hiding apply to the resulting rows. The remaining unexplained distance is a row of its own without fields.
2. **LOG-22.2** An entry stores vehicle, unit, odometer interval and time of the row it was made for. The time of an ended row goes from `start_hi` to `end_hi`, or to `start_hi` if that is later; it can be a single instant.
3. **LOG-22.3** Rows come into question if vehicle and unit are the same, the odometer intervals overlap or touch, and the times overlap or touch after the entry's time was widened by PAR-100 `anchor_time` at both ends. A row drops out if a row of another chain covers some of the same kilometres and is nearer in time to the entry (distance between the times, then between the two `start_hi`).
4. **LOG-22.4** The entry **belongs** to such a row if the odometer intervals overlap by more than PAR-99 `anchor_shift`, or if they overlap at all and the times overlap or touch. If no row fulfils this, only those rows count whose both ends are at most `anchor_shift` from the ends of the entry or that contain it completely; of these it belongs to the one nearest in time, if equal to the one with the larger overlap, then the nearer `start_hi`, then the earlier one.
5. **LOG-22.5** On one row an entry reaches as far as its interval and the row overlap; without an overlap it stands for the kilometre of the row nearest to it. A later entry replaces an earlier one of the same field as far as it reaches. If at most `anchor_shift` of the earlier one remains and something of it was replaced, it is replaced completely.
6. **LOG-22.6** An entry that belongs to no row, and that no later one for the same row has replaced, is `orphaned`: it is kept, counts nowhere and is listed (LOG-28.4). It applies again as soon as a row fits.
7. **LOG-22.7** An entry for a charge or a wallbox session stores its evidence key and its widest times. It applies to the charge or session with this key; if there is none, to the only one that overlaps it in time; otherwise it is `orphaned`. If several receipts or several links of different commands land on one charge in this way, none of them is used and all are listed.

**Why:** the cases of LOG-03 follow from these rules:

| Case on recalculation | Result |
|---|---|
| Unchanged, or boundary moved by at most `anchor_shift` | The entry stays with its trip, also for trips of 1 km |
| Boundary moved further | The trip that got larger is `mixed` |
| Trip divided | One entry over all parts; each part names the driver with the mark `wider_entry` |
| Trips merged, same driver for all | Assigned |
| Trips merged, different drivers, or more than `anchor_shift` without one | `mixed`: no driver, counted as not assigned; all entries are kept |
| Trip has become unexplained distance | `orphaned` |

### LOG-23 Assignment and note [LOG-02; F-59, F-66]

1. **LOG-23.1** `assign` sets one active driver for all its rows, or removes the assignment ("none").
2. **LOG-23.2** `note` sets a text of at most PAR-103 `note_max` characters; an empty text removes it. Control characters other than line breaks are rejected.
3. **LOG-23.3** Only entries that belong to a row and are not replaced count; "none" replaces and does not count itself. The driver of a row is `open` without such an entry. It is `assigned` if all of them name the same driver and of the row at most `anchor_shift` is uncovered at each end and at most `anchor_shift` in total between them. Otherwise it is `mixed`.
4. **LOG-23.4** If several notes count for a row, all are delivered in the order of their kilometres.
5. **LOG-23.5** Only ended rows can be targets (`not_ended`), and not unexplained distance except for `manual_trip`.

### LOG-24 Expected state, conflict, undo [LOG-03; D-76]

1. **LOG-24.1** Every row carries an opaque `target` (from vehicle, unit, interval and times) and for each field the number of the last command that concerns it, undo included; 0 if there is none. This number never falls.
2. **LOG-24.2** If no row has this `target` any more, the command fails with `outdated`. A new evaluation run that leaves the row as it was does not matter; after a restart every page has to be read again first.
3. **LOG-24.3** If the number of the same field differs, it fails with `conflict`. A change of another field of the same row is no conflict.
4. **LOG-24.4** `outdated` and `conflict` are ordinary answers with `stored` false. They name the targets concerned; for `conflict` with their present state, for `outdated` with the rows that now overlap them, if the client can know them (its vehicle). Of a command with several targets nothing is stored.
5. **LOG-24.5** Check and storage are one transaction: of two commands with the same expected state at most one is stored.
6. **LOG-24.6 Undo** makes a command ineffective: the state is then the same as without it. It fails with `conflict` if a later effective command other than an undo concerns the same field of one of its rows, charges, sessions, markers or splits.
7. **LOG-24.7** An undo is checked like a new command: if the resulting state breaks LOG-25.1, LOG-26.2, ENE-39.1 or ENE-41.2, nothing is stored and it fails with the code of this rule. An undo can itself be undone under the same conditions. Commands of LOG-21 have no undo.
8. **LOG-24.8** Entries on the parts of a split or on a manual trip do not prevent its undo or removal. They stay and follow LOG-22.

### LOG-25 Split [LOG-02; F-60, D-79]

1. **LOG-25.1** `split` divides one row at a whole number of km or mi strictly inside it (`outside`), optionally with a time within the bounds of the row.
2. **LOG-25.2** The logbook shows the parts instead of the row. Their distances add up to its distance (to 0.001). Without a time, or if the time lies outside later bounds, the end of the first and the start of the second part have the bounds of the whole row.
3. **LOG-25.3** The parts have no energy (`reason` `split`); the energy of the whole trip is delivered once, for the group.
4. **LOG-25.4** Several splits of one row are possible, in any order.
5. **LOG-25.5** A split stores its row like an entry and applies only to a row to which it belongs by LOG-22.3 and 22.4 and strictly inside which its value lies. It has no effect if the evaluation itself has divided the trip at most `anchor_shift` away. A boundary at most `anchor_shift` from one of those the row had when it was split does not count as such a division.

### LOG-26 Manual trip [LOG-02, TRP-01; F-61]

1. **LOG-26.1** `manual_trip` names whole km or mi, at least 1, inside one unexplained segment, and a start and an end with start < end, both within the bounds of the segment (`outside`). A missing lower bound of its start is the end of the segment before; without one there is no limit.
2. **LOG-26.2** Manual trips of one segment overlap neither in distance nor in time, and their times rise with the odometer (`overlap`).
3. **LOG-26.3** The logbook shows it with the class `confirmed_manual` and the rest of the segment as unexplained. Together they have exactly the distance of the segment.
4. **LOG-26.4** It only ever takes distance that is still unexplained: what a recorded trip covers later belongs to that one alone, whatever the entered times are. Recorded trips of another chain count for this only if they come into question by LOG-22.3 for the unexplained segment it was made for. If parts in several places remain, it keeps the longest. With less than 1 km or mi it is `superseded`, no longer shown and listed (LOG-28.4).
5. **LOG-26.5** Its driver and note follow LOG-22. A manual trip has no energy and never enters the learned model.

### LOG-27 Hide [LOG-03]

1. **LOG-27.1** `hide` and `restore` set the field "hidden" of rows. The logbook leaves hidden rows out unless asked for them, and always delivers their number and distance per day.
2. **LOG-27.2** A row is hidden if at least one `hide` counts for it and these cover it as in LOG-23.3. A row that is partly hidden is visible.
3. **LOG-27.3** Distances, energies and the sensors of ANA-11 contain hidden rows.

### LOG-28 Logbook, reading [LOG-02, LOG-05]

1. **LOG-28.1** `logbook` delivers the rows of a period by days like `trips`, each with driver, notes, states and origin (`recorded`, `split`, `manual`). Optional filters: one driver, `open` including `mixed`, hidden ones.
2. **LOG-28.2** The revision (LOG-05) also contains the number of the last command, so a list that is read in pages never mixes two states. After every stored command the subscription announces a publication.
3. **LOG-28.3** `corrections` delivers the commands of a vehicle, latest first, in pages: kind, time, name of the user (empty if the user no longer exists), targets, whether effective and whether it can be undone.
4. **LOG-28.4** It also delivers all entries that are `orphaned` or `superseded`, all rows that are `mixed` and all receipts that are not used (ENE-40.4, ENE-40.6). They demand nothing: no repair issue, no notification (GRD-02).
5. **LOG-28.5** `charge_entries` delivers the charges and wallbox sessions of a period with `target`, the numbers of LOG-24.1 for `receipt` and `link`, the receipt and the manual link; sessions without a charge are included.
6. **LOG-28.6** `drivers` delivers all drivers with state and change number, `markers` the event markers of a vehicle.

### LOG-29 Codes [LOG-04]

1. **LOG-29.1** Ordinary answers with `stored` false: `outdated`, `conflict`.
2. **LOG-29.2** Errors with a fixed text, nothing stored or unclear only where LOG-20.7 says so:

   | Code | Meaning |
   |---|---|
   | `unauthorized`, `not_loaded`, `paused`, `no_writer`, `timeout` | As in LOG-04 |
   | `failed` | The database refused |
   | `invalid_format` | Wrong type, length, number of targets, whole number or value beyond a limit of section 5 |
   | `not_found` | Vehicle not configured; driver, command, marker, split or manual trip unknown or already removed; undo of a driver command or of an ineffective one |
   | `command_reused` | LOG-20.3 |
   | `name_taken`, `driver_inactive` | LOG-21 |
   | `not_ended` | LOG-23.5 |
   | `not_allowed` | Kind and target do not fit: unexplained distance except for `manual_trip`, an imported charge for `link` |
   | `outside` | Value or time outside its bounds: LOG-25.1, LOG-26.1, ENE-39.1, ENE-41.2 |
   | `overlap` | LOG-26.2, ENE-39.1, ENE-41.2 |

### SEC-07 Write access [SEC-02, SEC-05; F-57]

1. **SEC-07.1** Every write command checks on the server that the user of the connection is active and an administrator, at the time of the command and again in the transaction. A missing user grants nothing.
2. **SEC-07.2** The vehicle must be configured (`not_found`); a target of another vehicle fails with `outdated` without any statement about it.
3. **SEC-07.3** Types, lengths, numbers of targets and finite numbers are checked before the transaction; SQL has parameters only. Error texts are fixed and do not repeat the input.
4. **SEC-07.4** Names, notes, user IDs and contents of commands never appear in states, attributes, events on the bus, diagnostics or the integration's own loggers. Diagnostics contain only the number of commands per kind and of entries per state. The README says that the debug log of Home Assistant's WebSocket component contains names and notes, too (LOG-04).
5. **SEC-07.5** There are no Home Assistant actions (services) for writing.
6. **SEC-07.6** A command that meets a confirmed backup pause fails with `paused`, without a writer with `no_writer`, instead of waiting; a command that has not begun by then is never stored. The same holds after `timeout`; one that is already running can still be stored (LOG-20.7). During an import or a rebuild, commands work on the published rows.

### ENE-39 Event markers [ENE-20; F-63]

1. **ENE-39.1** A marker has a vehicle, a kind (`tyres_summer`, `tyres_winter`, `software`, `workshop`), a time not in the future (`outside`) and optionally a note. Two tyre markers of a vehicle cannot have the same time (`overlap`).
2. **ENE-39.2** From a marker `tyres_winter` until the next `tyres_summer` the vehicle has winter tyres; a trip counts by its `start_hi`, exactly at the marker already with the new ones. Before the first tyre marker it has the other kind.
3. **ENE-39.3** Without a tyre marker every value is exactly that of 0.3; the fit then has three coefficients as before.
4. **ENE-39.4** With one, the fit (ENE-35.3) has a fourth coefficient d: energy per km added by winter tyres, start value 0 ± PAR-104 `tyre_prior_spread`; the scatter is divided by n − 4. d may be negative. The rules for negative a and g are applied first, with d in the fit. If then b or b + d is not above 0, it is repeated without d, and d is 0 ± PAR-104.
5. **ENE-39.5** If the basis of a month has trips with one kind of tyres only, the three coefficients are fitted as before and b is that of this kind. For the other kind the same value holds, its variance increased by PAR-104².
6. **ENE-39.6** Every use of the energy per km takes that of the tyres of the trip: expected energy, its state (a trip has one only if the value for its tyres is `learned`), start distance and the search for changes. In the distribution (ENE-27.2) and in the estimate (ENE-32.2) the distance of a trip is multiplied by the energy per km of its tyres divided by b, and its start distance is the energy of its start divided by b.
7. **ENE-39.7** Base consumption, uncertainty, state and usual curve of a month (sensor, `model`, `trips`) are those of the tyres at its end, for the running month those of now.
8. **ENE-39.8** The size of a detected change (ENE-36.5) compares the energies per km for the same tyres: those with the larger distance in the new basis. A tyre marker does not begin a new basis.
9. **ENE-39.9** `software` and `workshop` change no value.

**If it fails:** after the first tyre change the base consumption is unknown
until the new kind is learned, simulated from the second month on with two
trips a day and mostly from the second or third with one. Energies are
distributed and estimated meanwhile as if d were 0.

### ENE-40 Energy from a receipt [ENE-09, class F; F-64, D-81]

1. **ENE-40.1** A receipt E belongs to one published, ended charge: above 0 and at most PAR-105 `receipt_max`. A new one for the same charge replaces the old one. For a charge that stands for several stops of an imported journey, E is their sum.
2. **ENE-40.2** The energy into the battery lies between η_lo · max(0, E − PAR-70) and η_hi · (E + PAR-70), with η from PAR-64 for AC, from PAR-106 `eta_dc` for DC, and for an unknown type from the lower limit of the one to the upper limit of the other.
3. **ENE-40.3** This range is intersected with those from SoC and wallbox and takes part in the balance at the place of the wallbox energy (ENE-28).
4. **ENE-40.4 Conflict:** if the balance has a contradiction (ENE-29) or an empty intersection, it is tried in this order whether it disappears: without the receipts of the series concerned, without its wallbox energies (ENE-29.4), without both. The first one that solves it applies; what was left out is not used, all other values stay, and the charges concerned carry `source_conflict`. Only if none solves it ENE-29.2 follows.
5. **ENE-40.5** For a hidden charge (ENE-25.4) a receipt or a manual link is the proof that was missing: its energy has the range of 40.2 or of the wallbox instead of the open one, and this charge no longer makes the trips beside it `charging_possible`.
6. **ENE-40.6** A receipt for an imported charge that does not count beside recorded ones (ENE-25.5) is not used and is listed.
7. **ENE-40.7** The source of a value that a receipt has narrowed contains `receipt`. The charging efficiency (ENE-38) never uses a receipt.

### ENE-41 Manual link of the wallbox [ENE-11]

1. **ENE-41.1** `link` ties a wallbox session to one recorded or hidden charge of a vehicle, or to none ("another vehicle"). An imported charge cannot be linked (ENE-28.8). It takes precedence over every automatic link of this session and of this charge, also a later one. A new link of the same session replaces the old one.
2. **ENE-41.2** Session and charge must overlap in time, both with their widest times and the tolerance of the automatic link (TRP-12) (`outside`). A charge that another session is linked to by hand cannot be linked (`overlap`).
3. **ENE-41.3** It affects assigned and unassigned wallbox energy, the energy of the charge, the efficiency and the number of sessions without a charge in the data quality. Times and place of the charge stay those of the evaluation.

### ANA-11 Sensors of the logbook [ANA-04; F-65]

1. **ANA-11.1 Assigned distance (%)** per vehicle for month, year and total: distance of the `assigned` rows divided by the distance of all rows of the logbook, unexplained and hidden ones included. Counted are the rows from the start of the earliest `assigned` one on, in the period of their own `start_hi`, and only those in the unit of the newest segment, as for the existing sensors.
2. **ANA-11.2 Trips without driver** per vehicle: number of ended rows from the same start on that are `open` or `mixed`, unexplained distance not included.
3. **ANA-11.3** Without an `assigned` row, both are unknown, never 0 (ANA-04). A period without distance is unknown.
4. **ANA-11.4** The sensors for month and year are disabled at first. All change right after a command, without a new evaluation run.

### DBS-10 Schema 4 [TRP-06, SEC-04; D-73, D-77]

1. **DBS-10.1** The migration adds permanent tables and changes no other; it follows the rules of TRP-06 (one transaction, rollback, `migrated_to_4`, reminder of a backup). 0.3.x refuses the migrated data set.
2. **DBS-10.2** A rebuild, an import and a new algorithm version leave these tables untouched.
3. **DBS-10.3** `digest` is keyed with a random value of the data set (`meta` key `digest_key`), because a plain hash of a name could be guessed. An empty digest fits no content.
4. **DBS-10.4** `offline-deletion.md` removes the corrections of a vehicle with it, before the vehicle itself, and gets two further paths: the name of a driver (replaced by a neutral one, the assignments stay) and all notes. Both empty the digests of the commands concerned. The path for location data points out that notes are not searched.

```sql
CREATE TABLE driver (
  driver_id  TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  active     INTEGER NOT NULL CHECK (active IN (0,1)),
  change_no  INTEGER NOT NULL REFERENCES correction
) STRICT;

CREATE TABLE correction (
  command_no INTEGER PRIMARY KEY AUTOINCREMENT,
  command_id TEXT NOT NULL UNIQUE,
  kind       TEXT NOT NULL,
  vehicle_id TEXT REFERENCES vehicle,       -- NULL for drivers
  driver_id  TEXT,                          -- of assign and of driver commands
  concerns   INTEGER REFERENCES correction, -- undone, changed or removed command
  user_id    TEXT NOT NULL,
  at         INTEGER NOT NULL,
  digest     TEXT NOT NULL,                 -- of the content, for LOG-20.3
  fields     TEXT NOT NULL                  -- JSON, without names of drivers
) STRICT;

CREATE TABLE correction_target (
  command_no INTEGER NOT NULL REFERENCES correction,
  item       INTEGER NOT NULL,
  role       TEXT NOT NULL CHECK (role IN ('row','charge','session')),
  unit TEXT, odo_lo REAL, odo_hi REAL,      -- row
  evidence_key TEXT,                        -- charge or session
  at_lo INTEGER, at_hi INTEGER,
  PRIMARY KEY (command_no, item)
) STRICT;

-- Offline deletion of a vehicle, before its other data
DELETE FROM correction_target WHERE command_no IN
  (SELECT command_no FROM correction WHERE vehicle_id = 'VEHICLE_ID');
DELETE FROM correction WHERE vehicle_id = 'VEHICLE_ID';
```

## 5 Parameters

| ID | Name | Value | Basis |
|---|---|---|---|
| PAR-99 | `anchor_shift` | 1 km or mi | Resolution of the odometer |
| PAR-100 | `anchor_time` | 24 h | Assumption: later evidence moves the times of a trip by less. Chains with the same odometer values are told apart by LOG-22.3 |
| PAR-101 | `command_items` | 500 | Limits one transaction |
| PAR-102 | `name_max` | 50 characters | Assumption |
| PAR-103 | `note_max` | 500 characters | Assumption |
| PAR-104 | `tyre_prior_spread` | 0.02 kWh/km | Section 1; about a tenth of the usual consumption |
| PAR-105 | `receipt_max` | 300 kWh | Above any charge of a car; with several stops on one journey normally as well |
| PAR-107 | `command_page` | 50 commands | Assumption; one page of `corrections` |
| PAR-106 | `eta_dc` | 0.90–1.00 | Assumption; the losses of the station are normally not billed. Checked with the first receipts |

## 6 Tests

Place P unless stated. All data is synthetic. "Limits" means just below, at
and just above.

| ID | Covers | Check | Expectation | Must not happen |
|---|---|---|---|---|
| T-LOG-21 | LOG-20, DBS-10.2 | Every kind of command with the smallest and the largest number of targets and one more; the same again, at once, after a restart and after a later change; same ID with other content; failure at each statement and at the commit; answer lost by a pause right after the commit; rebuild and import afterwards | One command, the first number; all or nothing; state equal after a restart | A changed row outside the new tables |
| T-LOG-01 | LOG-22, LOG-23.1, 23.3, 23.4 | Recalculation through the real evaluation: older history imported (new chain key); boundary moved by just under 1, 1 and just over 1 km, also at both ends of a 1 km trip; trip divided; trips merged with the same, different and missing drivers, 1 and 2 km without one, over several days; trip turned into unexplained distance and back; new chain right after an odometer regression; limits of PAR-100; trip seen in a single report; times made narrower by an import; app journey later covered in part by history; one trip reassigned after a moved boundary, also one of 1 km; the same driver with gaps of 1 and 2 km inside; charge replaced by an import, two charges with receipts merged by one. Then random recalculations with a known true driver per km | The table in LOG-22; no entry changes any other row than its own | A lost command; a driver for more than 3 km that nobody entered for them (1 at each end, 1 inside) |
| T-LOG-02 | LOG-24, LOG-20.3, 20.7 | Two commands with the same expected state at once; publication in between, with and without a change of the row; restart in between; other field changed; undo, undo of an undo, undo of an earlier command after an undo, undo after a later change of the same and of another field, of a command with several targets, of a split with drivers on its parts; two manual trips and two links that an undo would let collide | At most the admissible change; the named code | Last writer wins; partly stored commands; a falling number |
| T-LOG-22 | LOG-21 | Each action; same name in other case, active and inactive; 1, 50 and 51 characters; expected number wrong; inactive and unknown driver assigned | As stated | A name in the log table |
| T-LOG-23 | LOG-23.2, 23.5, LOG-25, LOG-26, LOG-27 | Note with 500 and 501 characters, line break, control character; split at, just inside and outside the ends, also 1 km from an end, with and without time, twice, later divided by the evaluation 1 and 2 km away; drivers on both parts, on one part only; split and manual trip after an odometer regression that repeats their values; manual trip over all and part of the unexplained distance, 1 km long, touching, overlapping, backwards in time, segment without a lower bound; recorded trip added later over all, 1 km and the middle of it; hidden trip merged with a visible one, 1 km beside a hidden one; running trip | Distances add up; known distance, sums and old sensors unchanged | Distance counted twice; energy on a part |
| T-LOG-24 | LOG-28, LOG-29 | Paging over a command in between; every filter; deleted user; all states listed; notice after a command; a session without a charge; every code of LOG-29; answers added to `shapes.json` | Restart by `revision_changed`; old commands of the page unchanged | A repair issue or notification |
| T-SEC-05 | SEC-07 | Every write command as administrator, as another user, inactive owner, without a user, with the right withdrawn while the job waits; other vehicle; wrong types, lengths, NaN, infinity, SQL and HTML in texts; pause, stopped writer; own debug log and diagnostics after all of it; no service registered | Refused with a fixed text, nothing stored; texts come back unchanged | Input in a log, an error, a state or diagnostics; storage after `paused` or `no_writer` of a command that had not begun |
| T-SEC-03 | DBS-10.3, DBS-10.4 | The documented paths on a copy with corrections | Data removed; `integrity_check` and foreign keys passed; the integration starts; the digest cannot be computed from the name without the key | A name or note of the deleted kind left |
| T-DBS-05 | DBS-10.1 | Migration from schema 1, 2 and 3; failure at each statement; start of an older version | As TRP-06 | A changed old table |
| T-ENE-28 | ENE-39 | Simulated vehicles as in section 1. By hand: no marker, only software; first marker summer and winter; the same kind twice; same time; future; trip just before, at and after the marker; basis with one kind only; b + d at 0; distribution between a trip on each kind; curve before and after; estimate and distribution with both kinds in one run; size of a change of 15 % shortly before and after a change of tyres | Without a tyre marker equal to 0.3 to the last bit; with 5 % effect a smaller error than without the marker; start and cold stay learned; both kinds learned in the second winter; with 5 % effect and no growth in the cold at most 5 % of the vehicles with a report within two years, with growth at most a quarter of the share without the marker; the 15 % found and their size within twice its uncertainty in at least 80 % | A basis that begins anew because of a marker; a trip judged by the wrong tyres |
| T-ENE-29 | ENE-40, ENE-41 | True energy known: receipt for AC, DC and unknown type; 0, 0.05, 300 and more than 300 kWh; journey with one and two stops, with a recorded charge beside it; receipt just inside and just outside of the SoC range; receipt that contradicts only a neighbour in the series, beside a charge with a wallbox; receipt and wallbox both wrong; hidden charge with receipt and with link; link, link to none, second link, changed link, imported charge, limits of the tolerance, automatic link that comes later; undo of each | True energy inside the range, which never gets wider; after undo exactly the values from before; sums of the wallbox and number of sessions agree | A receipt that shifts a value although it contradicts, or takes the wallbox with it; an efficiency from a receipt |
| T-ANA-09 | ANA-11 | No driver; first assignment; older trip assigned later; mixed, hidden, manual and split rows; split trip over the change of a month; start of a month; two units; restart | As stated, never above 100 %, unknown before the first assignment | 0 as a placeholder; a name in an attribute |
| T-TRP-08 | LOG-20, D-73 | Ten years with three assigned trips a day | Fold and one page of the logbook below 1 s; recording not delayed | – |
| T-LOG-25 | all | R, read-only: migration on a copy of a backup, then installation with the owner's approval; old values before and after | Old sensors and answers equal; no log entry | – |

`tests/test_rules.py`, which checks that every rule is named by a test, is
extended to this document and to the groups SEC and DBS.

## 7 Order of work

1. `test_rules.py` for this document; schema 4, migration and offline deletion (T-DBS-05, T-SEC-03).
2. Pure module `corrections.py`: fold, place of entries, states (T-LOG-01).
3. Write path with idempotency, expected state, undo, drivers, access (T-LOG-02, T-LOG-21, T-LOG-22, T-SEC-05).
4. Split, manual trip, hiding, logbook, list of corrections (T-LOG-23, T-LOG-24).
5. Sensors (T-ANA-09).
6. Receipt and link in the balance (T-ENE-29), then the tyres (T-ENE-28).
7. Independent review of the code, fault sample, README and support matrix; release with the owner's approval; update on R after a current backup.

Steps 5 and 6 do not depend on each other. If the owner wants less in 0.4.0,
step 6 can follow as 0.4.1 without a further migration.

## 8 Not in this stage

- Any change of the page, warning texts included: stage H.
- Suggestions for drivers (K), statistics per driver (I), local place names and saved filters (SHOULD in LOG-02), categories of trips, export of the logbook.
- A tax logbook: the log is traceable, but it is not protected against changes to the file.
- Cost of a charge.

## 9 Differences to earlier documents

| Topic | So far | Here | Reason |
|---|---|---|---|
| Expected revision (LOG-03) | Revision and correction state | Correction state of the field and the unchanged row | D-76 |
| Key for corrections (D-38) | Vehicle, unit, chain, odometer start | Odometer interval and times | D-75 |
| Join by hand (LOG-02) | Split and join | Split | F-60 |
| Journeys as in the app (F-20) | A view for the logbook of 0.4 | Not built | F-67 |
| Divided trip (LOG-03) | Entry spans the parts | The same, and the parts count as assigned | The entry names who drove these kilometres |
| Merged trips (LOG-03) | Only with fully confirmed evidence | At most 1 km without an entry is tolerated at each end and inside | Resolution of the odometer |
| Recorded trip over a manual one (LOG-03) | Conflict or proposal of a link | The recorded one replaces it, the manual one is listed | Nothing to decide: only one of them can have driven the distance |
| Conflict preview (LOG-02) | Preview | The answer `conflict` names the present state; the display is stage H | LOG-24.4 |
| Default driver, reminders (LOG-02) | Guess, optional | Not built | F-59 |
| Other users (F-34) | With the permissions of 0.4 | Administrators only | F-57 |
| Event markers (ENE-20, T-ENE-14) | Older data down-weighted for the coefficients concerned, faster adaptation | A coefficient of its own for winter tyres; the other markers change nothing | Section 1 |
| Manual entry (ENE-09) | With its system boundary | Only delivered by a station and for a charge that was found; `eta_dc` new | F-64, D-81 |
| Order of doubt (ENE-29.4) | The wallbox is left out first | Receipts before the wallbox | The wallbox is measured, a receipt is typed in |
| New sensors (ANA-04) | Day to total where suitable | Month, year, total | A share per day says little |
| Read API (LOG-04) | All commands are read-only | Write commands added | SEC-07 |

Found while building:

| Topic | Approved text | Now | Reason |
|---|---|---|---|
| Expected state of `undo`, `remove_split`, `remove_manual_trip` | Every target carries one (LOG-20.1) | None; LOG-24.6 and `not_found` decide | A split or manual trip can only be removed, never changed, so no second state exists |
| Links of several vehicles to one session (ENE-41.1) | Undefined | A link to a charge goes before "another vehicle"; of two charges the later link counts | Each vehicle has its own log, the wallbox is shared |
| Odometer values | Not in any answer | The rows of `logbook` carry their odometer interval | A split and a manual trip name whole kilometres |
| Refuted receipt (ENE-40.4) | If nothing solves the contradiction, ENE-29.2 follows with the receipt in the balance | It never has an effect: everything is computed again without it | Otherwise a wrong receipt could take the values of the trips beside it |
| Source `receipt` (ENE-40.7) | Only if it has narrowed the value | Whenever it takes part, like the wallbox | One meaning for all sources |
| Entry of a trip that became unexplained (LOG-22.4) | To a row whose ends are near, also without a common kilometre | Not if its own kilometres are unexplained now | The entries of a trip of 1 km would have passed to the trip of 1 km beside it |
| Manual trip after an outage (LOG-26.4) | Looked for with the time of the unexplained segment | With this and with the times entered | After an outage the segment has only its end as its time |
| `undo` in `corrections` (LOG-28.3) | Whether it can be undone | Whether the rules of LOG-24.6 allow it; `overlap` or `outside` (LOG-24.7) can still follow | Every line would need a fold of its own |
| Rows in question (LOG-22.3) | Also up to 1 km apart | Only if they overlap or touch | No entry can belong to a row that lies apart |
| Replaced entries without a row (LOG-22.6) | Listed as `orphaned` | Not listed | Nothing is lost with an entry that a later one has replaced or removed |
| Entry without a fitting row (LOG-22.4) | Always goes to the nearest row in question | Only to a row that can be the same trip | The entry of a trip that became unexplained distance would have passed to the trip before it |

## 10 Review

Before the release an independent reviewer examined the code on 2026-12-27. Six
faults were found and corrected, among them entries of a trip of 1 km that
passed to the trip beside it, a manual trip that vanished after an outage and a
replaced link that came back.

An independent reviewer compared draft 0.1 with the code and the binding
documents on 2026-12-27 and tried the rules with a model of their own.

| Finding | Result |
|---|---|
| A manual trip of 1 km, or its last km, counted twice beside a recorded one | LOG-26.4 |
| A split 1 km from an end cancelled itself | LOG-25.5 |
| Reassigning one trip after a moved boundary changed its neighbour | LOG-22.4, 22.5 rewritten and tried by simulation |
| Parts and manual trips had no place in the rules for entries | LOG-22.1 |
| The first answer could not be repeated after a restart | LOG-20.3, D-80 |
| Drivers lost by an uncertain start; both chains matched after an odometer regression; reason of PAR-100 wrong | LOG-22.2, 22.3 |
| A vanished trip was never `orphaned`; "none" and missing entries undefined | LOG-22.1, 23.3, 27.2 |
| Undo could lead to forbidden states | LOG-24.6 to 24.8 |
| Targets did not fit all commands; markers without identity | LOG-20.6, column `role` |
| `paused` does not prove that nothing was stored | LOG-20.7 |
| Base consumption unknown after the first tyre change, size of a change and other uses of b undefined | ENE-39.4 to 39.8, F-63 |
| A receipt could take the wallbox energy of another charge with it | ENE-40.4 |
| Hidden, imported and several charges | ENE-40.1, 40.5, 40.6 |
| Charge keys change with an import | LOG-22.7 |
| A share above 100 % over the change of a month | ANA-11.1 |
| A plain digest gives names away | DBS-10.3 |
| Decisions F-20 and F-34 passed over | F-57, F-67 |
| The table of the simulation mixed two cases; false reports of a change not mentioned | Section 1 |
| Further limits, codes, tests and deviations | Sections 4, 6 and 9 |

The same reviewer checked draft 0.2 on the same day, again with a model
written from the text.

| Finding | Result |
|---|---|
| Undecided whether touching times overlap; each reading broke a case | LOG-22.4, D-82; tried with exact, narrowed and single times |
| An entry without a kilometre on its row could never be replaced | LOG-22.5 |
| Imported rows have a chain of their own and dropped out | LOG-22.3 |
| Splits and manual trips had no rule after an odometer regression | LOG-25.5, LOG-26.4 |
| Gaps inside a trip counted as covered | LOG-23.3 |
| After one undo no earlier command could be undone | LOG-24.6 |
| Charges and wallbox sessions could not be named | LOG-28.5 |
| Receipt and wallbox both wrong; changed links; receipts merged by an import | ENE-40.4, ENE-41.1, 41.2, LOG-22.7 |
| Distribution with both kinds of tyres in one run | ENE-39.6 |
| Codes without a definition | LOG-29 |
| Cases of the simulation not comparable | Missing cases computed, section 1 |
