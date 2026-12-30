# Škoda Analytics – Implementation specification 0.3.x (energy views)

| | |
|---|---|
| **Version** | 1.0 (draft 0.2, revised after an independent review, section 8, and approved by the owner on 2026-12-26); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-26 |
| **Refines** | Stage D of `roadmap.md`: LOG-01 for energy, ENE-06 (output), the energy part of T-LOG-04 of `specification.md` 3.3 |
| **Release** | 0.3.1: energy on the page; no schema change, no new evaluation, algorithm version unchanged; energy version 2 (upper bound of the assigned wallbox energy, section 8) |
| **Status** | Approved. LOG-04 to LOG-09 of `spec-0.2.x.md` stay in force; this document adds to them and replaces only what section 7 lists. |

Release 0.3.0 computes the energy of trips, charges and periods and delivers
it through the read API, but the page does not show it. This stage shows
exactly these values: with their range, their origin and the reason if there
is none. It computes nothing new, apart from one correction (section 8).

Every rule of section 3 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Owner decisions

| ID | Question | Decision (2026-12-26) | Affects |
|---|---|---|---|
| F-45 | How is the uncertainty of a value written? | As words with both bounds: "between 40.1 and 43.2 kWh". **Alternative:** "± 1.5 kWh", shorter, but wrong here: the value is rarely in the middle, and for the standby consumption the bounds are very different | LOG-11 |
| F-46 | How do values and estimates of a trip differ? | A value is "approx. 2.5 kWh", like the times on the page, because it is allocated and not measured (ENE-27.4). An estimate is "approx. 7.3 kWh estimated", never without that word, with the reason why there is no value in the opened row. In the overview the estimate stands beside the sum and is not added to it. **Consequence:** the estimates of the rows do not add up to that of the overview, because a trip with a change of the display that is too small shows an estimate, but counts in the sum with its allocated value (ENE-27.3) | LOG-11, LOG-12, LOG-13 |
| F-47 | A chart of the energy or consumption per day? | Not in this stage. On many days the car drives too little for a consumption (less than 20 km), and energy belongs to several days at once. Charts for energy come with the statistics (stage J, 0.5.x). **Alternative:** the consumption per month in the year view | LOG-12 |

## 2 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-58 | The API gets only values that the energy computation already has: the state of the energy, the energy of the last trip and the two wallbox sums of the installation | The page must be able to say why there is no energy; the sums exist only as a sensor so far |
| D-59 | Energies, consumption and bounds always have one decimal place, shares and efficiency none | "52.0" next to "41.3" reads as equally exact; a second decimal place would suggest an accuracy that no value has |
| D-60 | The range is always taken from the answer, never derived from flags or from the value | The bounds are exact (ENE-26.3) and not symmetrical |

## 3 Requirements

### LOG-11 Read API and numbers [LOG-05, LOG-10; F-45, F-46, D-58 to D-60]

1. **LOG-11.1** `overview`, `trips`, `charges` and the field `energy` of `quality` get `energy_state`: `capacity_missing` without a capacity, otherwise `ready` if the published run has energy for the vehicle, otherwise `unavailable` (the computation failed or has not finished). Unless it is `ready`, every `energy` of a period, trip or charge is null, also right after the capacity was removed and before the new computation.
2. **LOG-11.2** `last_trip` of `overview` gets the field `energy` with the fields of a row of `trips`.
3. **LOG-11.3** `energy` of `quality` gets `unassigned` (wallbox energy without a vehicle, ENE-28.5) and `outside` (ENE-28.6), both for the installation; they need no capacity. `unassigned` is null without a wallbox role or without energy of the published run, otherwise an object with `lo` and `hi`, each null if unknown. `outside` is null if it is unknown.
4. **LOG-11.4** A range is written as "between … and …", with one known bound as "at least …" or "at most …". All comparisons are made after rounding: if both bounds are equal, one number is written; if they also equal the value, and without a known bound, there is no text.
5. **LOG-11.5** A missing value is a dash in a tile and "unknown" in a row; it is never 0 and never blank. A value of 0 is "0.0"; a negative number that rounds to 0 has no sign.
6. **LOG-11.6** Energies are in kWh and consumption in kWh/100 km, also if the distances are in miles.
7. **LOG-11.7** Every reason, flag, method and source of LOG-10 has a text in both languages. The page shows a value it does not know by its key instead of failing.

