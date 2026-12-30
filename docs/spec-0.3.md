# Škoda Analytics – Implementation specification 0.3.0 (energy balance)

| | |
|---|---|
| **Version** | 1.1 (1.0 approved by the owner on 2026-12-26, after two independent reviews; 1.1 adds the standby energy, ordered by the owner on the same day, and the corrections of the code reviews, section 10); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-26 |
| **Refines** | Stage C of `roadmap.md`: ENE-01 to ENE-06, ENE-08 to ENE-13, ENE-18 and ENE-22 of chapter 16, ANA-04 for the energy sensors, and T-ENE-01, T-ENE-02, T-ENE-05 to T-ENE-09, T-ENE-12 and T-ENE-16 of `specification.md` 3.3 |
| **Release** | 0.3.0: first energy values; no schema change |
| **Status** | Approved. This document wins over `specification.md` for 0.3.0 where both differ; the differences are listed in section 9. |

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
| Observed | The first SoC during charging came with the first or second poll after the start, the final SoC within a minute of the end | ENE-23.4, ENE-23.6 |
| Observed | The session energy rises in steps of about 1 kWh every 5 to 6 minutes, returns to 0 at plug-in and can continue from an earlier value after a new recording session | ENE-28.2 |
| Observed | The total counter is reported about hourly; one report can contain energy of two sessions | ENE-28.4 |
| Derived | The efficiency of each AC session is known only as a range and only for an assumed capacity (77 kWh, `specification.md` ENE-02). All ranges share the values from about 0.93 to 0.98 | PAR-64 |
| Observed | With the rules of draft 0.3 all anchors of the own recording are compatible, all values lie inside their limits, and the sum of trips, parkings and charges equals the SoC difference exactly | T-ENE-18 |
| Observed | The implementation on a copy of a backup (2026-12-26): no conflict, every value inside its range. The export counts 0.77 kWh per point itself. Where recorded trips can be compared with it, the end SoC is the same and the sum of the energies differs by less than 1 %. Every recorded trip has an outdoor temperature | T-ENE-18 |
| Assumed | Limits of energy per trip and parking (PAR-55 to PAR-58), rounding to whole percent without hysteresis, equal capacity over the whole data set | Section 5 |
| Not observed | A DC charge in the own recording; a charge to 98 % or more; a wallbox outage during a charge; the total counter at a session (the copy is older than the role `wallbox_online`); two vehicles; a second vehicle model (all checked again on 2026-12-26) | T-ENE-18 |

## 2 Owner decisions

| ID | Question | Decision | Affects |
|---|---|---|---|
| F-37 | Where does the battery capacity come from? | Entered per vehicle in its settings (usable capacity in kWh). Without it there are no energy values from the SoC; the first start after the update asks for it with a repair issue. **Consequence:** a new capacity changes all past energy values and makes a jump in Home Assistant's statistics; an ageing battery is not represented. **Alternative:** a fixed 77 kWh, wrong for every other vehicle | ENE-31 |
| F-38 | Which energy sensors? | Driving energy, charging energy and consumption, each in total and per day, week, month and year like the distance (F-23); at the hub the wallbox energy without a vehicle. **Consequence:** 15 more sensors per vehicle, 20 with F-44. **Alternative:** only the totals; periods then only on the page (stage D) | ANA-09 |
| F-39 | How is energy allocated to trips, and how is an uncertain value shown? | **Principle of the owner (2026-12-26):** the energy is distributed over the trips where that makes sense; a trip without a measurement of its own gets an interpolated value. Every value has its range and its method. Consumption per 100 km only from 5 km for a trip and 20 km for a period. If the display falls by less than 2 points over a whole run, or a charge cannot be separated, the trip shows an estimate from the trips around it, marked as such. **Consequence:** estimates never enter the balance or its sums; they stand beside them | ENE-27, ENE-30, ENE-32 |
| F-40 | To what does the energy belong that the vehicle shows only after parking? | To the trip before it. Standby loss is counted separately only as far as the data prove it. **Consequence:** after plugging in at once the display is not yet settled; the value of that trip then rests on the reported charging power, and it is marked | ENE-23, ENE-27 |
| F-41 | Trips from the MyŠkoda export and before gaps in the recording: charging in between cannot be excluded | A value is shown if the SoC did not rise in between, marked as an assumption. Otherwise only a lower bound. **Consequence:** all values from the MyŠkoda export are only assumed. **Alternative:** no values for them | ENE-25 |
| F-42 | How strict are the tests? | The rules of T-QAS-04: a test for every rule, cases at every limit, and a sample of injected faults before each release. They stand in `AGENTS.md` for all later stages. No target for line coverage | T-QAS-04 |
| F-43 | Does a trip have a fixed share of energy besides the one per km? | **Yes, as agreed with the owner:** energy = a + b · distance, and a grows in the cold. The start value of a is 0.2 kWh plus 0.02 kWh per degree below 15 °C; it follows the vehicle's own trips month by month. A journey from the MyŠkoda export with stops counts as two starts. b always comes from the energy to be distributed. The temperature comes from the sensors chosen in the hub options. **Consequence:** short trips get more and long ones less than by distance alone, more so in winter; the sum of a run stays the same, a day can shift if midnight lies inside a run. **Alternative:** by distance alone until stage E; trips under 5 km then look too cheap | ENE-27.2, ENE-32, ENE-33 |
| F-44 | Is the energy lost while parked shown separately? | **Yes, in 0.3.0:** as a value of its own with its range, in total and per day, week, month and year, climate control while parked included. The expected 2 W stay; the real value, also over the temperature, is learned in stage E. **Consequence:** the range is wide, and energy that climate control took while parked mostly counts to the trips until then. **Alternative:** only on the page (stage D) | ENE-34, ANA-09 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-51 | R-09 is decided: closed-form arithmetic in pure Python; no solver, no `numpy` | The anchors of a vehicle form a chain in time, and the items between two neighbouring anchors only add up. On such a chain the ranges of ENE-13 follow exactly from one forward and one backward pass (ENE-26); two independent enumerations of random chains agree |
| D-52 | The point value is the exact minimum of Σ u²/w under all bands and all item limits (ENE-27). The same method gives B3 of stage E: only the weights change | Each item has the value clip(w · k, lower limit, upper limit) with a common factor k that changes only where a band holds. Tried on thousands of random chains: no feasible exchange improves the result; B1 and B3 of ENE-14 are reproduced. The shortest path through the bands of draft 0.1 ignored the item limits and put impossible energy into parkings |
| D-53 | Computation in SoC percentage points; kWh limits (PAR-55 to PAR-58, P · Δt, wallbox) are converted to points with the capacity | The displayed SoC is the measurement (D-18). Ranges depend on the capacity through these limits, so a new capacity recomputes everything |
| D-54 | Energy values are not stored. They are a pure function of the published evaluation rows and the capacity, computed with each publication and at the start, and kept in memory | A later charge can change an earlier value, far beyond the scope of a bounded run. 3,000 trips with regular charges took about 0.1 s; the time grows with the square of the trips between two charges (1,500 without any charge: 4 s), hence the executor. No second publication, no stale rows |
| D-55 | The additional evidence is stored in the existing JSON column `evidence` of `segment`, `charging_segment` and `wallbox_session`. The schema stays at 3 | A changed algorithm version already rebuilds everything (ANA-05), and going back to 0.2.x does the same. Stage E brings schema 4 with the parameter revisions |
| D-56 | Energy conflicts are part of the computed result, not rows of `finding` | The CHECK of `finding.kind` would need a schema change; a conflict follows from the same rows |
| D-57 | Only the ratio of a to b, the **start distance** in km, enters the allocation: the weight of a trip is distance + start distance | With fixed ends, minimizing Σ u²/w gives the same result for w and for any multiple of it (D-52). Tried on an export of real trips with hourly outdoor temperatures, in the order of time and with the SoC between the trips hidden: the error for trips under 5 km fell by about half, below 8 °C, on few trips, to about a sixth; the squared error over all trips fell by 1 to 7 % depending on the measure, which is not proven. The cold share of a was clearly proven (more than four standard errors). A share per km that depends on the temperature (a + b · d + c(T) · d, proposed by the owner) explains less than the cold share of a, is not distinguishable from 0 beside it and improves no allocation; the general level of a cold season is in b anyway, which comes from the energy to be distributed. A free fit without start values was worse on small data. The app joins legs with stops between them into one journey: counting such a journey as two starts lowered the squared error when distributing by about 4 %, clearly different from 0 over all data; on later data held back the direction was the same, but not proven by them alone |

