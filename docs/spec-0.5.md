# Škoda Analytics – Implementation specification 0.5.0 (statistics, backend)

| | |
|---|---|
| **Version** | 1.0 (approved by the owner on 2026-12-28 with F-75 to F-82 as recommended; reviewed twice by an independent reviewer, section 10); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-28 |
| **Refines** | Stage I of `roadmap.md`: STA-01 to STA-05, the statistics per driver left open by D-79, T-STA-01 to T-STA-03 and T-ANA-03 of `specification.md` 3.3 |
| **Release** | 0.5.0: two read commands. No new schema, no new sensors, no change of the page; the views are stage J |
| **Status** | Binding for 0.5.0. Earlier stage specifications stay in force; this document adds to them and replaces only what section 9 lists. |

The overview shows one week, month or year and the one before. This stage adds
what it cannot answer: is this year different from the last one, what is usual
for this month, who drove how much. Every figure says how sure it is, and what
cannot be compared is not compared but says why.

Every rule of section 4 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Basis

- **Energy taken from the battery is known better than driving energy.** What
  the battery loses between two charges is observed. How much of it was
  driving and how much parking is a distribution by the model (ENE-27).
  Simulated with known truth, half of the range in relation to the value, for
  vehicles that charge often and rarely:

  | Median / 90 % | Week, often | Week, rarely | Month, often | Month, rarely |
  |---|---|---|---|---|
  | Driving energy | 22 / 34 % | 17 / 30 % | 22 / 29 % | 17 / 22 % |
  | All energy taken from the battery | 19 / 31 % | 12 / 24 % | 18 / 25 % | 12 / 15 % |

  On a copy of real data the second range is about a third of the first one.
- **The values are much better than their ranges.** In the same simulations the
  consumption with parking missed the truth by at most 7 % for a month, and in
  80 % of the weeks by at most 4 to 9 %. The range holds in the worst case; it
  is no usual error. Two months therefore have ranges that do not overlap only
  if their consumption differs by about 30 to 40 %.
- **A hidden charge breaks the range.** If an outage hides a charge and a trip
  uses it up again, the display did not rise, and the energy is too low by the
  whole charge. Such energy carries `assumed_uncharged` (F-41), as does all
  energy from the app export.
- **Missing energy is not missing at random (observed, aggregated).** Nearly
  all short trips have a value, most long journeys with public charging from
  the app export have none. A period with such a journey then shows the
  consumption of the short trips. If 20 % of the distance is missing and would
  have needed 30 % more per km, the result is about 6 % too low.
- **The app and the own recording count trips differently.** A journey of the
  export can contain stops of up to two hours; own trips end at every parking
  of half an hour (F-20). Their numbers and lengths cannot be compared.
- **Two drivers between the same charges (simulated**, two months, true
  difference 24 to 25 % on average): shown were 15 to 18 % with rare charges and
  21 % with frequent ones. Without a true difference up to 5 % were shown beyond the
  difference that chance had made. So the direction is right, the size is too
  small.
- **Computing a month day by day with ten earlier years** asks for more than
  300 periods. `VehicleEnergy.period` goes through all trips for each one,
  inside a job of the writer thread, which may take PAR-51 `api_job_max`.

## 2 Owner decisions

Decided on 2026-12-28, each as recommended.

