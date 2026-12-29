# Škoda Analytics – Implementation specification 0.3.3 (vehicle model views)

| | |
|---|---|
| **Version** | 1.0 (approved by the owner on 2026-12-27; reviewed twice by an independent reviewer, section 10); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-27 |
| **Refines** | Stage F of `roadmap.md`: ENE-21 (display), LOG-01 for the vehicle model, F-52, the model part of T-LOG-04 of `specification.md` 3.3 |
| **Release** | 0.3.3: the learned model on the page; no schema change, no new evaluation, algorithm version and energy version unchanged |
| **Status** | Binding. LOG-04 to LOG-16 stay in force; this document adds to them and replaces only what section 8 lists. |

Release 0.3.2 learns the consumption of the vehicle, notices a lasting change
and determines the charging efficiency, but only sensors and the read API show
it. This stage shows it on the page: what the vehicle uses, how sure that is,
how it developed, what temperature and distance make of it, and whether it has
changed. It learns nothing new.

Every rule of section 4 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Basis

- The model of a month rests on the sections that ended before the month
  began, at most a year back (ENE-35.5). A value of a month is therefore the
  state at its begin and not the consumption in it.
- In simulations the true coefficient lies within twice its uncertainty in 93
  to 100 % of the cases, also where the range is cut at 0.
- The energy of a trip is itself distributed with the model (ENE-35.7). Below
  5 km a comparison with what is usual mostly compares the model with itself;
  the longer the trip, the more it follows the true energy, closely from about
  30 km on (simulated).
- With a start in summer the influence of the cold stays unknown for about
  three to six months (simulated). Above 15 °C the model is flat by construction.
- Not observed: a real change, a charging efficiency from real charges.

## 2 Owner decisions

Decided by the owner on 2026-12-27, each as recommended.

| ID | Question | Recommendation | Affects |
|---|---|---|---|
| F-53 | Where does the model stand? | **In an area of its own, "Vehicle"**, between charging and data quality, without the filter for the period. **Alternative:** in the overview, which then becomes long and mixes values of a period with the state of today | LOG-18 |
| F-54 | How is the influence of temperature and distance shown? | **As a chart of the usual consumption over the temperature, one line each for trips of 5, 10 and 30 km**, with a table like the other chart. **Consequence:** it appears only after the vehicle has been driven in the cold, and shows only the effect of the start. A higher consumption per km in the cold or with air conditioning is not in the model (F-49); if there is one, long trips in the cold are shown too low. **Alternative:** the energy per start over the temperature, as ENE-21 has it: closer to the model, but hard to relate to a trip | LOG-18.7 |
| F-55 | Where does a changed consumption appear? | **In the area "Vehicle", and for 60 days after its detection also at the top of the overview.** No notification and no repair issue (F-52). **Consequence:** a false report is just as visible. Simulated, they concern less than 1 % to about 4 % of the vehicles within two years, with strong shared influences such as weather up to 26 %; a loss of capacity looks the same. **Alternative:** only in the area "Vehicle", where a change is easily missed | LOG-18.6, LOG-19.3 |
| F-56 | Does a trip show what is usual? | **In the opened row, beside its own energy, from 5 km on**, without a mark or a judgement: a single trip deviates by about 30 % for reasons the model does not know. **Consequence:** the energy of a trip is distributed with the same model, so trips look more usual than they were, short ones most of all. **Alternative:** not at all, or a mark on closed rows, which would be on many trips without a reason | LOG-19.1 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-67 | The range of a coefficient and of the size of a change is the value ± twice the uncertainty, written "probably between … and …". The API delivers it. If both bounds are written alike, there is no range | Unlike the ranges of energies, which are exact limits, it is statistical and holds in about 95 % of the cases. One standard error, as in the attributes of the sensor, would be left by the truth in about a third |
| D-68 | A coefficient that is `uncertain` has no number on the page | The sensor has none either (ANA-10.1). The number would mostly be the start value |
| D-69 | Curve, limits and minimum numbers come from the API; the page contains none of them, except how many months it draws (PAR-98) and the conversion of `cold` to 10 °C (LOG-18.4) | One place for the formula and the parameters; the page computes nothing (LOG-11) |
| D-70 | The curve covers only temperatures at which the vehicle was driven, and has no range | Outside of them the straight line is an assumption. The uncertainty stands at the coefficients; three overlapping bands would hide the lines |
| D-71 | Energies per start have two decimal places, and the increase in the cold is given per 10 °C | One decimal place would show most of them as 0.0 or 0.1 (exception to D-59); per °C even two would hide the range |
| D-72 | A change is not marked in the chart over the months | The months follow a change only after it was detected and the basis began anew. A mark at its begin would stand before a step that comes months later |