## 4 Requirements

Terms: An **anchor** is a time at which the battery energy is limited to a
band. An **item** is a trip, a parking or a charge; an **interval** lies
between two neighbouring anchors and contains one or more items. "Point"
always means a percentage point of the SoC; "point value" is the single value
of ENE-27.

### ENE-23 Anchors [ENE-02, ENE-08, ENE-22; F-40]

The basic band of a displayed SoC q is [q − 0.5, q + 0.5], cut to [0, 100].

1. **ENE-23.1 Departure:** if the departure report is a change of the SoC, that SoC (`POLL_CLUSTER_US` around the report included), basic band. If it is only a change of the range, q is the last SoC before the poll of the first mileage increase and q_r the one valid at the report: band [min(q, q_r) − 0.5, q_r + 0.5], displayed value q. A change of SoC or range between the start of a charge and its first poll not charging is no departure report.
2. **ENE-23.2 Departure without a report:** the SoC before the first mileage increase, basic band with the lower bound reduced by PAR-52 `soc_settle`. The same applies, with the last SoC before the first increase, if climate control ran between the departure report and the first increase, because the change can come from it. An SoC reported no later than the last observation of the charge before is no departure SoC; then the charging end is the anchor.
3. **ENE-23.3 Parked:** the first SoC at least `soc_lag` after the end of the trip and before the next departure or charging start; basic band with the lower bound reduced by `soc_settle`. If there is none, there is no parked anchor; the departure or charging start follows directly.
4. **ENE-23.4 Charging start:** [q₁ − 0.5 − P · Δt, min(q₀, q₁) + 0.5], displayed value min(q₀, q₁). q₁ is the first SoC during charging, q₀ the last SoC before it, Δt the time from the lower bound of the start to q₁, P the higher of the highest power reported in this charge and PAR-69 `power_floor`. Without q₁ or q₀ there is no charging start anchor.
5. **ENE-23.5 Unsettled charging start:** if q₁ was reported less than `soc_lag` after the end of the trip before, the lower bound of 23.4 is reduced by `soc_settle` and PAR-72 `soc_unsettled`. With q₂, the first SoC during charging at least `soc_lag` after that end, the band is also cut to [q₂ − 0.5 − P · Δt₂, q₂ + 0.5]; for an AC charge the displayed value becomes q₂ minus the highest reported power · time from the middle of the start interval to q₂, cut to the band. Trip, charge and every sum that contains them carry `start_unsettled`. A charge inside a trip always counts as unsettled, because its arrival is unknown.
6. **ENE-23.6 Charging end:** `soc_end` (TRP-11), basic band. If the first observation not charging is missing or separated from the last observation charging by a gap longer than PAR-59 `charge_gap_max`, the upper bound is raised by P · Δt, Δt from the last SoC received while charging to the upper bound of the end, and the charge has no point value. The same applies if the first observation not charging comes later than the last one charging and already has the first mileage increase after it, and to a charge inside a trip. If the charge ends less than `soc_lag` after the arrival, the lower bound is reduced as in 23.5.
7. **ENE-23.7 Imported trip (MyŠkoda):** start SoC with the basic band, end SoC as 23.3.
8. **ENE-23.8** A quarantined SoC (TRP-10) is never an anchor.
9. **ENE-23.9** A charging end anchor of at least PAR-53 `soc_full` has a lower bound reduced by PAR-73 `full_settle`. It carries `near_full`, as does one at the charge limit, whose band stays as it is.
10. **ENE-23.10** If a time bound that a rule needs is unknown, the limit that depends on it is open (0 or 100 for a band, no upper limit for a parking).
11. **ENE-23.11** While no departure or charging start follows the newest parked anchor, all values that depend on it carry `provisional`.

**Why:** The display runs behind after a trip, never ahead (section 1). A parked value taken as exact cuts consumption from the trip; a value read before the display has settled can be wrong by more than `soc_settle`, and after plugging in at once most of a short trip would be missing; one read during a charge adds charged energy to the trip. Near 100 % the display may correct itself later (ENE-08).
**If it fails:** a missing anchor merges the two intervals beside it; the other anchors stay as they are.

### ENE-24 Items and their limits [ENE-03, ENE-13]

1. **ENE-24.1 Trip** of distance d: [0, PAR-55 · d + PAR-56]. A `combined_segment` additionally has the upper limit of a parking of its whole duration.
2. **ENE-24.2 Parking:** lower limit 0, or −r points if the displayed SoC rises by r ≤ 2 points over the parking without a charge (TRP-10 ignores such a rise); upper limit PAR-57 `standby_max` · duration + climate allowance. The duration runs from the lower bound of the end before to the upper bound of the start after it. If climate control ran between the departure report and the first mileage increase, the parking lasts until that increase.
3. **ENE-24.3 Climate allowance:** PAR-58 `climate_max` · the time in which `climate.air_conditioning` can have been on, i.e. from the last observation `off` before to the first `off` after every state that is neither `off` nor unavailable. If a part of the parking longer than PAR-59 is not observed, PAR-71 `climate_unseen_max` is added once. An imported parking is not observed. After a trip that contains a charge, the evidence is that of the parking after the later of the two.
4. **ENE-24.4 Charge:** withdrawal between −L_hi and −L_lo of ENE-28. Consumption on the cable is contained in L and has no item of its own.
5. **ENE-24.5** An `unallocated` segment has the limits of a trip of the same distance. Its energy is `unexplained_energy`, never driving energy.
6. **ENE-24.6** Distances in miles are converted with 1.609344.

**Why:** The limits exclude the impossible. If they described the usual, an unusual trip would become a conflict.

### ENE-25 Exclusion of charging [ENE-04, ENE-08; F-41]

1. **ENE-25.1 Excluded:** the charging state is observed without a gap as not charging (TRP-07); a gap of at most PAR-59 `charge_gap_max` counts as observed if the vehicle does not charge before and after it and the SoC after it is not higher than before it.
2. **ENE-25.2 Assumed absent:** charging is not excluded and no source reports one, the vehicle does not charge at either edge of the unobserved part, and the SoC after it is not higher than before it. The values are computed as in 25.1 and carry `assumed_uncharged`, also in every sum that contains them.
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

