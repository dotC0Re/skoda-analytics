# Škoda Analytics – Implementation specification 0.5.1 (statistics views)

| | |
|---|---|
| **Version** | 1.0 (approved by the owner on 2026-12-28; reviewed by an independent reviewer, section 9); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-28 |
| **Refines** | Stage J of `roadmap.md`: STA-01 to STA-05 on the page, T-STA-04 of `specification.md` 3.3 |
| **Release** | 0.5.1: the statistics of 0.5.0 on the page; no schema change, no new evaluation, no new figure |
| **Status** | Binding. Earlier stage specifications stay in force; this document adds to them and replaces only what section 7 lists. |

Release 0.5.0 computes figures of a period and compares them with earlier
years, but only through the API. This stage shows them. The page computes
nothing: what can be compared, what is certain and what a mean contains stays
in 0.5.0.

Every rule of section 4 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Basis

Found in the code and with simulated data, not assumed:

- `statistics` and `statistics_parts` are two requests. A publication can lie
  between them, and a removed capacity changes `energy_state` without a new
  `revision`; then the figures and the chart would show two states.
- The answers do not name the period before and after. The page could compute
  them itself, but then the calendar rules of STA-06 would exist twice, and the
  page does not know where the records begin. They name drivers by their ID
  only, and with a filter not the distance that cannot be assigned.
- The page rebuilds all its elements on every refresh (`spec-0.4.x.md`,
  section 1). A date that is being typed would be lost, as with every input.
- On a phone (320 pixels) a month by days has less than 8 pixels per day: two
  narrow bars and a gap. A third bar for the mean does not fit.
- A mean can rest on other years for every bar, because each part and each
  figure leaves out other years (STA-10.4). One line through all bars would
  suggest one mean.
- **A day without a record has no value, not 0.** The app export names only
  days with trips. Tried with five such years: the mean of the month was 528 km,
  the means of its days added up to 1,160 km.
- A period can be cut although it is complete, if the vehicle has reported
  nothing since (STA-09.1). `all` sets a running year beside whole ones.
- `year` is the year of the first day for a range, and for the December of a
  winter another one than for the winter itself.
- Differences of the consumption are rarely certain, those of the distance
  nearly always (F-82).

## 2 Owner decisions

Decided by the owner on 2026-12-28, each as recommended.

| ID | Question | Recommendation | Affects |
|---|---|---|---|
| F-83 | Where do the statistics stand? | **In a seventh area "Statistics" between "Charging" and "Vehicle"**, with its own period. The overview stays as it is. **Consequence:** the row of areas scrolls on a phone, as announced with F-69. **Alternative:** in the overview, which would become three times as long | LOG-38 |
| F-84 | What is shown first? | **The current year with its months, compared with the same part of the last year.** A year evens out weather and holidays the most. **Consequence:** in the first days of January the page is nearly empty, and years with long journeys from the app export often have a comparison of the distance only (F-76). **Alternative:** the current month by days | LOG-38.3 |
| F-85 | Which figures stand large at the top? | **Distance, consumption with parking, energy used, energy into the battery**, each with the difference to the last year and to the mean. All others stand below. **Consequence:** against years from the app export often only the distance has a comparison; a single public charge in it is enough to exclude the energy into the battery. With own recording on both sides all four have one. **Alternative:** the number of trips instead of the energy into the battery; it has no comparison with such years either | LOG-39 |
| F-86 | How are readings and modelled figures separated? | **As two cards one below the other**: "From readings" and "Distributed by the model", each with one sentence on what it rests on. **Consequence:** two consumptions on one page, "with parking" and "while driving", each in its own card. **Alternative:** a switch that shows only one of them | LOG-41 |
| F-87 | How is a difference shown that is not certain? | **With its value and the word "uncertain"**, in the same colour. No difference is coloured green or red: more distance is neither good nor bad. **Consequence:** most differences of the consumption say "uncertain". **Alternative:** "No clear difference" without the value | LOG-39.3 |
| F-88 | What does the chart show if one side cannot be compared? | **Only the bar of the period itself**, without the year before and without the mean; the table and the short text at the bar name the reason. **Consequence:** the chart has gaps although values are known. **Alternative:** a pale bar, easily read as a fair comparison | LOG-40.4 |
| F-89 | Is a mean of earlier years shown for single days? | **No**, only from months on; days are set against the same day of the last year. **Consequence:** the mean of a week or month stands in the tiles only. **Alternative:** a mean of the days with records, which is too high (section 1) | LOG-40.5 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-97 | The API adds the dates of the period before and after, the drivers and the distance that cannot be assigned; nothing else of 0.5.0 changes | One place for the calendar, the names and the assignment (section 1) |
| D-98 | One list selects either a driver or a length | STA-11.1 allows one filter at a time; so two cannot be chosen at all |
| D-99 | The mean is a short dashed line at each bar, not one line through the chart | Section 1 |
| D-100 | The period has the colour of its kind (LOG-09: trips, charging), the year before the neutral grey of the page | The data colours are fixed and checked; the past stands back |
| D-101 | A range from–to is entered in the input of LOG-31, but nothing is stored | It keeps typed dates and the focus |