| ID | Question | Recommendation | Affects |
|---|---|---|---|
| F-75 | Which consumption is compared? | **The one with parking**: all energy taken from the battery per 100 km. It is observed, except at the ends of the period, and has the smaller range. The driving consumption of the overview stands beside it. **Consequence:** two consumptions with different numbers; the one with parking is higher, most of all if the car stands a lot. Both use the capacity entered today for all years, so an ageing battery looks like a higher consumption (F-37). **Alternative:** only the driving consumption, less certain but the same number as today | STA-08 |
| F-76 | From when on is a consumption compared? | **From 80 % of the distance with energy on**, otherwise the reason is named. **Consequence:** periods with long journeys from the app export often have no comparison of the consumption, whole years as well. The distance is always compared if the recording covers the period. Own recording has the battery level before and after public charges and does not have this gap. **Alternative:** a lower limit, with results that stand mostly for short trips | STA-09 |
| F-77 | Which periods? | **Week, month, quarter, season, year, all years, and from–to.** Seasons are whole months; winter 2027 is December 2026 to February 2027. "The last twelve months" is a from–to. **Alternative:** without quarter and season | STA-06 |
| F-78 | How is a running period compared? | **With the same part of the earlier years**, up to the time of the last mileage the vehicle has reported: the same date and time, for a week the same weekday and time. **Consequence:** in a leap year the current side has one day more from March on. **Alternative:** only finished periods | STA-10 |
| F-79 | Which filters? | **Driver and length of the trip** (below 10, 10 to 50, from 50 km), one at a time. Instead of filters for data quality and source of the temperature (STA-01), each figure says how much of it is imported, assumed or without energy. **Alternative:** all filters of STA-01; hardly anybody would know what to do with them | STA-11 |
| F-80 | What is shown per driver? | **Distance, number of trips, driving energy and driving consumption.** No ranking and no computed difference between drivers. **Consequence:** differences look smaller than they are (section 1). **Alternative:** only distance and number of trips | STA-11 |
| F-81 | New sensors? | **None.** Comparisons are shown on the page; sensors for distance, energy and consumption per period exist. **Alternative:** the consumption with parking as a sensor per month and year | – |
| F-82 | When is a difference called certain? | **Only if the two ranges do not overlap and no energy rests on the assumption that nothing was charged in between.** The difference itself is shown whenever both sides can be compared. **Consequence:** for the consumption this is rare (section 1), and never the case with the app export; for the distance it is usual. **Alternative:** a usual error of about 5 to 10 % from the simulation; more helpful, but it holds only as far as the simulation resembles the vehicle | STA-10.8 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-90 | Everything is computed from the published run when it is asked for. Nothing is stored | One run is computed with one version of the evaluation and of the energy. No year is therefore computed by another model than the others (STA-05), and a correction or import acts on all years at once |
| D-91 | The rows are read in one job of the writer thread; the sums are computed outside of it | Section 1: recording must not wait for statistics |
| D-92 | Two commands: one period with all figures, and one figure for all parts of a period | The page draws one figure at a time. All figures of 31 days in eleven years would be a large answer |
| D-93 | The range of a sum adds the worst cases; no error is averaged away | STA-03: neighbouring periods share a battery level, so their errors are not independent |
| D-94 | Whether a difference is certain is decided by the ranges, not by a statistical test | The ranges hold always (ENE-26.3), except where a charge was only assumed absent (STA-10.8); a test would need an assumption about the errors |
| D-95 | A parking is divided at the ends of a period as the standby energy is (ENE-34.2) | The energy taken from the battery is then exactly driving, unexplained and standby energy together. If it went to the trip before it, weeks of parking would count in the week of that trip |
| D-96 | A period is compared as far as the odometer is known, not up to now | One rule for a running period, a sleeping vehicle and a source that has fallen silent |

## 4 Requirements

### STA-06 Periods [STA-01; F-77, F-78]

1. **STA-06.1** Kinds: `week` (ISO, Monday), `month`, `quarter`, `season`, `year`, `all` and `range`. A date selects the period that contains it. All start and end at local midnight of the time zone of Home Assistant and are half-open. `range` contains both days it names; `all` goes from the year of the first record to the current one.
2. **STA-06.2** Seasons start on 1 December, 1 March, 1 June and 1 September; the one from December belongs to the year of its January.
3. **STA-06.3** `week` and `month` can be divided into days, `quarter` and `season` into months, `year` into months or quarters, `all` into years; `range` has no parts. The parts together are exactly the period.
4. **STA-06.4** A day that starts or ends at a local midnight that exists twice or not at all follows ANA-07.
5. **STA-06.5** Trips and charges belong to the period in which the overview counts them (F-28, LOG-05, ENE-30.1). A row of the logbook belongs to the period of its published segment, whatever times were entered for it.
6. **STA-06.6** A period is `running` if it contains the time of the request, `future` if it starts after it, otherwise `complete`. A `future` one, and a running one without an odometer value yet, has no figures of its own; whole earlier periods and their mean are delivered.