## 4 Requirements

### LOG-17 Read API [LOG-04, LOG-05, LOG-16; D-67, D-69, D-70]

1. **LOG-17.1** In `model`, `base`, `start` and `cold` of every month get `lo` and `hi`: value ± twice the uncertainty, `lo` at least 0. A change gets `size_lo` and `size_hi` in the same way, without the limit at 0; they are null if the size is unknown.
2. **LOG-17.2** `model` gets `capacity` (kWh), `cold_limit` (PAR-81), `intervals_needed` (PAR-85) and, in `charging`, `charges_needed` (PAR-92). `charging` is null without a wallbox role.
3. **LOG-17.3** `model` gets `temperature_missing`: true if the basis of the current model has at least PAR-85 intervals, but fewer than PAR-85 with a temperature for all their trips.
4. **LOG-17.4** `model` gets `curve`: one entry per distance of PAR-96 with `distance` in km and `points`, each with `temperature` in °C and `consumption` in kWh/100 km. A point is the expected energy (ENE-35.1) of a trip with one start by the model of the current month, divided by the distance.
5. **LOG-17.5** The temperatures of the curve are the multiples of 5 °C from the lowest to the highest temperature of a single trip in the basis of the current model, both included. Intervals left out by ENE-35.5 do not count.
6. **LOG-17.6** `curve` is null unless `base`, `start` and `cold` are `learned` and there are at least two temperatures, one of them below PAR-81.
7. **LOG-17.7** `overview` gets `change`: the newest change (fields as in `model`) if it was detected at most PAR-97 before the request, otherwise null. It does not depend on the chosen period.
8. **LOG-17.8** Unless the state of the energy is `ready`, every field of this requirement is null. All other fields keep their name, meaning and rounding.

**If it fails:** as LOG-11: without energy the rest of the page stays as it is.

### LOG-18 Area "Vehicle" [LOG-08, LOG-09, ENE-21; F-53 to F-55, D-67 to D-72]

1. **LOG-18.1** The page has a fifth area `vehicle` between `charges` and `quality`. It asks the command `model` for the vehicle alone, without a period, and shows no filter. On a narrow screen the row of areas scrolls; the current one is visible after every rendering.
2. **LOG-18.2** The area shows, in this order: tiles for base consumption, energy per start, charging efficiency and battery capacity; changed consumption; usual consumption; base consumption over time. Unless the state of the energy is `ready`, one card takes the place of all this and names it, as in LOG-12.7.
3. **LOG-18.3 Base consumption** shows value and range in kWh/100 km, "plus extra per trip" and the number of measurements (`intervals`). Once below the tiles stands "Consumption as of" the first day of the current month in the time zone of Home Assistant. If it is `uncertain`, it shows a dash and "Not known yet" in place of value and range, and with fewer than `intervals_needed` measurements "{count} of {needed} measurements" instead of the number alone.
4. **LOG-18.4 Extra per trip** (the energy per start) shows value and range in kWh at `cold_limit` or warmer, as further lines what is added per 10 °C colder, with its range. The page multiplies value and bounds of `cold` by 10; this is its only conversion. Each of the two is replaced on its own if it is `uncertain`, the increase with "Below" the limit before the reason: by "Too few trips with outdoor temperature" with `temperature_missing`, otherwise by "Not known yet". If both are `uncertain`, the reason stands once.
5. **LOG-18.5 Charging efficiency** shows value and range in percent, the capacity it was computed with, the number of charges and the wallbox energy for 100 %. With too few charges it shows only a dash and "{count} of {needed} charges". With `capacity_doubtful` it says "Check battery capacity" as a warning. Its range is written as in LOG-11.4, because it consists of limits (ENE-38.2). Without a wallbox role the tile is missing. **Battery capacity** shows the entered value and where it is entered.
6. **LOG-18.6 Changed consumption:** a card with all changes, the newest first: "Higher consumption" or "Lower consumption" with "since" the day of the begin; the size as a signed whole percentage with its range; and "Detected on" the day of detection. If the size is unknown, it says "Size not known yet". A size or bound that rounds to 0 has no sign; a range that contains 0 is shown as it is. Dates include the year. The card names no cause (ENE-36.6). It also says whether changes are looked for: with `examined` "No change found" or, after a known one, "No further change found"; without it "Currently not checked", and with `temperature_missing` also "Too few trips with outdoor temperature".
7. **LOG-18.7 Usual consumption:** a card with a line chart, temperature on the horizontal axis, one line per distance, and a table instead on request. Each line is named at its cold end; names that would overlap are moved apart in the order of the distances, and the lines also differ by their dashes. With `curve` null it says "Not known yet", or "Too few trips with outdoor temperature" with `temperature_missing`.
8. **LOG-18.8 Base consumption over time:** a card with the last PAR-98 months, each as a point with its range as a vertical line, and a table instead on request. A month without a `learned` base consumption is a gap in the chart and a dash in the table, never 0. The card says that a value is the state on the first of the month and does not contain the extra per trip. With one month with a value there is only the table; without one it says "Not known yet".
9. **LOG-18.9** The vertical axis of both charts begins at the last multiple of its step at or below the lowest number shown, bounds included, and ends at the first one at or above the highest. The step is at least 1 kWh/100 km, there are at most four steps, and the axis has at least one. Each of the two cards switches between chart and table on its own.
10. **LOG-18.10** Charts can be read with the keyboard and by a screen reader like the one of LOG-08. In the chart over the temperature one target per temperature names all distances; in the one over the months one per month names value and range or "Not known yet".