**If it fails:** with `energy` null everything else on the page stays as in 0.2.x.

### LOG-12 Overview [LOG-08; ENE-30, ENE-34]

1. **LOG-12.1** Below the four tiles of LOG-08, and below the note about entries in another unit, stands the heading "Energy" with four tiles: consumption, driving energy, energy into the battery, standby consumption. Each shows the value of the period and its range. Energy counts trips in every unit; the note therefore belongs to the distances only.
2. **LOG-12.2 Consumption** also shows for which share of the distance it stands and the value of the previous period under its name ("Previous week", "Previous month", "Previous year"), or that it has none. If there is driving energy and a distance, but no consumption, it says "Too little distance with energy" (ENE-30.5).
3. **LOG-12.3 Driving energy** also shows for which share of the distance it stands and, if they are not 0.0 after rounding, the estimate for the other trips and the unexplained energy. Without a value it shows the reason, if the API names one, no share, and the estimate without the words "other trips", because it then covers all trips (ENE-32.4).
4. **LOG-12.4 Energy into battery** also shows the number of charges without a value, if there are any, and as "Wallbox in total" the wallbox energy of all assigned charges, also of those without a value. If the energy of one of them is unknown, it is "at least" the others (ENE-28.5).
5. **LOG-12.5 Standby consumption** also shows for which share of the parked time it stands, but only with a value.
6. **LOG-12.6** `provisional`, `assumed_uncharged` and `start_unsettled` stand below the tiles as marks, because every sum that contains them carries them (ENE-23.5, ENE-25.2). A period has no other flags.
7. **LOG-12.7** Unless the state is `ready`, one card takes the place of the tiles and names it. For `capacity_missing` it says where to enter the capacity.
8. **LOG-12.8** The last trip shows its energy as a row of LOG-13 does, with the mark of LOG-13.3.
9. **LOG-12.9** A tile that has neither a value nor a bound nor any other line says "No data".

### LOG-13 Trips [LOG-08; ENE-27, ENE-32]

1. **LOG-13.1** A row shows energy and consumption above the battery level, with one "approx." in front (F-46); without a value the estimate, without an estimate "Energy unknown".
2. **LOG-13.2** The opened row shows the energy, or the estimate or "unknown" with the reason; the range, unless it only says "at least 0"; the consumption, if there is one; what the value is based on (`method`); and the flags as notes. For a running trip the reason is always "in progress".
3. **LOG-13.3** `implausible` is also a mark on the closed row. The other flags are not, because they concern many rows (all trips from the MyŠkoda export are assumed, F-41) and would hide the marks that matter; "approx." stands for them.
4. **LOG-13.4** A running trip can have an estimate for the distance so far; the mark "in progress" of LOG-08 belongs to it.
5. **LOG-13.5** An `unallocated` segment is treated in the same way. It never shows an estimate or a consumption, because the API delivers none.
6. **LOG-13.6** Unless the state is `ready`, no row has a line for energy, and one line above the list names the state. The same applies to charging.

### LOG-14 Charging [LOG-08; ENE-28]

