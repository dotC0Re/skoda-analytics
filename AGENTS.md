# Rules for this repository

* Public repository `dotC0Re/skoda-analytics`: Home Assistant custom
  integration `skoda_analytics`, installable through the Marketplace.
* `docs/specification.md` (version 3.4) is authoritative, with the numbered
  rules of the releases 0.2 to 0.5 in `docs/spec-0.*.md`. `docs/roadmap.md`
  holds the phases, the next step and deviations with their reason;
  `docs/support-matrix.md` the tested versions. Build only the scope of the
  current phase.
* Language: code, identifiers, commit messages, README, specification and all
  other docs in English; UI in English with German localization
  (`translations/`).
* No real data in the repository, its issues, fixtures, logs or docs (GRD-06,
  SEC-06): no VIN, licence plate, coordinates, zone names, addresses, real
  trips or their counts, distances and periods, wallbox, circuit or site
  identifiers, tokens or details of the owner's home. Trips, distances and
  periods are product functions, but test data is synthetic and may fill all
  fields. Findings from real data only as aggregated, anonymous statements.
* There is no second Home Assistant instance (F-11). Tests run in-process
  with pytest. The production Home Assistant at
  `http://homeassistant.local:8123` is only read through its API: never set
  states, never call services or actions.
* Installation, update and restart on the production Home Assistant only with
  the owner's explicit approval for each occasion (F-12); the first
  installation only after all 0.1 tests of place P have passed (F-13).
* Never open `observations.db` over the Samba share or otherwise while Home
  Assistant runs (DBS-09); only copies from a backup.
* `HA_TOKEN` only from the Windows user scope
  (`[Environment]::GetEnvironmentVariable('HA_TOKEN','User')`); never print
  it. Raw API data goes to the scratchpad only, never into the repository.
  Read WebSocket history in daily blocks.
* Files UTF-8 without BOM, LF; Python with four spaces, YAML/JSON with two.
* No Python dependencies besides Home Assistant (`requirements: []`).
* Before every commit: `ruff check .`, `ruff format --check .`, `pytest`,
  `python scripts/check_private_data.py` and `node --test tests/frontend/`.
  Tests run on Linux only (`scripts/check.ps1` runs all five in containers).
  After a change of the page also `tests/frontend/check.html` in a browser.
* Tests (T-QAS-04, F-42): every numbered rule of a stage's specification is
  named in the docstring of the test that decides it; every limit is tested
  just below, at and just above; what must not happen is asserted too; known
  truth from simulated data instead of a copy of the formula. Cases go into
  tables; a new test must find a fault that no other finds. Before a release
  `scripts/fault_sample.py` runs on the pure modules.
* Commit and push after every finished step without asking. Keep commits
  small, message style `feat: …`, `fix: …`, `docs: …`. Keep the version in
  `manifest.json` and the release tag (SemVer) equal.
* No force-push, no `git reset --hard`, no `git clean`.