### LOG-19 Trips and overview [LOG-12, LOG-13, ENE-37; F-55, F-56]

1. **LOG-19.1** The opened row of a trip with a value and at least PAR-62 `trip_min_distance` shows below its energy the line "Usual" with the expected energy as "approx. … kWh". Otherwise, or without an expected energy, the line is missing. It never stands beside an estimate: that would be two guesses side by side. The API decides: it delivers `expected` as before, and the page takes the limit from the presence of `consumption`, which ENE-27.5 ties to the same distance.
2. **LOG-19.2** The line has no judgement and no mark, also not on the closed row. The text of the flag `implausible` changes to "Consumption hardly plausible", because it means the fixed limits of PAR-63 and not a deviation from "Usual".
3. **LOG-19.3** If `change` of the overview is not null, a card at the top of the overview shows direction, begin, size and day of detection as LOG-18.6 does, without whether changes are looked for, and a button to the area "Vehicle". Otherwise there is no card.

### Texts

F-36 applies. The distances of the curve are always in km and temperatures in
°C, also if the distances of the page are in miles (as LOG-11.6).

| English | German |
|---|---|
| Vehicle | Fahrzeug |
| Base consumption | Grundverbrauch |
| plus extra per trip | zuzüglich Zuschlag je Fahrt |
| Extra per trip | Zuschlag je Fahrt |
| at {limit} or warmer | bei {limit} oder wärmer |
| + {value} per 10 °C colder | + {value} je 10 °C kälter |
| probably between {lo} and {hi} | wahrscheinlich zwischen {lo} und {hi} |
| Below {limit}: {text} | Unter {limit}: {text} |
| Consumption as of {date} | Verbrauch: Stand {date} |
| Not known yet | Noch nicht bekannt |
| {count} measurements | {count} Messungen |
| {count} of {needed} measurements | {count} von {needed} Messungen |
| {count} charges | {count} Ladevorgänge |
| {count} of {needed} charges | {count} von {needed} Ladevorgängen |
| With {capacity} usable capacity | Bei {capacity} nutzbarer Kapazität |
| From the wallbox for 100%: {value} | Aus der Wallbox für 100 %: {value} |
| Check battery capacity | Akkukapazität prüfen |
| Usable battery capacity | Nutzbare Akkukapazität |
| Too few trips with outdoor temperature | Zu wenige Fahrten mit Außentemperatur |
| Changed consumption | Geänderter Verbrauch |
| Higher consumption since {date} | Höherer Verbrauch seit {date} |
| Lower consumption since {date} | Niedrigerer Verbrauch seit {date} |
| Detected on {date} | Erkannt am {date} |
| Size not known yet | Höhe noch nicht bekannt |
| No change found | Keine Änderung erkannt |
| No further change found | Keine weitere Änderung erkannt |
| Currently not checked | Derzeit nicht geprüft |
| Usual consumption | Üblicher Verbrauch |
| kWh/100 km by outdoor temperature and distance | kWh/100 km nach Außentemperatur und Strecke |
| Outdoor temperature | Außentemperatur |
| Line chart of the usual consumption | Liniendiagramm des üblichen Verbrauchs |
| Chart of the base consumption per month | Diagramm des Grundverbrauchs je Monat |
| Base consumption over time | Grundverbrauch im Verlauf |
| As of the 1st, from up to 12 months before | Stand am Monatsersten, aus bis zu 12 Monaten davor |
| Usual | Üblich |
| Consumption hardly plausible | Verbrauch kaum plausibel |
| Restart Home Assistant | Home Assistant neu starten |

