# Škoda Analytics

A custom integration for Home Assistant that passively records the data of
the official Škoda integration and of a wallbox into a local SQLite database,
as the basis for a logbook, energy and charging analysis and statistics.

**Status:** Recorder 0.1, a pilot release for the owner's own installation.
It records vehicle, wallbox and outdoor temperature messages; there are no
analyses yet. Not yet recommended for general use.

Deleting recorded data: [docs/offline-deletion.md](docs/offline-deletion.md)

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
