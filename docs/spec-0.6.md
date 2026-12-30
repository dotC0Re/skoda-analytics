# Škoda Analytics – Implementation specification 0.6.0 (consumption at 110 km/h)

| | |
|---|---|
| **Version** | 1.0, reviewed by an independent reviewer (section 9), approved by the owner on 2026-12-30 |
| **Date** | 2026-12-30 |
| **Refines** | Stage M of `roadmap.md`; the strategy [`base-speed.md`](base-speed.md) |
| **Release** | 0.6.0: consumption of longer trips converted to 110 km/h, in the opened trip and in the statistics. No schema change; one new evaluation of all recorded data at the first start |
| **Status** | Approved on 2026-12-30: F-91 to F-95 with the strategy, F-96 and F-97 with this document. Built in place P, N and B; what was found on the way stands in section 10. Earlier stage specifications stay in force; this document adds to them and replaces only what section 7 lists. |

Two trips can only be compared if they were driven at a similar speed. This
stage answers what a trip would have consumed at 110 km/h. The consumption as
driven stays the main value and does not change.

Every rule of section 4 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Basis

| Kind | Finding | Used in |
|---|---|---|
| Observed | The vehicle is polled every 5 minutes. While driving, the mileage changes one or two polls apart (5 to 11 minutes) (`spec-0.2.md`, section 1) | ENE-42.2, 42.3 |
| Published | An Enyaq iV 80 consumed [166 Wh/km at 90 km/h and 236 Wh/km at 120 km/h](https://insideevs.com/news/506153/skoda-enyaq-iv-bjorn-range/): 11.1 kWh/100 km for each (100 km/h)². Physics with c_w 0.256, 2.6 m² (unconfirmed) and 87 % efficiency (assumed) gives 9.8 | PAR-118 |
| Tried | On an app export the consumption depends on speed for trips from about 50 km on; for shorter ones the speed improves nothing | PAR-120 |
| Simulated | The average speed of a trip is far below the speed that counts for drag: 11 km/h at 100 km without a stop, 27 km/h with one | F-94, ENE-42 |
| Simulated | If every report is taken on its own, the speed comes out up to 10 km/h too high, because a report can be some minutes old. Joined to at least 10 minutes this error disappears; joined to 20 minutes the speed is too low | ENE-42.3 |
| Simulated | A stop of 5 to 28 minutes that is not recognized lowers the speed by 7 km/h at 100 km and by 16 km/h at 50 km. If gaps of more than two polls are left out, 3 and 10 km/h remain | ENE-42.2 |
| Simulated | The limits of 42.6 contain the true speed in 84 to 92 % of the trips without a stop, and with a stop in 69 to 87 %, least at 50 km | ENE-42.6 |
| Simulated | The energy value of a trip from 50 km on misses the truth by about 1 kWh/100 km, at 150 km by 0.4. The speed is the larger uncertainty | ENE-43.4 |
| Not observed | A real trip with a known speed profile; a measured k of the own vehicle | F-96, T-ENE-32 |

The simulated trips are invented: motorway, country road and mixed, with town
at both ends, uploads of the vehicle every 4, 7 and 10 minutes.

## 2 Owner decisions

All were approved on 2026-12-30 as recommended.

| ID | Question | Decision | Affects |
|---|---|---|---|
| F-91 | Base speed | **Fixed 110 km/h**, as the reference consumption of [ABRP](https://abrp.featurebase.app/articles/3305478-reference-consumption). **Alternative:** a setting, on demand | PAR-117 |
| F-92 | Is the temperature converted as well? | **No.** **Consequence:** the value is higher in winter than the reference of ABRP, which holds for mild weather without wind | ENE-43 |
| F-93 | From which distance on? | **50 km** | PAR-120 |
| F-94 | Trips from the app export | **No converted value**, because only their average speed is known. **Consequence:** a comparison with the year before is possible only when both years were recorded by this integration | ENE-43.1 |
| F-95 | Does the speed change how energy is distributed over trips? | **No.** a(T) + b · distance stays, and no existing value changes | ENE-43.6 |
| F-96 | Is the additional consumption by speed (k) learned at once? | **Not yet.** At first 10 ± 3 applies to every vehicle; the range contains the uncertainty. **Consequence:** trips far from 110 km/h have a wide range. **Alternative:** learn it now, which nobody could check before enough long trips are recorded | PAR-118, section 8 |
| F-97 | Where is it shown? | **In the opened trip**, and in the statistics as one more figure and per driver. Neither in the closed row nor in the overview, and no sensor. **Alternative:** also as a sensor | LOG-43, LOG-44 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-102 | Only the difference in drag is added; the consumption is not multiplied by a ratio | Rolling, heating and electronics do not grow with the square of the speed. From 90 to 120 km/h the ratio of the squares gives +78 %, measured were +42 % |
| D-103 | The evaluation stores the mileage readings of a trip, not a speed | `evidence.energy` contains measured values only (ANA-08.1); another parameter then needs no new evaluation |
| D-104 | The uncertainties of energy, speed and k are added as squares; those of the speed of several trips are added plainly | Energy, speed and k have nothing to do with each other. The speeds of the trips of one vehicle do: the same upload interval, the same roads |
| D-105 | The share of a period refers to the distance of the trips from 50 km on, not to the whole distance | Short trips can never have a value; a share of the whole distance would say how much was driven far, not how much is missing |

## 4 Requirements

Speeds are in km/h and distances in km; miles are converted first. V is
PAR-117 `base_speed`.

### ENE-42 Speed of a trip for drag [TRP-07, TRP-09, ANA-08; F-94, D-103]

1. **ENE-42.1 Readings:** the `energy` evidence of a segment built from own observations or imported Home Assistant history gets `readings`: time and mileage of every accepted increase within it, in time order, the first and the last included. Quarantined values and repeated ones are not contained. A segment from a MyŠkoda trip has none. ANA-08.2 and 08.3 apply: a bounded run and a rebuild give the same readings.
2. **ENE-42.2 Steps:** a step lies between two neighbouring readings. A step longer than PAR-121 `step_max` is left out with its distance: a moving vehicle reports more often, so it contains a stop or a failed poll.
3. **ENE-42.3 Parts:** the remaining steps are joined, in time order and never across one that was left out, until a part lasts at least PAR-122 `part_min`. What is left at the end of a series joins the part before it; without one it is left out.
4. **ENE-42.4 Speed for drag** v = √(Σ d · (d / t)² / Σ d) over the parts, d and t their distance and duration. The distance before the first reading and that of the steps left out does not enter; they count as driven at this speed.
5. **ENE-42.5** There is no v if the parts contain less than PAR-123 `read_share` of the distance of the trip. A gap in the coverage alone excludes nothing: 42.2 leaves the step out, and a gap from PAR-33 `park_min` on makes the section a `combined_segment`.
6. **ENE-42.6 Uncertainty:** the true speed lies between v − (4 + 500 / D) and v + (5 + 600 / D) km/h, D the distance of the trip in km (PAR-124 `speed_error`). The lower one is at least 0.

**Why:** Drag grows with the square of the speed, so 50 km at 130 km/h and 50 km at 50 km/h consume more than 100 km at the average of both. The average speed of the whole trip hides that.
**If it fails:** without v the trip has no converted value; everything else stays.

### ENE-43 Consumption at the base speed [ENE-27; F-91 to F-96, D-102, D-104]

1. **ENE-43.1 Which trips:** a `candidate_trip` whose state is not `open` and which is not from the app export, with a consumption of ENE-27.5, both bounds of its energy, a distance of at least PAR-120 `base_min_distance` and v of at least PAR-119 `base_min_speed`. An estimate (ENE-32) is never converted.
2. **ENE-43.2 Value:** c + k · (V² − v²) / 100², c the consumption of ENE-27.5 in kWh/100 km, k PAR-118 `drag_rate`.
3. **ENE-43.3** Above V the value is lower than the consumption, below V higher, at V equal to it.
4. **ENE-43.4 Range:** the distance from the value to the lower bound is √(e² + s² + r²), and to the upper bound the same with the parts of that side:

   | Part | Lower side | Upper side |
   |---|---|---|
   | e, energy | c less the lower bound of the energy per 100 km | the upper bound less c |
   | s, speed | k · (v_hi² − v²) / 100² | k · (v² − v_lo²) / 100² |
   | r, drag rate | 3 · \|V² − v²\| / 100² (the ± of PAR-118) | the same |

   v_lo and v_hi are the limits of 42.6. The lower bound is at least 0.
5. **ENE-43.5** If one side exceeds PAR-125 `base_range_max`, the trip has no value of its own. It still counts in a sum (44.1).
6. **ENE-43.6** The converted value is a comparison. It enters no value, estimate, sum, learned coefficient or `expected` (ENE-37), and nothing that existed before 0.6.0 changes.

*Example:* 100 km with 18.0 kWh/100 km (17.0 to 19.5) and v = 85 km/h: 18.0 +
10 · (1.21 − 0.7225) = 22.9. Lower side √(1.0² + 1.99² + 1.46²) = 2.7, upper
side √(1.5² + 1.45² + 1.46²) = 2.5: 22.9 (20.2 to 25.4).

**Why:** Driver, wind, cold, load and terrain stay in the value, because they are what is to be compared.
**Consequence:** the value is no measurement at 110 km/h. In winter and with headwind it is higher, and a trip that ends higher than it began differs from the way back. Of the
trips between 50 and 70 km a large part has no value of its own because of
43.5, simulated between a tenth and more than half, most of them fast ones.

### ENE-44 Sum of several trips [ENE-30; D-104, D-105]

1. **ENE-44.1** The converted consumption of a set of trips covers those that meet 43.1, also those without a value of their own by 43.5: 100 · (sum of their energies) / (sum of their distances) + the mean of k · (V² − v²) / 100² weighted with the distance. It is never an average of the trips, but equals the mean of 43.2 weighted with the distance.
2. **ENE-44.2** Its range follows 43.4 with e from the range of ENE-30.3 for these trips, all others being other items; s = Σ (distance · s of the trip) / Σ distance; and r from the sum of the signed differences V² − v², because k is the same for all trips.
3. **ENE-44.3 Share:** the distance of these trips divided by that of all `candidate_trip` from PAR-120 on, those from the app export included. Without such a trip it is null. For a driver the denominator is the distance of their rows that belong to such a trip; a part of a split trip counts with its own distance.
4. **ENE-44.4** Without a trip that meets 43.1 there is no value, never 0. The reason is `no_long_trip` if the set contains no `candidate_trip` from PAR-120 on, otherwise `not_convertible`; both are added to STA-07.4. Unless the energy is `ready`, `energy_state` comes first. PAR-125 does not apply to a sum.

**Why:** The errors of the speed do not become smaller in a sum. The interval in
which the vehicle uploads and the kind of the trips stay the same, so they
mostly point in one direction (D-93). Simulated with 20 trips of one kind, a sum
of squares contained the truth in some cases in only 4 %, the sum of 44.2 always.

### STA-13 Figure of the statistics [STA-07, STA-09 to STA-11; F-94, F-97]

1. **STA-13.1** The statistics get the figure `converted_consumption`, basis `estimated` (E), with value and range of ENE-44 for the trips of the period, its share (44.3) and its reason. It is an allocated consumption plus an estimated term and enters no other figure (exception to STA-07.3).
2. **STA-13.2** It is compared with earlier years as the other consumptions. The reason `coverage` applies if its share is below PAR-109 `ratio_coverage`; STA-10.5 applies with the converted energy, that is value · distance / 100, and the distance of the trips it covers. A difference of this figure is never `certain`: its range does not hold always (STA-10.8, D-94). `assumed` is delivered as for `driving_consumption`.
3. **STA-13.3** It exists with every filter of STA-11.1. With one for a length below PAR-120 it has the reason `no_long_trip`. As in STA-11.4, only a row that is the whole trip counts for a driver.
4. **STA-13.4** The groups of STA-11.6 contain it for every driver and every length.
5. **STA-13.5** The sums of `overview`, the sensors and the logbook sums do not contain it. `last_trip` of `overview` delivers it as every row of `trips` (LOG-11.2); the page does not show it there.

**Consequence:** the share counts every trip from 50 km on, also those that
never get a value, such as slow country roads below 70 km/h. A driver of mostly
such trips, and a year with many trips from the export, get no comparison. No
difference is called certain.

### LOG-43 Opened trip [LOG-13, LOG-10; F-97]

1. **LOG-43.1 API:** the `energy` of a trip gets `converted`: null, or an object with `value`, `lo` and `hi` in kWh/100 km and `speed`, the v of 42.4 in km/h as a whole number. `trips` and `logbook` deliver it in the same way; `energy_version` rises by one. All other fields keep their name and meaning.
2. **LOG-43.2** The opened row shows it below the consumption: "At 110 km/h: approx. 22.9 kWh/100 km", and below it the range and "Speed that counts for drag: approx. 85 km/h". It is never called the average speed, which the vehicle displays and which is lower. With miles both speeds are in mph.
3. **LOG-43.3** Without `converted` there is no line and no reason. Most trips are short; the reason would stand in nearly every row.
4. **LOG-43.4** A row that is only a part of a trip shows none, as it shows no energy (LOG-25.3). The heading of the split trip delivers it, and the page does not show it there.

### LOG-44 Statistics on the page [LOG-39 to LOG-42; F-97]

1. **LOG-44.1** The card "Distributed by the model" gets the row "Consumption at 110 km/h" below the consumption while driving, with the line "Trips from 50 km on". It opens as the other rows (LOG-41.3), its share is "for {share} of these trips' distance". The sentence of LOG-41.2 stays; the row has the explanation of 44.5.
2. **LOG-44.2** The list of the chart (LOG-40.1) offers it in the group "Distributed by the model".
3. **LOG-44.3** The cards by driver and by length (LOG-42.1) name it in a second line below the consumption, only for groups that have it. No group is marked as best (LOG-42.3).
4. **LOG-44.4** Without a value in the period and in every year shown, the row is missing.
5. **LOG-44.5** The explanation of the figure says in two sentences what it is: "Only the air resistance is converted. Wind, cold and driving style stay in the value."

### Texts

F-36 applies: short and unambiguous.

| English | German |
|---|---|
| At {speed} | Bei {speed} |
| Speed that counts for drag: approx. {speed} | Für den Luftwiderstand zählt: ca. {speed} |
| Consumption at {speed} | Verbrauch bei {speed} |
| Trips from {distance} on | Fahrten ab {distance} |
| for {share} of these trips' distance | für {share} der Strecke dieser Fahrten |
| No trip from {distance} on (`no_long_trip`) | Keine Fahrt ab {distance} |
| No trip can be converted (`not_convertible`) | Keine Fahrt umrechenbar |
| Only the air resistance is converted. Wind, cold and driving style stay in the value. | Umgerechnet wird nur der Luftwiderstand. Wind, Kälte und Fahrweise bleiben im Wert. |

## 5 Parameters

| ID | Name | Value | Basis |
|---|---|---|---|
| PAR-117 | `base_speed` | 110 km/h | F-91 |
| PAR-118 | `drag_rate` | 10 ± 3 kWh/100 km for each (100 km/h)² | Section 1; the spread is assumed |
| PAR-119 | `base_min_speed` | 70 km/h | Assumed: below it stop-and-go counts more than drag |
| PAR-120 | `base_min_distance` | 50 km | F-93 |
| PAR-121 | `step_max` | 12.5 min | Between two and three polls of 5 minutes |
| PAR-122 | `part_min` | 9.5 min | Simulated: two polls less jitter |
| PAR-123 | `read_share` | 50 % | Assumed: more than half must be known |
| PAR-124 | `speed_error` | −(4 + 500 / D), +(5 + 600 / D) km/h | Simulated |
| PAR-125 | `base_range_max` | 5 kWh/100 km | Assumed: a wider range says nothing about a trip |

"At least", "at most" and "from … on" include the limit itself. None of them
joins the configuration hash.

## 6 Tests and order of work

The rules of section 6.1 of `spec-0.3.md` apply; `tests/test_rules.py` reads
this document as well. P, N, B and R as in
`spec-0.2.x.md` and `specification.md`.

| ID | Requirement | Test | Passed when | Fault it must reject |
|---|---|---|---|---|
| T-ENE-30 | ENE-42 | P, by hand: steps just below, at and just above PAR-121; parts just below, at and just above PAR-122; a rest at the end with and without a part before it; a share just below, at and just above PAR-123; one reading, none; one failed poll before the first increase and in the middle; quarantined jump; miles; a segment from each source; bounded run against rebuild. Simulated trips with a known speed profile, with and without a stop, from 50 to 200 km | Speeds written by hand; for each distance, over all kinds and upload intervals together: mean error at most 3 km/h without a stop; the limits of 42.6 contain the truth in at least 80 % without a stop and in at least 65 % with one | Average speed of the trip; every report on its own; a stop counted as slow driving |
| T-ENE-31 | ENE-43, ENE-44 | P, by hand: the example; v just below, at and above V; every limit just below, at and just above; each reason for no value; missing upper bound; one and several trips, also of different length and within one run. Simulated vehicles with a known energy per distance and speed, k of 7, 10 and 13. Sums of 20 trips of one kind with one fixed upload interval of 4, 7 and 10 minutes | Values by hand; all sums, estimates, coefficients and sensors equal with and without it; the true consumption at V lies in the range in at least 80 % of the trips and in at least 95 % of the sums; with k = 10 the slope of the converted values over the square of the speed is at most a quarter of that of the consumption as driven | Ratio of the squares; a mean of the trips; an uncertainty of k or of the speed that disappears in a sum |
| T-STA-10 | STA-13 | P: a period with and without long trips, with app trips only and mixed; every filter; groups; a split trip; share just below and at PAR-109; two years recorded, one recorded and one from the export | Value and mean by hand; no comparison with a year from the export; no `certain` difference; sums of the overview and sensors unchanged | A year from the export with a converted value |
| T-LOG-33 | LOG-43, LOG-44 | P and N: `shapes.json` and the examples from the real balance; trip with and without `converted`, split trip with its heading; every reason; kilometres and miles; English and German | No line without a value; texts as listed | A reason in every short trip |
| T-LOG-34 | LOG-43, LOG-44 | B: `check.html`, areas trips and statistics, 320, 390 and 1,100 pixels, light and dark, both languages | As in T-LOG-32 | – |
| T-ENE-32 | ENE-42, ENE-43 | Read-only on a copy of a backup, then on R after the update with the owner's approval | Everything that existed before is unchanged. The rest is a report without a limit: number of refused trips as a share, slope over the speed with and without conversion; aggregated statements only | – |

1. Readings in the evidence and ENE-42 as a pure module, with the simulated speed profiles (T-ENE-30). `ALGORITHM_VERSION` rises by one.
2. ENE-43 and ENE-44 (T-ENE-31); `ENERGY_VERSION` rises by one.
3. STA-13 and the API (T-STA-10).
4. Page (T-LOG-33, T-LOG-34).
5. Fault sample with the new module, independent review of the code, T-ENE-32 on a copy of a backup, README and support matrix, release 0.6.0 with the owner's approval, update on R after a current backup.

## 7 Differences

| Topic | So far | Here | Reason |
|---|---|---|---|
| Figures of a period (STA-07.1), those with a filter (STA-11.2) | Without a converted one | One more figure | F-97 |
| Evidence of a segment (ANA-08.1) | Anchors, temperature, watch | Also the readings | D-103 |
| Reasons (STA-07.4, STA-09.2) | Without these two; `coverage` for two consumptions | `no_long_trip`, `not_convertible`; `coverage` with the share of 44.3 | ENE-44.4, STA-13.2 |
| `allocated` and `estimated` never added (STA-07.3) | So | One figure consists of both and says so | STA-13.1 |
| Certain differences (STA-10.8) | By the ranges | Never for this figure | Its range does not hold always |
| Worst cases are added in sums (D-93) | Everywhere | Speed plainly; energy, speed and k as squares | D-104 |
| Groups (STA-11.6, LOG-42.1), cards of the figures (LOG-41.1) | Without it | One more value and row | F-97 |
| Speed term k_v (ENE-19) | Part of the model for the distribution | Conversion only | F-95 |
| Average speed including stops (ENE-19) | Stated as an approximation | Replaced by v of 42.4 | Section 1 |

## 8 Not in this stage

- Learning k per vehicle (F-96). Precondition: enough recorded long trips at
  different speeds; the fit then has to beat the start value on trips it has
  not seen.
- Conversion of temperature, wind or height.
- Converted values for trips from the app export (F-94).
- A setting for the base speed, a sensor, a term for speed in the distribution.

## 9 Review

An independent reviewer compared draft 0.1 with the code and the binding
documents on 2026-12-30 and simulated trips of their own. Mathematics, numbers
and the data for the readings were found right. Changed:

| Finding | Result |
|---|---|
| The error of the speed does not average out over the trips of one vehicle | ENE-44.2, D-104, T-ENE-31 |
| A difference could have been called certain although the range does not hold always | STA-13.2 |
| One failed poll would have removed a whole trip | ENE-42.5 |
| Refused single values were missing in the sums | ENE-43.5, 44.1 |
| "Speed unknown" was wrong for most reasons | ENE-44.4, texts |
| The figure mixes two bases; its name was taken; `last_trip` contains it as well | STA-13.1, 13.5, names |
| "Driven: 85 km/h" would be taken for the average speed | LOG-43.2 |
| Running trips, split trips, share of a driver undecided | ENE-43.1, 44.3, LOG-43.4 |
| Pass criteria without a number or a grouping; missing consequences and differences | Sections 4, 6 and 7 |

## 10 Found while building

The rules are to be read with it:

| Rule | Found | Done |
|---|---|---|
| ENE-43.2, 44.1 | A very fast trip with an energy far too low would get a converted value of 0 or less | Such a value is not shown: the trip has none, a sum has the reason `not_convertible` |
| ENE-44.4 | A period in which the mileage was never known has no trips either, but "No trip from 50 km on" would claim to know that | It has the reason `no_evidence`, as the distance (STA-07.4) |
| T-ENE-31 | "In at least 80 % of the trips and 95 % of the sums" did not say whether for each k. Many runs: k = 7 84 % and 99.7 %, k = 10 89 % and 100 %, k = 13 79 % and 95.7 %; the least are long country roads with k = 13, 36 % | The criterion is for the three k together. **Consequence:** for a vehicle whose true k lies at the edge of PAR-118 and which mostly drives slowly, the true value can lie outside the range. This ends with a learned k (section 8) |
| LOG-44.1 | The basis "Distributed by the model" does not say that a value was converted | The opened row says "Distributed by the model, then converted" ("Vom Modell verteilt, dann umgerechnet") |
| LOG-44.1, 44.3 | 50 km are 31.07 mi, so "from 31 mi on" was wrong. In the cards by driver and length nothing said which trips the share means | With miles one decimal. The share there begins with "Trips from 50 km on:" |

An independent review of the code on 2026-12-30 found no wrong value and no
change of an existing one. It compared the rules with an implementation of its
own on 400 random vehicles. Besides the last row of the table it led to tests
with miles, below the resolution and with one wide side.
