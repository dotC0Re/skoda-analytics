# Consumption at a base speed: strategy

**Status:** Approved by the owner on 2026-12-30 with the recommendations of
section 6. The rules stand in the draft [`spec-0.6.md`](spec-0.6.md), which counts
where the two differ. Nothing is built.

**Aim:** Trips at different speeds become comparable: "What would this trip
have consumed at 110 km/h?" The measured consumption stays what it is and is
shown first; the converted one is an estimate next to it.

## 1 Known approaches

| Approach | How | Suitable here |
|---|---|---|
| [ABRP](https://abrp.featurebase.app/articles/3305478-reference-consumption) | Reference consumption at a constant 110 km/h without wind, on a flat road, at a mild temperature; elevation, temperature and speed are added for a route. Older posts of the developers describe a curve of power over speed from dense driving data | The idea and the speed yes; the curve no, it needs power and speed every few seconds |
| Average speed in a regression ([De Cauwer 2015](https://www.mdpi.com/1996-1073/8/8/8573)) | Energy = distance + distance · (average speed)² + heating time · temperature difference + climbs | The form yes. The authors call the average speed a large approximation |
| Fleet curves ([Geotab](https://geotab.com/blog/ev-range-impact-of-speed-and-temperature)) | Models from hundreds of vehicles; most economical speed about 30 km/h at 20 °C and about 60 km/h at 0 °C | As a check: slower is not always more economical, because heating counts per hour |
| Machine learning ([Chalmers](https://research.chalmers.se/publication/541705)) | Neural network from the field data of a fleet, about 5 to 6 % error | No: needs a fleet and dense data |
| Classes of speed ([TeslaMate dashboard](https://github.com/tero-jarvinen/teslamate-speed-temperature)) | Mean consumption per class of speed and temperature | No: needs dense data, and compares without converting |
| Ratio of the squares (forums) | Consumption · (110 / speed)² | No: takes all consumption for drag. From 90 to 120 km/h it gives +78 %, measured are [+42 %](https://insideevs.com/news/506153/skoda-enyaq-iv-bjorn-range/) |

The three comparable integrations (`specification.md`, sources) do not convert:

- **hass-ev-trip-logger** stores average speed, the speed that 95 % of the
  readings stay below, and the share above 80 km/h, shows consumption by speed
  and passes live data to ABRP. Worth adopting: the speed *within* the trip
  counts, not only its average.
- **EV Assistant** has classes of temperature, weighted by distance, and shows
  the average speed only.
- **Cardata Analytics** states that its speed from positions enters no
  consumption.

## 2 Method

    converted = measured + k · (v_ref² − v_drag²) / 100²     [kWh/100 km]

- `v_ref` = 110 km/h.
- `v_drag` = the speed that counts for drag: the root of the mean square speed,
  weighted by distance, from the mileage readings within the trip.
- `k` = additional consumption per 100 km for each (100 km/h)², that is the
  drag of the car including the losses of the drivetrain.

Only the difference in drag is added. Everything else that made the trip
economical or not (driver, wind, cold, load, terrain) stays in the value: this
is what is to be compared.

**k** starts with 10 ± 3 and is then learned per vehicle:

| Source | k |
|---|---|
| Published test of an Enyaq iV 80 at 90 and 120 km/h (166 and 236 Wh/km) | 11.1 |
| Physics: c_w 0.256, 2.6 m² (unconfirmed estimate), 87 % efficiency (assumed) | 9.8 |
| De Cauwer 2015, a smaller car, average speed | 5.0 |
| Trial on an app export, longer trips, average speed | 7 ± 2 |

The last two are lower because the average speed smears motorway and town. A k
found with the average speed must therefore never be used with `v_drag`, or the
other way round.

## 3 Why the speed within the trip

Simulated trips with a known speed, read as whole kilometres every ten minutes;
error of the recovered `v_drag` in km/h (mean ± scatter):

| Trip | Average of the trip | From the readings within it |
|---|---|---|
| 20 km, motorway | −28 ± 10 | −20 ± 11 |
| 50 km, motorway | −18 ± 6 | −8 ± 4 |
| 100 km, motorway | −12 ± 4 | −5 ± 3 |
| 100 km, mixed | −16 ± 4 | −7 ± 3 |
| 100 km, country road | −7 ± 2 | −3 ± 1 |

The readings halve the error; a systematic rest remains and is to be corrected
or carried in the range. The app export knows only the average. Its trips
therefore get no converted value at first; they serve as a check.

## 4 What the trial shows

On an app export, with outdoor temperature and start energy considered, error
for trips left out of the fit:

- Up to about 50 km, speed improves nothing. Start energy, rounding of the
  battery level and heating dominate.
- From about 50 km on, the error falls by about a tenth.
- The difference between fast and slow trips nearly vanishes after the
  conversion (from 3.4 to about 0.5 kWh/100 km), but the total scatter falls by
  only about 15 %. Wind, terrain, load and rounding remain. A single converted
  value is therefore accurate to about ±3 to 5 kWh/100 km. A mean evens out
  wind and terrain, but not the error of the speed (`spec-0.6.md`, ENE-44).
- Driving time as a further term (heating per hour) cannot be separated from
  speed with these data.

## 5 Stages

1. **Speed of a trip:** `v_drag` from the stored mileage readings, also for the
   trips already recorded. Correction of the systematic rest, checked on
   simulated trips.
2. **Conversion with the start value of k:** only for trips with an energy of
   their own, from 50 km on, `v_drag` of at least 70 km/h and a range that is
   narrow enough. The range contains the uncertainty of the energy, of
   `v_drag` and of k. Otherwise nothing is shown, not even a reason in every
   row.
3. **Display:** in the opened trip "At 110 km/h: 21.4 kWh/100 km"; in the
   statistics the mean over the qualified distance with its share, also by
   driver and against the previous period.
4. **Learning k** per vehicle as in ENE-35: the start value counts until the
   own data are clearly more certain.
5. **Later, if proven:** a speed term in the distribution of energy over trips
   (`k_v` of ENE-19). Until then the relation a(T) + b · distance stays
   unchanged, and no existing value changes.

**Accepted if:** on simulated trips with a known truth the converted value has
no trend over speed; on hidden real trips the dependence on speed vanishes and
the error is not larger than without conversion; short trips never show one.

## 6 Decisions

| No. | Question | Recommendation |
|---|---|---|
| 1 | Base speed | Fixed 110 km/h, as in ABRP. A setting only on demand |
| 2 | Convert temperature as well? | No. Speed alone stays comprehensible; the value is then higher in winter than the ABRP reference, which holds for mild weather |
| 3 | From which distance? | 50 km |
| 4 | Trips from the app export | No converted value at first, because only their average speed is known |
| 5 | Change the distribution of energy? | No, conversion only |
