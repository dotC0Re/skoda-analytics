# Škoda Analytics – Implementation specification 0.3.2 (learned consumption)

| | |
|---|---|
| **Version** | 1.0 (draft 0.3 reviewed twice by an independent reviewer, section 9; since 0.2 the relation is fitted over whole sections between charges, as asked by the owner); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-27 |
| **Refines** | Stage E of `roadmap.md`: ENE-15, ENE-17, ENE-19 to ENE-21, ANA-04 for the coefficients, and T-ENE-10, T-ENE-13, T-ENE-14 of `specification.md` 3.3 |
| **Release** | 0.3.2: no schema change, no new evaluation, algorithm version unchanged, energy version 3 |
| **Status** | Approved by the owner on 2026-12-27. `spec-0.3.md` stays in force; this document adds to it and replaces only what section 8 lists. |

This stage finds the consumption of the vehicle from its own trips. Between
two charges the battery gives an energy that is known from the SoC. It is the
sum over all trips in between:

> energy = Σ (a(T) + b · distance)

with the same a(T) and b for every trip: b is the energy per km, a(T) the
energy per start, which grows in the cold. Many such sections determine a(T)
and b. With them the energy of a section is distributed over its trips, a trip
can be compared with what is usual for its distance and temperature, and a
lasting change of the consumption is noticed. The stage also shows how
efficiently the vehicle charges.

The way to read the rules is that of `spec-0.3.md`.

## 1 Basis

Tried on 2026-12-27 on a MyŠkoda export of one vehicle with hourly outdoor
temperatures, read-only, outside the repository, and on simulated vehicles;
only aggregated statements follow (GRD-06).

| Grade | Statement | Used by |
|---|---|---|
| Observed | The relation gives the energy of a whole section with a typical deviation of about 7 %. The energy per km is known to about 3 % | ENE-35 |
| Observed | A higher energy per start in the cold is clearly proven, also with separate values for classes of temperature. The energy per start above 15 °C is close to 0. A dependence of the energy per km on the temperature is not proven, but up to about 1 % per °C is possible | ENE-35.1, 36.3 |
| Observed | A single trip deviates much more than a section: short ones because of the rounding of the SoC, those of medium length by about 30 % for reasons the relation does not contain (speed, wind, slope, heating) | F-49, ENE-37 |
| Observed | The scatter grows in proportion to the distance, not with its root as ENE-33.3 assumes | ENE-35.3 |
| Observed | Part of the consumption of a trip shows only during the parking after it (F-40). The SoC at the next departure contains it, the one at the parking not always | ENE-35.2 |
| Observed | The new fit distributes the energy over the trips of a section as well as the present one, and slightly better than the distance alone; neither difference is proven | F-49 |
| Observed | **Standby consumption cannot be learned with this vehicle.** The drop over a parking does not grow with its duration; more than about 2 W does not fit the data. A vehicle with 10 to 20 W would be visible | F-50 |
| Observed | More complex relations with driving time and speed were not proven better (D-57) | F-49 |
| Simulated | With the start values of section 5 the true a, g and b lie within twice their uncertainty in 94 to 99 % of the cases, after three months as well as after a year. With the narrow start values of 0.3.0 the energy per start does so in only 60 to 80 % | ENE-35.3, 35.4 |
| Simulated | Without a change one is reported in less than 1 % of the vehicles within two years, with a scatter of 25 % per trip in about 3 %. Deviations shared by neighbouring days (weather) raise this to about 4 %, strong ones to 26 %; the export neither shows nor excludes them | ENE-36, PAR-87 |
| Simulated | +15 % and −15 % are found in nearly all vehicles: with two trips per day after about one month, with 25 % scatter after one and a half, with half as many trips after two to three. +8 % is found in about 90 % after two to three months, with half as many trips in nearly half after five. A change of 30 % is reported twice in about 10 %: if the sum was above 0 by chance, the begin lies too early and the new basis still contains older sections | ENE-36 |
| Simulated | If the energy per km also grows in the cold, by 0.5 % per °C, a change is reported wrongly in 0 to 4 % of the vehicles within two years; without the rule for unseen cold (36.3) in 2 to 14 % | ENE-36.3 |
| Tried | On the real trips no change is reported. Of an increase of 15 % put into them four of six are found, the others because too few trips follow. +8 % and a decrease were not found there: the real scatter is higher and the data ends too early | ENE-36 |
| Not observed | Charging efficiency over many sessions; a real change such as a change of tyres; two vehicles; a whole winter | Section 6 |

