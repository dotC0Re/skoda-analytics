# Škoda Analytics – Implementation specification 0.3.0 (energy balance)

| | |
|---|---|
| **Version** | 0.3 (draft, revised after an independent review and its re-check) |
| **Date** | 2026-12-26 |
| **Refines** | Stage C of `roadmap.md`: ENE-01 to ENE-06, ENE-08 to ENE-13, ENE-18 and ENE-22 of chapter 16, ANA-04 for the energy sensors, and T-ENE-01, T-ENE-02, T-ENE-05 to T-ENE-09, T-ENE-12 and T-ENE-16 of `specification.md` 3.3 |
| **Release** | 0.3.0: first energy values; no schema change |
| **Status** | Draft for the owner's approval; the decisions F-37 to F-42 are proposals. Once approved, this document wins over `specification.md` for 0.3.0 where both differ; the differences are listed in section 9. |

Release 0.3.0 turns the trips and charges of 0.2 into an energy balance: how
much energy each trip took from the battery, how much each charge put in, and
how certain that is. It learns nothing: the vehicle model (ENE-14 to ENE-17,
ENE-19 to ENE-21) is stage E, the display on the page is stage D.

**How to read it.** Every rule of section 4 has a number (ENE-23.1) and states
one thing that a test can decide. **Why** names what goes wrong without the
rule. **If it fails** says what a missing or contradicting input costs, and
what it must not touch. Section 6 assigns a test to every rule.

## 1 Basis on real data

Measured on 2026-12-26 on a copy of a backup and a MyŠkoda export, read-only,
outside the repository; only aggregated statements follow (GRD-06). The sample
is small and comes from one vehicle.

| Grade | Statement | Used by |
|---|---|---|
| Observed | The SoC sent with the last mileage change of a trip is often still too high, by up to 3 points. The value at least `soc_lag` after the end equalled the end SoC of the app | ENE-23.3 |
| Observed | The SoC sent with the departure report equalled the start SoC of the app in nearly all journeys. The value just before it was 1 or 2 points higher in about a quarter of them | ENE-23.1, ENE-23.2 |
| Observed | A part of the SoC decrease appears between two trips, by at most 2 points each time, and does not grow with the parking time. It is mostly consumption of the trip before that shows up late | ENE-23.3, F-40 |
| Observed | The first SoC during charging came with the first or second poll after the start, the final SoC within a minute of the end | ENE-23.4, ENE-23.5 |
| Observed | The session energy rises in steps of about 1 kWh every 5 to 6 minutes, returns to 0 at plug-in and can continue from an earlier value after a new recording session | ENE-28.2 |
| Observed | The total counter is reported about hourly; one report can contain energy of two sessions | ENE-28.4 |
| Observed | The efficiency of each AC session is known only as a range. All ranges share the values from about 0.93 to 0.98 | PAR-64 |
| Observed | With the rules of section 4 all anchors of the own recording are compatible, all values lie inside their limits, and the sum of trips, parkings and charges equals the SoC difference exactly | T-ENE-18 |
| Assumed | Limits of energy per trip and parking (PAR-54 to PAR-58), rounding to whole percent without hysteresis, equal capacity over the whole data set | Section 5 |
| Not observed | A DC charge in the own recording; a charge to 100 %; a wallbox outage during a charge; two vehicles; a second vehicle model | T-ENE-18 |

## 2 Owner decisions (proposed)

