# Support matrix

Only combinations that were actually tested are committed to (SRC-09). The
matrix is kept per Home Assistant minor version: patch releases of a tested
minor version count as tested (D-26).

## Target

| Component | Target | Reference installation (23.1) |
|---|---|---|
| Home Assistant Core | 2026.12.x | 2026.12.3 |
| Home Assistant OS | – | 18.4 |
| Python | 3.14 (Core 2026.12 needs ≥ 3.14.2) | 3.14.10 |
| SQLite | ≥ 3.37 (STRICT tables, DBS-02) | 3.53.4 |
| Storage | Local, configuration directory | Local |

## Tested combinations

| Home Assistant | Python | SQLite | Release | Result |
|---|---|---|---|---|
| 2026.12.2 | 3.14.10 | 3.46.1 | 0.1.0 | All 0.1 tests of place P passed (in-process, `scripts/check.ps1` and CI) |
| 2026.12.2 | 3.14.10 | 3.46.1 | 0.1.1 | All 0.1 tests and T-HIS-01 to T-HIS-06 of place P passed, including the migration of a schema-1 data set (T-HIS-04) |
| 2026.12.2 | 3.14.10 | 3.46.1 | 0.1.2 | As 0.1.1; unreadable trip times are counted by reason code only (HIS-08) |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.2.0 | All 0.1 tests, T-HIS-01 to T-HIS-06, T-TRP-01 to T-TRP-08 and T-ANA-01 to T-ANA-04 of place P passed, including the migration of schema 1 and 2 data sets (T-TRP-05); T-TRP-09 passed on a copy of a backup |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.2.1 | As 0.2.0, and T-LOG-03 to T-LOG-11 of the places P, N and B passed (B on 2026-12-26 in the browser of the Claude desktop app, Chromium); T-LOG-04 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.2.2 | As 0.2.1 for the places P and N; B not repeated, because the page is unchanged; T-LOG-04 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.3.0 | As 0.2.2 for the places P and N, and all energy tests of `spec-0.3.md` of place P passed (T-ENE, T-LOG-12, T-ANA-05, T-ANA-06), with a rule test and a fault sample without open faults (T-QAS-04); B on 2026-12-26, the page is unchanged; T-ENE-18 passed on a copy of a backup, its part on R and T-LOG-04 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.3.1 | As 0.3.0 for the place P, and T-LOG-13 to T-LOG-16 of the places P, N and B passed (B on 2026-12-27 in the browser of the Claude desktop app, Chromium); T-ENE-18 not repeated, because only one upper bound of the energy changed; on R on 2026-12-27: T-ENE-18 and the energy part of T-LOG-04 passed, its read part (computer and phone) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.3.2 | As 0.3.1 for the places P and N, and T-ENE-23 to T-ENE-26 and T-LOG-17 passed, with a rule test and a fault sample without open faults (T-QAS-04); B not repeated, because the page is unchanged; T-ENE-27 passed on a copy of a backup; not installed on R by itself |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.3.3 | As 0.3.2 for the places P and N, and T-LOG-18 to T-LOG-20 of the places P, N and B passed (B on 2026-12-27 in the browser of the Claude desktop app, Chromium), with a rule test and a fault sample without open faults (T-QAS-04); on R on 2026-12-27: T-ENE-27 and the model part of T-LOG-04 passed, its read part (computer and phone) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.4.0 | As 0.3.3 for the places P and N, and all tests of `spec-0.4.md` of place P passed (T-LOG-01, 02 and 21 to 24, T-SEC-03, T-SEC-05, T-DBS-05, T-ENE-28, T-ENE-29, T-ANA-09, T-TRP-08), with a rule test and a fault sample without open faults (T-QAS-04); B not repeated, because the page is unchanged except for one text; the part of T-LOG-25 on a copy of a backup passed (migration, energies without entries, entries after a rebuild), its part on R open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.4.1 | As 0.4.0 for the place P, and T-LOG-26 to T-LOG-29 of `spec-0.4.x.md` passed (P, N and B), with a rule test, a fault sample of `corrections` and faults put into the page; the write part of T-LOG-04 on R open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.4.2 | As 0.4.1; only texts changed; all tests of the places P and N and the browser check (B) repeated |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.4.3 | As 0.4.2; one fault against ENE-23.4 corrected; all tests of the places P and N repeated, B not, because the page is unchanged |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.0 | As 0.4.3 for the places P and N, and T-STA-01 to T-STA-03 and T-STA-05 to T-STA-07 of `spec-0.5.md` passed, with a rule test and a fault sample of the new modules without open faults (T-QAS-04); B not repeated, because the page is unchanged; T-STA-08 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.1 | As 0.5.0, and T-LOG-30 to T-LOG-32 and T-STA-04 of `spec-0.5.x.md` passed (P, N and B), with a rule test, a fault sample of `spans` without open faults and faults put into the page; T-STA-09 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.2 | As 0.5.1; corrections of limits, wallbox sessions and texts; all tests of the places P, N and B repeated, with a fault sample of `charging` and `balance` without open faults; checked on a copy of a backup; T-STA-08 and T-STA-09 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.4 | Corrections of a full code review, rebuild in parts, smaller modules; all tests of the places P, N and B repeated, with fault samples of the changed modules without open faults; the same rows as 0.5.2 on a copy of a backup; reviewed independently, its findings corrected; update from 0.3.3 tested with synthetic data; T-STA-08 and T-STA-09 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.5 | As 0.5.4; second part of the restructuring; all tests of the places P, N and B repeated, with a fault sample of the energy balance without open faults; the same rows and energies as 0.5.4 on a copy of a backup; reviewed independently; update from 0.3.3 tested with synthetic data; T-LOG-25, T-STA-08 and T-STA-09 (R) passed on 2026-12-29 except an error in the log at the start (module name `logbook`); T-LOG-04 (R) open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.6 | As 0.5.5; one module renamed, so that Home Assistant no longer takes it for a platform; all tests of the places P and N repeated; B and the fault sample not repeated, because the page and the rules are unchanged; log at the start on R open |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.7 | As 0.5.6; hints of the statistics reworked; all tests of the places P and N repeated, B for the areas statistics and vehicle; the fault sample not repeated, because the pure modules are unchanged; on R since 2026-12-30 with Home Assistant 2026.12.4 |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.5.8 | Algorithm version 7 and energy version 6: wallbox session after a charge, repeated old values, standby energy; all tests of the places P and N repeated, B for the areas charges and quality, the fault sample for the changed pure modules; not installed on R by itself, its changes came there with 0.6.0 |
| 2026.12.3 | 3.14.10 | 3.46.1 | 0.6.0 | Algorithm version 8 and energy version 7: consumption at 110 km/h. All tests of the places P and N repeated, with T-ENE-30, T-ENE-31, T-STA-10 and T-LOG-33 of `spec-0.6.md`; T-LOG-34 (B) for the areas trips and statistics; the fault sample for the changed pure modules; T-ENE-32 on a copy of a backup and on R, except the slope over the speed; on R since 2026-12-31 with Home Assistant 2026.12.4 |