## 2 Owner decisions

Decided on 2026-12-27 by the approval, as recommended.

| ID | Question | Decision | Affects |
|---|---|---|---|
| F-48 | Does the user enter data sheet values (rated consumption, heat pump, charging power)? | **No.** The only entry stays the battery capacity. **Consequence:** in the first weeks general start values apply; the energy per start needs a winter. **Alternative:** more optional fields that only help in this time | ENE-35 |
| F-49 | How is the consumption found? | **Principle of the owner (2026-12-27):** the energy between two charges is the sum of a(T) + b · distance over its trips; a(T) and b are found over many sections from the SoC. They are common to all trips, because values of its own for each trip cannot be determined. **Consequence:** the relation describes the usual consumption, not the reasons of a single trip. Driving time, speed and a share per km that depends on the temperature are examined again after a recorded winter | ENE-35, ENE-37 |
| F-50 | Is the standby consumption learned, also over the temperature (announced with F-44)? | **No.** With a battery level in whole percent it cannot be seen for this vehicle. The expected 2 W and the standby consumption of 0.3.0 with its range stay. **Alternative:** a learned value that is mostly noise | ENE-34 (unchanged) |
| F-51 | Which new sensors? | Two per vehicle: base consumption and charging efficiency. The energy per start is an attribute. **Alternative:** a sensor for each number | ANA-10 |
| F-52 | How is a changed consumption reported? | As attributes of the sensor of the base consumption, and on the page with stage F. No repair issue: a change of tyres is not a fault. **Consequence:** until stage F only those see it who look at the sensor or use it in an automation; in rare cases a very cold season is reported as a change. **Alternative:** a repair issue that can be dismissed | ENE-36, ANA-10 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-61 | The model of a month is a pure function of the published rows, the capacity and the temperatures, like all energy (D-54). There are no stored parameter revisions and no schema 4 | It uses only sections that ended before the month, so every earlier state can be computed again. It changes only with a new month or changed data. A stored revision could contradict the rows it came from |
| D-62 | Learning stays in kWh with the entered capacity | One capacity for the whole data set (F-37) makes both units equal up to a factor. The start values are energies, so a new capacity can slightly change states and reports |
| D-63 | No down-weighting by age; the window PAR-88 and the begin of a detected change limit the basis | A window of a year always contains each season once, which the energy per start in the cold needs |
| D-64 | The rounding belongs to a reading, not to a drop: neighbouring intervals share it with opposite sign | Only then does the sum of a section have the small error it really has. The covariance is tridiagonal; the fit stays in closed form and needs one pass per section |
| D-65 | A change is looked for in the sums of the sections, not in single trips | The sums are independent of each other and the rounding nearly disappears in them. Tried: at the same rate of false reports much more is found, also a decrease |
| D-66 | No running comparison of the distribution with one by distance (ENE-16) | A vehicle without an energy per start gets a ≈ 0 and g ≈ 0 from the fit, and the distribution is then one by distance. A switch between both changed back and forth in simulations and made estimates wrong. Any further term still needs the proof of ENE-16 before it is built |

## 4 Requirements

Terms as in `spec-0.3.md`; T, a, g and b as in ENE-33.1: a(T) = a + g ·
max(0, PAR-81 − T).

### ENE-35 Consumption model [ENE-15, ENE-19 to ENE-21; F-48, F-49, D-61 to D-64]