### STA-07 Figures of a period [STA-02, STA-03]

1. **STA-07.1** Every figure has a value, a range where one exists, and a basis, which stands for a class of STA-03:

   | Figure | Content | Basis (class) |
   |---|---|---|
   | `distance` | Known distance, unexplained distance included | `observed` (A) |
   | `unexplained_distance` | Unexplained distance | `observed` (A) |
   | `trips`, `combined` | Number of single trips, number of combined sections | `observed` (A) |
   | `used`, `total_consumption` | Energy taken from the battery, and the same per 100 km (STA-08) | `balance` (B) |
   | `driving`, `driving_consumption` | Driving energy and consumption of ENE-30 | `allocated` (D) |
   | `standby` | Standby energy of ENE-34 | `allocated` (D) |
   | `estimated` | Sum of the estimates of ENE-32.4 | `estimated` (E) |
   | `charged` | Energy into the battery (ENE-30.4) | `balance` (B) |
   | `wallbox` | Energy from the wallbox of assigned charges; its value is the lower bound, that is what the wallbox has counted | `metered` (none of A to F: it is grid energy) |
   | `charges` | Number of charges: at the wallbox, elsewhere, place unknown | `observed` (A) |

2. **STA-07.2** For the same period these figures equal those of `overview`: `distance`, `unexplained_distance`, `trips` and `combined` together, `driving`, `driving_consumption`, `standby`, `estimated`, `charged`, the bounds of `wallbox`, the number of charges and of those at the wallbox.
3. **STA-07.3** No figure adds values of `allocated` or `balance` to those of `estimated` or `metered`.
4. **STA-07.4** A missing value is null, never 0, and has a reason:

   | Reason | Means |
   |---|---|
   | Codes of ENE-30 | As there, `below_resolution` included |
   | `no_evidence` | The period has no odometer value and no segment |
   | `too_short` | A consumption below PAR-68 `period_min_distance` |
   | `no_charge` | `wallbox` without a charge at the wallbox |
   | `no_energy` | No item of the period has such an energy, without a code of ENE-30 |
   | `filtered` | Does not exist with a filter (STA-11.2) |

   Without a capacity or a finished computation `energy_state` is the reason for all energy.
5. **STA-07.5** Every figure of energy names the share of the distance that has such energy: for `used` and `total_consumption` of the known distance, for `driving` and `driving_consumption` as in ENE-30.6, for `standby` of the parked time (ENE-34.5); `charged` and `wallbox` name the number of charges without it. The period names the share of the distance from the app export (`myskoda`), the share for which no charging in between is assumed (F-41), whether a charge in it is possible (ENE-25.3, also a hidden one of ENE-25.4) or only assumed absent (ENE-25.2), and the versions of the evaluation and of the energy computation; without usable energy all of these are null except `myskoda`. At 0 km a share of the distance is null and never a reason against a comparison.
6. **STA-07.6** The range of `distance` reaches from the distance without the trips that may have started before the period, to the distance with those of later periods that may have started in it: the start interval of the trip crosses the boundary (F-28). A missing lower bound of a start is the `end_lo` of the segment before; without one the trip may have started before any period.
7. **STA-07.7** Hidden trips count (LOG-27.3). Without a filter the numbers of trips are those of the evaluation, not of the logbook (F-62).

### STA-08 Energy taken from the battery [STA-02, STA-03, ENE-03; F-75, D-95]