## 4 Requirements

"Compared side" is `current` with its `obstacle`; "own value" is that of
`figures` or, for a part, `figure`.

### LOG-38 Area "Statistics" [STA-01, STA-06, STA-11, STA-12; F-83, F-84, D-97, D-98, D-101]

1. **LOG-38.1 API:** the period of `statistics` gets `earlier` and `later`: the first day of the period of the same kind before and after it. `earlier` is null if the period begins at or before the first record of the vehicle, `later` if the period is not `complete`; both are null for `all` and `range`. The answer gets `drivers` as `logbook` delivers them and, with a filter, `unassigned`: the distance of STA-11.3 in the period. All other fields keep their name, meaning and rounding.
2. **LOG-38.2** The page has the area `statistics` between `charges` and `vehicle`. It reads `statistics` and, unless the kind is `range`, `statistics_parts`. Both answers shown have the same `revision` and `energy_state`; otherwise both are read again, at most three times, then the page says that it could not load.
3. **LOG-38.3 Period:** a list with "Week", "Month", "Quarter", "Season", "Year", "All years" and "From – to", at first "Year" with today. Beside it stand "Earlier" and "Later", disabled where the date is null and missing for the last two kinds. The choice is independent of the other areas and stays until the page is closed. Another kind selects the period with today.
4. **LOG-38.4 Parts:** `week` and `month` are divided into days, `quarter`, `season` and `year` into months, `all` into years.
5. **LOG-38.5 From – to:** opens an input with two dates. At first they are the last twelve months: today, and the day after the same date one year earlier. The page refuses an end before the start with "End before start" and a date that is missing or does not exist with "Enter a date". The buttons are "Show" and "Cancel"; whatever else closes the input does so without a question, because nothing is lost. "Change" opens it again. "Cancel" at the first time returns to the kind before.
6. **LOG-38.6 Filter:** a list with "All trips", every driver, "Without driver", "Below 10 km", "10 to 50 km" and "From 50 km", in miles with the limits converted. An inactive driver is marked. Drivers and "Without driver" are missing while no driver exists. A filter stays when the period changes and ends with the vehicle; for a driver that no longer exists (`not_found`) "All trips" takes its place.
7. **LOG-38.7 Names of periods:** a week by its number and its dates, a month, quarter and summer with the year, a winter with both years ("Winter 2026/27"), a range by its dates. An earlier year is named by its year (for a week the ISO year), a winter with both years, that of a range "one year earlier" or "{count} years earlier". A day of a week is named by its weekday, because its date is another one in the earlier year.
8. **LOG-38.8 Cut:** if `compared_until` lies before the end of the period, the area says "Compared until {date}, {time}", and each part to which this applies says so in its text and its row of the table. In `all` the running year is marked "so far".
9. **LOG-38.9** A publication loads the area again; period, filter, figure and opened rows stay.
10. **LOG-38.10** The states of LOG-08 apply (loading, error, paused, outdated view). If `energy_state` is not `ready`, one card with its text stands in place of all energies: their tiles, rows and columns are missing, and the list of LOG-40.1 does not offer them.
11. **LOG-38.11** Without `figures` (a period that has just begun or lies ahead) the page says "No data yet" in place of the values. The earlier years are shown as far as they are delivered.

### LOG-39 Figures at the top [STA-07, STA-10; F-85, F-87]