| ID | Question | Proposal | Affects |
|---|---|---|---|
| F-37 | Where does the battery capacity come from? | Entered per vehicle in its settings (usable capacity in kWh). Without it there are no energy values from the SoC; the first start after the update asks for it with a repair issue | ENE-31 |
| F-38 | Which energy sensors? | Driving energy, charging energy and consumption, each in total and per day, week, month and year like the distance (F-23); at the hub the wallbox energy without a vehicle | ANA-09 |
| F-39 | How is an uncertain value shown? | One value with its range. Consumption per 100 km only from 5 km for a trip and 20 km for a period | ENE-27, ENE-30 |
| F-40 | To what does the energy belong that the vehicle shows only after parking? | To the trip before it. Standby loss is counted separately only as far as the data prove it | ENE-23, ENE-27 |
| F-41 | Trips from the MyŠkoda export and before gaps in the recording: charging in between cannot be excluded | A value is shown if the SoC did not rise in between, marked as an assumption. Otherwise only a lower bound | ENE-25 |
| F-42 | How strict are the tests? | The rules of T-QAS-04: a test for every rule, cases at every limit, and a sample of injected faults before each release. If approved, they go into `AGENTS.md` for all later stages. No target for line coverage | T-QAS-04 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-51 | R-09 is decided: closed-form arithmetic in pure Python; no solver, no `numpy` | The anchors of a vehicle form a chain in time, and the items between two neighbouring anchors only add up. On such a chain the ranges of ENE-13 follow exactly from one forward and one backward pass (ENE-26); two independent enumerations of random chains agree |
| D-52 | The point value is the exact minimum of Σ u²/w under all bands and all item limits (ENE-27). The same method gives B3 of stage E: only the weights change | Each item has the value clip(w · k, lower limit, upper limit) with a common factor k that changes only where a band holds. Tried on thousands of random chains: no feasible exchange improves the result; B1 and B3 of ENE-14 are reproduced. The shortest path through the bands of draft 0.1 ignored the item limits and put impossible energy into parkings |
| D-53 | Computation in SoC percentage points; kWh limits (PAR-54 to PAR-58, P · Δt, wallbox) are converted to points with the capacity | The displayed SoC is the measurement (D-18). Ranges depend on the capacity through these limits, so a new capacity recomputes everything |
| D-54 | Energy values are not stored. They are a pure function of the published evaluation rows and the capacity, computed with each publication and at the start, and kept in memory | A later charge can change an earlier value, far beyond the scope of a bounded run. 3,000 trips with regular charges took about 0.1 s; the time grows with the square of the trips between two charges (1,500 without any charge: 4 s), hence the executor. No second publication, no stale rows |
| D-55 | The additional evidence is stored in the existing JSON column `evidence` of `segment`, `charging_segment` and `wallbox_session`. The schema stays at 3 | A changed algorithm version already rebuilds everything (ANA-05), and going back to 0.2.x does the same. Stage E brings schema 4 with the parameter revisions |
| D-56 | Energy conflicts are part of the computed result, not rows of `finding` | The CHECK of `finding.kind` would need a schema change; a conflict follows from the same rows |

## 4 Requirements

Terms: An **anchor** is a time at which the battery energy is limited to a
band. An **item** is a trip, a parking or a charge; an **interval** lies
between two neighbouring anchors and contains one or more items. "Point"
always means a percentage point of the SoC; "point value" is the single value
of ENE-27.

### ENE-23 Anchors [ENE-02, ENE-08, ENE-22; F-40]

The basic band of a displayed SoC q is [q − 0.5, q + 0.5], cut to [0, 100].

1. **ENE-23.1 Departure:** the SoC valid `POLL_CLUSTER_US` after the departure report, basic band.
2. **ENE-23.2 Departure without a report:** the SoC before the first mileage increase, basic band with the lower bound reduced by PAR-52 `soc_settle`.
3. **ENE-23.3 Parked:** the first SoC at least `soc_lag` after the end of the trip and before the next departure or charging start; basic band with the lower bound reduced by `soc_settle`. If there is none, there is no parked anchor; the departure or charging start follows directly.
4. **ENE-23.4 Charging start:** [q₁ − 0.5 − P · Δt, min(q₀, q₁) + 0.5]. q₁ is the first SoC during charging, q₀ the last SoC before it, Δt the time from the lower bound of the start to q₁, P the higher of the highest power reported in this charge and PAR-69 `power_floor`. Without q₁ or q₀ there is no charging start anchor.
5. **ENE-23.5 Charging end:** `soc_end` (TRP-11), basic band. If the first observation not charging is missing, the upper bound is raised by P · Δt, Δt from the last SoC to the upper bound of the end.
6. **ENE-23.6 Imported trip (MyŠkoda):** start SoC as 23.1, end SoC as 23.3.
7. **ENE-23.7** A quarantined SoC (TRP-10) is never an anchor.
8. **ENE-23.8** A charging end anchor of at least PAR-53 `soc_full` or at the charge limit carries `near_full`. The flag changes no value.
9. **ENE-23.9** If a time bound that a rule needs is unknown, the limit that depends on it is open (0 or 100 for a band, no upper limit for a parking).
10. **ENE-23.10** While no departure or charging start follows the newest parked anchor, all values that depend on it carry `provisional`.

**Why:** The display runs behind after a trip, never ahead (section 1). A parked value taken as exact cuts consumption from the trip; a value read before the display has settled can be wrong by more than `soc_settle`; one read during a charge adds charged energy to the trip.
**If it fails:** a missing anchor merges the two intervals beside it; the other anchors stay as they are.

### ENE-24 Items and their limits [ENE-03, ENE-13]