1. **STA-08.1** `used` is the sum of the values of ENE-27.2, shown or not, of all trips and unexplained segments of the period, and of all parkings of ENE-34.1, each with its part in the period by ENE-34.2.
2. **STA-08.2** Its range: for each unbroken series of whole items within a run (trips, unexplained segments and parkings that lie completely in the period) the rule of ENE-30.3; for a part of a parking the rule of ENE-34.3. These are added.
3. **STA-08.3** It is not shown if the displayed SoC falls by less than PAR-61 `point_min_drop` over all runs together to which these items belong (as ENE-30.8, reason `below_resolution`).
4. **STA-08.4** `total_consumption` = 100 · `used` / distance of the trips and unexplained segments whose energy it contains, from PAR-68 `period_min_distance` of this distance on. It is never an average of trips or periods.
5. **STA-08.5** The values of the parts of a period add up to that of the period, whether they are shown or not.

**Why:** what the battery loses between two charges needs no distribution. Only
where a period begins or ends between two charges does the model divide it.
**Consequence:** `used` is driving, unexplained and standby energy together.
Energy during a charge is not contained (ENE-24.4). The parking that still
lasts counts only once it has ended (ENE-34.1); an earlier year contains its own
up to the cut. After weeks of parking the current side is therefore a little too
low until the next trip or charge.

### STA-09 Comparable periods [STA-05; F-76, D-96]

1. **STA-09.1** A period is compared from its start to its **end of comparison**: its end if a later odometer value exists, otherwise the time of the newest odometer value, changed or not, this value included. Without an odometer value in the period there is no comparison (`no_value`).
2. **STA-09.2** Whether a period, or the compared part of it, can be compared is decided for each figure. The first reason that applies is named:

   | Reason | Figures | Applies if |
   |---|---|---|
   | `before_records` | all | The first odometer value of the vehicle is later than the start of the period |
   | `after_records` | all, only in earlier years | The newest odometer value lies before the end of the period |
   | `other_unit` | all | A segment of the period has another unit than the newest one |
   | `boundary` | all | The larger of the two deviations of STA-07.6 is more than PAR-108 `boundary_share` of `distance`; at 0 km, if it is above 0 |
   | `unassigned` | all with a filter | More than PAR-108 of the distance cannot be assigned (STA-11.3) |
   | `no_value` | all | The figure has no value |
   | `coverage` | `total_consumption`, `driving_consumption` | Its share of the distance (STA-07.5) is below PAR-109 `ratio_coverage` |
   | `coverage` | `used`, `driving`, `standby` | Its share is below PAR-110 `sum_coverage` |
   | `coverage` | `charged` | A charge has no energy into the battery |
   | `coverage` | `wallbox` | A charge at the wallbox has no wallbox energy, or the upper bound is unknown |

3. **STA-09.3** Two reasons belong to a pair of periods and are named with the earlier one: `no_counterpart` (STA-10.1), before all others; and `other_source`, after all others, for `trips`, `combined` and all figures with a filter for the length, if the shares from the app export are not both at most PAR-108 or both at least 1 − PAR-108. If the current side has no figures, the earlier years are held against the latest one that can be compared.
4. **STA-09.4** `estimated`, `unexplained_distance` and `charges` are not compared.
5. **STA-09.5** A period that cannot be compared still shows its own figures.

**Consequence:** public charges of the app export have no energy into the
battery, so a period with one has no comparison of `charged`.

### STA-10 Comparison with earlier years [STA-04, STA-05; F-78, F-82, D-93, D-94]