1. **ENE-27.1 Ends:** the anchors at the ends of all runs are fixed in time order, each at the value nearest to its displayed value (ENE-23) that is still compatible with all bands, limits and ends fixed before.
2. **ENE-27.2 Distribution:** between fixed ends the energy of a run is distributed over **all** its trips and parkings, also over a trip during which no SoC was reported or the display did not change. The values minimize Σ u²/w within all bands and item limits. The weight w of a trip is its distance plus the start distance of ENE-33, that of an `unallocated` segment its distance; for a parking its duration · PAR-60 `standby_expected` / 0.2 kWh/km, at least 1 m.
3. **ENE-27.3** The values of 27.2 exist for every trip whose interval contains no charge and is neither cut by 25.3 nor part of a conflict. A trip **shows** its value only if the displayed SoC falls by at least PAR-61 `point_min_drop` over the run; otherwise the reason is `below_resolution` and ENE-32 applies. The sums of ENE-30 use the value in both cases.
4. **ENE-27.4** The method is `window` for a run with a single trip, otherwise `allocated`. Both are model-based allocations and are never called a measurement.
5. **ENE-27.5** Consumption per 100 km of a trip exists only with a shown value and from PAR-62 `trip_min_distance` on.
6. **ENE-27.6** `implausible` marks a trip whose consumption by 27.5 lies outside PAR-63 `plausible_band`. The flag changes no value.

**Why:** With fixed ends in the middle of one-sided bands the last trip before a fast charge would get energy that the charge brought. With limits checked only for trips, parkings would take what no parking can use. If trips with a drop of 0 or 1 point were left out of the sums, only those rounded upwards would remain, and short trips would look up to half as expensive again.
**Consequence:** between two cuts, conflicts or bridged intervals the point values of trips, parkings and charges add up to the SoC difference; every point value lies inside its range.

### ENE-28 Charging and wallbox energy [ENE-08 to ENE-11]

1. **ENE-28.1 L** (net energy into the battery) has as its range the difference of charging end and start anchor (`soc`). With a linked session it is intersected with [η_lo · W_lo, η_hi · W_hi], η from PAR-64 `eta_ac` (`soc+wallbox`). Without a charging anchor the session alone gives it (`wallbox`), without both L is unknown. The point value of L is the difference of the ends fixed by ENE-27.1; without both charging anchors or with a raised end (23.6) there is none.
2. **ENE-28.2 W_lo** of a session is its highest reported session energy until the next reset or session, minus the start value. The start value is 0 after a reset; otherwise the last value before the start plus the possible missing step of the session before (its highest power · time from the first report of its highest energy value to its end). W_lo is never below 0. After a new recording session the value counts from the last one before. If it is higher than that one, a reset can have gone unseen: then the start value is 0 for W_hi, and the last value before is part of the missing step for W_lo. A higher value that appears after an interruption and after the end of the session belongs to a session that nobody saw and does not count.
3. **ENE-28.3 W_hi** = W_lo + highest reported power of the session · time from the first report of its highest energy value to its end + the missing step subtracted by 28.2. Without a reported power W_hi is unknown. Energy in Wh or MWh and power in W are converted first.
4. **ENE-28.4 Total counter:** its difference is the value valid PAR-65 `meter_lag` after the upper bound of the end minus the value valid at the lower bound of the start. Silence is an unchanged value (TRP-07). It exists only if the wallbox was observed at both times, the session before ended at least `meter_lag` before the start and the next one does not start before `meter_lag` after the end. A difference outside [W_lo − PAR-70, W_hi + PAR-70 `meter_tolerance`] extends the range to it and sets `meter_conflict`. Without the session energy role the difference itself is W, otherwise W is unknown.
5. **ENE-28.5 Assignment:** W belongs to a vehicle only if the session is `linked` (TRP-12). An `ambiguous` or unlinked session is wallbox energy without a vehicle and is never split. If it overlaps a hidden charge, that charge carries `wallbox_candidate`; no value changes. If such a session has unknown energy, the sum without a vehicle has no upper bound; the same applies to the sum of the assigned sessions of a period; if none has a known one, the sum is unknown, not 0. Since 0.5.8 a session after a charge (`after`, TRP-12) is not without a vehicle: its W stands with that charge as `on_cable`, apart from the energy and the W of the charge, and enters no efficiency. If a person links it, or takes the wallbox session from that charge, this ends.
6. **ENE-28.6** Energy outside of sessions is the increase of the total counter from `meter_lag` after the end of a session to the start of the next one, added over all pairs in which both values exist. A decrease counts as 0. A session after a charge (28.5) is none here, so its energy is contained.
7. **ENE-28.7 Implied efficiency** L / W is a range for charges with a gain of at least PAR-66 `eta_min_gain`, from the SoC range alone. Its upper bound is at most 100 %; if its lower bound is higher, there is none, because the two sources contradict each other. It changes no parameter.
8. **ENE-28.8** W and L are never added and never stand in for each other. A charge elsewhere has no W.
9. **ENE-28.9** If L_lo from the SoC, divided by the longest possible duration of the charge, exceeds the highest reported power by more than PAR-67 `power_tolerance`, the charge carries `power_conflict`. The flag changes no value.

**If it fails:** a missing or silent wallbox costs only W and the narrowing of L. The trips keep their values from the SoC.

### ENE-29 Conflicts [ENE-03, ENE-04]

1. **ENE-29.1** If the forward pass has no value left at an anchor, the conflict is the shortest series of intervals ending there that has no solution on its own.
2. **ENE-29.2** All items of the conflict and the nearest trip or charge on each side of it (the neighbours) get the energy "unknown" with the reason `conflict`.
3. **ENE-29.3** The chain is cut beyond the neighbours, so no anchor between them affects any other value.
4. **ENE-29.4** If the ranges of L from SoC and wallbox do not intersect, or if a conflict of 29.1 disappears without the narrowing of its charges by the wallbox, both ranges stay visible, the balance uses the SoC range of these charges, and they carry `source_conflict`. This is tried before 29.2; then nothing becomes unknown. Conflicts are treated from the oldest on; after each one the forward pass starts again.
5. **ENE-29.5** No band and no limit is widened to remove a conflict. The diagnostics count the conflicts and the `source_conflict` charges separately.

**Why:** A wrong display usually shows only one interval later. The trip or charge before it then looks valid and is wrong; hence the neighbours.

### ENE-30 Sums and periods [ENE-06, STA-02; ANA-07]

