# Škoda Analytics

A custom integration for Home Assistant that passively records the data of
the official Škoda integration and of a wallbox into a local SQLite database,
as the basis for a logbook, energy and charging analysis and statistics.

**Status:** Release 0.5.8, a pilot release for the owner's own installation.
It records vehicle, wallbox and outdoor temperature messages, imports the
Home Assistant history and the MyŠkoda trip export, and derives trips,
charging and their energy from them. Not yet recommended for general use.

Page in the sidebar (since 0.2.1, English and German):

- "Škoda Analytics" shows an overview, the trips and the charges per week,
  month or year, what the vehicle usually consumes (since 0.3.3), your entries
  (since 0.4.1) and the data quality. Only administrators see it. Lighter parts
  of a day's strip mean that the exact time is unknown.
- The page needs no setup. After an update, reload it once if it says so.
- With debug logging of `homeassistant.components.websocket_api`, Home
  Assistant itself writes the page's answers, and with them trips and times,
  to its log. Do not share such a log.

Trips and charging (since 0.2.0):

- Sensors per vehicle: distance, the unexplained part of it and the number of
  trips, in total and for today, this week, month and year, and the
  last trip. Distance that no trip explains is shown, not guessed.
- The charges are listed on the page, with their energy (since 0.3.1).
- Hub → configure → "Recalculate everything" recalculates everything from the
  recorded and imported data.
- With an Easee wallbox, add its "Online" entity under hub → configure →
  "Temperature and wallbox": only then can a charge be recognized as made elsewhere.

Statistics (since 0.5.1):

- The area "Statistics" compares a week, month, quarter, season, year or any
  range with the year before and the mean of up to five earlier years: as
  figures, as a chart with its table, by driver and by length of the trip.
- A running period is compared with the same part of the earlier years.
  Where a comparison would mislead, the page names the reason instead.
- Figures from readings and those that the model distributes to trips stand
  apart. "uncertain" marks a difference that the readings do not prove.

Importing history (since 0.1.1):

- MyŠkoda trips: in the MyŠkoda app export the trip statistics as CSV (choose
  the period up to today: the default export can end days earlier), then
  in Home Assistant open the hub → the vehicle → reconfigure → "Import
  MyŠkoda trips". Addresses are always discarded; coordinates are kept only
  if "Also coordinates of imported trips" is on for the vehicle.
- Home Assistant history: hub → configure → "Import history".
  Home Assistant keeps no attributes in this history, so it contains no
  coordinates; days it has purged cannot be recovered.

Energy (since 0.3.0):

- Set "Usable battery capacity" (10 to 150 kWh) per vehicle, when adding it or
  under hub → the vehicle → reconfigure → "Name, battery, recording".
  Without it there are no energy values from the battery level, and a repair
  issue asks for it. A new capacity recalculates all past values.
- Sensors per vehicle: driving energy, energy into the battery, consumption and
  standby consumption, in total and per day, week, month and year; at the hub
  the wallbox energy without a vehicle.
- The page shows the energy of the period, of each trip and of each charge, with
  its range, origin and the reason when there is no value (since 0.3.1).
- Standby consumption is what the vehicle used while parked, climate control
  included. It is mostly smaller than one step of the battery level, so its
  range is wide, and energy used by climate control while parked is for now
  mostly counted to the trips around it.
- A value is a share of the battery level change, allocated by a model, not a
  measurement. Its range holds every value that fits the reported battery
  levels and the assumed limits. An estimate, taken from other trips, stands in
  for a trip too short to have a value of its own; it is kept apart and never
  added to a sum.
- Consumption at 110 km/h (since 0.6.0): what a trip from 50 km on would have
  used at that speed, in the opened trip and in the statistics. Only the air
  resistance is converted; wind, cold and driving style stay in the value. It
  needs trips recorded by this integration, not those of the app export.
- Base consumption (since 0.3.2): what the vehicle uses per 100 km, without the
  extra energy each start costs. It is learned from all trips between two
  charges of the last year and has no value until it is known to 5 %, mostly
  after some weeks. Its attributes show this extra per trip, how much it grows
  per °C below 15 °C, and the latest lasting change of the consumption, for
  example after a change of tyres. A very cold season can rarely look like a
  change, and a large change can be reported twice.
- Charging efficiency (since 0.3.2, with a wallbox): the share of the wallbox
  energy that reaches the battery, from at least five charges of 30 % or more
  within a year. It is only as right as the battery capacity you entered; if
  both cannot fit, the attribute `capacity_doubtful` appears.