1. **ENE-24.1 Trip** of distance d: [−PAR-54 · d, PAR-55 · d + PAR-56]. A `combined_segment` additionally has the upper limit of a parking of its whole duration.
2. **ENE-24.2 Parking:** lower limit 0, upper limit PAR-57 `standby_max` · duration + climate allowance. The duration runs from the lower bound of the end before to the upper bound of the start after it.
3. **ENE-24.3 Climate allowance:** PAR-58 `climate_max` · the time in which `climate.air_conditioning` can have been on, i.e. from the last observation `off` before to the first `off` after every state that is neither `off` nor unavailable. If a part of the parking is not observed, PAR-71 `climate_unseen_max` is added once. An imported parking is not observed.
4. **ENE-24.4 Charge:** withdrawal between −L_hi and −L_lo of ENE-28. Consumption on the cable is contained in L and has no item of its own.
5. **ENE-24.5** An `unallocated` segment has the limits of a trip of the same distance. Its energy is `unexplained_energy`, never driving energy.
6. **ENE-24.6** Distances in miles are converted with 1.609344.

**Why:** The limits exclude the impossible. If they described the usual, an unusual trip would become a conflict.

### ENE-25 Exclusion of charging [ENE-04, ENE-08; F-41]

1. **ENE-25.1 Excluded:** the charging state is observed without a gap as not charging (TRP-07); a gap of at most PAR-59 `charge_gap_max` counts as observed if the vehicle does not charge before and after it and the SoC after it is not higher than before it.
2. **ENE-25.2 Assumed absent:** charging is not excluded and no source reports one, but the SoC after the unobserved part is not higher than before it. The values are computed as in 25.1 and carry `assumed_uncharged`, also in every sum that contains them.
3. **ENE-25.3 Possible:** in all other cases the trips of the interval have only a lower bound and no point value, and the chain is cut after the interval.
4. **ENE-25.4 Hidden charge** (TRP-10): a charge with L ≥ gain − 1 point, no upper bound and no point value; 25.3 applies to its interval.
5. **ENE-25.5 Public charge of an app trip:** a charge inside the trip with the reported SoC gain ± 1 point per stop. If own charges lie in the time range of the app trip, only they count. If their gain is smaller than the reported one by more than the tolerance, 25.3 applies to the trip.
6. **ENE-25.6** A **run** is a series of trips and parkings between two charges, cuts or changes of the odometer chain. It ends before an interval with `charge_bridged` and a new one begins after it.

**Why:** A charge that nobody saw makes a trip look cheap. A charge that two sources report must not count twice.

### ENE-26 Range [ENE-13; D-51]

1. **ENE-26.1** For anchors with bands B_a and intervals whose items' limits add up to [lo_a, hi_a], the forward pass keeps for each anchor the energies reachable from the left, the backward pass those reachable from the right.
2. **ENE-26.2** The range of an interval is [lowest left − highest right, highest left − lowest right]. The range of one item is that minus the limits of the other items of the interval, cut to its own limits.
3. **ENE-26.3** The range is exact: every value in it is compatible with all anchors and limits, no other value is.
4. **ENE-26.4** The range is available for every trip and charge outside a conflict; its upper bound can be missing (25.3).
5. **ENE-26.5** An interval that contains a charge together with trips, because a charging anchor is missing, uses the same formula and carries `charge_bridged`.

### ENE-27 Point value [ENE-04, ENE-14; D-52, F-39, F-40]

1. **ENE-27.1 Ends:** the anchors at the ends of all runs are fixed in time order, each at the value nearest to its displayed SoC that is still compatible with all bands, limits and ends fixed before. The displayed value of a charging start is min(q₀, q₁).
2. **ENE-27.2 Distribution (B1):** between fixed ends the values minimize Σ u²/w within all bands and item limits. The weight w is the distance of a trip; for a parking its duration · PAR-60 `standby_expected` / 0.2 kWh/km, at least 1 m.
3. **ENE-27.3** A point value exists only if the displayed SoC falls by at least PAR-61 `point_min_drop` over the run and the interval contains no charge.
4. **ENE-27.4** The method is `window` for a run with a single trip, otherwise `distance`. Both are model-based allocations and are never called a measurement.
5. **ENE-27.5** Consumption per 100 km of a trip exists only with a point value and from PAR-62 `trip_min_distance` on.
6. **ENE-27.6** `implausible` marks a trip whose consumption by 27.5 lies outside PAR-63 `plausible_band`. The flag changes no value.

**Why:** With fixed ends in the middle of one-sided bands the last trip before a fast charge would get energy that the charge brought. With limits checked only for trips, parkings would take what no parking can use.
**Consequence:** between two cuts, conflicts or bridged intervals the point values of trips, parkings and charges add up to the SoC difference; every point value lies inside its range.

### ENE-28 Charging and wallbox energy [ENE-08 to ENE-11]