## Test helpers (QAS-01, D-21)

Checked on 2026-12-12 (details and sources: specification 23.1):

- `pytest-homeassistant`: published by Home Assistant Core from
  `packages/pytest-homeassistant` of the Core repository together with each
  Core release (betas and patches included since 2026.11.0b4), versioned and
  pinned to it. Release 2026.12.2 pins `homeassistant==2026.12.2`. Licence
  Apache-2.0 (notice shipped in the package).
- `pytest-homeassistant-custom-component`: latest release 0.13.375, pins
  Home Assistant 2026.10.4 – not used; never install both packages together.

Fallback if a release is missing (D-21): keep the previous pin, then install
the package from the archive of the Core tag
(`https://github.com/home-assistant/core/archive/refs/tags/<version>.tar.gz#subdirectory=packages/pytest-homeassistant`)
with `homeassistant` pinned separately; verified with 2026.12.2.

Pinned in `requirements_test.txt`:

| Package | Version |
|---|---|
| `homeassistant` | 2026.12.3 |
| `pytest-homeassistant[bluetooth]` | 2026.12.3 (pins pytest 9.2.0, pytest-asyncio 1.5.0; the extra pins `habluetooth` to the version of Core, which its fixtures patch: a newer one broke every test on 2026-12-21) |
| `ruff` | 0.17.7 |

Tests run on Linux only: in CI on `ubuntu-latest` with Python 3.14, locally in
a throwaway `python:3.14` Docker container (`scripts/check.ps1`). No Home
Assistant instance is started (F-11).

On each new Home Assistant version follow QAS-07: pin `homeassistant` and
`pytest-homeassistant` to the same version, run `scripts/check.ps1` and CI;
on a new minor version run the contract tests (T-SRC-08) and add a row above
only for passed combinations.