1. **LOG-39.1** Four tiles: `distance`, `total_consumption`, `used`, `charged`; with a filter `distance`, `trips`, `driving_consumption`, `driving`, the last two with the line "Distributed by the model". Each shows its own value with its unit and, if it has one, its range as in the overview. The consumptions are always called "Consumption with parking" and "Consumption while driving", never only "Consumption".
2. **LOG-39.2** Below stand two lines: the difference to the year before and to the mean, each in percent with the value it refers to, for example "+12% to 2025 (9,800 km)". Without `relative` the absolute difference is shown. If the compared value, rounded as shown, differs from the own one, the line begins with it.
3. **LOG-39.3** A difference that is not `certain` has the mark "uncertain". The mark is missing if the difference has no range by the nature of the figure (numbers of trips) or if both its bounds are 0. No difference has a colour or an arrow that rates it.
4. **LOG-39.4** Without a difference the line names the reason instead: that of the compared side, if it has one, otherwise with the year that of the year before. For `no_value` it is the `reason` of the figure. For a mean without any year it says "No year to compare". `before_records` applies to every figure: it stands once below the period ("2025: no data to compare", or "data incomplete, no comparison" if that year has a value), the tiles have no line for it, and "Compared until" (LOG-38.8) is missing.
5. **LOG-39.5 Mean:** from three years on it is called "Mean of {count} years", with two "Mean of 2024 and 2025", with one by its year. If its only year is the year before, the line is missing.
6. **LOG-39.6** Tiles have no difference lines for `all`.
7. **LOG-39.7** A figure without a value shows "–" and its reason. 0 is shown only if the value is 0.
8. **LOG-39.8** A share stands at the figure if it is below 100% when rounded as shown ("for 92% of the distance", "2 charges without value").

### LOG-40 Chart [STA-04, STA-06.3, LOG-08, LOG-09, LOG-18.9; F-88, F-89, D-99, D-100]

1. **LOG-40.1** One card shows one figure for all parts of the period. A list in its heading offers every compared figure in two groups, "From readings" and "Distributed by the model"; at first `distance`. The card names the group of the chosen one. If it does not exist with a filter, `distance` takes its place.
2. **LOG-40.2** Each part has two bars side by side, the year before on the left, the period on the right, with the same unit and scale, and a dashed line over both for the mean. The axis begins at 0 and covers all bars and means.
3. **LOG-40.3** The bar of the period is the compared value if the comparison of this part ends before the part, otherwise its own value. It is drawn whether the part can be compared or not.
4. **LOG-40.4** The bar of the year before and the line of the mean are drawn only if the compared side has no `obstacle`, and the bar only if the year before has none. In a part that is `future`, or a running one without an odometer value yet, nothing is drawn for the period; the earlier years are drawn if they have no obstacle of their own.
5. **LOG-40.5** Parts that are days have no mean, neither in the chart nor in its table and texts.
6. **LOG-40.6** A missing value has no bar; a value of 0 has a line on the axis.
7. **LOG-40.7** `all` shows only the bars of the years. A `range` has no chart.
8. **LOG-40.8** The legend names the period and the year before as in LOG-38.7 and "Mean of earlier years", each only if it is drawn. In a season the parts have the names of the season.
9. **LOG-40.9** Each part is one target for pointer and keyboard. It says what its row of the table says.
10. **LOG-40.10 Table:** columns for the part, the period, the year before, the difference to it and the mean. A cell contains the value, its range and its share as in LOG-39.8, the reason if there is one, also beside a value, "uncertain", and for the mean its years. A missing value is "–" with its reason.
11. **LOG-40.11** On a phone not every part is named, as in the overview; bars are at least 2 pixels wide with 1 pixel between them, also for 31 days at 320 pixels.
12. **LOG-40.12** For days the card of `used` and `total_consumption` adds "Divided by the model between two charges".

### LOG-41 All figures [STA-02, STA-03, STA-04, STA-07, STA-10; F-86]

1. **LOG-41.1** Two cards: "From readings" with `distance`, `unexplained_distance`, `trips`, `combined`, `used`, `total_consumption`, `charged`, `wallbox` and the number of charges, and "Distributed by the model" with `driving`, `driving_consumption`, `standby` and `estimated`. No figure stands in both, and nothing is added across them.
2. **LOG-41.2** Each card says in one sentence what it rests on: "Odometer, wallbox and battery level times capacity" and "Battery level distributed to trips and parking".
3. **LOG-41.3** Each figure is a row: below its name its share as in LOG-39.8 or, without a value, the reason; below its value the difference to the year before, if there is one. Why there is none is said only when it is opened. Opened, it shows range, share, "Assumed: not charged" for `assumed`, both differences, and the single years. `estimated`, `unexplained_distance` and the charges have no years (STA-09.4).
4. **LOG-41.4 Single years:** the latest first, each with its value and, if it has one, its reason. Years contained in the mean are marked. Years with `before_records` are left out.
5. **LOG-41.5** `wallbox` is named "Counted by the wallbox" and is never set against `charged` as an efficiency.
6. **LOG-41.6** The first card ends with the notes that apply: the share of the distance from the app export, the share for which it is unknown whether the vehicle was charged in between (`assumed_uncharged`; `charge_assumed_absent` adds no line of its own), and that a charge may be missing (`charge_possible`).
7. **LOG-41.7** A line at the end of the area names what all years have in common: "All years with today's battery capacity" and the versions of the evaluation and the energy computation.