1. **STA-10.1** The counterpart of a period in an earlier year is, for `week` the ISO week with the same number in the ISO year, for a day of a week also the same weekday; for `month`, `quarter`, `season` and `year` the same one; for a day of a month and for `range` the same dates. There is none (`no_counterpart`) for an empty compared part, for week 53 in a year without it, for 29 February alone in a year without it, for `all`, and for a `range` that would overlap its counterpart one year earlier. A longer `range` that starts on 29 February starts on 1 March there, one that ends on it ends with 28 February.
2. **STA-10.2** If the end of comparison (STA-09.1) is the end of the period, whole periods are compared. Otherwise both sides end at the same local time: for `week` and its days on the same weekday of the same ISO week, for all others on the same date; for 29 February in a year without it with the end of 28 February. A time that exists twice is the first one, for one that does not exist the first instant after the gap. All figures of a comparison, also the current ones, are those of the compared parts.
3. **STA-10.3** **Previous year** is only the year immediately before. If it cannot be compared, no other takes its place.
4. **STA-10.4** The **mean** uses, for each figure and each part, the latest PAR-111 `mean_years` earlier years that can be compared, at most PAR-112 `years_back` years back, never the current one. It names their number and years, and the years left out with the reason. From three years on it is the long-term mean, with one or two only the mean of these years.
5. **STA-10.5** The mean of a sum or a number is its arithmetic mean. The mean of a consumption is 100 · sum of the energies / sum of the distances to which these energies belong (STA-08.4, ENE-30.5).
6. **STA-10.6** The range of a mean is computed in the same way from the lower and from the upper bounds.
7. **STA-10.7** A **difference** exists only if both sides can be compared: absolute, and relative to the earlier value if that is above 0. Its range goes from the lower bound of the current value less the upper bound of the earlier one to the upper bound less the lower one. Without a range on one side it has none.
8. **STA-10.8** A difference is `certain` if it has a range that does not contain 0 and no energy in it carries `assumed_uncharged`; for `charged` and `wallbox`, if in addition no charge of the compared parts is possible or only assumed absent (STA-07.5); for `used` and `total_consumption`, if in addition no charge is possible in them and at least PAR-110 of their parked time has energy (ENE-34.5), because no range contains what is missing there.
9. **STA-10.9** An earlier year without a value stays a gap. Nothing is interpolated, and nothing is set to 0.

**Example** (STA-04): 1,000, 2,000 and 3,000 km with 250, 440 and 630 kWh give
the means 2,000 km, 440 kWh and 22.0 kWh/100 km, not 22.7.
**Consequence:** all years use the capacity that is entered today. If the
battery has lost capacity, the same driving seems to need more energy.

### STA-11 Driver and length of the trip [STA-01, STA-03; F-79, F-80]

1. **STA-11.1** One filter at a time: `driver` selects the rows of the logbook that are `assigned` to this driver, or those that are `open` or `mixed`; `length` the published single trips (`candidate_trip`) with a distance below 10 km, from 10 to below 50 km, or from 50 km on (PAR-113 `length_limits`). For distances in miles the limits are converted.
2. **STA-11.2** With a filter there are `distance`, `trips` (for a driver the number of rows), `driving` and `driving_consumption` with its share; all other figures are null, because parkings and charges have no driver and no length.
3. **STA-11.3** Not assignable is, for `driver`, the distance of the rows that are `open` or `mixed` and the unexplained distance that is left in the logbook (LOG-26.3), for the filter "open or mixed" only the latter; for `length`, that of combined sections and `unexplained_distance`.
4. **STA-11.4** A row that is a part of a split trip or a trip by hand has distance but no energy (LOG-25.3, LOG-26.5); it lowers the share.
5. **STA-11.5** `driving` is the sum of ENE-30.2 over the selected trips, its range that of ENE-30.3, with all trips not selected as other items. ENE-30.8 and PAR-68 apply.
6. **STA-11.6** Without a filter an answer also contains, side by side, the figures of 11.2 for every driver with a row in the period and for "open or mixed", and for every length and combined sections, each with the unexplained distance of 11.3 as the rest. The distances of the drivers and the rest, and those of the lengths and the rest, each add up to `distance`.
7. **STA-11.7** No difference between drivers or lengths is computed.
8. **STA-11.8** Answers name drivers by their ID. The rules of SEC-07.4 for names apply.

### STA-12 Read API [LOG-04, LOG-05; D-90 to D-92]