1. **ENE-30.1** A trip belongs to the period of its distance (F-28), a charge to the period of the upper bound of its start.
2. **ENE-30.2 Driving energy** is the sum of the values of ENE-27.3, shown or not, of all trips (`candidate_trip`, `combined_segment`) that have one: the **qualified** trips.
3. **ENE-30.3** Its range covers the same trips. For each unbroken series of them within a run: lower bound = range of the outer anchors, lower end, minus the upper limits of all other items between; upper bound = upper end minus the lower limits of those items; both cut to the sum of the single ranges. Series are added.
4. **ENE-30.4 Charging energy** is the sum of the point values of L of the charges that have one; its range is the sum of their ranges. The number of charges left out accompanies the sum.
5. **ENE-30.5 Consumption** = 100 · driving energy / distance of the qualified trips. It is never an average of trips, and exists only from PAR-68 `period_min_distance` of that distance on and if 30.8 shows the sum.
6. **ENE-30.6 Energy coverage** = distance of the qualified trips / known distance. It accompanies every sum of driving energy.
7. **ENE-30.7** Driving energy is 0 for a period with evidence but without any segment. Charging energy is 0 for a period without a charge in which charging is excluded or assumed absent throughout. In all other cases without a value of 27.3 or 28.1 there is no value.
8. **ENE-30.8** A sum of driving energy is not shown if the displayed SoC falls by less than PAR-61 `point_min_drop` over all runs together to which its qualified trips belong: a constant display is not zero consumption (ENE-01). The drop of a run counts in full, also outside the period. The reason is `below_resolution`; the period then shows only its range and the estimate of ENE-32.4.

### ENE-31 Capacity [ENE-02, ENE-19, ANA-02; F-37]

1. **ENE-31.1** The vehicle settings get the optional field "Usable battery capacity", 10 to 150 kWh, both included.
2. **ENE-31.2** Without it there are no energy values from the SoC. A repair issue points to the field once per vehicle; it disappears when the field is filled or the issue is ignored.
3. **ENE-31.3** It applies to the whole data set of the vehicle. A change recomputes the values in memory and sends a notice with a new revision (D-47). It neither reloads the hub nor starts a recording session or an evaluation run, and it is not part of the configuration hash.
4. **ENE-31.4** Every result names the capacity, the algorithm version of the evaluation and the version of the energy computation, which is a constant of its own.

### ENE-32 Estimate for trips without a value of their own [ENE-04 B2, ENE-06; F-39]

1. **ENE-32.1** A `candidate_trip` or `combined_segment` that shows no value by ENE-27.3 gets an estimate: (distance + start distance of ENE-33) · c, cut to its range by ENE-26 as far as it has one.
2. **ENE-32.2** c is energy divided by distance + start distance of the qualified trips of other runs, added run by run from the nearest in time on, earlier or later, until their distance reaches PAR-74 `estimate_distance`. A run counts as a whole. Its distance in time is the shortest one between the upper start bound of the trip and that of a qualified trip of the run; at equal distance the earlier run comes first. Only runs at most PAR-75 `estimate_window` away count. If they do not reach the distance, there is no estimate.
3. **ENE-32.3** An estimate has the method `estimate`, keeps the reason why there is no value, and is shown apart from values. It is never an anchor, an item of the balance, part of a sum of ENE-30 or a basis of another estimate, and it carries no `implausible`.
4. **ENE-32.4** The sum of the estimates of a period accompanies its driving energy as a separate quantity: of the trips that are not qualified, and of all trips if 30.8 applies.

**Why:** Without it a short trip between two charges would show nothing or 0 although it used energy. On simulated trips below the resolution, an estimate from the trips around it missed the truth by 0.02 to 0.16 kWh on average, the changed display by about 0.25 kWh.
**If it fails:** the trip keeps its range and its reason.

### ENE-33 Start distance [ENE-14, ENE-15, SRC-10; F-43, D-57]

Since 0.3.2 [`spec-0.3-model.md`](spec-0.3-model.md) replaces 33.2, 33.3, the
second sentence of 33.4, PAR-76, PAR-79 and PAR-80.

1. **ENE-33.1** The energy expected for a trip is a + g · max(0, PAR-81 `cold_limit` − T) + b · distance, T its outdoor temperature. Its start distance is the part without b · distance divided by b, cut to [0, PAR-78 `start_distance_max`]. An imported journey with the flag `contains_stops` counts as two starts: its part without b · distance is 2 · (a + g · max(0, PAR-81 − T)), in the fit of 33.3 as well as in its start distance, whose upper limit is then 2 · PAR-78. The number of its stops is unknown, so it never counts more than twice. Trips of the own recording are legs and always count as one start. a, g and b are computed per vehicle and month and apply to the trips whose upper start bound lies in that month (boundaries as in ANA-07).
2. **ENE-33.2 Basis:** the intervals with exactly one `candidate_trip` between departure and parked anchor that end before the month begins, at most PAR-79 `start_window` before. Left out are intervals with a charge, a possible charge or a conflict, with a departure from PAR-53 `soc_full` on, and those whose displayed drop ± 1 point lies entirely outside PAR-63 `plausible_band`.
3. **ENE-33.3 Fit:** a, g and b minimize Σ (e − expected energy)² / v + ((a − a₀) / s_a)² + ((g − g₀) / s_g)² + ((b − b₀) / s_b)² with e the displayed drop in kWh and v = (0.4 points in kWh)² + 0.05 kWh · (a₀ + b₀ · distance). The start values and their spreads are PAR-76 `start_energy`, PAR-80 `start_cold` and PAR-77 `rate_prior`. It is solved in closed form.
4. **ENE-33.4** Without a basis the start values apply, also if b is not positive. a, g and b are no result: they appear in no value, sensor or answer.
5. **ENE-33.5 Temperature of a trip:** the value of an outdoor temperature sensor of the hub valid at the upper start bound of the trip, in °C. Silence within one recording session is an unchanged value (TRP-07), for at most PAR-84 `temperature_silence`; across a gap in the recording the value may be at most PAR-82 `temperature_max_age` old. The sensor at home also stands for trips that start elsewhere. Of several sensors the lowest value counts. Values outside of −40 to 50 °C do not count. Without a value the trip counts as PAR-83 `temperature_default`, also in the basis.
6. **ENE-33.6 Choice of sensors:** the sensors are those of the hub options (SRC-10), none, one or several. A change applies from then on; earlier trips keep the temperature of the sensors bound at their time. The description of the field and the README ask for a sensor of the outside air, in the shade, and advise against the internal temperature of a device.

**Why:** Heating up and getting going cost energy that does not depend on the distance, and more in the cold. By distance alone, short trips look too cheap and long ones too expensive. Sun and waste heat only ever raise a reading, so the lowest of several sensors is the most credible one. As only earlier months count, a new trip does not change the values of past months; a later import can.
**If it fails:** the start values and the default temperature apply; the sum of a run never depends on them.

### ENE-34 Standby energy [ENE-22; F-44]

1. **ENE-34.1** The standby energy of a period is the sum of the values of ENE-27.2 of the parkings between two trips or charges: everything the vehicle used there, climate control included. Consumption on the cable during a charge is part of L (24.4). The parking that still lasts counts once a trip or charge has ended it.
2. **ENE-34.2** A parking belongs to every period it touches. Its part in a period is its value · (the energy possible in that part / the energy possible in the whole parking). Possible are PAR-57 `standby_max` · duration + PAR-58 `climate_max` · the time of ENE-24.3 + PAR-71 `climate_unseen_max`, the latter spread over the unobserved time.
3. **ENE-34.3** The range is the sum of the ranges of ENE-26. For a part of a parking the lower bound is 0, or its negative lower bound, and the upper bound that of the parking, at most the limit of ENE-24.2 for this part. In the sum neither the value nor a bound of a parking is below 0 (0.5.8): a display that rises over a parking is no gain. The energy taken from the battery (STA-08) keeps such a rise.
4. **ENE-34.4** The value is not shown if the displayed SoC falls by less than PAR-61 over all runs together to which these parkings belong, as in 30.8. Without a parking with a value there is neither a value nor a range, never 0.
5. **ENE-34.5** The share of the ended parking time of the period that has a value accompanies the sum, as do `provisional`, `assumed_uncharged` and `start_unsettled` if they apply to one of its parkings.