1. **ENE-28.1 L** (net energy into the battery) has as its range the difference of charging end and start anchor (`soc`). With a linked session it is intersected with [η_lo · W_lo, η_hi · W_hi], η from PAR-64 `eta_ac` (`soc+wallbox`). Without a charging anchor the session alone gives it (`wallbox`), without both L is unknown. The point value of L is the difference of the ends fixed by ENE-27.1; without both charging anchors there is none.
2. **ENE-28.2 W_lo** of a session is its highest reported session energy until the next reset or session, minus the start value. The start value is 0 after a reset; otherwise the last value before the start plus the possible missing step of the session before (its highest power · time from the first report of its highest energy value to its end). W_lo is never below 0.
3. **ENE-28.3 W_hi** = W_lo + highest reported power of the session · time from the first report of its highest energy value to its end + the missing step subtracted by 28.2. Without a reported power W_hi is unknown. Energy in Wh or MWh and power in W are converted first.
4. **ENE-28.4 Total counter:** it checks W only if its last report before the start and its first report at least PAR-65 `meter_lag` after the end enclose no other session. A difference outside [W_lo − PAR-70, W_hi + PAR-70 `meter_tolerance`] extends the range to it and sets `meter_conflict`. Without the session energy role the difference itself is W under the same condition, otherwise W is unknown.
5. **ENE-28.5 Assignment:** W belongs to a vehicle only if the session is `linked` (TRP-12). An `ambiguous` or unlinked session is wallbox energy without a vehicle and is never split. If it overlaps a hidden charge, that charge carries `wallbox_candidate`; no value changes.
6. **ENE-28.6** An increase of the total counter beyond all sessions is shown separately as energy outside of sessions, never below 0.
7. **ENE-28.7 Implied efficiency** L / W is a range for charges with a gain of at least PAR-66 `eta_min_gain`, from the SoC range alone. It changes no parameter.
8. **ENE-28.8** W and L are never added and never stand in for each other. A charge elsewhere has no W.
9. **ENE-28.9** If L_lo from the SoC, divided by the longest possible duration of the charge, exceeds the highest reported power by more than PAR-67 `power_tolerance`, the charge is a conflict.

**If it fails:** a missing or silent wallbox costs only W and the narrowing of L. The trips keep their values from the SoC.

### ENE-29 Conflicts [ENE-03, ENE-04]

1. **ENE-29.1** If the forward pass has no value left at an anchor, the conflict is the shortest series of intervals ending there that has no solution on its own.
2. **ENE-29.2** All items of the conflict and the nearest trip or charge on each side of it (the neighbours) get the energy "unknown" with the reason `conflict`.
3. **ENE-29.3** The chain is cut beyond the neighbours, so no anchor between them affects any other value.
4. **ENE-29.4** If the ranges of L from SoC and wallbox do not intersect, both stay visible, the balance uses the SoC range, and the charge carries `source_conflict`.
5. **ENE-29.5** No band and no limit is widened to remove a conflict. The diagnostics count the conflicts.

**Why:** A wrong display usually shows only one interval later. The trip or charge before it then looks valid and is wrong; hence the neighbours.

### ENE-30 Sums and periods [ENE-06, STA-02; ANA-07]

1. **ENE-30.1** A trip belongs to the period of its distance (F-28), a charge to the period of the upper bound of its start.
2. **ENE-30.2 Driving energy** is the sum of the point values of all trips (`candidate_trip`, `combined_segment`) that have one: the **qualified** trips.
3. **ENE-30.3** Its range covers the same trips. For each unbroken series of them within a run: lower bound = range of the outer anchors, lower end, minus the upper limits of all other items between; upper bound = upper end minus the lower limits of those items; both cut to the sum of the single ranges. Series are added.
4. **ENE-30.4 Charging energy** is the sum of the point values of L of the charges that have one; its range is the sum of their ranges. The number of charges left out accompanies the sum.
5. **ENE-30.5 Consumption** = 100 · driving energy / distance of the qualified trips. It is never an average of trips, and exists only from PAR-68 `period_min_distance` of that distance on.
6. **ENE-30.6 Energy coverage** = distance of the qualified trips / known distance. It accompanies every sum of driving energy.
7. **ENE-30.7** Driving energy is 0 for a period with evidence but without any segment. Charging energy is 0 for a period without a charge in which charging is excluded or assumed absent throughout. In all other cases without a point value there is no value.

### ENE-31 Capacity [ENE-02, ENE-19, ANA-02; F-37]

1. **ENE-31.1** The vehicle settings get the optional field "Usable battery capacity", 10 to 150 kWh, both included.
2. **ENE-31.2** Without it there are no energy values from the SoC. A repair issue points to the field once per vehicle; it disappears when the field is filled or the issue is ignored.
3. **ENE-31.3** It applies to the whole data set of the vehicle. A change recomputes the values in memory and sends a notice with a new revision (D-47). It neither reloads the hub nor starts a recording session or an evaluation run, and it is not part of the configuration hash.
4. **ENE-31.4** Every result names the capacity and the algorithm version it was computed with.