The attribute "Sections used" ("Genutzte Abschnitte") of the sensor for the
base consumption becomes "Measurements used" ("Genutzte Messungen"): one
quantity has one name.

## 5 Parameters

| ID | Name | Value | Basis |
|---|---|---|---|
| PAR-96 | `curve_distances` | 5, 10 and 30 km | Assumed: errand, short and longer trip |
| PAR-97 | `change_shown` | 60 days | Simulated: the size is known 14 to 20 days after the detection in the median, after 31 days at most |
| PAR-98 | `history_shown` | 36 months, in the page | About 7 pixels per month at a width of 320; three winters |

"At most" and "at least" include the limit itself. None of them joins the
configuration hash.

## 6 Tests

The rules of section 6.1 of `spec-0.3.md` apply; `tests/test_rules.py` reads
this document as well once it is implemented. P, N and B as in
`spec-0.2.x.md`.

| ID | Requirement | Test | Passed when | Fault it must reject |
|---|---|---|---|---|
| T-LOG-18 | LOG-17 | P: vehicle with known a, g and b: points against values computed by hand; coldest and warmest trip on, just below and just above a multiple of 5 °C; a section whose trips differ in temperature; a colder trip older than PAR-88, one before a change and one in an interval that is left out; each coefficient `uncertain`; warmest trip below, coldest above 15 °C; no temperature, 19 and 20 intervals with one; bounds below 0; change 59, 60 and 61 days old; two changes; size unknown; no wallbox role; 4 and 5 charges; every state of the energy; two vehicles | Curve equals the expected energy of a trip of the same distance and temperature; answers equal the sensors; `shapes.json` extended | Limits from the means of sections or from trips outside the basis; a flat curve while the cold is unknown; the change of another vehicle |
| T-LOG-19 | LOG-18, LOG-19 | N: every combination of `learned` and `uncertain`; 19 and 20 intervals; `examined` with no, one and two changes; size known, unknown, −0.4 %, range over 0; months with gaps, none, one, 36 and 37; Berlin time at the begin of a month; an answer with other limits than those of today; all numbers equal, also exactly on a step; one card switched to its table; accessible names; trips of 4.9 and 5 km with value, estimate and neither, each with and without an expected energy; examples from answers of the read API. P: writes the accepted fields of `COMMANDS` to a file, like `shapes.json` | Exactly the lines named by the rule, in its order; the lines that must not appear are asserted too; every text in both languages | The number of an uncertain coefficient; "No change found" without `examined`; a gap as 0; "Usual" beside an estimate; limits written into the page; the previous month as the date |
| T-LOG-20 | LOG-09, LOG-18, LOG-19 | B: `check.html` with the fifth area: English and German, light and dark, 320, 390 and 1,100 pixels; learned, partly learned and nothing learned; no influence of the cold; without wallbox, temperature and capacity; two vehicles; keyboard; refresh; the simulated backend refuses every field that `COMMANDS` does not accept | As T-LOG-09; the names of the lines do not overlap; the current area is visible, also after a refresh | A period in the request for the model |
| T-LOG-04 (model part) | LOG-17 to LOG-19 | R, read-only, with the owner's approval after the update: the page against the sensors | Equal | – |

## 7 Order of implementation