1. **ENE-35.1 Expected energy** of a trip: starts · a(T) + b · distance, starts and T as in ENE-33.1 and 33.5. A model consists of a, g and b.
2. **ENE-35.2 Sections:** A **reading** is the displayed SoC at a departure (ENE-23.1, 23.2, 23.7), and after the last trip before a charge the one of the charging start (23.4), otherwise the parked one (23.3). If a trip that follows a charge has no reading at its departure, the charging end (23.6) takes its place. An interval lies between two neighbouring readings of a run and contains at least one trip; trips without a reading of their own share an interval. Its drop is the difference of the readings in kWh minus PAR-60 `standby_expected` · the parking time in it. A **section** is a series of neighbouring intervals. It counts only when a charge or a cut has closed it; the running one waits. An interval is left out, and the section ends before it and a new one begins after it, if one of these applies: a possible charge or a conflict; a reading of at least PAR-53 `soc_full` or with `start_unsettled` (plugging in at once therefore costs the last interval of the section); an unallocated or combined segment; observed climate control while parked (24.3); a drop ± 1 point that lies entirely outside PAR-63 `plausible_band`.
3. **ENE-35.3 Fit:** a, g and b minimize the sum of (start value − coefficient)² / spread² over the three coefficients (PAR-76, PAR-80, PAR-77) and of r′ V⁻¹ r / s² over all sections of the basis. r are the differences between the drops and the sums of the expected energies of the intervals. V has the diagonal PAR-93 `reading_error`² + Σ (PAR-94 `trip_scatter` · b₀ · distance)² over the trips of the interval, and between neighbouring intervals −PAR-93² / 2. s is 1 in a first fit and then max(1, √(first sum of r′ V⁻¹ r / (n − 3))), n the number of intervals; with n ≤ 3 it stays 1. A negative g is set to 0 and the others are fitted again, then a negative a in the same way.
4. **ENE-35.4 Uncertainty** of a coefficient: its standard error in the second fit of 35.3, with the start values as part of the data.
5. **ENE-35.5 Basis:** the model of a month uses the closed sections that ended before the month began, at most PAR-88 `model_window` before. If at least PAR-85 of their intervals have a temperature for all their trips, the other intervals are left out as in 35.2; otherwise trips without one count as in ENE-33.5, and g stays `uncertain`. After a detected change it uses, for months that begin after the day of detection, only sections that began at the begin of the change or later, as soon as these have PAR-85 `model_min_intervals` intervals; until then the basis stays as it was.
6. **ENE-35.6 State:** with at least PAR-85 intervals a and g are `learned` if their uncertainty is at most the spread of their start value divided by √2, and b if it is at most PAR-89 `base_uncertainty_max` of b. Otherwise they are `uncertain`. The fitted value is delivered in both cases.
7. **ENE-35.7 Effect:** the start distance of ENE-33.1 comes from the model of the month in which the upper start bound of the trip lies. This replaces ENE-33.2 and 33.3. If b is not positive, the start values apply (33.4).

**Why:** The sum of a section is known much better than the energy of a single trip. Trips too short for a value of their own take part through the sum.
**If it fails:** without a basis the start values apply; without a capacity there is no model.

### ENE-36 Changed consumption [ENE-20; F-52, D-65]

1. **ENE-36.1** The closed sections are examined in the order of their end. For each, z = (sum of the drops − sum of the expected energies) / (s · √(PAR-93² + Σ (PAR-94 · b₀ · distance)²)), with the model of the month in which the section ended. Two sums start at 0 and become max(0, sum ± z − PAR-86 `change_slack`), one for more and one for less consumption.
2. **ENE-36.2** If a sum exceeds PAR-87 `change_limit`, the consumption has changed. Reported are the direction, the day of detection, that is the end of the section, and the begin, that is the start of the first section since this sum was last 0. Both sums then return to 0.
3. **ENE-36.3 Not examined**, with unchanged sums, is a section whose model has fewer than PAR-85 intervals, one with a trip without a temperature, and one below PAR-81 `cold_limit` for which the basis contains fewer than PAR-95 `cold_sections` sections that were as cold (at most 1 °C warmer) and have a temperature for all their trips. The temperature of a section is the mean of its trips weighted with the distance.
4. **ENE-36.4** After a change nothing is examined until the model rests on the sections since its begin (35.5). There is therefore normally one report per change; a large one can be reported again in the same direction (section 1).
5. **ENE-36.5 Size:** b of the first model that rests on the sections since the begin, divided by b of the month in which the change began, minus 1, with its uncertainty from both. Until then, or if that month had fewer than PAR-85 intervals, it is unknown.
6. **ENE-36.6** A change names no cause and changes no energy of a run. A later import can add, move or remove a report, because everything is computed again (D-61).

**Why:** Tyres, a roof box or a fault raise the consumption by an amount that disappears in the scatter of single trips. The first cold months are not evidence of a change, because the vehicle has not been seen in the cold before.
**If it fails:** `examined` is true if the last closed section was examined, otherwise false. False is not the same as "no change".

### ENE-37 Usual consumption of a trip [ENE-04 B2, ENE-06; F-49]

1. **ENE-37.1** Every `candidate_trip` has an expected energy (35.1) with the model of its month, if b is `learned` in it. Otherwise it is unknown.
2. **ENE-37.2** It is a comparison and never enters a value, an estimate or a sum. It is delivered beside the value and never in its place.