### ANA-08 Computation [ANA-01, ANA-03; D-54, D-55]

1. **ANA-08.1** `evidence` gets the key `energy`. Segment: the SoC anchors with their times and the evidence of ENE-24.3 and ENE-25 for the trip and for the parking after it. Charge: the values of ENE-23.4 and 23.5 and the same evidence for the parking after it. Session: W_lo, W_hi, the check of ENE-28.4 and its flags. For this the evaluation also reads `climate.air_conditioning`, `number.charge_limit` and `wallbox_energy_total`; all three are already recorded, and a missing one costs only what depends on it.
2. **ANA-08.2** The evidence of a parking is a list of intervals. It keeps growing after its trip or charge is settled: a bounded run keeps the part before its cutoff and recomputes the part after it.
3. **ANA-08.3** A bounded run and a rebuild give the same `energy` evidence for the same input state.
4. **ANA-08.4** No other consumer of `evidence` uses the key `energy`; findings contain no SoC or energy value.
5. **ANA-08.5** The energy is computed in an executor job from rows read in pages (D-33). The result belongs to one published run and replaces the previous one as a whole.
6. **ANA-08.6** The notice about a publication goes out when the computation has ended or failed. Every energy result carries its run number; sensors and API use it only together with rows of the same run, also for a request or a rollover while the computation is still running, and otherwise show no energy.
7. **ANA-08.7** If the computation fails, trips and distances are published as before, all energy values are missing, and the diagnostics name the reason code. The recording is not affected.
8. **ANA-08.8** Logs, diagnostics and repair issues contain counts, shares, states and reason codes, but no energy, SoC or capacity value (D-43).

### ANA-09 Energy sensors [ANA-04; F-38]

| Sensor | State | Device class, state class |
|---|---|---|
| `driving_energy`, `driving_energy_<period>` | Driving energy in kWh | `energy`, `total` |
| `charging_energy`, `charging_energy_<period>` | Energy into the battery in kWh | `energy`, `total` |
| `consumption`, `consumption_<period>` | kWh/100 km | none, `measurement` |
| `unassigned_wallbox_energy` (hub) | Sum of W_lo of the sessions without a vehicle in kWh | `energy`, `total` |

1. **ANA-09.1** Attributes: lower and upper bound, view state, `assumed_uncharged` if it applies, `previous` for periods; driving energy and consumption also energy coverage, driving energy also `unexplained_energy`, charging energy also the assigned wallbox energy and the number of charges left out, the hub sensor also the energy outside of sessions.
2. **ANA-09.2** The value and the absence of a value follow ENE-30. The hub sensor needs no capacity; without a wallbox role it does not exist.
3. **ANA-09.3** Periods, boundaries and rollover follow ANA-07, the state of a period without a trip or charge ENE-30.7.
4. **ANA-09.4** No sensor is `total_increasing`: a later charge or import may lower a value. The README recommends the counter of the wallbox for the energy dashboard.

### LOG-10 Read API [LOG-04, LOG-05]

1. **LOG-10.1** `overview` adds driving energy, consumption, charging energy, wallbox energy and energy coverage of the period and the one before; `trips` and `charges` add per row the point value, the range, the method or source and the flags; `quality` adds the number of conflicts, the share of assumed windows and whether the capacity is missing.
2. **LOG-10.2** Without energy the new fields are null. Existing fields keep their name, type and meaning.

## 5 Parameters

| ID | Name | Initial value | Basis |
|---|---|---|---|
| PAR-52 | `soc_settle` | 2 points | Observed: highest decrease between parking and departure |
| PAR-53 | `soc_full` | 98 % | ENE-08: anchors near 100 % |
| PAR-54 | `trip_recovery_max` | 0.1 kWh/km | Assumed: long descent |
| PAR-55 | `trip_energy_max` | 0.6 kWh/km | Assumed: far above the plausible band |
| PAR-56 | `trip_start_max` | 3 kWh | Assumed: heating a cold vehicle on a short trip |
| PAR-57 | `standby_max` | 20 W | Assumed: about ten times the expected value |
| PAR-58 | `climate_max` | 7 kW | Assumed: cabin and battery heating |
| PAR-59 | `charge_gap_max` | 30 min | Restarts and failed polls (section 1 of `spec-0.2.md`) |
| PAR-60 | `standby_expected` | 2 W | Order of magnitude from long parkings |
| PAR-61 | `point_min_drop` | 2 points | Below it the rounding is as large as the value |
| PAR-62 | `trip_min_distance` | 5 km | ENE-18 |
| PAR-63 | `plausible_band` | 8–40 kWh/100 km | ENE-18 |
| PAR-64 | `eta_ac` | 0.80–0.98 | ENE-09, upper value raised after section 1 |
| PAR-65 | `meter_lag` | 75 min | Observed: total counter reported about hourly |
| PAR-66 | `eta_min_gain` | 10 points | Below it the range says nothing |
| PAR-67 | `power_tolerance` | 20 % | Assumed: quantization of SoC and time |
| PAR-68 | `period_min_distance` | 20 km | F-39 |
| PAR-69 | `power_floor` | AC 11 kW, DC and unknown type 200 kW | Assumed: the highest power may lie between two reports |
| PAR-70 | `meter_tolerance` | 0.1 kWh | Resolution of the counters |
| PAR-71 | `climate_unseen_max` | 3 kWh | Assumed: one preconditioning |

