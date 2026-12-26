# Škoda Analytics

A custom integration for Home Assistant that passively records the data of
the official Škoda integration and of a wallbox into a local SQLite database,
as the basis for a logbook, energy and charging analysis and statistics.

**Status:** Release 0.2.0, a pilot release for the owner's own installation.
It records vehicle, wallbox and outdoor temperature messages, imports the
Home Assistant history and the MyŠkoda trip export, and derives trips and
charging from them. There are no energy values and no views of its own yet.
Not yet recommended for general use.

Trips and charging (since 0.2.0):

- Sensors per vehicle: known and unexplained distance and the number of
  detected trips, in total and for today, this week, month and year, and the
  last trip. Distance that no trip explains is shown, not guessed.
- Charging is evaluated and stored, but not shown in a sensor yet.
- Hub → configure → "Rebuild evaluation" recalculates everything from the
  recorded and imported data.
- With an Easee wallbox, add its "Online" entity under hub → configure →
  "Context sources": only then can a charge be recognized as made elsewhere.

Importing history (since 0.1.1):

- MyŠkoda trips: in the MyŠkoda app export the trip statistics as CSV (choose
  the period up to today: the default export can end days earlier), then
  in Home Assistant open the hub → the vehicle → reconfigure → "Import
  MyŠkoda trips". Addresses are always discarded; coordinates are kept only
  with the vehicle consent "Location including historical data".
- Home Assistant history: hub → configure → "Import Home Assistant history".
  Home Assistant keeps no attributes in this history, so it contains no
  coordinates; days it has purged cannot be recovered.

Release 0.2.0 migrates the data set to schema 3 (0.1.1 and 0.1.2: schema 2).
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
then create an automation from it with the hub's recording status, the
vehicles' source statuses and the notification action; use `{{ message }}`
as the message text. An automation saved in the editor is stored in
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
and pytest in a `python:3.14` Docker container. The private-data check reads
an optional local, untracked `.private-denylist`.

## License

MIT, see [LICENSE](LICENSE). The test helpers come from Home Assistant Core
(`pytest-homeassistant`, Apache-2.0) and are installed, not copied.