1. **STA-12.1** `statistics` takes a vehicle, a kind, a date (for `range` two) and at most one filter. It delivers the period with its state and end of comparison, its figures, the groups of STA-11.6, and for each figure that is compared: the compared current value, the previous year, the mean, both differences and the single years.
2. **STA-12.2** `statistics_parts` takes the same, the kind of the parts and one figure that is compared. It delivers for each part the value of the part, and as in 12.1 its compared value, previous year, mean, differences and single years, each with range, share and reason.
3. **STA-12.3** Both follow LOG-04 and LOG-05: administrators only, configured vehicle only, revision, codes, `energy_state` (LOG-11.1), no internal identifiers. An unknown kind or figure, parts that STA-06.3 does not contain, a `range` that ends before it starts and two filters are `invalid_format`, an unknown driver is `not_found`.
4. **STA-12.4** One answer is computed from one published run, its energy and one state of the corrections. If the energy belongs to another run, all energy is null as in LOG-11.1. The newest odometer value (STA-09.1) is at most as new as the evidence this run has seen.
5. **STA-12.5** The job in the writer thread only reads; it stays below PAR-51 `api_job_max` with the data of T-STA-05.
6. **STA-12.6** Without a capacity, distances and numbers are compared all the same.

**If it fails:** the two commands answer with an error code; recording,
sensors and all other commands do not depend on them.

## 5 Parameters

| ID | Name | Value | Basis |
|---|---|---|---|
| PAR-108 | `boundary_share` | 5 % | Assumption: smaller than the differences one looks for |
| PAR-109 | `ratio_coverage` | 80 % | Section 1: error of about 6 % in an unfavourable case |
| PAR-110 | `sum_coverage` | 95 % | A missing share lowers a sum by about the same share |
| PAR-111 | `mean_years` | 5 | STA-04 |
| PAR-112 | `years_back` | 10 years | Limits the size of an answer |
| PAR-113 | `length_limits` | 10 and 50 km | Assumption: errand, regular trip, journey |

PAR-108 to PAR-110 were checked on a copy of a backup on 2026-12-28 (STA-05):
they exclude no week of the own recording, and in imported history mainly weeks
in which a good part of the distance has no energy. The values stay.

## 6 Tests

Place P unless stated. All data is synthetic. "Limits" means just below, at
and just above.

| ID | Covers | Check | Expectation | Must not happen |
|---|---|---|---|---|
| T-STA-03 | STA-06, STA-09.1, STA-10 | Calendar table with dates written by hand: ISO years with 52 and 53 weeks, 1 January in week 52, 53 and 1; both DST days, midnight that does not exist and that exists twice; seasons over the turn of the year; 28 and 29 February, 1 March; ranges that start on, end on and are only 29 February, that overlap their counterpart by a day and just do not; each kind and a day of a week running at its first and last moment, in the middle, on 29 February and in March of a leap year; week 9 with 29 February in it; cut at 02:30 in the gap and in the double hour of the other year; vehicle silent since a week, in the running and in the last period; first record at the start of a period and just after; 0, 1, 2, 3, 5 and 6 earlier years with gaps, 10 and 11 years ago; a part in the future | Bounds, cuts and years of the table; means of the example of STA-10, also with less than all of the distance having energy | A value for the future; 0 for a gap; the current year in its own mean; another year in place of the previous one; days of silence compared with days of driving |
| T-STA-01 | STA-07, STA-09 | Figures of the same periods from `overview`; every reason alone, and two together; every limit of section 5; 90 of 100 km with energy; only estimates; unexplained distance with energy; a trip whose start crosses the start, the end and both; missing lower bound; segment in miles; 0 km with a trip just after the end; every reason of STA-07.4; public charge, recorded and imported; charge at the wallbox without energy; no capacity | Equal to `overview`; the first reason of the table; the figure itself stays | An estimate in a sum; a comparison that a reason excludes; a reason for a figure it does not concern |
| T-STA-06 | STA-08 | Simulated vehicles with known energy (`World` of T-ENE-17, two months) that charge often and rarely, with and without outages, and unexplained segments: days, weeks, months and random periods; 24 days of parking over two ends of a week and over a cut; parking between two charges | True energy in the range unless `assumed_uncharged`; parts add up; `used` equals driving, unexplained and standby energy; consumption over all months within 5 % on average | A parking counted twice or not at all; energy of a charge in `used` |
| T-STA-02 | STA-10.7, 10.8, D-93, D-94 | Pairs of simulated years with equal and with 40 % higher consumption, warm and cold; a charge hidden by an outage, for the consumption and for `charged`; app export against own recording; numbers without a range | Every `certain` difference has the sign of the true one; with 40 % more at least a third of the months is `certain` for `total_consumption` | A certain difference that is not true, or that rests on an assumption; numbers of trips of the export compared with own ones |
| T-STA-07 | STA-11 | Two drivers by trip, day and week, one with a quarter more consumption, and both alike; split trip with two drivers, `mixed` and hidden rows; trip by hand, also with times in the month before its segment; combined section; 9.9, 10, 49.9 and 50 km, in miles as well | Distances add up; the true sum inside the range; right direction | A difference between drivers; energy on a part of a trip; a name in an answer |
| T-STA-05 | STA-12 | Every combination of kind and parts, valid or not; other user, unknown vehicle and driver, two filters; run, capacity or correction changed between two answers and during one; pause, stopped writer; ten years with three trips a day, a month by days with ten earlier years; answers added to `shapes.json` | One state per answer; codes of LOG-04; job of the writer thread below PAR-51, answer below 1 s; recording not delayed | An answer of two runs; an identifier of LOG-04 |
| T-ANA-03 | ANA-04 | Existing cases with the new version | Sensors and all old commands unchanged | – |
| T-STA-08 | all | R, read-only, after the update with the owner's approval: figures of `statistics` against the sensors of the same period; no log entry | Equal | – |