"At least", "at most" and "from … on" include the limit itself. The values
that decide on stored evidence (PAR-59) are part of the configuration hash;
the others only affect the computation in memory.

## 6 Tests

### 6.1 Rules for tests (T-QAS-04, F-42)

1. **A test for every rule.** Each numbered rule of section 4 is named in the docstring of the test that decides it. `tests/test_rules.py` compares the numbers of this document with the tests and fails for a rule without a test and for a number that does not exist. It is switched on with the last step of section 7.
2. **Every limit three times:** just below, exactly at and just above it.
3. **What must not happen** is asserted too: the flag that does not appear, the neighbour that keeps its value, the sensor without a state instead of 0.
4. **Known truth where possible:** a simulated vehicle has a true energy per trip; the test compares with it and not with a copy of the formula.
5. **Injected faults:** the faults named in section 6.2 are applied to a copy one by one and must each be found. In addition `scripts/fault_sample.py` changes single comparisons, signs and logical operators in a copy of the pure modules and runs their tests. Before a release every fault in `energy.py` is found by a test, or is listed with the reason why it changes no result. It runs on request, not in CI, and adds no dependency.
6. **Lean:** cases go into tables of one test, not into one test each. A new test must find a fault that no other test finds.

Basis: at 0.2.1 the tests reach 94 % of all branches, but a random sample of 96
injected faults in four pure modules left 22 undetected, more than half of
them exactly at a limit. Reached lines therefore say little about found faults.

### 6.2 Cases

Place P unless stated; all data synthetic (GRD-06). "Fault" is a wrong
implementation that the test must reject.