### LOG-42 By driver and by length [STA-11; F-79, F-80]

1. **LOG-42.1** Without a filter two cards show the groups of STA-11.6: "By driver" and "By trip length", as a table with distance, trips, driving energy and consumption while driving, and the rest as "Unexplained". Both say "Energy distributed by the model". "By driver" is missing while no driver exists.
2. **LOG-42.2** A tap on the name of a group sets the filter to it. Combined sections ("Maybe several trips") and the rest are no buttons.
3. **LOG-42.3** Drivers stand in the order of the area "Entries", not by a figure. No difference between groups is shown, and no group is marked as best (F-80).
4. **LOG-42.4** An energy or consumption whose share is below 100% names the share.
5. **LOG-42.5** With a filter the area shows the tiles, the chart and the row of each figure that exists with it; the cards of 42.1 and all other figures are missing, not empty. If `unassigned` is above 0, a line says "{distance} not assignable".

**Consequence:** with a filter there is often no comparison: 5% of the distance
without a driver, or in sections with maybe several trips, exclude it
(STA-09.2). Whoever enters drivers since this year has none for them before the
next.

### Texts

F-36 applies; the translation files are binding (`spec-0.4.x.md`, section 7).
Texts that the page already has are used again, also for reasons.

| English | German |
|---|---|
| Statistics | Statistik |
| Quarter / Season / All years / From – to | Quartal / Jahreszeit / Alle Jahre / Von – bis |
| Spring / Summer / Autumn / Winter | Frühling / Sommer / Herbst / Winter |
| Compared until {date}, {time} | Verglichen bis {date}, {time} |
| so far | bisher |
| No data yet | Noch keine Daten |
| Consumption with parking / while driving | Verbrauch mit Stehen / beim Fahren |
| Energy used | Energie verbraucht |
| {difference} to {year} ({value}) | {difference} zu {year} ({value}) |
| one year earlier / {count} years earlier | ein Jahr davor / {count} Jahre davor |
| Mean of {count} years / Mean of {a} and {b} | Mittel aus {count} Jahren / Mittel aus {a} und {b} |
| Mean of earlier years | Mittel früherer Jahre |
| uncertain | unsicher |
| From readings | Aus Messwerten |
| Odometer, wallbox and battery level times capacity | Kilometerstand, Wallbox und Akkustand mal Kapazität |
| Distributed by the model | Vom Modell verteilt |
| Battery level distributed to trips and parking | Akkustand auf Fahrten und Standzeiten verteilt |
| Divided by the model between two charges | Zwischen zwei Ladungen vom Modell aufgeteilt |
| Counted by the wallbox | Von der Wallbox gezählt |
| By driver / By trip length | Nach Fahrer / Nach Fahrtlänge |
| {distance} not assignable | {distance} nicht zuzuordnen |
| Below 10 km / 10 to 50 km / From 50 km | Unter 10 km / 10 bis 50 km / Ab 50 km |
| No year to compare | Kein Vergleichsjahr |
| Records begin later (`before_records`) | Aufzeichnung beginnt später |
| {year}: no data to compare / data incomplete, no comparison | {year}: keine Daten zum Vergleich / Daten unvollständig, kein Vergleich |
| Other trips, estimated / All trips, estimated | Übrige Fahrten, geschätzt / Alle Fahrten, geschätzt |
| not contained in driving energy | nicht in der Fahrenergie enthalten |
| Records end earlier (`after_records`) | Aufzeichnung endet früher |
| Trip across the boundary (`boundary`) | Fahrt über die Grenze |
| Too much not assignable (`unassigned`) | Zu viel nicht zuzuordnen |
| Too few values (`coverage`) | Zu wenige Werte |
| Other unit (`other_unit`) | Andere Einheit |
| App counts trips differently (`other_source`) | App zählt Fahrten anders |
| Not in this year (`no_counterpart`) | Gibt es in dem Jahr nicht |
| No records (`no_evidence`) | Keine Aufzeichnung |
| Energy unknown (`no_energy`) | Energie unbekannt |
| No charge at the wallbox (`no_charge`) | Keine Ladung an der Wallbox |
| All years with today's battery capacity | Alle Jahre mit heutiger Akkukapazität |