**Why:** Only the comparison shows whether 5 kWh are much or little for this distance and temperature.

### ENE-38 Charging efficiency [ENE-17]

1. **ENE-38.1** Counted are the charges that ended at most PAR-90 `efficiency_window` ago, with an assigned session, a known lower and upper bound of the wallbox energy, their own anchors at both ends and a gain of at least PAR-91 `efficiency_min_gain`. Left out are charges with `meter_conflict` or `start_unsettled`, with an uncertain end (23.6), and those that share their interval with a trip or another charge. `source_conflict` and `power_conflict` exclude nothing, because a wrong capacity causes them.
2. **ENE-38.2** From PAR-92 `efficiency_min_charges` charges on, the efficiency is the sum of the energies by the displayed SoC divided by the sum of the middle values of the wallbox energy. Its range is the sum of the lower bounds from the SoC alone divided by the sum of the upper bounds of the wallbox, and the reverse. Value and bounds are at most 100 %.
3. **ENE-38.3** The energy from the wallbox for 100 points is the sum of the middle values divided by the sum of the gains in points, times 100. It does not depend on the capacity.
4. **ENE-38.4** If the whole range of 38.2 lies outside PAR-64 `eta_ac`, `capacity_doubtful` is set. It changes no value. An error of the capacity of 10 to 15 % can stay unseen.
5. **ENE-38.5** The efficiency does not replace the limits of PAR-64 in the balance.

**Why:** SoC and wallbox give only the ratio of capacity and efficiency. The efficiency is as good as the entered capacity; as a limit it would confirm a wrong capacity with itself.

### ANA-10 Sensors [ANA-04, ENE-21; F-51, F-52]

| Sensor | State | Device class, state class |
|---|---|---|
| `base_consumption` | b in kWh/100 km | `energy_distance`, `measurement` |
| `charging_efficiency` | Efficiency of ENE-38.2 in % | none, `measurement` |

1. **ANA-10.1** The base consumption has a state only if b is `learned`, the efficiency only from PAR-92 on; never the start value or 0. ANA-09.5 applies.
2. **ANA-10.2** The model is that of the current month; the month changes as in ANA-07, also without a new evaluation. The time in ENE-38.1 is that of the computation.
3. **ANA-10.3** Attributes of the base consumption: uncertainty, number of intervals, energy per start at 15 °C and its increase per °C below, both with uncertainty and state; whether changes are examined; and for the latest change direction, begin, day of detection, size and its uncertainty.
4. **ANA-10.4** Attributes of the charging efficiency: lower and upper bound, number of charges, energy from the wallbox for 100 % and `capacity_doubtful`, if it applies. Without a wallbox role the sensor does not exist.

| Key | English | German |
|---|---|---|
| `base_consumption` | Base consumption | Grundverbrauch |
| `charging_efficiency` | Charging efficiency | Ladewirkungsgrad |

### LOG-16 Read API [LOG-04, LOG-05; ENE-21]

1. **LOG-16.1** A new command `model` answers for one vehicle with the state of the energy (LOG-11.1) and, if it is `ready`, with `current`, `history` (one model per month since the first section, oldest first), `changes`, `examined` and `charging`. Authorization, errors and rounding follow LOG-04 and LOG-05.
2. **LOG-16.2** A model consists of its month, the number of intervals and for `base`, `start` and `cold` the value, the uncertainty and the state. An unknown quantity is null.
3. **LOG-16.3** The `energy` of a trip gets the field `expected` (ENE-37). All other fields keep their meaning. The page does not change in this release (stage F).

## 5 Parameters

| ID | Name | Value | Basis |
|---|---|---|---|
| PAR-76 | `start_energy` | 0.15 ± 0.10 kWh (was 0.2 ± 0.05) | Simulated: the narrow value held a too high |
| PAR-80 | `start_cold` | 0.02 ± 0.02 kWh per °C (was ± 0.01) | As PAR-76 |
| PAR-79 | `start_window` | Dropped, replaced by PAR-88 | ENE-35.5 |
| PAR-85 | `model_min_intervals` | 20 | ENE-15 |
| PAR-86 | `change_slack` | 0.5 | Simulated |
| PAR-87 | `change_limit` | 10 | Simulated: few false reports also with a scatter of 25 % |
| PAR-88 | `model_window` | 365 days | D-63 |
| PAR-89 | `base_uncertainty_max` | 5 % | Simulated: reached after some weeks |
| PAR-90 | `efficiency_window` | 365 days | Assumed |
| PAR-91 | `efficiency_min_gain` | 30 points | ENE-17 |
| PAR-92 | `efficiency_min_charges` | 5 | ENE-17 |
| PAR-93 | `reading_error` | 0.4 points for a drop | As in ENE-33.3: rounding of two readings |
| PAR-94 | `trip_scatter` | 15 % | Tried; more is contained in s |
| PAR-95 | `cold_sections` | 5 | Simulated |