**Why:** Standby loss would otherwise be hidden in the difference between what was charged and what was driven. A split by time alone would give a day without climate control energy that it cannot have used.
**Consequence:** in runs with values, driving energy, unexplained energy and standby energy add up to the SoC difference, apart from a rise over a parking (34.3).

### ANA-08 Computation [ANA-01, ANA-03; D-54, D-55]

1. **ANA-08.1** `evidence` gets the key `energy` with measured values and times only, never with a result that depends on a parameter of the energy computation:
   - segment: the SoC anchors with their times, the outdoor temperature at the start with its time, and the evidence of ENE-24.3 and ENE-25 for the trip and for the parking after it;
   - charge: q₀, q₁, q₂ and the last SoC received while charging with their times, the highest power, the bounds of start and end, the charge limit, and the same evidence for the parking after it;
   - session: start value and highest value of the session energy with their times, highest power, missing step, and the values of the total counter at the start and `meter_lag` after the end.

   For this the evaluation also reads `climate.air_conditioning`, `number.charge_limit`, `wallbox_energy_total` and `outdoor_temperature`; all four are already recorded, and a missing one costs only what depends on it.
2. **ANA-08.2** The evidence of a parking is a list of intervals. It keeps growing after its trip or charge is settled: a bounded run keeps the part before its cutoff and recomputes the part after it. What a session needs from the session before, a bounded run takes from the stored evidence of that session.
3. **ANA-08.3** A bounded run and a rebuild give the same `energy` evidence for the same input state.
4. **ANA-08.4** No other consumer of `evidence` uses the key `energy`; findings contain no SoC or energy value.
5. **ANA-08.5** The energy is computed in an executor job from rows read in pages (D-33). The result belongs to one published run and replaces the previous one as a whole.
6. **ANA-08.6** The notice about a publication goes out when the computation has ended or failed. Every energy result carries its run number; sensors and API use it only together with rows of the same run, also for a request or a rollover while the computation is still running, and otherwise show no energy.
7. **ANA-08.7** If the computation fails, trips and distances are published as before, all energy values are missing, and the diagnostics name the reason code. The recording is not affected.
8. **ANA-08.8** Logs, diagnostics and repair issues contain counts, shares, states and reason codes, but no energy, SoC, capacity or temperature value (D-43).

### ANA-09 Energy sensors [ANA-04; F-38]

| Sensor | State | Device class, state class |
|---|---|---|
| `driving_energy`, `driving_energy_<period>` | Driving energy in kWh | `energy`, `total` |
| `charging_energy`, `charging_energy_<period>` | Energy into the battery in kWh | `energy`, `total` |
| `consumption`, `consumption_<period>` | kWh/100 km | `energy_distance`, `measurement` |
| `standby_energy`, `standby_energy_<period>` | Standby energy in kWh | `energy`, `total` |
| `unassigned_wallbox_energy` (hub) | Sum of W_lo of the sessions without a vehicle in kWh | `energy`, `total` |

1. **ANA-09.1** Attributes: lower and upper bound, view state, `assumed_uncharged`, `start_unsettled` and `provisional` if they apply, `previous` for periods; driving energy and consumption also energy coverage, driving energy also `estimated_energy` (32.4), `unexplained_energy` and the reason of a missing value, standby energy also the share of 34.5 as `time_coverage`, charging energy also the assigned wallbox energy and the number of charges left out, the hub sensor also the energy outside of sessions.
2. **ANA-09.2** The value and the absence of a value follow ENE-30 and ENE-34. The hub sensor needs no capacity; without a wallbox role it does not exist.
3. **ANA-09.3** Periods, boundaries and rollover follow ANA-07, the state of a period without a trip or charge ENE-30.7.
4. **ANA-09.4** No sensor is `total_increasing`: a later charge or import may lower a value. The README recommends the counter of the wallbox for the energy dashboard.
5. **ANA-09.5** No sensor shows a number before the first computation or without its unit: Home Assistant's statistics keep the unit of the first number.

Names, for periods with the same endings as the distance sensors:

| Key | English | German |
|---|---|---|
| `driving_energy` | Driving energy | Fahrenergie |
| `charging_energy` | Energy into battery | Energie in den Akku |
| `consumption` | Consumption | Verbrauch |
| `standby_energy` | Standby consumption | Standverbrauch |
| `unassigned_wallbox_energy` | Wallbox energy without vehicle | Wallbox-Energie ohne Fahrzeug |
| Setting | Usable battery capacity | Nutzbare Akkukapazität |
| Repair issue | Battery capacity missing | Akkukapazität fehlt |

### LOG-10 Read API [LOG-04, LOG-05]

1. **LOG-10.1** Every object of this table is a new field `energy` in the object named on the left. Energies are kWh, consumption is kWh/100 km in every unit of distance, shares are 0 to 1, rounded like the distances:

| In | Fields of `energy` |
|---|---|
| `overview`: `current`, `previous` | `driving`, `charging`, `consumption`, `standby` (each `value`, `lo`, `hi`), `standby_coverage`, `estimated`, `unexplained`, `wallbox` (`lo`, `hi`), `coverage`, `charges_without_energy`, `reason`, `flags` |
| `trips`: row | `value`, `lo`, `hi`, `estimate`, `consumption`, `method`, `reason`, `flags` |
| `charges`: row | `value`, `lo`, `hi`, `source`, `wallbox` (`lo`, `hi`), `efficiency` (`lo`, `hi`), `reason`, `flags` |
| `quality` | `conflicts`, `source_conflicts`, `assumed_share`, `capacity_missing` |

2. **LOG-10.2** Without a capacity or a finished computation `energy` is null, except in `quality`. A value or bound that does not exist is null, never 0; an estimate never stands in `value`.
3. **LOG-10.3** `reason` is null or one of `conflict`, `charging_possible`, `charge_bridged`, `below_resolution`, `no_anchor`, `end_open` (23.6). `flags` is a list of `provisional`, `assumed_uncharged`, `charge_bridged`, `start_unsettled`, `near_full`, `implausible`, `wallbox_candidate`, `source_conflict`, `meter_conflict`, `power_conflict`. `assumed_share` is the distance of the qualified trips with `assumed_uncharged` divided by that of all qualified trips.
4. **LOG-10.4** Existing fields keep their name, type and meaning.

## 5 Parameters