| ID | Rules | Case | Expected | Fault |
|---|---|---|---|---|
| T-ENE-01 | ENE-23.1 to 23.9, ENE-24.1 to 24.6 | One anchor of each kind from a simulated vehicle that is polled; SoC sent just after the departure report; charge that starts just before, at and just after `soc_lag`; charge without a first observation not charging, without a lower start bound; quarantined value next to an anchor; 97, 98 and 99 % and the charge limit; `combined_segment`; 0, 1 and 100 %; rounding down instead of to nearest between 1 and 99 %; miles; climate control on, unavailable and unobserved | Bands and limits as numbers in a table; equal ranges for both kinds of rounding; the true energy inside the band | q₀ ignored; Δt from the upper bound of the start; parked value read before `soc_lag`; quarantined value used |
| T-ENE-02 | ENE-26.4, ENE-27.3 to 27.6, ENE-30.1 to 30.7 | Example of ENE-05; downhill trip; `unallocated` between two trips; period boundary inside a run; run with one trip without a value; period without a segment, with only `unallocated`, with a possible charge; run with one and with several trips; drop of 1, 2 and 3 points; qualified distance 19.9, 20 and 20.1 km | Point value inside the range in every sum; pooled consumption differs from the mean of the trips and is the one shown; coverage and method as numbers and names in the table; 0 and "no value" as in 30.7 | Range of the outer anchors without subtracting other items; sum over trips and range over different trips |
| T-ENE-05 | ENE-27.1, ENE-27.2, ANA-08.5 | Short trips without a change of the display, then later anchors, then a fast charge whose first SoC comes 5 min after the start; long parking between two short trips | Expected point values as numbers; trips, parkings and charges add up to the SoC difference after every step; no energy counted twice | Values kept from the run before; ends at the middle of the band; ends fixed in reverse order; parking weight ten times too high |
| T-ENE-06 | ENE-24.4, ENE-26.5, ENE-28.1, ENE-29.4 | ENE-10 with the parameters of section 5; each item follows the one before at once and with the same displayed SoC, the first SoC during charging comes with the start (Δt = 0): with charging anchors; without any SoC between 80 % and 90 %; the same without a charging measurement; SoC and wallbox without an intersection | A 2.31–3.85, L 10.01–11.55, B 3.85–5.39 kWh; A 1.45–5.22, L 9.92–12.15, B 3.85–5.39 kWh with `charge_bridged` and no point value for A; A only the lower bound −2.0 kWh, L unknown, B 3.85–5.39 kWh; last case: SoC range and `source_conflict` | L from the wallbox instead of the intersection; A = 0 |
| T-ENE-07 | ENE-25.1 to 25.6 | Gaps of 29, 30 and 31 min with an SoC change of −1, 0 and +1; imported trips; public stop with and without the same charge in the own recording; two stops of which one is recorded; hidden charge; new odometer chain | Table of state and flag for each case; the same charge counts once; the flag appears in the sum | Flag lost in the sum; charge counted twice |
| T-ENE-08 | ENE-28.2 to 28.8 | Session with reset, without reset after a session with a missing step, without the last step; the last value repeated just before the end; no power role; Wh, MWh and W; one counter report for two sessions; first counter report 74, 75 and 76 min after the end; both counters apart by less, exactly and more than PAR-70; two vehicles overlapping; guest vehicle; energy outside of sessions; charge elsewhere; gain of 9, 10 and 11 points | The true W always inside [W_lo, W_hi]; assignment only for linked sessions; nothing negative | W_hi = W_lo; start value ignored; time from the last instead of the first report |
| T-ENE-09 | ENE-26.1, 26.2, ENE-27.2 | Example of ENE-14 with the ends fixed at exactly 80 and 78 %, with item limits [0, ∞) and with those of section 5; weights of B1 and B3 | First: the table of ENE-14. Second: ranges −0.15–0.385, 0–1.305, −0.2–0.77 and 0.385–1.155 kWh; the same B1 | Other weights; limits not applied |
| T-ENE-12 (part) | ENE-27.5, 27.6, ENE-28.9 | Trips of 4.9, 5 and 5.1 km; consumption just below, at and just above 8 and 40; charge just within and just above the tolerance of the power | Flag and consumption exactly as in the rules; the value itself unchanged | Limit excluded; value clamped |
| T-ENE-16 | ENE-23.3, 23.10 | Display falls only at the next departure after a parking of 2 h, by 0, 1, 2, 3 and 4 points; newest trip | Up to 3 points no conflict (3 only just, by the rounding of both values) and the energy belongs to the trip; 4 points are a conflict unless climate control can explain them; `provisional` until the departure | `soc_settle` of 1; energy given to the parking |
| T-ENE-17 | ENE-26.3, ENE-27.1, 27.2 | Random chains with integer limits against the enumeration of all solutions; random chains with bands and limits against random feasible exchanges; simulated vehicles with a known energy per trip, rounding, late display, charges and climate control | The same ranges and the same chains without a solution; no exchange improves the point values; the true energy always inside the range | Any error of the passes |
| T-ENE-19 | ENE-29.1 to 29.5 | One wrong display value inside a run, at a departure, after parking, at the end and at the start of a charge | Every wrong trip and charge is unknown; everything beyond the neighbours has exactly the values it has without the wrong part; the diagnostics count one conflict | Cut at the edge of the conflict; only trips as neighbours; band widened |
| T-ENE-18 | Section 1, section 5 | R, read-only: before the release on a copy of a backup, after the installation through the read API | Every conflict explained here in one sentence, otherwise no release; each "not observed" line of section 1 updated; parameters confirmed or changed with a note | – |
| T-ANA-05 | ANA-08.5 to 08.7, ANA-09.1 to 09.4, ENE-31.1 to 31.4 | Request and rollover between publication and end of the computation; failing computation; every attribute with and without its input; capacity missing, 9.9, 10, 150, 150.1 and changed; hub without a capacity and without a wallbox; update from 0.2.x and back; restart; midnight | Energy and distance always of the same run; one issue per vehicle; no reload, no new session and no evaluation run after a new capacity, but a new revision; sensors without a state instead of 0 | Notice before the energy; capacity in the hash |
| T-ANA-06 | ANA-08.4, 08.8 | Synthetic year of T-TRP-08; all texts of findings, logs, diagnostics and issues | Each read job within PAR-51; computation for the year under 1 s in the executor; no value of energy, SoC or capacity | An SoC value of `energy` in the text of a finding |
| T-ANA-07 | ANA-08.1 to 08.3 | Parkings of 23, 25 and 60 h after a trip and after a charge, with a gap and climate control on the second day; a run after every hour | The evidence of the bounded runs equals that of a rebuild | Parking frozen together with its trip |
| T-LOG-12 | LOG-10.1, 10.2 | Shapes of the answers with and without energy; the page of 0.2.x with the new answers | `shapes.json` extended; the page unchanged | 0 instead of null without energy |