## 5 Tests

The rules of section 6.1 of `spec-0.3.md` apply; `tests/test_rules.py` reads
this document as well once it is implemented. P, N and B as in
`spec-0.2.x.md`. No new parameters. The tests of the page use example answers
that the API has computed from synthetic data, not only their field names.

| ID | Requirement | Test | Passed when | Fault it must reject |
|---|---|---|---|---|
| T-LOG-30 | LOG-38.1 | P: `earlier` and `later` of every kind at the first record, one period later, in the running period and the one before; ISO years with 53 weeks, winter over the turn of the year; first record exactly at the start of a period and just after; `all`, `range`; drivers, also none and inactive ones; `unassigned` for every filter, 0 included | Dates written by hand; going back and forth returns to the same period; `distance` of all groups and the rest as in STA-11.6 | A step that skips or repeats a period; a period without any record; a name of a driver outside of `drivers` |
| T-LOG-31 | LOG-38 | N, with a simulated backend: every kind, filter and figure as a request; publication, and a capacity removed, between the two answers once and three times; publication, live state and another width with an open range input; changing area and vehicle; a driver that is gone; `not_loaded`, `timeout`, an old program without the commands; default range on 28 and 29 February and 1 March | Both answers of one state; choice kept; one pair of requests per change | Figures and chart of two states; a filter of another vehicle; two filters at once; a default range that overlaps its counterpart |
| T-STA-04 | LOG-38.7 to 38.11, LOG-39 to LOG-42 | N: every field in every value; differences certain, uncertain, 0, with both bounds 0 and without a relative one; mean of 0, 1 (the year before and another), 2, 3 and 5 years, a comparable sixth one; every reason on either side and on both, with and without a value; gap, 0 and future part; complete period of a silent vehicle; running part; `figures` null; range over the turn of the year, winter and its December, 53rd week, 29 February; shares of 99.4, 99.6 and 100%; days with the mean delivered; filter by driver and length; both energy states other than `ready`; no driver; km and mi | Exactly the lines, bars and cells named by the rule, those that must not appear asserted too; the text of a bar equals its row; every reason has a text in both languages | A pair of bars of which one side cannot be compared; a wrong name of a year; a mean of days; a bar for a missing value; a mean without its years; an uncertain difference without its mark; a modelled figure without its label; a sum across both cards |
| T-LOG-32 | LOG-09, LOG-38 to LOG-42 | B: `check.html` with seven areas: every kind, filter and figure by touch and by keyboard, range entered, chart as table, English and German, light and dark, 320, 390 and 1,100 pixels, month by days on 320 pixels, twenty drivers, long names with HTML characters | No overflow, no text over another, contrast as in LOG-09, everything reachable by keyboard, names of drivers as text | A chart that says more than its table |
| T-STA-09 | all | R, read-only, after the update with the owner's approval: the area with the real data against the sensors and the overview of the same period; no log entry | Equal | – |

## 6 Order of work

1. API with T-LOG-30; example answers for the page.
2. Area, period, filter, loading (T-LOG-31).
3. Tiles, chart with table (T-STA-04).
4. All figures, groups (T-STA-04).
5. T-LOG-32 in a browser, independent review of the code, README and support matrix, release 0.5.1 with the owner's approval, update on R after a current backup.

## 7 Differences

| Topic | So far | Here | Reason |
|---|---|---|---|
| Areas of the page (LOG-18, LOG-36.1) | Six | Seven | F-83 |
| Period of the page (LOG-08) | One for all areas with a period | An own one for the statistics | Seven kinds instead of three; F-84 |
| Two views (STA-03) | A default view and another one | Two cards on one page | F-86 |
| Mean (STA-04) | "dashed line for the respective period mean" | One dashed line per part, none for days | D-99, F-89 |
| Median, range, equally weighted yearly values (STA-04) | Optional | Only the single years | Up to ten years are a short list; more figures for the same comparison would confuse |
| Provenance and model version in tooltip and table (STA-04) | At every bar | At the figure (LOG-41.3, 41.6) and once for the area (LOG-41.7) | All bars come from one run; `statistics_parts` does not deliver the origin per part |
| Names of drivers (STA-11.8, T-STA-07) | IDs only | `statistics` delivers the list as `logbook` does; everywhere else IDs | D-97 |
| Input (LOG-31.4, 31.10) | Stores; asks before text is lost | The range input stores nothing and closes without a question | D-101 |
| Saved filters, quality filter (STA-01, LOG-02) | Named | Not in this stage | F-79 |