1. **LOG-14.1** A row shows the energy into the battery with "approx." below the gain, or "Energy unknown".
2. **LOG-14.2** The opened row shows the energy into the battery, or "unknown" with the reason; its range; the source; the wallbox energy as a range; the charging efficiency as a range; what the parked car drew on the cable after the charge (`on_cable`, ENE-28.5), if anything; and the flags as notes, except `charge_bridged`, because the reason already says it.
3. **LOG-14.3** Three reasons have a text of their own, because the general one would be wrong for a charge: a running charge "in progress", a hidden charge "Charge not observed", and an imported public charge with a range "Only the gain is known".
4. **LOG-14.4** Wallbox energy and energy into the battery have different names in every place; the page adds neither to the other and never shows one in place of the other (ENE-28.8). A charge without assigned wallbox energy shows no line for it, not 0.
5. **LOG-14.5** With `source_conflict` both ranges stay visible, and the note names the contradiction (ENE-29.4).

### LOG-15 Data quality [LOG-08; ENE-28.5, ENE-28.6, ENE-29.5]

1. **LOG-15.1** A card "Energy", marked "All data" because the filter does not apply to it, shows: the share of the distance with energy for which no charging in between is assumed; the number of contradictions in the battery level and between battery and wallbox; the wallbox energy without a vehicle; and the wallbox energy between charges as "at least", because pairs without counter values are missing in it.
2. **LOG-15.2** A quantity that the API delivers as null has no line. `unassigned` without a known bound is "unknown".
3. **LOG-15.3** Unless the state is `ready`, the card names it, for `capacity_missing` with where to enter the capacity; the lines for the wallbox stay.
4. **LOG-15.4** During a pause or without the writer the card names that as the other cards do, in place of `unavailable`; a missing capacity is named as well.

### Texts

Examples; F-36 applies to all of them.

| English | German |
|---|---|
| between {lo} and {hi} | zwischen {lo} und {hi} |
| approx. {value} estimated | ca. {value} geschätzt |
| Other trips: approx. {value} estimated | Weitere Fahrten: ca. {value} geschätzt |
| for {share} of the distance | für {share} der Strecke |
| Too little distance with energy | Zu wenig Strecke mit Energiewert |
| Wallbox in total: {value} | Wallbox gesamt: {value} |
| Assumed: not charged in between | Annahme: dazwischen nicht geladen |
| Battery level hardly changed | Akkustand kaum verändert |
| Share of several trips | Anteil an mehreren Fahrten |
| Unusual consumption | Ungewöhnlicher Verbrauch |
| Only the gain is known | Nur Anstieg bekannt |
| No charging assumed, share of the distance with energy | Annahme „nicht geladen“, Anteil der Strecke mit Energiewert |
| Wallbox energy between charges | Wallbox-Energie zwischen den Ladevorgängen |
| Battery capacity missing | Akkukapazität fehlt |

## 4 Tests

The rules of section 6.1 of `spec-0.3.md` apply, also the naming of every rule
(`tests/test_rules.py` reads this document as well). P, N and B as in
`spec-0.2.x.md`.

| ID | Requirement | Test | Passed when | Fault it must reject |
|---|---|---|---|---|
| T-LOG-13 | LOG-11.1 to 11.3 | P: all states of the energy: no capacity, capacity just entered and just removed, failed computation, energy of another run; no wallbox role; a session without a vehicle with known and with unknown energy | The sums equal those of the sensors, and there is energy exactly when the sensors show it; `shapes.json` extended | `ready` with the energy of another run; energy without a capacity; 0 instead of null; a session of unknown energy like an installation without a wallbox |
| T-LOG-14 | LOG-11.4 to 11.7 | N: table of all combinations of value and bounds, also equal only after rounding, negative, −0.04, −0.06 and 0; both languages; miles. P: the texts against `REASONS`, `FLAGS`, methods and sources of the code | The text of the table; no key without a text and no text without a key | A symmetrical "±"; "-0.0"; a missing bound as 0 |
| T-LOG-15 | LOG-12 to LOG-15 | N: the view functions with one example for every reason, flag, method, source and state, with a small stand-in for the DOM; running, hidden and public charges, a running trip, an empty period, a period just below and at the distance for a consumption. The examples come from answers of the read API in the Python tests, not from invented ones | Exactly the lines named by the rule, in its order; the lines that must not appear are asserted too | An estimate added to the sum; an estimate without the word; wallbox energy named as energy into the battery |
| T-LOG-16 | LOG-08, LOG-09, LOG-12 to LOG-15 | B: `check.html` with energy in all areas: English and German, light and dark, 320, 390 and 1,100 pixels, a month and a year, without capacity, sparse and no data, two vehicles, HTML characters, pause, refresh with open rows | As T-LOG-09 | – |
| T-LOG-04 (energy part) | LOG-12 to LOG-15 | R, read-only, with the owner's approval after the update: the values of the page against the sensors of the same period | Equal | – |