`tests/test_rules.py` is extended to this document and to the group STA.

## 7 Order of work

1. Done, released as 0.4.3: correct ENE-23.4 in the evaluation (section 10): the first SoC during a charge is looked for from the vehicle's own upper start bound on, if that is later than the bound narrowed by the wallbox. New version of the evaluation, case added to T-ENE-01.
2. `test_rules.py` for this document; periods, parts, counterparts and cuts in `periods.py` (T-STA-03).
3. `used` in `balance.py`, and sums for a selection of trips (T-STA-06, energy part of T-STA-07). Runs that consist only of a parking are kept for it.
4. Pure module `comparison.py`: figures, reasons, means, differences (T-STA-01, T-STA-02).
5. Drivers and lengths (T-STA-07).
6. The two commands and their load (T-STA-05).
7. Check of the parameters on a copy of a backup; independent review of the code, fault sample, README and support matrix; release with the owner's approval; update on R after a current backup.

## 8 Not in this stage

- Any change of the page: stage J.
- Cost, CO₂ and tariffs.
- Consumption by temperature: the area "Vehicle" shows what the model has learned. A mean temperature beside a comparison would mix sensors at different places, because their choice can change (F-43).
- Two vehicles added up or compared with each other.
- Median, range and equally weighted mean of the years (optional in STA-04).
- Suggestions for drivers (K), saved filters, export.

## 9 Differences to earlier documents

| Topic | So far | Here | Reason |
|---|---|---|---|
| Filters (STA-01) | Also source of the temperature and data quality | Shares beside every figure | F-79 |
| Periods (STA-01) | Day and rolling periods of their own | A day is a part or a `range`; rolling is a `range` | One rule less |
| Unassigned wallbox energy (STA-02) | Among the statistics | Stays in the data quality, for all time | It belongs to no vehicle |
| Observation-bound view (STA-03) | Net windows | `used`, which also holds for a period that begins between two charges | Windows do not end with the month. At its ends the model divides a run |
| Leap year (STA-05) | Common calendar days | Same date and time; 29 February stays in the current side | At most one day in four years, against a period with a hole in it |
| Thresholds for the quality of the anchors (STA-05) | A limit for each figure | None for the range | The range and `certain` say it; a limit would exclude good values, because the ranges are much wider than the errors |
| Source gaps (STA-02) | A coverage of their own | Unexplained distance and the share with energy | They show what the gaps have cost |
| Weeks and seasons in a year | – | Not offered as parts | The ISO year and December to November are not the calendar year; the sum would differ from the year |
| Energy of a split trip per driver (D-79) | Left open | None | Energy cannot be divided without another estimate |
| Uniform model (STA-05) | Recalculate or block | Always one version per run | D-90 |