| ID | Name | Initial value | Basis |
|---|---|---|---|
| PAR-52 | `soc_settle` | 2 points | Observed: highest decrease between parking and departure |
| PAR-53 | `soc_full` | 98 % | ENE-08: anchors near 100 % |
| PAR-54 | – | – | Dropped in 0.5.2 (0.1 kWh/km recovered on a descent): the energy of a trip is never negative |
| PAR-55 | `trip_energy_max` | 0.6 kWh/km | Assumed: far above the plausible band |
| PAR-56 | `trip_start_max` | 3 kWh | Assumed: heating a cold vehicle on a short trip |
| PAR-57 | `standby_max` | 20 W | Assumed: about ten times the expected value |
| PAR-58 | `climate_max` | 7 kW | Assumed: cabin and battery heating |
| PAR-59 | `charge_gap_max` | 30 min | Restarts and failed polls (section 1 of `spec-0.2.md`) |
| PAR-60 | `standby_expected` | 2 W | Assumed: real standby loss lies below the resolution of the SoC (ENE-22) |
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
| PAR-72 | `soc_unsettled` | 3 points | Observed: highest excess of the SoC sent with the last mileage change |
| PAR-73 | `full_settle` | 2 points | Assumed: correction of the display after a full charge; not observed |
| PAR-74 | `estimate_distance` | 100 km | Tried on simulated trips |
| PAR-75 | `estimate_window` | 30 days | Assumed: similar season and use |
| PAR-76 | `start_energy` | 0.2 ± 0.05 kWh | Tried (D-57) |
| PAR-77 | `rate_prior` | 0.2 ± 0.05 kWh/km | Same rate as PAR-60 uses; weak |
| PAR-78 | `start_distance_max` | 5 km per start | Assumed: the start values give 3.5 km at −10 °C; more would hide a fault in the data |
| PAR-79 | `start_window` | 180 days | Tried together with the start value (D-57) |
| PAR-80 | `start_cold` | 0.02 ± 0.01 kWh per °C | Tried (D-57); close to the preliminary analysis (`specification.md`) |
| PAR-81 | `cold_limit` | 15 °C | Preliminary analysis; 10 and 20 °C fit about as well |
| PAR-82 | `temperature_max_age` | 3 h | Assumed: the outside air changes slowly |
| PAR-83 | `temperature_default` | 10 °C | Assumed: yearly mean in Central Europe |
| PAR-84 | `temperature_silence` | 24 h | Assumed: after that the source is taken as failed |

"At least", "at most" and "from … on" include the limit itself. PAR-59,
PAR-65, PAR-82 and PAR-84 decide on stored evidence and join the configuration
hash, like `soc_lag` today; the others only affect the computation in memory. The
algorithm version becomes 4, so the first start evaluates everything again.

## 6 Tests

### 6.1 Rules for tests (T-QAS-04, F-42)