## 5 Order of implementation

1. API with T-LOG-13.
2. Numbers and texts with T-LOG-14.
3. The four areas with T-LOG-15 and T-LOG-16.
4. README and support matrix, release 0.3.1 with the owner's approval.
5. Update on R with the owner's approval after a current backup, then T-LOG-04 (energy part). 0.3.0 and 0.3.1 can be installed in one step; the check of the values on R (stage C) then belongs to the same step.

## 6 Not in this stage

- Charts and comparisons of energy (F-47): stage J.
- The vehicle model, its coefficients and the temperature: stage F.
- Entering the capacity on the page: the page stays read-only until 0.4.
- Cost, photovoltaics, charging loss as a value of its own (ENE-06).

## 7 Differences

| Topic | So far | Here | Reason |
|---|---|---|---|
| Energy on the page (LOG-08 of `spec-0.2.x.md`) | Not mentioned before 0.3 | Shown | Stage D |
| Start of a stage (`roadmap.md`) | After the backend stage has been checked on R | Built before; the check of 0.3.0 on R is still open | The owner continues with the roadmap and installs later. Risk: a fault that only real data show appears after the page is built; the page computes nothing, so it would be corrected in the backend |
| Note about entries in another unit (LOG-08) | Below the tiles | Between the distances and the energy | Energy contains them, the distances do not |

## 8 Review

An independent reviewer compared draft 0.1 with the code and the binding
specifications on 2026-12-26.

| Finding | Result |
|---|---|
| `start_unsettled` was not shown for a period | LOG-12.6 |
| Wallbox energy of unknown amount could not be told from a missing wallbox | LOG-11.3, LOG-15.2 |
| Labels of the data quality said more than the numbers mean | LOG-15.1 |
| Energy still delivered right after the capacity was removed | LOG-11.1 |
| The reason for missing energy stood only in the overview | LOG-11.1, LOG-13.6, LOG-15.3 |
| The sum of the estimates could be read as complete and added twice | F-46, LOG-12.3 |
| Consumption without a share; wrong text for an empty period | LOG-12.2 |
| Rows looked like measurements | F-46, LOG-13.1. The assumption and "provisional" as marks on closed rows were not adopted (LOG-13.3) |
| Wrong reasons for hidden, public and running charges and trips | LOG-13.2, LOG-13.4, LOG-14.3 |
| Wallbox energy covers more charges than the energy into the battery | LOG-12.4 |
| Rounding, dash or "unknown", and a rule that contradicted the efficiency | LOG-11.4, LOG-11.5, LOG-14.4 |
| Entries in another unit are part of the energy | LOG-12.1 |
| Invented examples hid wrong reasons | T-LOG-15 |

A second independent review compared the code with this document on 2026-12-26.

| Finding | Result |
|---|---|
| hassfest accepts no "+" in the key of a text | Key renamed; `test_package.py` checks all keys |
| An opened charge could say "Contains a charge" | LOG-14.2 |
| "Wallbox in total" left out a session of unknown energy without saying so | ENE-28.5, LOG-12.4 |
| The last trip had no mark for an unusual consumption | LOG-12.8 |
| Rule and code differed during a pause | LOG-15.4 clarified |
| Faults that no test found; examples for some flags missing | Tests extended; `test_examples.py` requires every reason, flag, method and source |