## 10 Review

An independent reviewer compared draft 0.1 with the code and the binding
documents on 2026-12-28 and tried the rules with a model of their own: the
calendar by brute force over 20 years, the energy on simulated vehicles.

| Finding | Result |
|---|---|
| A running week was compared up to the same date instead of the same weekday | STA-10.2 |
| Energy of a long parking counted in the week of the trip before it, and beyond the cut | STA-08.1, 08.2, D-95 |
| `certain` with energy that rests on the assumption of no charge | STA-10.8, F-82 |
| `certain` will be rare for the consumption; T-STA-02 could not be met | Section 1, F-82, T-STA-02 |
| Mean consumption divided by the whole distance | STA-10.5 |
| A trip by hand in another month than its segment | STA-06.5 |
| One public charge blocked the comparison of the wallbox | STA-09.2 |
| A silent source compared with full days | STA-09.1, D-96 |
| One capacity for all years | F-75, STA-10 |
| Rule for 29 February differed from section 9 | STA-10.2, section 9 |
| ISO year and seasons as parts of a calendar year | Dropped, STA-06.3 |
| Share with energy, app export, start of a segment, pairs of periods, figures without a range, future parts undefined | STA-06.6, 07.5, 07.6, 09.3, 10.7, 12.2 |
| Names of figures that mean something else in `overview` | STA-07.1 |
| Limit of 25 % for the range excluded one month in eight | Limit dropped, section 9 |
| Combined filters and the share of common runs not needed | Dropped, STA-11 |
| Classes A to F, open trips as a filter, source gaps not mentioned | STA-07.1, STA-11.1, section 9 |

The same reviewer checked draft 0.2 on the same day, again with a model written
from the text: 48 simulated vehicles, all days, weeks and months and 6,048
random periods. The true value was inside the range of `used` in every period
that could be checked, and no certain difference between months had the wrong sign.

| Finding | Result |
|---|---|
| An outage that hides a charge left no trace on `charged` | STA-07.5, STA-10.8 |
| The parking that still lasts is missing on the current side only | Named in STA-08; one end of comparison for all figures is kept |
| The newest odometer value itself fell out of the comparison | STA-09.1 |
| Reasons of missing values not listed | STA-07.4 |
| Unexplained distance counted twice beside a trip by hand | STA-11.3, 11.6 |
| Empty counterparts, shares at 0 km, a period just begun | STA-06.6, 07.5, 10.1 |
| Limit for the range not needed | Dropped |
| **Fault in the released code** against ENE-23.4: if the wallbox begins less than a second after a report of the vehicle, a battery level from before the charge counts as the first one during it. In 4 of 3,439 simulated runs the true energy then lay outside its range, by 0.05 kWh in the case examined; with the correction in none | Section 7, step 1 |

A second independent reviewer checked the code on 2026-12-28 with examples and
models of their own: `used` in 6,072 periods with known energy, 3,448 cuts in
five time zones and 300 vehicles with random trips without a deviation, old
sums and sensors unchanged. The findings are corrected:

| Finding | Result |
|---|---|
| A parking without energy lowered `used`, and the difference was `certain` | STA-10.8 |
| Records that the published run had not seen yet moved the end of comparison | STA-12.4 |
| A year that was not over entered the mean as a whole one | STA-09.2 `after_records` |
| 0 km compared with the app export was `other_source` | Code, STA-07.5 |
| Without energy "no charge possible" was claimed | STA-07.5 |
| A hidden charge without a gap was not "possible" | STA-07.5 |
| Rounding noise was a certain difference; share above 100 % with two units | Code |
| Means of future periods mixed sources; version without energy not defined | STA-09.3, 07.5 |

Not tried by simulation: contradictions in the battery level, journeys of the
app export, drivers and lengths, and the load of the two commands. The tests of
section 6 cover them.