T-ENE-03, T-ENE-04, T-ENE-10, T-ENE-11 and T-ENE-13 to T-ENE-15 belong to stage E.

## 7 Order of implementation

Each step ends with all checks, a commit and a push.

1. Module `energy.py`: bands, chain, ranges, point values, conflicts and sums as pure functions, with T-ENE-09, T-ENE-17 and T-ENE-19; `scripts/fault_sample.py`.
2. Corrections in 0.2 code that the anchors need: `soc_after` gets the limit that TRP-10 already demands (it is missing in the call), and the SoC at the departure allows for the poll cluster.
3. Evidence of the evaluation: anchors, exclusion of charging, climate control, parkings, wallbox energy, with T-ENE-01, T-ENE-07, T-ENE-08, T-ENE-16 and T-ANA-07.
4. Balance over the published rows with T-ENE-02, T-ENE-05, T-ENE-06 and T-ENE-12.
5. Capacity in the vehicle settings, computation with each publication, sensors, texts in English and German, with T-ANA-05 and T-ANA-06.
6. Read API with T-LOG-12; diagnostics; README.
7. `tests/test_rules.py` and the fault sample for `energy.py` (T-QAS-04); T-ENE-18 on a copy of a backup; then release 0.3.0 and the update on R with the owner's approval (F-12).

## 8 Out of scope

- The page for energy (stage D) and the learning model with charging diagnosis C/η (stage E).
- Reference estimate B2: without a learned or entered rated consumption it would be a guess; it comes with the vehicle profile (ENE-19).
- Integrated charging power as an energy source (ENE-09): its system boundary is not proven.
- Manual energy entries, cost, photovoltaics, V2X.
- Common sum constraint for two vehicles that charge overlapping (ENE-11, "at most").

## 9 Differences from `specification.md` 3.3

| Topic | Specification 3.3 | This document | Reason |
|---|---|---|---|
| Solver (ENE-12, D-15, R-09) | Two linear programs per trip, solver open | Closed form | D-51, D-52 |
| End anchor of a trip (ENE-22) | First SoC after the lag | The same value with a band open downwards; the next departure or charging start is the firm anchor | Section 1 |
| Charging start anchor (ENE-08) | Last fresh SoC before the start, otherwise the first one during charging | Both together | Section 1 |
| Charging not excluded (ENE-08) | Only a lower bound or a scenario | Point value marked as an assumption if the SoC did not rise | F-41 |
| Disjoint charging sources (ENE-09) | Trips get a scenario or "unknown" | Trips keep the values from the SoC, the charge carries `source_conflict` | The wallbox cannot refute a displayed SoC; trips need no W |
| Intermediate SoC values within a trip (ENE-04) | Usable as anchors | Not used | The display runs behind while driving (section 1) |
| Efficiency (ENE-09) | 0.80–0.95 | 0.80–0.98 | Section 1 |
| Capacity (ENE-02) | 77 kWh | Entered per vehicle | F-37 |
| Reference estimate (ENE-04 B2) | Optional in 0.3 | Stage E | Section 8 |
| Sensors (ANA-04) | Energy coverage and unexplained energy as sensors | Attributes; unassigned wallbox energy as a sensor | Fewer entities |
| Tests T-ENE-03, T-ENE-04 | 0.3 | Stage E | They test the learning model |

## 10 Review

Draft 0.1 was reviewed on 2026-12-26 by an independent reviewer against the
specification, the code and own enumerations, and the revision once more by
the same reviewer. Confirmed: the ranges (ENE-26), the point values (ENE-27,
more than 100,000 random chains), no schema change. Changed:

| Finding | Change |
|---|---|
| Evidence of a parking was frozen 24 h after its trip | ANA-08.2, T-ANA-07 |
| `soc_after` and the SoC at the departure are not what the anchors assumed | ENE-23.1, 23.3, step 2 of section 7 |
| A charge in the own recording and in the export counted twice | ENE-25.5 |
| Range of a period did not contain its value | ENE-30.3 |
| Point value ignored limits of parkings and fixed the ends wrongly | ENE-27.1, 27.2, D-52 |
| A conflict left the neighbouring trip with a wrong value | ENE-29.1, 29.2, T-ENE-19 |
| Capacity in the configuration hash; notice before the energy exists | ENE-31.3, ANA-08.6 |
| W_lo was no lower bound after a session with a missing step | ENE-28.2 |
| Re-check: neighbours of a conflict include charges and the cut lies beyond them; unsettled value before `soc_lag`; repeated energy report; incomplete recording of public charges; 0 only without any segment; no reload after a new capacity | ENE-29.2, 29.3, 23.3, 28.3, 25.5, 30.7, 31.3 |
| Unclear quantities, limits without a case, vague expected results | Numbered rules, sections 5 and 6 |