1. **A test for every rule.** Each numbered rule of section 4 is named in the docstring of the test that decides it. `tests/test_rules.py` compares the numbers of this document with the tests and fails for a rule without a test and for a number that does not exist. It proves only that a rule is named, not that the test decides it; that is what the injected faults are for. It is switched on with the last step of section 7.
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
| T-ENE-01 | ENE-23.1 to 23.10, ENE-24.1 to 24.6 | One anchor of each kind from a simulated vehicle that is polled; SoC sent just after the departure report; a range change 18 min and an SoC change 8 min before the first increase; an SoC report at the departure and a lower SoC while driving before the first increase; charge that starts just before, at and just after `soc_lag`; display 2 and 5 points too high at a charge that starts at once, with and without q₂, AC and DC; charge without a first observation not charging, and with one after a gap of 29, 30 and 31 min; without a lower start bound; quarantined value next to an anchor; 97, 98 and 99 % and the charge limit; `combined_segment`; 0, 1 and 100 %; rounding down instead of to nearest between 1 and 99 %; miles; rise of 1 and 2 points while parked; climate control on, unavailable and unobserved for 30 and 31 min | Bands and limits as numbers in a table; equal ranges for both kinds of rounding; the true energy inside the band | q₀ ignored; Δt from the upper bound of the start; parked value read before `soc_lag`; quarantined value used; earliest instead of last SoC at the departure; unsettled start taken as exact |
| T-ENE-02 | ENE-26.4, ENE-27.3 to 27.6, ENE-30.1 to 30.8 | Example of ENE-05; downhill trip; `unallocated` between two trips; period boundary inside a run; many simulated trips of 5 km with a charge after each, once started later and once at once with an unsettled display; a day with one trip of 3 km, once alone between two charges and once in a run of 200 km over several days; period without a segment, with only `unallocated`, with a possible charge; run with one and with several trips; drop of 1, 2 and 3 points; qualified distance 19.9, 20 and 20.1 km | Point value inside the range in every sum; pooled consumption differs from the mean of the trips and is the one shown; 5 km trips: consumption of the sum within 3 % of the true one, at once within 8 % if 5 % of the reported power are lost; the day of the 3 km trip alone without a value instead of 0, in the long run with one; trips with a drop of 0 or 1 without a shown value; coverage and method as numbers and names in the table; 0 and "no value" as in 30.7 | Range of the outer anchors without subtracting other items; sum over trips and range over different trips; only shown values in the sum |
| T-ENE-05 | ENE-27.1, ENE-27.2, ANA-08.5 | Short trips without a change of the display and one without any SoC report, then later anchors, then a fast charge whose first SoC comes 5 min after the start; long parking between two short trips | Expected point values as numbers with the start distance 0 and 1 km; trips, parkings and charges add up to the SoC difference after every step; no energy counted twice | Values kept from the run before; ends at the middle of the band; ends fixed in reverse order; parking weight ten times too high |
| T-ENE-06 | ENE-24.4, ENE-26.5, ENE-28.1, ENE-29.4 | ENE-10 with the parameters of section 5; the end of A is known exactly and the charge starts exactly `soc_lag` after it; B starts at once after the charge and a departure at 84 % follows it at once, always with the same displayed SoC; the first SoC during charging comes with the start (Δt = 0): with charging anchors; without any SoC between 80 % and 90 %; the same without a charging measurement; SoC and wallbox without an intersection; two and three charges in a row (from 65 % on, 10 points and 10.3 kWh each) with only parkings between | A 2.31–3.85, L 10.01–11.55, B 3.85–5.39 kWh; A 1.45–5.22, L 9.92–12.15, B 3.85–5.39 kWh with `charge_bridged` and no point value for A; A only the lower bound −2.0 kWh, L unknown, B 3.85–5.39 kWh; last cases: SoC range and `source_conflict` (of three charges on the first two), the trips beside them unchanged | L from the wallbox instead of the intersection; A = 0 |
| T-ENE-07 | ENE-25.1 to 25.6 | Gaps of 29, 30 and 31 min with an SoC change of −1, 0 and +1; imported trips; public stop with and without the same charge in the own recording; two stops of which one is recorded; hidden charge; new odometer chain; outage of 4 h that begins while charging, with the same SoC after it | Table of state and flag for each case; the same charge counts once; the flag appears in the sum; the outage gives a possible charge and the charge before it no point value | Flag lost in the sum; charge counted twice |
| T-ENE-08 | ENE-28.2 to 28.8 | Session with reset, without reset after a session with a missing step, without the last step; the last value repeated just before the end; no power role; Wh, MWh and W; one counter report for two sessions; last counter report 74, 75 and 76 min after the end, then silence; no report at all after the end; restart three days later; both counters apart by less, exactly and more than PAR-70; two vehicles overlapping; guest vehicle; energy outside of sessions with and without a counter that decreases; charge elsewhere; gain of 9, 10 and 11 points | The true W always inside [W_lo, W_hi]; assignment only for linked sessions; nothing negative | W_hi = W_lo; start value ignored; time from the last instead of the first report |
| T-ENE-09 | ENE-26.1, 26.2, ENE-27.2 | Example of ENE-14 with the ends fixed at exactly 80 and 78 %, with item limits [0, ∞) and with those of section 5; weights of B1 and B3 | First: the table of ENE-14. Second: ranges −0.15–0.385, 0–1.305, −0.2–0.77 and 0.385–1.155 kWh; the same B1 | Other weights; limits not applied |
| T-ENE-12 (part) | ENE-27.5, 27.6, ENE-28.9 | Trips of 4.9, 5 and 5.1 km; consumption just below, at and just above 8 and 40; charge just within, exactly at and just above the tolerance of the power | Flag and consumption exactly as in the rules; the value itself unchanged | Limit excluded; value clamped |
| T-ENE-16 | ENE-23.3, 23.11 | Display falls only at the next departure after a parking of 2 h, by 0, 1, 2, 3 and 4 points; newest trip | Up to 3 points no conflict (3 only just, by the rounding of both values) and the energy belongs to the trip; 4 points are a conflict unless climate control can explain them; `provisional` until the departure | `soc_settle` of 1; energy given to the parking |
| T-ENE-17 | ENE-26.3, ENE-27.1, 27.2, over the whole way also ENE-23, 24, 28, 29 and 34 | Random chains with integer limits against the enumeration of all solutions; random chains with bands and limits against random feasible exchanges; simulated vehicles with a known energy per trip, rounding, late display, charges that start at once, and climate control; simulated weeks from the polls of vehicle and wallbox through recording, evaluation and balance, with and without outages | The same ranges and the same chains without a solution; no exchange improves the point values; the true energy of every trip, parking and charge inside the range and no conflict, except where an outage hides a whole charge | Any error of the passes or of the evidence |
| T-ENE-19 | ENE-29.1 to 29.5 | One display value wrong by 25 points, with trips of at most 20 km, inside a run, at a departure, after parking, at the end and at the start of a charge | Every wrong trip and charge is unknown (a smaller error can stay within the limits and is not found); everything beyond the neighbours has exactly the values it has without the wrong part; the diagnostics count one conflict | Cut at the edge of the conflict; only trips as neighbours; band widened |
| T-ENE-20 | ENE-32.1 to 32.4 | Simulated vehicle with trips of 3 to 40 km and known energy: trips below the resolution, with `charge_bridged`, with a possible charge and in a conflict; neighbours of together 99, 100 and 101 km, on one side only, 30 days away and one minute more, one run over several days, two runs equally far away; estimate outside of the range; downhill trip | Mean error below that of the changed display; estimate inside the range and only in its own field; every value and sum the same with and without estimates; none if the neighbours do not suffice | Estimate in the sum; estimate based on estimates; only earlier trips used |
| T-ENE-21 | ENE-33.1 to 33.6, ENE-27.2 | Simulated vehicles with a = 0, 0.2 and 0.6 kWh, whose true energy per trip is known; no, one and many intervals; an interval 180 days and 181 days before the month and one at its first minute; trip at the turn of the month in local time; charge, conflict, departure at 98 % and an implausible trip in the basis; b ≤ 0; a start distance above 5 km, and above 10 km with two starts; the same imported trip with and without `contains_stops`, in the basis and in a run; trips at 14, 15 and 16 °C and at −10 °C; no sensor, one, two with different values, one in °F; a sensor replaced between two trips; a sensor silent for 24 h and one minute more in a session; a value 3 h old and one minute more across a gap; values of −41 and 51 °C | Start distance as numbers against an independent solution of the fit; error for trips under 5 km smaller than by distance alone for 0.2 and 0.6 kWh; sums of runs the same for every start distance; past months unchanged after new trips; two equal trips differ only by the cold share; the imported trip with stops has twice the start distance of the one without; the trip before the replacement keeps its temperature | a added on top of the balance; fit with trips of the same month; several trips counted as one start; `contains_stops` counted only in the fit or only in the start distance; mean instead of the lowest sensor; missing temperature as 0 °C |
| T-ENE-22 | ENE-34.1 to 34.5 | Parking over three days with climate control on the second and an unobserved part on the third; period without an ended parking; drop of 1, 2 and 3 points; a possible and an assumed absent charge, a conflict; newest trip; charge right after the arrival | With the driving energy exactly the SoC difference; the days add up to the total, none above its own limit; unknown instead of 0; share and flags as in the rules | Split by time alone; a period without a value as 0 |
| T-ENE-18 | Section 1, section 5 | R, read-only: before the release on a copy of a backup, after the installation through the read API | Every conflict explained here in one sentence, otherwise no release; each "not observed" line of section 1 updated; parameters confirmed or changed with a note; share of `start_unsettled` trips and their mean difference to the end SoC of the app, told to the owner before the release | – |
| T-ANA-05 | ANA-08.5 to 08.7, ANA-09.1 to 09.5, ENE-31.1 to 31.4 | Request and rollover between publication and end of the computation; failing computation; every attribute with and without its input; capacity missing, 9.9, 10, 150, 150.1 and changed; hub without a capacity and without a wallbox; update from 0.2.x and back; restart; midnight; new installation | Energy and distance always of the same run; one issue per vehicle; no reload, no new session and no evaluation run after a new capacity, but a new revision; sensors without a state instead of 0; every number with its unit | Notice before the energy; capacity in the hash |
| T-ANA-06 | ANA-08.4, 08.8 | Synthetic year of T-TRP-08; all texts of findings, logs, diagnostics and issues | Each read job within PAR-51; computation for the year under 1 s in the executor; no value of energy, SoC or capacity | An SoC value of `energy` in the text of a finding |
| T-ANA-07 | ANA-08.1 to 08.3 | Parkings of 23, 25 and 60 h after a trip and after a charge, with a gap and climate control on the second day; a run after every hour; a charge that ends in an outage of 4 h; two sessions of which the first has a missing step, the second two days later; counter silent after the end; restart three days later | The evidence of the bounded runs equals that of a rebuild | Parking frozen together with its trip; missing step of a settled session taken as 0 |
| T-LOG-12 | LOG-10.1 to 10.4 | Shapes of the answers with and without energy; the page of 0.2.x with the new answers | `shapes.json` extended; the page unchanged | 0 instead of null without energy |

T-ENE-03, T-ENE-04, T-ENE-10, T-ENE-11 and T-ENE-13 to T-ENE-15 belong to stage E.

## 7 Order of implementation

Each step ends with all checks, a commit and a push.

1. Module `energy.py`: bands, chain, ranges, point values, conflicts and sums as pure functions, with T-ENE-09, T-ENE-17 and T-ENE-19; `scripts/fault_sample.py`.
2. Correction in 0.2 code that the anchors need: the SoC at the departure allows for the poll cluster (ENE-23.1). The limit of `soc_after` (TRP-10) is already corrected in 0.2.2; the parked anchor is not `soc_after`, which may be the departure value.
3. Evidence of the evaluation: anchors, exclusion of charging, climate control, parkings, wallbox energy, with T-ENE-01, T-ENE-07, T-ENE-08, T-ENE-16 and T-ANA-07.
4. Balance over the published rows with T-ENE-02, T-ENE-05, T-ENE-06, T-ENE-12, T-ENE-20 and T-ENE-21.
5. Capacity in the vehicle settings, computation with each publication, sensors, texts in English and German, with T-ANA-05 and T-ANA-06.
6. Read API with T-LOG-12; diagnostics; README.
7. `tests/test_rules.py` and the fault sample for `energy.py` (T-QAS-04); T-ENE-18 on a copy of a backup; then, with the owner's approval, release 0.3.0 and the update on R with the owner's approval (F-12).