- The area "Vehicle" (since 0.3.3) shows both with their probable range, how the
  base consumption developed, a lasting change, and the usual consumption by
  outdoor temperature for trips of 5, 10 and 30 km. That chart needs trips
  below 15 °C and contains only the extra energy of a start in the cold, not a
  higher consumption while driving. An opened trip from 5 km on shows what is
  usual for it; short trips look more usual than they were, because their
  energy is allocated with the same model.
- Marks say what a value rests on: `provisional` (can still change),
  `assumed_uncharged` (no charge was seen while not observed),
  `charge_bridged` (a charge could not be separated: range only),
  `start_unsettled` (plugged in before the battery level had settled),
  `near_full`, `implausible` (consumption unusual), `wallbox_candidate` (a
  wallbox session without a vehicle may belong to the charge),
  `source_conflict`, `meter_conflict` and `power_conflict` (battery level,
  wallbox counters and charging power disagree).
- Outdoor temperature (hub → configure → "Temperature and wallbox"): choose a sensor of
  the outside air, in the shade, not the internal temperature of a device. Of
  several sensors the lowest value counts.
- A later charge or import can lower a value, so no energy sensor is
  `total_increasing`. For the energy dashboard of Home Assistant use the energy
  counter of your wallbox.

Logbook and corrections (since 0.4.0, on the page since 0.4.1):

- An administrator can assign drivers, add notes, hide a trip, split it, enter
  a trip where distance is unexplained, enter the energy of a charging receipt,
  link a wallbox session to a charge, and mark tyre changes, software updates
  and workshop visits.
- Start in the area "Entries" with the drivers. Open a trip or a charge to
  enter something for it; "Select" assigns many trips at once. Events are in
  the area "Vehicle".
- "Entries" also lists everything entered, with "Undo", and under "Please check"
  for example an entry whose trip no longer exists.
- An entry never changes recorded data. It stays with its kilometres when the
  evaluation is rebuilt or history is imported later, and every entry can be
  undone.
- Drivers are names without a link to Home Assistant users. Names and notes
  are stored in the data set and its backups, never in logs, diagnostics or
  sensors.
- Sensors per vehicle: distance with driver in percent (total; month and year are
  disabled by default) and trips without driver, both counted from the first
  trip that has a driver.
- A receipt narrows the energy of a charge. If it contradicts the battery
  level, it is shown but not used.
- After the first tyre marker, winter tyres have a consumption of their own.
  Enter every change then, otherwise both are mixed; the base consumption has
  no value until enough trips on the new tyres exist.

Release 0.2.0 migrates the data set to schema 3 (0.1.1 and 0.1.2: schema 2),
release 0.4.0 to schema 4.
Take a Home Assistant backup before the update: going back to an earlier
release needs that backup.

Deleting recorded data: [docs/offline-deletion.md](docs/offline-deletion.md)

Notifications (optional): the blueprint
[`status_notify.yaml`](blueprints/automation/skoda_analytics/status_notify.yaml)
sends a notification through any notification action once the recorder or a
vehicle has needed attention for 30 minutes; a normal backup pause raises
none. Import it in Home Assistant under Settings → Automations & scenes →
Blueprints → Import blueprint with the URL
`https://github.com/dotC0Re/skoda-analytics/blob/main/blueprints/automation/skoda_analytics/status_notify.yaml`,
then create an automation from it with the hub's sensor "Recording", the
vehicles' sensors "Connection", the notification action and the language
(English or German); use `{{ message }}` as the message text. An imported
blueprint does not update with the integration: after an update that changes
it, use "Re-import blueprint" in its menu. An automation saved in the editor is stored in
`automations.yaml`: if your configuration keeps its automations elsewhere,
add `automation ui: !include automations.yaml` to `configuration.yaml`.
Without the blueprint, repair issues stay passive.

- Specification: [docs/specification.md](docs/specification.md)
- Roadmap: [docs/roadmap.md](docs/roadmap.md)
- Supported versions: [docs/support-matrix.md](docs/support-matrix.md)

## Principles

- Passive: only public Home Assistant interfaces; no manufacturer queries, no
  vehicle or wallbox control.
- Local: all data stays in the Home Assistant configuration directory and is
  protected by the regular Home Assistant backups.
- Private: no personal data in this repository; test data is synthetic.

## Development

Tests run on Linux only. `scripts/check.ps1` runs Ruff, the private-data check
and pytest in a `python:3.14` Docker container and the tests of the page in a
`node:26` container. The private-data check reads an optional local, untracked
`.private-denylist`. The page itself is checked in a browser with synthetic
data: serve the repository root (`python -m http.server`) and open
`/tests/frontend/check.html`.

## License

MIT, see [LICENSE](LICENSE). The test helpers come from Home Assistant Core
(`pytest-homeassistant`, Apache-2.0) and are installed, not copied.
