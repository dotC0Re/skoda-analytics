# Roadmap

`docs/specification.md` (version 3.1) is authoritative. This file only tracks
where the project stands and what comes next; it repeats no requirements.

## Phases

| Phase | Scope | Status |
|---|---|---|
| 0 Repository setup | Repository, licence, tooling, CI, integration skeleton with a hub config flow that creates no database, private-data check (SEC-06, T-SEC-04) | Done |
| Technical prototype | Chapter 12, procedure: in place P events, binding by role key, SQLite, writer and backup hooks with synthetic data; on R read-only through the API the role inventory (T-SRC-03), report intervals and peak rates, behaviour during charging, SoC lag after parking, Easee cadence and counter behaviour | **Next** |
| Recorder 0.1 | Vertical slice config flow → capture → writer → database → status → backup hooks; all 0.1 tests of place P (chapter 20) | Planned |
| First installation on R | Only after all 0.1 tests of place P and T-SRC-03, with the owner's approval (F-12, F-13, QAS-06); T-BAK-01 and the R parts of the 0.1 tests | Planned |
| Own operation | At least `pilot_observation` (PAR-22); T-QAS-02 | Planned |
| General release of 0.1 | Only if needed (QAS-05) | Optional |
| 0.1.x | History import (chapter 13) | Optional |
| 0.2 | Trips and charging (chapter 15) | Later |
| 0.3 | Energy and SoC (chapter 16); decide R-09 first | Later |
| 0.4 | Logbook and corrections (chapter 17) | Later |
| 0.5 | Statistics (chapter 18) | Later |
| 1.0 | Business criteria, unattended own operation (T-GRD-01) | Later |

## Next step: technical prototype

1. In place P: synthetic Škoda and Easee registry fixtures with the verified
   role keys (SRC-05, SRC-11), listeners (CAP-01), a throwaway writer and the
   schema draft (DBS-03), backup hooks (BAK-02 to BAK-04).
2. On R, read-only through the API: role inventory of the real vehicle
   (T-SRC-03), report intervals and peak rates from the recorder history (in
   daily blocks) and a live subscription, charging behaviour, Easee behaviour.
   Raw measurements stay outside the repository (GRD-06); only aggregated,
   anonymous findings enter it.
3. Fix PAR-03, PAR-14/15 and the schema of Recorder 0.1 from the findings.

## Deviations from the specification

| Topic | Deviation | Reason |
|---|---|---|
| – | None at present. The use of `pytest-homeassistant` instead of a generator script, recorded here during phase 0, is covered by D-21 since specification 3.1. | – |