Found while building; the rules are to be read with it:

| Rule | Addition | Reason |
|---|---|---|
| LOG-38.8 | `all` has no line "Compared until"; its bars show the own values | Nothing is compared there |
| LOG-39.1, 41 | A distance from 100 on has no decimal place | A mean of 4,160.3 km suggests an accuracy that nobody needs |
| LOG-39.4 | If the period itself cannot be compared, one line "No comparison: {reason}" stands in place of both; if its value is missing, the reason stands there once | The same text twice in one tile |
| LOG-39.5 | For a range the mean of two years is "Mean of 2 years"; the single years are marked | Its earlier years have no names that fit into the sentence |
| LOG-40.8 | The legend and the table name the period by its year as well, for example "2030" and "2031" also for a month | The name of the period stands at the top; both names are read together |
| LOG-40.9, 40.10 | A consumption stands without its unit, which the card names above | "kWh/100 km" wrapped in every cell on a phone |
| LOG-38.6 | "Without driver" stays in the list while it is chosen, also when the last driver is gone | The list would name another filter than the one that applies |
| LOG-38.10 | If another period or filter cannot be loaded, the figures shown before disappear; if only the same ones cannot be read again, they stay | The new filter stood above the old figures |
| LOG-39.1, 40.1, 42.5 | With a driver as filter the number is called "Trips", not "Single trips" | It counts every row of the logbook (STA-11.2), also those that may be several trips |
| LOG-39.4 | A value whose period has no odometer value has the reason "No records" | "No data" stood beside a value |
| LOG-39.7 | A mean of numbers of trips has a decimal place | "0" stood there for one trip in three years |
| LOG-41.6, 42.5 | With a filter all these notes are missing | They are about the whole period, not about the driver or the length |
| LOG-41.1 | `estimated` is missing if nothing was estimated | "Energy unknown" would be wrong |
| LOG-41.1 | `estimated` is called "Other trips, estimated", without a driving energy "All trips, estimated", with the line "not contained in driving energy" (2026-12-29) | "Also estimated" did not say what was estimated |
| LOG-39.4, 41.3, 41.6 | The reason of a missing comparison stands once, not in every row; the share of the distance stands in the row; clearer notes (2026-12-29) | Seen on R: the same three lines beside every value, while nothing said that an energy covers only a part of the distance |
| LOG-41.3 | An opened figure also names its origin ("Based on") | The API delivers it; STA-04 asks for the provenance |
| LOG-42.1 | "Without driver" and "Maybe several trips" are missing without such trips | A row of zeros |

## 8 Not in this stage

- Sensors for comparisons (F-81), export and print.
- Differences between drivers (F-80), suggestions for drivers (stage K).
- A chart by driver or with several figures at once.
- Quarters as parts of a year on the page; the API can deliver them.

## 9 Review

An independent reviewer compared draft 0.1 with the code and the binding
documents on 2026-12-28 and tried the cases with synthetic data. The structure
was found right. Changed:

| Finding | Result |
|---|---|
| A bar with 40% of the energy stood beside a complete one of the year before | F-88, LOG-40.4 |
| Ranges and winters were compared "to" the wrong year; the default range had no counterpart | LOG-38.5, 38.7, 40.8 |
| Means of days add up to far more than the mean of the month | F-89, LOG-40.5 |
| The distance that cannot be assigned was not delivered | LOG-38.1 |
| Cuts of complete periods and of single parts, and the running year in "All years", were not named | LOG-38.8 |
| No rule for a period that has just begun | LOG-38.11, F-84 |
| "Measured" for energies that depend on the capacity; modelled tiles without a label | F-86, LOG-39.1, 40.1, 40.12, 41.2, 42.1 |
| State without energy undecided; removed capacity between two answers | LOG-38.10, 38.2 |
| Value with a reason, ten earlier years, content of table and bar text undecided | LOG-40.9, 40.10, 41.4 |
| "uncertain" at 0 km against 0 km; share of 99.7%; same line twice | LOG-39.3, 39.5, 39.8 |
| Consequences missing in the decisions | F-84, F-85, LOG-42 |
| Colour of charging, input that stores nothing, names in answers, missing texts, 320 pixels | D-100, D-101, section 7, texts, LOG-40.11 |

Layout, contrast, keyboard and screen reader can only be examined once the page
is built (T-LOG-32).