1. API with T-LOG-18; for the limits of the curve the model also keeps the lowest and highest temperature of its basis.
2. Area "Vehicle" with T-LOG-19, then trips and overview.
3. T-LOG-20 in a browser, independent review of the code.
4. README, support matrix, release 0.3.3 with the owner's approval.
5. Update on R with the owner's approval after a current backup, then T-LOG-04 (model part).

By decision of the owner the implementation started before 0.3.2 was checked
on R (T-ENE-27). A fault found there is corrected in 0.3.3 as well.

## 8 Differences

| Topic | So far | Here | Reason |
|---|---|---|---|
| Areas of the page (LOG-08) | Four | Five | F-53 |
| Curves (ENE-21) | P_aux(T) and c_start(T) with support points | Usual consumption over the temperature for three distances | F-54; there is no P_aux (F-49), and c_start(T) is contained in it |
| Coefficients (ENE-21) | Heating power, standby loss | Not shown | Not learned (F-49, F-50) |
| History (ENE-21) | Every coefficient across stored revisions | The base consumption, one model per month | D-61; the energy per start changes with the season in which it was learned rather than with the vehicle |
| Wording of a range (F-45, LOG-11.4) | "between … and …" | "probably between … and …" for learned values | D-67 |
| Decimal places (D-59) | One for all energies | Two for the energy per start | D-71 |
| `charging` of `model` (LOG-16.1) | Always an object | Null without a wallbox role | LOG-17.2 |
| Text of `implausible` (LOG-13.3) | Unusual consumption | Consumption hardly plausible | LOG-19.2 |
| Frontend stage without evaluation logic (`roadmap.md`) | None | The API evaluates the learned relation at given points | The page would otherwise contain the formula (D-69) |

## 9 Not in this stage

- Causes of a change and event markers: with the logbook (stage G).
- Energy or consumption per day, month or season: statistics (stage J).
- Entering anything on the page: read-only until 0.4.

## 10 Review

An independent reviewer compared draft 0.1 with the code and the binding
specifications on 2026-12-27, with simulations of their own.

| Finding | Change |
|---|---|
| Flat curve although the influence of the cold is only unknown | LOG-17.6 |
| Names of the lines overlap at the warm end | LOG-18.7 |
| Increase per °C hidden by rounding, its range missing | LOG-18.4, D-71 |
| "All data" was wrong, the date of the values missing | LOG-18.3, LOG-18.8 |
| The energy of a trip depends on the model it is compared with | F-56, LOG-19.1 |
| "Usual" next to "Unusual consumption" | LOG-19.2 |
| Consequences missing: consumption per km in the cold, false reports | F-54, F-55 |
| Two kinds of range with the same words | D-67 |
| Efficiency without the capacity it depends on | LOG-18.5 |
| Without an outdoor temperature "not known yet" forever | LOG-17.3 |
| Unnamed changes of the API, undefined cases, format of the size | LOG-17.5, 17.8, 18.1, 18.6, 18.8, 18.9, section 8 |
| Mark of a change before the step in the chart | D-72: no mark |
| Faults that no test would find | Section 6 |
| Texts; scrolling row of areas; number of keyboard stops; order of the cards | Texts, LOG-18.1, 18.2, 18.10 |

The same reviewer checked draft 0.2 and found the structure right. Changed:

| Finding | Change |
|---|---|
| Comparison of trips from 10 km on described as better than it is | Section 1, F-56 |
| Without a temperature the energy per start is never known either | LOG-18.4 |
| Conversion to 10 °C assigned to nobody; two counts at once | LOG-18.3 to 18.5, D-69 |
| Overview without `examined`; axis without a height | LOG-19.3, LOG-18.9 |
| Figures, dates, texts, place of a test | Sections 1, 2 and 6, texts |

Clarified while building, without a change of the approved content:

| Case left open | Rule |
|---|---|
| Energy per start known, its increase in the cold not: "Not known yet" would not say what | LOG-18.4: "Below 15 °C: …"; both unknown: the reason once |
| Both bounds of a learned value rounded alike | D-67: no range |
| After an update the new page runs against the old program until Home Assistant restarts; `model` then has no `curve` | LOG-18.2: one card "Restart Home Assistant" |
| Seen on R: "Outdoor temperature missing" reads as if no sensor were set up, although it is recorded and only the older trips have none | Text "Too few trips with outdoor temperature" (LOG-18.4, 18.6, 18.7) |