"At least", "at most" and "from … on" include the limit itself. None of them
joins the configuration hash.

## 6 Tests

The rules of section 6.1 of `spec-0.3.md` apply; `tests/test_rules.py` reads
this document as well. The simulated vehicle has a true a, g and b, seasons
with weather, two trips per day, 15 % scatter per trip, a SoC in whole percent
shown completely only during the parking, plugging in some time after the arrival,
and charges before it is empty, all from fixed seeds. The energy of every trip
is known.

| ID | Requirement | Test | Passed when | Fault it must reject |
|---|---|---|---|---|
| T-ENE-23 | ENE-35 | Sections by hand: every reason of 35.2 for leaving an interval out; trips without a reading. Fit against a direct solution with the full matrix. Simulated vehicles with and without an energy per start, after 90 and 365 days. 19, 20 and 21 intervals; uncertainties just below, at and just above their limits; section that ends at the start of a month; two vehicles; no temperature, in the first year only and always; b not positive; negative a and g; a running section at the start of a month | Sections and coefficients as expected; the truth within twice the uncertainty in at least 90 % of the vehicles; the root mean square of error / uncertainty between 0.7 and 1.2; states change exactly at the limits; no mixing | A model that contains a trip of its own month; rounding counted for every drop on its own; the parking after a trip left out |
| T-ENE-24 | ENE-36, ENE-35.5 | Simulated vehicles over two years: no change, also with 25 % scatter; energy per km + 0.5 % per °C; +8 %, ±15 %; half as many trips; a second change. By hand: sums just below, at and just above the limit; each reason of 36.3; 19 and 20 intervals after a change | Without a change and with the growing energy per km at most 5 % with a report; ±15 % found in at least 90 % within 90 days, with half as many trips in at least 85 % at all; +8 % in at least 65 % at all; one report per change; begin within 30 days in most cases; size unknown until learned, then within twice its uncertainty in at least 80 % | The first winter as a change; repeated reports; a change that moves energy between runs |
| T-ENE-25 | ENE-37 | Trip with a value, with an estimate only, running; `uncertain` base consumption; imported journey with stops | Known exactly with a learned b; sums, values and estimates the same with and without it | The expected energy in the place of a missing value |
| T-ENE-26 | ENE-38 | True capacity and efficiency known; capacity entered 15 and 50 % too high; gains of 29, 30 and 31 points; 4 and 5 charges; every reason of 38.1 | The true efficiency lies in the range; a wrong capacity shifts the efficiency and not the energy for 100 %; at 50 % `capacity_doubtful`; exactly outside PAR-64 | A charge whose energy came from the wallbox itself; a wrong capacity that hides itself |
| T-ANA-08 | ANA-10 | States and attributes with and without learned coefficients, capacity, wallbox role, change; restart; first moment of a month | No state before learning; unit always present; new model at the start of the month without a new evaluation | The start value as a state |
| T-LOG-17 | LOG-16 | All states of the energy; vehicle not permitted; unknown vehicle; `shapes.json` extended | The answer equals the sensors; existing fields unchanged | A model of another run |
| T-ENE-27 | ENE-35 to ENE-38 | Read-only on a copy of a backup and the export, then on R with the owner's approval; there also the distribution of hidden readings by the new fit, the one of 0.3.0 and the distance | Values plausible; the new distribution not proven worse than the others; aggregated statements only | – |

All models, changes and expected energies of ten years with daily trips are
computed in less than one second (part of T-TRP-08).

## 7 Order of implementation

1. ENE-35 as a pure module, with the simulated vehicle; it replaces the fit in `start_distance.py`.
2. ENE-36, ENE-37, ENE-38.
3. Sensors and read API; README, support matrix.
4. Fault sample, independent review of the code, T-ENE-27 on a copy of a backup.
5. With the owner's approval release 0.3.2, then the update on R after a current backup.

Stage F then shows model, history, changes, usual consumption and charging
efficiency on the page.