## 8 Out of scope

- The page for energy (stage D) and the learning model with charging diagnosis C/η (stage E).
- A temperature-dependent share per km, heating by driving time, heat, warm restarts and the late display in the morning (D-57): stage E tests them with a whole winter of recorded trips (ENE-19). With an SoC in whole percent the present data would show a better relation in only about one of five cases.
- Rated consumption, speed, preconditioning and the parking place (a heated or closed garage) in the allocation: they come with the vehicle profile and the learning model (ENE-19). Until then only the start distance of ENE-33 is learned.
- Integrated charging power as an energy source (ENE-09): its system boundary is not proven.
- Manual energy entries, cost, photovoltaics, V2X.
- Common sum constraint for two vehicles that charge overlapping (ENE-11, "at most").

## 9 Differences from `specification.md` 3.3

| Topic | Specification 3.3 | This document | Reason |
|---|---|---|---|
| Solver (ENE-12, D-15, R-09) | Two linear programs per trip, solver open | Closed form | D-51, D-52 |
| End anchor of a trip (ENE-22) | First SoC after the lag | The same value with a band open downwards; the next departure or charging start is the firm anchor | Section 1 |
| Charging start anchor (ENE-08) | Last fresh SoC before the start, otherwise the first one during charging | Both together | Section 1 |
| Unsettled charging start (ENE-22) | No fresh anchor | An anchor with a wider band and `start_unsettled` | Without it every trip before plugging in at once would have no value |
| Remainder R (ENE-03, ENE-08) | Own item; display jumps after a full charge go into R | No item: `full_settle` after a full charge, a negative limit for a rise of up to 2 points while parked | A free R would hide conflicts |
| Charging not excluded (ENE-08) | Only a lower bound or a scenario | Point value marked as an assumption if the SoC did not rise | F-41 |
| Disjoint charging sources (ENE-09) | Trips get a scenario or "unknown" | Trips keep the values from the SoC, the charge carries `source_conflict` | The wallbox cannot refute a displayed SoC; trips need no W |
| Intermediate SoC values within a trip (ENE-04) | Usable as anchors | Not used | The display runs behind while driving (section 1) |
| Efficiency (ENE-09) | 0.80–0.95 | 0.80–0.98 | Section 1 |
| Capacity (ENE-02) | 77 kWh | Entered per vehicle | F-37 |
| Capacity (ANA-02) | Versioned with business validity | One value for the whole data set | F-37; validity comes with the vehicle profile (stage E) |
| Trips mixed with a charge (ENE-08, ENE-10) | "Unknown", never a negative value | No point value, but the lower bound, which can be negative | Net recovery downhill is possible; the bound claims nothing else |
| Settled rows (ANA-05 of `spec-0.2.md`) | A row that ends before the cutoff stays | The `energy` evidence of its parking still grows | ANA-08.2 |
| Outdoor temperature (section 3) | Not assumed for the place of the trip | The sensor at home counts for every trip | Only the weight of a trip depends on it; the vehicle reports none |
| Unit of learning (ENE-15) | SoC percent | kWh | The start values are energies; only the ratio enters (D-57) |
| Reference estimate (ENE-04 B2) | Optional, distance · reference consumption | From the vehicle's own trips around it, cut to the range | F-39; no reference value is needed |
| Model-weighted allocation (ENE-14 to ENE-16) | Active only after validation on pseudo windows; until then by distance | The start allowance alone already applies, with its dependence on the temperature, with cautious start values and without validation on R | F-43, D-57; the full model of stage E needs the validation as before |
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

Draft 0.3 was reviewed on 2026-12-26 by a second reviewer who had not seen
the first review. Confirmed again with own enumerations: ranges and point
values. The numerical findings were recomputed independently. Changed:

| Finding | Change |
|---|---|
| Charge right after parking: the true energy lay outside the "exact" range, and most of a short trip was missing in the sums | ENE-23.5, PAR-72 |
| Charge that runs into an outage counted as ended and as excluded | ENE-23.6, 25.2 |
| The check with the total counter waited for a report that does not come | ENE-28.4, 28.6 |
| Evidence of sessions was not sufficient for a bounded run | ANA-08.1, 08.2, T-ANA-07 |
| Configuration hash incomplete, versions unclear | Section 5, ENE-31.4 |
| The wallbox could make trips unknown | ENE-29.4 |
| Consumption of short trips up to 54 % too high, because only trips rounded upwards counted | ENE-27.3, 30.2 |
| Remainder R dropped without a record; conflicts after a full charge and after a rise of 2 points | ENE-23.9, 24.2, PAR-73, section 9 |
| Early range change taken as the departure; flag confused with a conflict; gaps of any length; device class of consumption; field names and labels; consequences of the owner decisions | ENE-23.1, 28.9, 24.3, ANA-09, LOG-10, section 2 |
| Re-check: driving in the departure band; direction of conflicts; missing evidence and field definitions; a real trip with 0 kWh | ENE-23.1, 29.4, ANA-08.1, LOG-10, ENE-30.8 |

The last check of draft 0.5 also covered the estimate (ENE-32) and led to the
present wording of ENE-30.8 and ENE-32.2. After it the owner recalled the
agreement on a + b · distance with a depending on the temperature of a sensor
that can be chosen; F-43, ENE-33 and T-ENE-21 follow from it. The same reviewer
checked them: silent sensor, evidence and hash (ENE-33.5, ANA-08.1, section 5).

Draft 0.8 follows a study of more complex relations with temperature, distance
and other available parameters. None was proven better than the relation of
ENE-33; the owner adopted only the two starts of an imported journey with stops
(ENE-33.1, D-57, T-ENE-21). The session that wrote this document recomputed the
gain independently and confirmed it.

The code of 0.3.0 was reviewed on 2026-12-26 by two independent reviewers
before its release, one of them with a simulated vehicle of known energy. The
findings were reproduced first and corrected; the simulation is now a test
(T-ENE-17). Changed in this document:

| Finding | Change |
|---|---|
| Leaving right after a charge: values reported while charging taken as the departure, the end taken as exact | ENE-23.1, 23.2, 23.6 |
| Climate control just before the departure counted to the trip and caused conflicts | ENE-23.2, 24.2, 24.3 |
| Charge inside a trip and charge that ends right after the arrival had too narrow bands | ENE-23.5, 23.6 |
| Reset of the session energy during an outage not seen | ENE-28.2 |
| Wallbox energy without a vehicle 0 instead of unknown | ENE-28.5 |
| Request of the owner: standby consumption apart from the trips | F-44, ENE-34, T-ENE-22 |
| Third review, of these changes: part of a parking with climate control on after the departure report; energy of an unseen session after an outage; second charge right after an arrival; end of a short charge without a start; time counted twice around a hidden charge | ENE-24.2, 28.2, 23.5, 23.6, 34.5; T-ENE-17 now also cuts every parking at each hour |