## 8 Differences from `specification.md` 3.3 and `spec-0.3.md`

| Topic | There | This document | Reason |
|---|---|---|---|
| Basis and fit of the start distance (ENE-33.2, 33.3) | Single trips from departure to parking, 180 days, variance with the root of the distance | Whole sections from departure to departure, 365 days, scatter in proportion to the distance | F-49, section 1 |
| a, g and b in no value, sensor or answer (ENE-33.4) | So | They are shown; the start values still apply without a basis | F-51 |
| Vehicle profile (ENE-19) | Data sheet values as a prior | None | F-48 |
| Coefficients (ENE-14, ENE-19) | Seven, partly as curves over the temperature | Three; the others examined again after a recorded winter | F-49 |
| Standby loss and power of climate control while parked (ENE-19, F-44, roadmap) | Learned | Not learned; for climate control there are too few parkings yet | F-50 |
| Unit of learning (ENE-15) | SoC percent | kWh | D-62 |
| Loss function (ENE-15) | Interval-censored, robust | Least squares with the covariance of the rounding; implausible intervals left out | Closed form; more scatter raises the uncertainty |
| Revisions (ENE-15, ENE-20, D-55) | Stored, daily, active only after a better score, notice after two failures | One per month, computed; schema stays at 3 | D-61 |
| Forgetting (ENE-20) | Half-life of 120 days | Window of a year and the begin of a change | D-63 |
| Event markers (ENE-20) | From 0.4 | Unchanged: with the logbook | – |
| Gradual loss of capacity (T-ENE-14) | Detected as drift | Looks like a growing consumption and can be reported as a change; not told apart | Needs the wallbox energy over years |
| Validation and activation (ENE-16, T-ENE-03, T-ENE-04, T-ENE-11) | Running, with metrics by class | Once per release on hidden readings (T-ENE-27) | D-66 |
| Diagnosis C/η (ENE-17) | Median; own range of η replaces the assumption; power conflicts excluded | Ratio of the sums; it replaces nothing; power conflicts count | ENE-38 |
| Coefficients ≥ 0 (ENE-15) | Constraint of the fit | Negative ones set to 0, the others fitted again | Closed form |
| Plausible band (ENE-18) | Own quantiles after learning | Unchanged 8 to 40 kWh/100 km | No need shown |

## 9 Review

Draft 0.1 was reviewed on 2026-12-27 by an independent reviewer with
simulations of their own.

| Finding | Change |
|---|---|
| Basis of the draft, code and trial differed (parking after a trip) | ENE-35.2, section 8 |
| Variance too small for long trips: uncertainty too low, too many false reports | ENE-35.3, PAR-94, section 5 |
| Winter and missing temperature reported as a change | ENE-36.3, F-52, T-ENE-24 |
| Order of computation, day of detection and later imports open | ENE-35.5, 36.2, 36.6 |
| Size of a change without uncertainty | ENE-36.5 |
| Test without a fixed frequency and scatter | Section 6 |
| State `start_value` misleading; scatter raised the part of the start values | ENE-35.3, 35.4, 35.6 |
| Switching the start allowance off made estimates wrong and changed back and forth | D-66: dropped |
| A grossly wrong capacity hid itself | ENE-38.1 |
| Incomplete list of differences; reference time; owner decisions without all consequences | Sections 2 and 8, ANA-10.2 |

The same reviewer checked draft 0.2 with a simulated vehicle of their own. The
fit of the text and the prototype agree to five digits. Changed:

| Finding | Change |
|---|---|
| The running section moved in and out of the basis | ENE-35.2, 35.5, 36.1 |
| Limit too low for the real scatter | PAR-87 = 10 |
| Trips without a temperature distorted the energy per start | ENE-35.5 |
| The parked reading before a charge misses energy that shows up late | ENE-35.2 |
| First interval after a charge without a reading at the departure | ENE-35.2 |
| Size of a change too small with little driving; `examined` undefined; negative coefficients | ENE-36.5, 36, 35.3 |
| Tests that a wrong uncertainty or a missing late display would pass | Section 6 |

The code was reviewed on 2026-12-27 by another independent reviewer with an
implementation of their own; both agree on every model and change of 150
simulated vehicles. Changed: the search for a month from two threads, a settled
charging end as a reading after an unsettled start, tests, labels, and the
simulated figures of section 1, which now come from a vehicle with other,
invented driving habits.
