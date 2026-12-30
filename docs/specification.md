# Škoda Analytics – Specification

| | |
|---|---|
| **Version** | 3.4 (document version, independent of the software version) |
| **Date** | 2026-12-28 |
| **Status** | Binding specification for development. The releases 0.1.0 to 0.6.0 are published; what is installed on the reference installation (R) and which tests are open there is tracked in `docs/roadmap.md`. The functions of chapters 13 to 18 are built; their detailed rules stand in the implementation specifications named there. All decisions are made (chapter 22). Assumptions about the target platform were verified against the source code of Home Assistant Core 2026.12.2 and on the reference installation (23.1). |
| **Integration domain** | `skoda_analytics` |
| **Target platform** | Home Assistant Core 2026.12.x on Home Assistant OS, local storage (support matrix: SRC-09) |
| **Scope of use** | Private use; one vehicle, optionally a second |
| **Reference vehicle** | Škoda Elroq 85, nominal 77 kWh usable (model assumption) |
| **Language** | Everything in the repository is English. The user interface is English with a German localization. |

**Contents**

- 0 Conventions · 1 Foundations
- **Part A – Recorder 0.1:** 2 Architecture · 3 Setup and sources · 4 Capture · 5 Write path · 6 Sessions and coverage · 7 Database · 8 Backup and restore · 9 Operation and monitoring · 10 Privacy and security · 11 Parameters · 12 Quality assurance
- **Part B – Later releases:** 13 History import · 14 Analysis foundation · 15 Trips and charging · 16 Energy and SoC · 17 Logbook and corrections · 18 Statistics · 19 Driver assignment
- **Part C – Release and evidence:** 20 Releases · 21 Test catalogue · 22 Decisions · 23 Status and risks · 24 Glossary · 25 References · 26 Change history

---

## 0 Conventions

**ID scheme**

| Kind | Format | Example | Rule |
|---|---|---|---|
| Requirement | `ARE-NN` | `WRT-03` | One area code (three letters) per chapter, numbered with two digits |
| Test | `T-ARE-NN` | `T-WRT-03` | Code of the area mainly tested; numbers independent of requirement numbers |
| Parameter | `PAR-NN` + name | `PAR-09 backup_pause_max` | All values of released functions in chapter 11. A Part B chapter may name provisional values in its text; the implementation specification of its release turns them into parameters, and they move into chapter 11 after the release |
| Owner decision | `F-NN` | `F-01` | Confirmed by the owner (22.1); marked [F-NN] in the text |
| Developer decision | `D-NN` | `D-04` | Made, justified, revisable; marked [D-NN] |
| Risk | `R-NN` | `R-01` | Known risk with its handling (23.3) |

| Code | Chapter | Code | Chapter |
|---|---|---|---|
| GRD | 1 Foundations | OPS | 9 Operation and monitoring |
| ARC | 2 Architecture | SEC | 10 Privacy and security |
| SRC | 3 Setup and sources | QAS | 12 Quality assurance |
| CAP | 4 Capture | HIS | 13 History import |
| WRT | 5 Write path | ANA | 14 Analysis foundation |
| COV | 6 Sessions and coverage | TRP | 15 Trips and charging |
| DBS | 7 Database | ENE | 16 Energy and SoC |
| BAK | 8 Backup and restore | LOG | 17 Logbook and corrections |
| | | STA | 18 Statistics |
| | | DRV | 19 Driver assignment |

**Obligation**

- Requirements are binding (MUST) for their functional area unless marked *SHOULD*, *MAY* or *optional*. Optional functions are not a release condition and are only tested if implemented.
- Part A is the binding implementation specification for Recorder 0.1. Part B is binding for the respective function but not a precondition for the recorder; technical details are decided on real data, without speculative components or tables. Before a Part B release is implemented, its requirements are refined into an implementation specification of their own; once the release is done, its decisions (chapter 22), its parameters (chapter 11) and everything that changes a requirement are taken over into this specification. The numbered rules, schemas and test cases stay in the implementation specification, which remains binding for them [F-90]. Only 0.1.1 is merged completely (chapter 13).
- **As released:** a note with these words below a requirement states what the released functions do instead of, or in addition to, its text. The note wins over the text. Where the note is silent, the text applies.
- **Order of validity** between the documents: a rule of a later implementation specification over one of an earlier one, both over the general text of a requirement here; for a parameter chapter 11, for a text of the interface the translation files.
- Content marked *informative* (e.g. schema draft, package layout) is a proposal; the corresponding requirements are binding.

**Places of verification** (used in chapters 12 and 21)

| Code | Place | Allowed |
|---|---|---|
| P | In-process tests (pytest) against the real state machine and registries of the target version, without a running Home Assistant instance; on Linux only: in CI on GitHub-hosted Ubuntu runners, locally in a throwaway `python:3.14` container (QAS-01) | Everything, including fault injection and simulated vehicles |
| R | The reference installation: the owner's production Home Assistant, which is also the only running instance (F-11) | Observing, reading through the public API, downloading diagnostics, regular backups. No injected states on real entities, no fault injection, no direct database access (D-25). Installation, update and restart only with the owner's approval each time (F-12) |

---

## 1 Foundations

### 1.1 Product goal

Škoda Analytics is a standalone custom integration for Home Assistant, distributed through the Marketplace (formerly HACS), for the passive, permanent capture of vehicle data. A logbook, SoC reconstruction, consumption and charging analysis, driver assignment and long-term comparisons build on it. Own public repository, local data storage, MIT licence [F-07, F-10]; third-party code only in accordance with its licence.

### 1.2 Out of scope

Not part of the product:

- Changes to Home Assistant Core or to the official Škoda integration.
- Mandatory hardware, smartphone/companion app, additional containers or services, a mandatory cloud, mandatory AI.
- Active manufacturer queries, vehicle control, direct vehicle access (GRD-03).
- Its own data export or its own backup and restore functions (chapter 8).
- High availability, complete loss accounting, guaranteed recovery time, gap-free vehicle telemetry.
- A logbook certified for tax purposes.
- Commitments for untested combinations of Home Assistant, Python, SQLite or storage (SRC-09).
- A separate Home Assistant instance for development or testing (F-11).

### 1.3 Proportionality

Simple, reliable and comprehensive recording takes precedence over maximum fault tolerance.

| Acceptable residual risks | Not acceptable |
|---|---|
| Individual lost messages | Unnoticed permanent recording failures |
| Gaps caused by restarts | Avoidable mix-ups of vehicles |
| Data loss since the last successful Home Assistant backup | Silent overwriting of existing data |
| A full restore of Home Assistant is not rehearsed (R-07) | Untested code on the reference installation (F-13) |

Faults should become visible locally and promptly. If Home Assistant fails completely, information is only possible after it is back.

### 1.4 Principles

- **GRD-01 Unattended operation:** After setup, the basic functions run unattended for months. Recoverable faults are handled automatically; faults that need action are reported promptly. No claim to gap-free telemetry or complete fault detection.
- **GRD-02 No mandatory maintenance:** Manual, authorized and reversible corrections remain possible. Neither data maintenance nor driver assignment is mandatory.
- **GRD-03 Passive access:** Only passive public Home Assistant interfaces. No manufacturer queries, no `update_entity`, no service calls to vehicle or wallbox entities, no credentials, no OBD/CAN, no mandatory cloud.
- **GRD-04 Evidence-based statements:** Observations, derivations, estimates and manual entries are kept apart; "unknown" instead of false precision. No unsupported live routes, trip times, recuperation, state of health, climate energy or charging losses.
- **GRD-05 Store first, interpret later:** Raw data is stored permanently, never overwritten and never deleted or condensed automatically. Improved algorithms can re-evaluate existing evidence.
- **GRD-06 No real data in the repository:** Trips, trip counts, distances, periods, positions and the other recorded data are the product's subject: the integration captures, imports, stores and evaluates them on the user's installation (logbook, statistics). What never enters the public repository, its issues, test fixtures, logs or documentation is real data of a real person or vehicle: no VIN, licence plate, coordinates, zone names, addresses, real trip lists or their counts, distances and periods, charger or site identifiers, tokens or details of the owner's home. Test data is synthetic and may cover all of these fields. Findings from the owner's data enter the repository only as aggregated, anonymous statements.

---

# Part A – Recorder 0.1

## 2 Architecture

```mermaid
flowchart LR
  S[Official Škoda integration] -->|state events| A[Adapter in the event loop: binding, copy, ordinal]
  K[Context sources: wallbox, outdoor temperature] -->|state events| A
  A -->|put_nowait| Q[Bounded data queue]
  C[Control channel: pause, stop] --> W
  Q --> W[Writer thread with its own connection]
  W --> D[(observations.db)]
  D --> B[Regular Home Assistant backup]
  W -->|call_soon_threadsafe| H[Status, repair issues, diagnostics]
  O[Periodic check] --> H
  D -. confirmed inputs from 0.2 .-> P[Replaceable evaluation]
```

**ARC-01 One primary database:** One authoritative SQLite primary database `observations.db` per installation with exactly one owner for writing and migration (the writer). Recorder 0.1 contains no analysis projections. Later projections must not require an atomic transaction across the authority boundary. A second database only with demonstrated need (T-ARC-03).

**ARC-02 Configuration model [F-01]:** One config entry ("hub") per installation owns the database, the writer, the installation-wide status entity and the context sources (SRC-10). Each vehicle is a config subentry of the hub; at most two active vehicles. Consents and options are managed per vehicle. Supported environment: one Home Assistant process per data set.

**ARC-03 Runtime object:** A small runtime object (in the hub's `entry.runtime_data`) manages vehicles, bindings, listeners, writer, queue, control channel and status. It is created with the setup of the hub and ends with its unload. Standard library and Home Assistant standard functions only; no broker, ORM, supervisor framework, generic journal or pre-built extension architecture.

**ARC-04 Threading contract**

| Context | May | Must not |
|---|---|---|
| Home Assistant event loop | Listener callbacks, copying, ordinal assignment, `put_nowait`, status entities, repair issues, timers | Blocking I/O, SQLite access, blocking waits on the writer |
| Writer thread | Exclusive ownership of the SQLite connection; write batches; report status as an immutable snapshot via `hass.loop.call_soon_threadsafe` | Call Home Assistant APIs, modify event loop objects |

- Control commands (pause, stop) use a control channel of their own (`threading.Event` or state variables), never the data queue, so they also work when the queue is full [D-05].
- If the event loop waits for the writer, it does so only through awaitable futures with a timeout.
- The writer is a daemon thread; on shutdown it is joined through an executor job with a timeout, never in the event loop [D-11].
- Recording and later evaluation preserve the responsiveness of Home Assistant. No hard process isolation, no additional backup instance.

**ARC-05 Package and dependencies [D-09]:** No external Python dependencies (`requirements` empty).

- `manifest.json`: `after_dependencies: ["skoda"]`, `dependencies: []`, `iot_class: "calculated"`, `config_flow: true`, `integration_type: "hub"`, `single_config_entry: true` (one hub per installation, ARC-02), `categories: ["vehicles_transport.cars_evs"]`, `version` equal to the release tag (QAS-05), plus `domain`, `name`, `codeowners`, `documentation` and `issue_tracker`.
- Brand assets in the package: `brand/icon.png` (256 × 256) and `brand/icon@2x.png` (512 × 512). The Marketplace validation fails without brand assets, unless the domain is listed in the Home Assistant brands repository (QAS-05).
- `hacs.json` in the repository root with `name` and the minimum Home Assistant version (`homeassistant`) of the supported minor version (SRC-09); required for Marketplace updates (QAS-05).
- Translations in English and German for the config flow, repair issues and entities: `strings.json` is the English source, `translations/en.json` an identical copy (a custom integration loads only `translations/`), `translations/de.json` the German localization with the same keys. `scripts/copy_texts.py` writes the copy and names missing German keys; a test keeps the three files in step.

*Package layout (informative)*

| File | Responsibility |
|---|---|
| `manifest.json`, `brand/`, `strings.json`, `translations/` | Metadata, brand assets and texts (ARC-05) |
| `const.py` | Constants (domain, title) |
| `__init__.py` | Setup/unload of the hub and the subentries, runtime lifecycle |
| `config_flow.py` | Hub flow, vehicle subentry flow, options (consents, context sources) |
| `roles.py` | Static, versioned role table, attribute allowlists, known exclusions |
| `adapter.py` | Binding, listeners, copying, ordinal assignment |
| `writer.py` | Writer thread, batching, error classes, pause |
| `db.py`, `schema.sql` | Schema, startup check, PRAGMAs |
| `backup.py` | Home Assistant backup platform (`async_pre_backup`, `async_post_backup`) |
| `monitor.py` | Periodic check, status derivation, repair issues |
| `sensor.py`, `diagnostics.py` | Status entities, redacted diagnostics |
| `blueprints/automation/skoda_analytics/status_notify.yaml` | Optional blueprint (import by URL) |

> **As released:** `dependencies` is still empty; `after_dependencies` names `file_upload`, `recorder`, `frontend`, `http`, `panel_custom` and `websocket_api` besides `skoda` (D-46): the history import and the page use them, recording starts without them. The page consists of plain JavaScript modules in `frontend/` without a build step (D-44). `docs/roadmap.md` names the modules of the evaluation.

## 3 Setup and sources

**SRC-01 Hub and vehicle setup**

- Graphical config flow. The hub flow has a step "Context sources" (wallbox, outdoor temperature); the hub options are a menu of "Context sources" and, from 0.1.1, "Import Home Assistant history" (HIS-05). The hub creates the database only after explicit confirmation (DBS-06) or takes over an existing valid data set.
- Vehicle subentry: selection of a device of the `skoda` platform from the device registry. A Škoda device can be bound to only one active vehicle. The Škoda integration creates one config entry and one device per VIN.
- Each vehicle receives a stable UUID of its own, stored in the data set and in the subentry.
- If the data set contains vehicles without an active subentry (after removal, reinstallation or restore), the flow offers to re-attach them (shown: label, last observation). One-time manual confirmation, no automatic assignment.
- Removing a vehicle ends its bindings but deletes no data. Removing the hub closes the database and leaves the file unchanged.
- No HMAC or key management system; no VIN as a separate field; the VIN is never stored (GRD-06).

**SRC-02 Role binding [D-04]**

- Binding goes through the source platform, config entry, device registry and entity registry plus the role key, never through the entity ID or display name alone.
- The role key is the pair (entity domain, source key). For the `skoda` platform the source key is the `key` of the entity description. It is taken from the registry `unique_id`, which has the form `<VIN>_<key>` (verified on 2026.12.2): the part after the first underscore. `translation_key` is not used: it is missing for `lock` and `parking_position` and differs from the key for the ranges. The domain is part of the role key because `air_conditioning` exists both as `binary_sensor` and as `climate`.
- The `unique_id` itself is never stored, logged or included in diagnostics, because it contains the VIN (Škoda) or the charger ID (Easee). Stored are the entity registry ID (an opaque identifier), the device ID and the config entry ID, only as far as needed; never in diagnostics.
- Context sources independent of the vehicle are bound once at the hub, not per vehicle (SRC-10).
- The role table fixes the semantics of a role. Device class, unit and state class are checked against the entity registry, never against the state attributes: a local customization can add a state class there (23.1).

**SRC-03 Binding changes**

- Registry check on the event; re-evaluation on registry or config entry changes (registry events). No additional periodic synchronization.
- Renaming an entity with the same registry ID is not a new binding.
- A change of unit or source creates a new binding; the old one ends with a reason.
- If a binding is unclear, the affected role is suspended with a repair issue; other roles and vehicles continue to be recorded.
- Binding changes and revocations are persisted even without a subsequent observation.

**SRC-04 Core roles and setup display**

- Mileage and SoC are the core roles, if present. Missing roles do not block other data.
- Only an unclear vehicle identity or unusable storage prevents recording of the affected data set.
- The setup shows detected, available and disabled roles, allows consents, explains that data not recorded cannot be recovered later, and gives the backup notice (BAK-08).
- No driver or capacity confirmation is needed before recording starts.
- The hub flow recommends an outdoor temperature sensor as a context source, because the learning energy model (ENE-19) depends on it and temperatures not recorded cannot be recovered.
- The hub flow offers to include the wallbox (SRC-10, SRC-11) directly and points out that a later inclusion does not act retroactively; without a wallbox, charging balances are only possible with SoC bracket anchors (ENE-08/09).

**SRC-05 Role table**

- Static Python role table with a version number (`roles_version`); no dynamic mapping engine. For each binding the following is stored permanently: role key, entity domain, Home Assistant unit, native semantics, status or control character, allowed attributes, consent level, report policy.
- Every relevant, available and consented message is captured, also with an identical value.
- The table below is verified against the `skoda` integration of Core 2026.12.2 and the reference vehicle. Roles marked "not on reference vehicle" exist in the integration but were not created for the Elroq; they are bound if present.

| Role key (domain.key) | Type / unit | Consent level | Limits of meaning |
|---|---|---|---|
| `sensor.mileage` | distance, km, `total_increasing` | Standard (core role) | Quantization; freshness unknown |
| `sensor.battery_percentage` | %, device class `battery`, no state class | Standard (core role) | Whole percent; freshness unknown |
| `sensor.charging_state` | enum | Standard | Charging/discharging state; raw value stored |
| `binary_sensor.charging_cable` | plug | Standard | Cable connected; not a charging proof |
| `sensor.charging_power` | kW, `measurement` | Standard | System boundary of the power to be determined (ENE-09) |
| `sensor.charge_type` | enum | Standard | AC/DC only as reported |
| `sensor.remaining_electric_range` | km | Standard | Manufacturer forecast, no independent SoC or energy measurement |
| `sensor.remaining_range` | km | Standard; not on reference vehicle | as above |
| `number.charge_limit` | %, configuration entity | Standard | Target value; read only, never set (GRD-03) |
| `sensor.remaining_time_to_full_battery` | timestamp | Standard | Target time, possibly optimistic; not a measurement time |
| `binary_sensor.air_conditioning` | running | Standard | Activity |
| `climate.air_conditioning` | state = HVAC mode | Standard | Mode and setpoint; status and control intent are kept apart |
| `sensor.remaining_ac_time` | timestamp | Standard | Target time, not a measurement time |
| `sensor.preset_temperature_value` | °C | Standard | Setpoint |
| `binary_sensor.auxiliary_heating`, `sensor.auxiliary_heating_mode`, `sensor.aux_heating_duration` | | Standard; not on reference vehicle | Status and control intent are kept apart |
| `switch.charging` | switch | Optional, individually | Control state, no substitute for the charging state |
| Independent vehicle-related energy measurement (any platform, selected by the user) | energy | Optional, individually | Document the system boundary; no new hardware or manufacturer API |
| `binary_sensor.doors`, `.windows`, `.sunroof`, `.trunk`, `.bonnet`, `.lights`, `.lock` | | Activity context | Possible indications, no proof of movement or driver; `sunroof` not on reference vehicle |
| `device_tracker.parking_position` – state | `home`, `not_home` or zone name | Activity context | The zone name is sensitive; no live route; `unknown` alone is no proof of driving |
| `device_tracker.parking_position` – coordinates | attributes | Location | as above |
| *Context sources (wallbox, outdoor temperature)* | | *At the hub, see SRC-10/11* | Outdoor temperature: document source, place, unit; do not assume the temperature at the trip location |

- **Known exclusions** (never stored and no repair issue, SRC-08): `sensor.licence_plate`, `sensor.fuel_level`; the attributes `entity_picture`, `in_zones`, `options`, `min`, `max`, `step`, `mode`, `hvac_modes`, `min_temp`, `max_temp`, `target_temp_step`, `temperature_unit`, `supported_features`, `source_type`, `tracking_type`.
- New source keys are treated by SRC-08 and enter the role table only with a new `roles_version` (R-02). Example: `switch.active_ventilation` exists in the `skoda` integration of 2026.12.2 for vehicles with that capability; it is not created for the reference vehicle and is not in the role table.
- Status and control entities are not merged.

**SRC-06 Consent levels [F-04]:** Consents apply per vehicle and can be changed at any time in the vehicle options.

| Level | Scope | Default |
|---|---|---|
| Standard | Core, charging, range and climate roles | on |
| Optional, individually | `switch.charging`, independent vehicle-related energy measurement – per source | off |
| Activity context | Doors, windows, sunroof, bonnet, trunk, lights, lock, tracker state – together | off |
| Location | Coordinate attributes of the tracker; explicit opt-in of its own, includes the tracker state | off |

**SRC-07 Attribute allowlist:** Only attributes on the allowlist of the respective role are stored. Verified on 2026.12.2, the allowlist is:

| Role | Allowed attributes |
|---|---|
| `climate.air_conditioning` | `hvac_action`, `temperature`, `current_temperature` |
| `device_tracker.parking_position` | `latitude`, `longitude`, `gps_accuracy` – only with location consent |
| All roles | the Home Assistant flag `restored` |
| All other vehicle roles and all context sources | none |

Always excluded: licence plates, tokens, render or picture URLs, private API payloads, the full `State.as_dict()`, general context and user IDs, and all attributes of the Easee integration (they contain charger, circuit and site IDs, a site key, network names and addresses). A denylist is never the only privacy filter.

**SRC-08 Inventory and repair issues:** New unknown roles or attributes and vanished bound roles are captured in redacted form (for attributes only name and type, no values or IDs) and reported once per change as a Home Assistant repair issue. Nothing is recorded without review. Known exclusions (SRC-05) do not raise repair issues.

**SRC-09 Version compatibility [F-06, D-26]**

- Only the Home Assistant/Python/SQLite combination that was actually tested is released and committed to (support matrix). The matrix is kept per Home Assistant minor version (for example 2026.12.x): patch releases of a tested minor version count as tested. Only public interfaces; contract tests on each new minor version (T-SRC-08, R-10).
- At startup a self-check tests the required interfaces (event helpers, registry fields for role keys, backup platform, Python and SQLite version, the `unique_id` form of SRC-02 for bound entities).
- On an untested minor version, recording starts if the self-check passes, and a single repair issue "untested version" is raised. If the self-check fails: visible safe error state, no recording through private APIs.

**SRC-10 Context sources of the installation [D-12]**

- Sources independent of the vehicle – wallbox and outdoor temperature – are bound at the hub (binding scope "installation"). They are selected in the hub flow or the hub options and apply to all vehicles.
- Each message is stored exactly once. Assignment to a vehicle happens only in the evaluation (ENE-11), so wallbox energy is never counted twice with two vehicles.
- The selection is the consent; removing the selection ends the binding from that point on; existing data is kept.
- In 0.1 one wallbox per installation; the reference wallbox is an Easee with a lifetime energy counter [F-09]. More wallboxes only when needed.

**SRC-11 Wallbox roles (vendor-neutral) [D-13]**

| Role | Expected entity | Required | Limits of meaning |
|---|---|---|---|
| `wallbox_energy_total` | `sensor`, device class `energy`, unit Wh/kWh/MWh, state class `total_increasing` or `total` | Yes, for including the wallbox | Grid-side energy delivered to the vehicle; system boundary and the wallbox's own consumption to be determined; resets possible |
| `wallbox_session_energy` | `sensor`, device class `energy` (no state class required) | No | Session reference vendor-specific; reset per session |
| `wallbox_power` | `sensor`, device class `power`, unit W/kW | No | Instantaneous value; sampling vendor-specific |
| `wallbox_status` | status `sensor` or `binary_sensor` | No | Vendor-specific state values; raw text stored |
| `wallbox_online` | `binary_sensor`, device class `connectivity` | No | Connection of the wallbox; from 0.2 the proof that the wallbox was observed (F-32). An additive role: `roles_version` and existing bindings stay |

- Selection through entity selectors filtered by domain, device class and unit; the flow rejects unsuitable entities. No vendor-specific logic in the recorder, no wallbox control, no service calls (GRD-03).
- Allowlist: none (SRC-07). The unit, device class and state class are stored once in the binding.
- A falling meter reading is stored unchanged and reported (OPS-02). The evaluation treats it as a new meter epoch, never as negative energy.
- The interpretation of status values (connected, charging) is part of the evaluation, not of the recorder [D-23]; the recorder stores the raw text.

*Easee profile (reference wallbox) [F-09, D-14]*, verified on the reference installation with the community integration `easee` (version 2026.11.0, `cloud_push`):

| Role | Easee entity (key) | Note |
|---|---|---|
| `wallbox_energy_total` | `lifetime_energy` (kWh, `total_increasing`) | Updated about hourly by the Easee cloud, independently of the charging session, so it lags a session end by up to about an hour; only as a sum and epoch anchor, not for time boundaries |
| `wallbox_session_energy` | `session_energy` (kWh, no state class) | Preferred source for the energy per charging session; resets to 0 at plug-in, before charging starts, keeps its value after the end and rises in steps of about 5–6 minutes, so its end value can miss the last minutes (lower bound) |
| `wallbox_power` | `power` (kW, `measurement`) | Basis for start and end of wallbox charging sessions; reported only on change, every 5–15 minutes while charging |
| `wallbox_status` | `status` (no device class) | 24 possible values in version 2026.11.0, among them `disconnected`, `awaiting_start`, `charging`, `completed`, `ready_to_charge`, `offline`, `error` and several `awaiting_*` and `error_*` values; during start-up also the raw text `unknown 0`, which is not one of them |
| `wallbox_online` | `online` (`connectivity`) | The other entities never become `unavailable`: they keep their last values during an outage. `online` turns `off` only after about 17 minutes without contact, checked once a minute; after a restart it is `off` for some seconds |

- If the user selects a device of the `easee` platform in the hub flow, the flow proposes these entities (matched by source key as in SRC-02). The user confirms or selects manually.
- An outage of the Easee cloud affects only the wallbox roles (OPS-02). The Easee integration is a community project whose keys, units and attributes may change (R-04).

**SRC-12 Report policy per role [F-08]**

- The role table defines a policy per role, stored in the binding:
  - `all`: every message (default for all vehicle roles);
  - `changes_heartbeat`: every change of state or allowed attributes; unchanged messages at most every `PAR-23 report_heartbeat`.
- `changes_heartbeat` applies to the context sources (wallbox, outdoor temperature), because their integrations may report unchanged values often (temperature sources on the reference installation: every 1 to 15 minutes, depending on the integration).
- Throttled unchanged messages are not a loss and create no gap; throttling happens in the callback before the ordinal is assigned.
- Expected volume: the Škoda integration polls every 5 minutes and writes every entity on each poll, so each bound vehicle entity yields about 12 observations per hour (R-05); confirmed in the prototype, unchanged values arrive as `reported` (23.1).

## 4 Capture

**CAP-01 Listeners:** Home Assistant helpers `async_track_state_change_event` and `async_track_state_report_event` with synchronous `@callback` listeners filtered by entity (both present in 2026.12.2). Listeners are registered again on binding changes.

**CAP-02 Message kinds:** Each observation has exactly one kind: `changed` (state changed), `attributes` (only attributes changed), `forced` (force update without change), `reported` (unchanged message), `removed` (entity removed), `snapshot` (state machine at start or restart), `absent` (bound entity without a state at the snapshot). A Home Assistant message is not a new physical vehicle measurement. The Škoda `device_tracker` is written with force update, so it arrives as `forced` on every poll and its `last_changed` moves without a state change.

**CAP-03 Copy in the callback [F-03, F-05]**

- Values and allowed attributes are copied immediately in the callback into immutable structures and limited to `PAR-04 obs_payload_max`; mutable state objects never enter the queue.
- If the attributes exceed the limit, the observation is stored without attributes and with the flag `attrs_oversize`.
- If an attribute cannot be copied or serialized, the observation is stored with the remaining data and the flag `copy_error`. Only if the state itself cannot be captured is the observation discarded and counted as a loss (COV-02).

**CAP-04 Start observation [D-27]**

- Listeners are registered before the snapshot, so no message is lost between snapshot and listener.
- The snapshot is taken as soon as the config entries of all bound sources (Škoda, wallbox, temperature) are `loaded`, at the latest after `PAR-18 startup_snapshot_max_wait`; likewise after a source change or a restart of the writer.
- Placeholder states restored by Home Assistant are stored with the flag `restored` and raise no source warning.
- A missing role does not block others. No gap-free activation sequence or exact capture during setup is guaranteed.

**CAP-05 Observation content:** Per observation: capture ID (CAP-06), binding, kind, raw state (text), numeric value (only finite numbers), allowed attributes (canonical JSON), flags and times. The unit belongs to the binding (a unit change creates a new binding, SRC-03) [D-22].

| Field | Source |
|---|---|
| `event_at` | `event.time_fired` |
| `ha_last_changed_at`, `ha_last_updated_at` | New state |
| `ha_last_reported_at` | Event-specific (report event) |
| `captured_at` | Wall clock in the callback, UTC, µs |
| `captured_mono` | Monotonic clock in the callback; comparable only within one session |

All times as INTEGER microseconds since the epoch, UTC [D-01]. Not stored: old state copies, batch IDs, acknowledgement times, the unit per observation. No source exposes a vehicle capture time on the observation level (verified on 2026.12.2, R-11); a field for it is added by migration only when a source provides one [D-22].

**CAP-06 Capture ID:** The ID is the pair (session, ordinal). The ordinal is assigned on receipt in the callback, consecutively, also for messages that are discarded afterwards. Missing ordinals within a session therefore prove discarded messages [D-06].

## 5 Write path

**WRT-01 Data queue [F-03]:** Bounded `queue.Queue`, filled with `put_nowait`; limits `PAR-03 queue_max` (items) and `PAR-05 queue_bytes_max` (estimated bytes). When a limit is reached, the new message is discarded, the loss counter increased and a warning raised; existing entries are never displaced. `queue_max` must cover the expected peak rate over `PAR-09 backup_pause_max` with a reserve; confirmed with measured rates in the prototype.

**WRT-02 Writer and batching:** One writer thread writes small batch transactions of up to `PAR-01 batch_max` observations or `PAR-02 batch_wait`. No future per event, no priority or fairness scheduler. The writer updates the session's `last_commit_at` in the same batch (COV-01).

**WRT-03 Idempotence and unclear commit:** UNIQUE constraint on the capture ID; no `INSERT OR IGNORE`/`REPLACE`. If `COMMIT` raises an exception, a still open transaction is rolled back and the unchanged batch is reconciled through its IDs:

| Finding | Reaction |
|---|---|
| All IDs present | Stored |
| No ID present | Retry |
| Partial presence, or reconciliation impossible | Warning; do not write the batch blindly again |
| ID present with different content | Integrity error (WRT-04) |

A regular retry needs no separate payload comparison and no acknowledgement contract.

**WRT-04 Error classes**

| Class | Examples | Reaction |
|---|---|---|
| Transient | `SQLITE_BUSY`, `SQLITE_LOCKED` | Retry with backoff `PAR-07`; the queue buffers |
| Resource | `SQLITE_FULL`, disk full | Retry with backoff; storage repair issue; after queue overflow, losses as in WRT-01. Queries are answered meanwhile |
| Unclear commit | Exception at `COMMIT` | Reconciliation as in WRT-03 |
| Single observation | Repeated failure of a batch without a data set error | Write the batch one by one; document an unwritable observation as a loss; continue [D-08] |
| Integrity | Different content with the same ID, FK violation | Stop writing, `error`, repair issue |
| Data set | `SQLITE_CORRUPT`, `SQLITE_NOTADB`, repeated `SQLITE_IOERR`, unknown schema | Stop writing, `error`, repair issue; no automatic repair or re-initialization |

The opening of the data set follows the same classes: what may pass (transient, resource, a first `SQLITE_IOERR`) is repeated with the same backoff, and a failed attempt leaves no open connection behind.

A successful commit is a local confirmation, not a guarantee against hardware defects.

**WRT-05 Counters:** Per session: received, stored, discarded; in the runtime status also pending, queue fill level and unresolved commit. The counters are persisted in the session row with every commit. No complete loss accounting, no exact loss count after a crash.

**WRT-06 Stop and unload:** A runtime lock protects setup, unload and writer start. When a vehicle is removed, its listeners are removed. On unload of the hub or Home Assistant stop: stop accepting, write the queue within `PAR-10 shutdown_flush` as far as possible, close the connection, close the session as `clean` – only on an orderly end. No blocking join in the event loop. Offline maintenance only with Home Assistant stopped.

**WRT-07 Hanging writer:** If the writer does not respond within its deadlines, no second writer is started; status `error`, repair issue, possibly a recommendation to restart Home Assistant. No lifecycle state machine of its own, no OS lock system.

## 6 Sessions and coverage

**COV-01 Recording session:** Each start of the writer registers a session with a UUID, the Home Assistant, integration, Python and SQLite versions, time zone, start and activation time. `last_commit_at` is updated with every commit; on an orderly end `ended_at` and `end_status = clean`. If the start finds an open previous session, it is closed as `unclean` and a gap from its `last_commit_at` is recorded.

**COV-02 Coverage and gaps [D-07]**

- Capture coverage follows from the session intervals; the time between orderly ended sessions is not covered, without claiming a loss.
- Recorded as a gap: unclean end of a session, queue overflow, observations that cannot be captured or written, source outage, continuation after the backup pause was exceeded. At the latest with the next successful commit.
- Time boundaries and loss counts may be unknown; losses known from ordinal gaps are counted.

**COV-03 Presentation:** Historical gaps and acute faults are shown separately. Completeness is never claimed afterwards. A missing source message is not a missing vehicle measurement.

## 7 Database

**DBS-01 Location:** `hass.config.path("skoda_analytics", "observations.db")`, local storage. Directory and file with restrictive permissions (0700/0600) as far as the platform allows. All authoritative data lives in the Home Assistant configuration directory.

**DBS-02 SQLite configuration:** `journal_mode=DELETE`, `synchronous=EXTRA`, `foreign_keys=ON`, `busy_timeout` = `PAR-06`. Python ≥ 3.12 with `autocommit=True` and explicit SQL transactions (`BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK`); STRICT tables need SQLite ≥ 3.37. The reference installation runs Python 3.14.10 and SQLite 3.53.4 (23.1). The effective PRAGMAs and the runtime versions are checked after opening. No automatic mode selection, no WAL or checkpoint framework; WAL only with measured need. No absolute durability promise.

**DBS-03 Schema 1:** Tables `meta`, `vehicle`, `binding`, `session`, `observation`, `gap` as `STRICT` tables with FK, UNIQUE and CHECK constraints for identity, kind, consent level and status [D-02]. An observation refers to exactly one binding; a binding belongs either to a vehicle or to the installation. No mandatory tables for drivers, models or projections. Indexes initially only on the capture ID and on (binding, sequence); more after measurement. Schema 1 is frozen with the first installation on the reference installation [F-13]; every later change is a migration (DBS-06).

*Schema 1 as confirmed in the prototype [D-22]*

```sql
PRAGMA application_id = 0x534B4F41;  -- 'SKOA', file recognition
PRAGMA user_version = 1;

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
  -- db_uuid, created_at, created_by_version

CREATE TABLE vehicle (
  vehicle_id TEXT PRIMARY KEY,               -- own UUID
  label      TEXT NOT NULL,
  created_at INTEGER NOT NULL
) STRICT;

CREATE TABLE binding (
  binding_id    INTEGER PRIMARY KEY,
  scope         TEXT NOT NULL CHECK (scope IN ('vehicle','installation')),
  vehicle_id    TEXT REFERENCES vehicle,     -- NULL for scope = installation
  role          TEXT NOT NULL,               -- e.g. 'sensor.battery_percentage', 'wallbox_power'
  roles_version INTEGER NOT NULL,
  entity_reg_id TEXT NOT NULL,               -- entity registry ID, not entity_id or unique_id
  device_id     TEXT, entry_id TEXT,
  entity_id     TEXT NOT NULL,               -- informative, at binding time
  unit          TEXT,
  semantics     TEXT NOT NULL,               -- JSON: type, control character, allowlist
  consent       TEXT NOT NULL CHECK (consent IN ('standard','optional','activity','location')),
  report_policy TEXT NOT NULL CHECK (report_policy IN ('all','changes_heartbeat')),
  valid_from    INTEGER NOT NULL,
  valid_to      INTEGER,
  end_reason    TEXT,
  CHECK ((scope = 'vehicle') = (vehicle_id IS NOT NULL))
) STRICT;

CREATE TABLE session (
  session_no     INTEGER PRIMARY KEY,        -- compact key used by observation
  session_uuid   TEXT NOT NULL UNIQUE,
  started_at     INTEGER NOT NULL, activated_at INTEGER,
  last_commit_at INTEGER, ended_at INTEGER,
  end_status     TEXT CHECK (end_status IN ('clean','unclean')),
  ha_version TEXT NOT NULL, integration_version TEXT NOT NULL,
  python_version TEXT NOT NULL, sqlite_version TEXT NOT NULL, tz TEXT NOT NULL,
  n_received INTEGER NOT NULL DEFAULT 0,
  n_stored   INTEGER NOT NULL DEFAULT 0,
  n_dropped  INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE observation (
  seq        INTEGER PRIMARY KEY AUTOINCREMENT,
  session_no INTEGER NOT NULL REFERENCES session,
  ordinal    INTEGER NOT NULL,
  binding_id INTEGER NOT NULL REFERENCES binding,
  kind       TEXT NOT NULL CHECK (kind IN
             ('changed','attributes','forced','reported','removed','snapshot','absent')),
  state      TEXT,                           -- raw text incl. unknown/unavailable
  value_num  REAL CHECK (value_num IS NULL OR abs(value_num) <= 1.7976931348623157e308),
                                             -- finite numbers only; SQLite keeps ±Inf
  attrs      TEXT,                           -- canonical JSON
  flags      INTEGER NOT NULL DEFAULT 0,     -- restored, attrs_oversize, copy_error
  event_at INTEGER, ha_last_changed_at INTEGER,
  ha_last_updated_at INTEGER, ha_last_reported_at INTEGER,
  captured_at INTEGER NOT NULL, captured_mono INTEGER NOT NULL,
  UNIQUE (session_no, ordinal)
) STRICT;
CREATE INDEX observation_binding_seq ON observation (binding_id, seq);

CREATE TABLE gap (
  gap_id     INTEGER PRIMARY KEY,
  session_no INTEGER REFERENCES session,
  binding_id INTEGER REFERENCES binding,     -- NULL = all roles
  cause      TEXT NOT NULL CHECK (cause IN ('unclean_end','overflow','copy_error',
             'write_error','source_outage','backup_pause_overrun')),
  start_at INTEGER, end_at INTEGER,          -- NULL = unknown
  lost_count INTEGER                         -- NULL = unknown
) STRICT;
```

*Schema 2 (0.1.1) is schema 1 plus the following tables, created by `migration_2.sql` (informative; HIS-04 to HIS-07 are binding).*

```sql
CREATE TABLE import_run (
  run_id       INTEGER PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('ha_history','myskoda_trips')),
  vehicle_id   TEXT REFERENCES vehicle,      -- NULL for ha_history
  session_no   INTEGER NOT NULL REFERENCES session,
  started_at   INTEGER NOT NULL, finished_at INTEGER,
  status       TEXT NOT NULL CHECK (status IN ('running','done','partial','failed')),
  format       TEXT,                         -- 'myskoda-trips-en-1'
  source_hash  TEXT,                         -- normalized rows, HIS-06
  window_from  INTEGER, window_to INTEGER,   -- ha_history: requested period
  cursor       TEXT,                         -- canonical JSON, HIS-05
  tz           TEXT NOT NULL,
  counts       TEXT NOT NULL DEFAULT '{}',   -- canonical JSON
  CHECK ((kind = 'myskoda_trips') = (vehicle_id IS NOT NULL))
) STRICT;

CREATE TABLE imported_state (
  import_id    INTEGER PRIMARY KEY,
  run_id       INTEGER NOT NULL REFERENCES import_run,
  binding_id   INTEGER NOT NULL REFERENCES binding,
  kind         TEXT NOT NULL CHECK (kind IN ('changed','boundary')),
  at           INTEGER NOT NULL,             -- µs UTC: last_updated or window start
  state        TEXT NOT NULL,
  value_num    REAL CHECK (value_num IS NULL OR abs(value_num) <= 1.7976931348623157e308),
  matches_seq  INTEGER REFERENCES observation,
  own_coverage INTEGER NOT NULL CHECK (own_coverage IN (0,1)),
  UNIQUE (binding_id, kind, at)
) STRICT;

CREATE TABLE imported_trip (
  trip_id        INTEGER PRIMARY KEY,
  vehicle_id     TEXT NOT NULL REFERENCES vehicle,
  run_id         INTEGER NOT NULL REFERENCES import_run,
  start_at       INTEGER NOT NULL, end_at INTEGER NOT NULL,
  time_flags     INTEGER NOT NULL DEFAULT 0, -- start: 1 ambiguous, 2 nonexistent; end: 4, 8
  odo_start_km   INTEGER NOT NULL, odo_end_km INTEGER NOT NULL,
  distance_km    INTEGER NOT NULL,
  driving_min    INTEGER NOT NULL, travel_min INTEGER NOT NULL,
  avg_speed_kmh  INTEGER,
  energy_kwh     REAL NOT NULL,
  energy_basis   TEXT NOT NULL CHECK (energy_basis = 'soc_derived'),
  avg_kwh_100km  REAL,
  soc_start      INTEGER, soc_end INTEGER NOT NULL,
  public_stops   INTEGER NOT NULL, public_soc_gain INTEGER NOT NULL,
  short_trip     INTEGER NOT NULL CHECK (short_trip IN (0,1)),
  classification TEXT,
  start_lat REAL, start_lon REAL, end_lat REAL, end_lon REAL,  -- HIS-07 only
  inconsistent   INTEGER NOT NULL CHECK (inconsistent IN (0,1)),
  own_coverage   INTEGER NOT NULL CHECK (own_coverage IN (0,1)),
  raw            TEXT NOT NULL,              -- canonical JSON minus discarded fields
  UNIQUE (vehicle_id, start_at, odo_start_km)
) STRICT;

CREATE TABLE trip_conflict (
  conflict_id INTEGER PRIMARY KEY,
  trip_id     INTEGER NOT NULL REFERENCES imported_trip,
  run_id      INTEGER NOT NULL REFERENCES import_run,
  raw         TEXT NOT NULL
) STRICT;
```

Value representation as DBS-04; `value_num` is set like in `observation`. `PRAGMA user_version = 2`; the migration also writes the meta key `migrated_to_2`.

**DBS-04 Value representation:** Raw text including `unknown`/`unavailable`; removal and absence as kinds of their own; JSON canonical (sorted keys, compact separators) and size-limited; no NaN/Inf as numeric values; timestamp states (for example `remaining_time_to_full_battery`) only as raw text. Unit or epoch changes are not interpreted as an odometer reset.

**DBS-05 Sequences:** `seq` is the persisted processing order; `AUTOINCREMENT` prevents reuse in the continuous data set. Sequence gaps are no proof of loss. A restore can reset the sequence; afterwards a new session begins, and retained rows keep their provenance. A restore generation is introduced only together with persistent evaluations (ANA-01).

**DBS-06 Schema version and migration:** Recorder 0.1.0 creates only schema 1, and only on a confirmed first setup or a confirmed fresh start (BAK-07). Release 0.1.1 introduced schema 2 (`migration_2.sql`, HIS-04): it creates new data sets directly at schema 2 and migrates schema 1 in the startup check; it accepts `user_version` 1 and 2 and refuses every other value. No speculative migration code. Every schema change after the first installation on the reference installation is a transactional migration with tests on a copy of a realistic data set (P), preceded by the recommendation of a current Home Assistant backup. A newer schema is never opened by older code: an older release finds an unknown `user_version`, refuses to write and reports it (WRT-04, data set class); downgrading the integration after a migration therefore needs a restore. Unknown or unsupported schemas and damaged data sets are never overwritten or re-initialized.

> **As released:** Schema 3 came with 0.2.0 (`migration_3.sql`, TRP-06 in `spec-0.2.md`: tables of the evaluation), schema 4 with 0.4.0 (`migration_4.sql`, DBS-10 in `spec-0.4.md`: drivers and corrections). 0.3 and 0.5 changed no schema.

**DBS-07 Startup check [D-03]:** Before accepting writes, the writer checks in its own thread: file present (for an existing setup), `application_id`, `user_version`, `PRAGMA quick_check`, effective PRAGMAs. Messages are buffered meanwhile. On failure: data set error as in WRT-04, no empty fallback.

**DBS-08 Storage space:** Database size and free space are monitored; below `PAR-16 disk_min_free` a repair issue. No automatic truncation of old observations.

**DBS-09 No access to the live file [D-25, R-08]:** Nothing but the writer opens `observations.db` while Home Assistant runs, in particular no tool over a network share (SMB): SQLite file locking is unreliable on network file systems, and a reader that finds a hot rollback journal would try to roll it back. Live checks use the status entities and the diagnostics; offline analysis uses only copies taken from a backup or made with Home Assistant stopped.

## 8 Backup and restore

**BAK-01 Principle:** The vehicle history is protected exclusively by regular Home Assistant backups. Schedule, retention, storage targets, success messages and restore are managed by Home Assistant. No backup schedule of its own, no copies, rotation, backup worker, backup sensors, backup monitoring, restore UI or import function. `observations.db` lies in the configuration directory and is part of every backup that includes the Home Assistant configuration, independent of the option to include the recorder database.

**BAK-02 Consistent pause:** Through the public Home Assistant backup platform (`backup.py`), `async_pre_backup` pauses the writer at a transaction boundary. Home Assistant calls the hooks for core backups and, on Home Assistant OS, through the Supervisor's `backup/start` and `backup/end` (verified on 2026.12.2). The pause is level-triggered: the writer pauses as long as the request is set and confirms the entry through a future [D-05]. In DELETE mode the connection stays open without an open transaction; no rollback journal exists then. No transactions during the pause; messages continue to be buffered. The pause also takes effect during a backoff. Without an active writer the hooks have no effect.

**BAK-03 Errors during preparation:** `async_pre_backup` waits at most `PAR-08 backup_pause_wait` for the confirmation. On timeout or an internal error the request is withdrawn (no late pause), normal writing continues, and a repair issue reports that the consistency of the database in this backup is not assured; no success message. Both hooks catch their own errors and never raise: an exception would make Home Assistant abort the backup. A cancellation of the Home Assistant task is not swallowed; the request is safely withdrawn.

**BAK-04 End of the pause:** `async_post_backup` withdraws the request without file operations; repeated or late calls are harmless. Independently, the writer ends every pause itself after `PAR-09 backup_pause_max` (monotonic clock) and reports continuing during a possibly running backup as a consistency risk. No guarantee with a blocked Home Assistant process or a defective disk.

**BAK-05 Ways to restore**

- Normal way: restore a regular Home Assistant backup; this can also reset the rest of the Home Assistant configuration.
- Documented expert way without integration code: take `skoda_analytics/observations.db` from a backup that is accessible with Home Assistant means or correctly decrypted, check it with `PRAGMA integrity_check` on a local copy, and put it in place only with Home Assistant fully stopped; save the existing data set including journal files beforehand; never combine unsuitable journal files with the replacement file.

**BAK-06 Start after a restore:** Normal startup check (DBS-07, COV-01, SRC-03); detectable gaps as in COV-02. Unclear bindings and consents are confirmed before recording; location consents are not knowingly extended. If the database is missing for an existing setup or the data set is damaged or unclear: repair issue, no silent re-initialization, no automatic deletion. A fully restored Home Assistant cannot always detect a reset to an older data state.

**BAK-07 Deliberate fresh start [F-02]:** The hub flow offers "Start over" only with explicit confirmation. An existing data set – also a damaged one – is not deleted but renamed with the connection closed to `observations.<timestamp>.retired.db` (including any journal file) and remains part of future backups until the user removes it. Adding another vehicle never creates a new data set.

**BAK-08 Backup coverage**

- The hub flow states briefly that the vehicle history is protected only by the Home Assistant backup and that regular automatic backups should be set up (Settings → System → Backups). This does not block the setup.
- Notifications about missing or overdue backups use the existing Home Assistant backup entities and the user's own automations.
- One-time evidence on the reference installation (T-BAK-01): a regular automatic backup contains `observations.db`, and the copy taken from the backup passes `PRAGMA integrity_check` and the startup check of the integration in an in-process test. A full restore of Home Assistant is not rehearsed (R-07). No further restorability is promised.

## 9 Operation and monitoring

**OPS-01 Periodic check:** Independent of the writer, a timer checks every `PAR-11 ops_interval`: last Home Assistant message and availability per core role, state of the bound sources' config entries, last commit, oldest pending message, error and loss counters, queue fill level, free storage.

**OPS-02 Conditions and reactions**

| Condition | Trigger | Reaction |
|---|---|---|
| Loss (overflow, observation that cannot be captured or written) | Immediately | Counter, status, gap (COV-02) |
| Write error | Immediately | Status |
| Persistent write error, or nothing stored despite pending data | > `PAR-12 write_stall` | Single repair issue; confirmed backup pause and the opening of the data set (startup check and migration, DBS-07) excepted |
| Confirmed backup pause | During the pause | `backup_paused`; no stall alarm because of the pause |
| Pause not confirmed, hook error, continuation after `backup_pause_max` | On detection | Repair issue "Consistency not assured in this backup" |
| Core role missing, `unavailable`/`unknown` (without `restored`), or Škoda entry not `loaded` | > `PAR-13 source_grace` | Source repair issue; other roles continue |
| No Home Assistant message for a core role | > `PAR-14 silence_default`; > `PAR-15 silence_regular` only with demonstrated regular reports | Repair issue on silence – no proven vehicle or recorder failure |
| Unclear binding, new or vanished source or attributes, changed unit | On detection | Repair issue as in SRC-03/SRC-08 |
| Conspicuous value (e.g. SoC outside 0–100, negative odometer jump) | On detection | Repair issue, for a negative odometer jump up to `PAR-115 event_hold`; store the raw value unchanged, never invent a value |
| Storage low | < `PAR-16 disk_min_free` | Repair issue with action needed |
| Untested Home Assistant minor version | At start | Single repair issue (SRC-09) |
| Wallbox counter missing or `unavailable`/`unknown`, or `wallbox_online` bound and not `on` | > `source_grace` | Source repair issue for the installation; vehicle roles unaffected |
| Wallbox counter falls | On detection | Repair issue "Counter reset" up to `event_hold`; raw value stored |

No warning only because a value is constant. The prototype confirmed that the Škoda integration writes every vehicle entity on every 5-minute poll (23.1), so `silence_regular` applies to the core roles; `silence_default` remains the deadline for core roles without demonstrated regular reports. Wallbox roles are not monitored for silence: they are legitimately silent for days while idle. A consented 24-hour report profile in the parked state calibrates the deadlines but does not block the release.

> **As released:** Two more repair issues: `evaluation_failed`, if the evaluation keeps failing, until the next published run [F-30], and `capacity_missing`, while a vehicle has no battery capacity [F-37, ENE-31.2].

**OPS-03 Repair issues:** Home Assistant repair issues (issue registry) with a stable `issue_id` per condition and affected vehicle; on recovery the issue is removed, historical gaps remain. Backup success and age are managed by Home Assistant (BAK-08).

**OPS-04 Status entities [F-01]:** `recording_status` at the hub device, `source_status` per vehicle device. Attributes of `recording_status`: last commit, action needed (a repair issue is open that is more than a notice; notices are: untested version, new roles or attributes, odometer or counter gone back, missing capacity); of `source_status`: report age per core role. Updated at most every `PAR-21 status_min_interval`, except on a state change. Stable `unique_id`s based on the hub or vehicle UUID. Context sources are monitored through repair issues and diagnostics, without a status entity of their own. Further entities only with an implemented function (ANA-04).

**OPS-05 Status derivation [D-10]:** The first matching row applies.

| `recording_status` | Condition |
|---|---|
| `error` | Writer stopped (data set or integrity error, failed startup check, hanging writer) |
| `degraded` | Write error active, loss within `PAR-17 loss_hold`, queue fill level ≥ `PAR-19 queue_warn`, storage low |
| `backup_paused` | Confirmed backup pause |
| `recording` | otherwise |

| `source_status` | Condition |
|---|---|
| `unbound` | Core role without a valid binding or suspended |
| `unavailable` | Core role `unavailable`/`unknown` or Škoda entry not `loaded`, each > `source_grace` |
| `stale` | Silence as in OPS-02 |
| `ok` | otherwise |

`source_status` describes the age of Home Assistant messages, not an assured vehicle freshness.

**OPS-06 Diagnostics:** `diagnostics.py` returns counters, queue and storage pressure, an overview of sessions and gaps, roles and bindings, and version information, redacted with `async_redact_data`: no VIN, licence plate, tokens, coordinates, zone names, registry IDs, `unique_id`s, charger, circuit or site identifiers. Diagnostics are the means to check the database on the reference installation (DBS-09).

**OPS-07 Notification blueprint (optional)**

- Home Assistant automation blueprint, imported once by the user through its URL from the public repository; runs independently of the recorder; uses a freely chosen existing notification action; no companion app required.
- Monitors both status entities including a missing state and `unknown`/`unavailable` after a start or reload grace period.
- Normal `backup_paused` phases alone raise no alarm; real faults and the repair issues from BAK-03/04 do.
- Notifies once after `PAR-20 blueprint_wait`, also after a Home Assistant start and through a periodic check; resets on recovery. Implemented as template triggers with `for` (each fires once per fault episode, rechecked every minute), one each for the recording, the vehicles and, if neither of them reports a fault, an issue with `action_needed`: a lasting fault does not hide another one. The text is English or German by an input; a fault already present at a start or an automation reload, which a template trigger does not fire for, is notified when it lasts the waiting time. Faults: hub status other than `recording` and `backup_paused` (including unknown or missing), `action_needed`, or a vehicle status other than `ok`.
- Home Assistant backup sensors are monitored separately through a native automation if needed. Without an active automation, repair issues stay passive. No warning on a complete Home Assistant failure.

## 10 Privacy and security

**SEC-01 Confidentiality of outputs:** No confidential details in general entities, logs (also debug), diagnostics or the repository (GRD-06); no additional telemetry. Recorder 0.1 has no detail API and no panel. The Home Assistant host administrator and compromised integrations are outside the isolation boundary.

> **As released:** The sentence about the missing detail API and panel holds for 0.1 only. Since 0.2.1 the page and its API exist, with the authorization of SEC-05, LOG-04 and SEC-07; TRP-15 (`spec-0.2.md`) applies SEC-01 to the evaluation.

**SEC-02 Input handling:** Allowlist as in SRC-07, simple type and size checks, only parameterized SQL, fixed local data paths.

**SEC-03 Revoking consent:** Location and context consents can be revoked per vehicle. A revocation ends the affected bindings from the change on; existing data is kept until deliberately deleted (GRD-05).

**SEC-04 Deletion:** A documented offline deletion path (Home Assistant stopped, standard SQLite tools, on the file in the configuration directory) removes the data of one vehicle, the whole data set or the location data consistently; before the release this path is enough, no deletion UI. Existing Home Assistant backups may still contain deleted content; their retention is up to the user. No forensic destruction.

**SEC-05 Later interfaces (from 0.4):** An API of its own is authorized on the server per action and vehicle; admin-only by default; a missing user context grants no admin right. XSS and permission checks for the paths actually implemented.

> **As released:** Reading since 0.2.1, writing since 0.4.0, both for administrators only [F-34, F-57]; rules LOG-04 (`spec-0.2.x.md`) and SEC-07 (`spec-0.4.md`).

**SEC-06 Repository hygiene [R-13]:** Test fixtures are synthetic (invented VIN-like strings are marked as such and fail the VIN check digit; synthetic coordinates have at most three decimals). The check `scripts/check_private_data.py` rejects files with:

- generic patterns: 17-character VINs with a valid check digit, coordinates with more than three decimals (as a pair or after a latitude/longitude key);
- entries of a denylist of real identifiers (the owner's VIN, licence plate, charger ID, coordinates of home). Entries match case-insensitively and ignore spaces, hyphens and underscores. Locally the denylist is the untracked file `.private-denylist` (excluded by `.gitignore`, never read by tools other than the check); in CI it comes from the repository secret `PRIVATE_DENYLIST`. Findings name only file, line and kind, never the value.

The check runs before every commit (`scripts/check.ps1`; additionally a local, unversioned git pre-commit hook or the `pre-commit` configuration checks the staged contents) and in CI on every push and pull request. Without a denylist it checks only the generic patterns and says so in its output. In CI the denylist is required (`--require-denylist`): a run without the secret fails, except for pull requests from forks, which get no secrets [F-14, R-14]. Issues and pull requests follow the same rule.

## 11 Parameters

All values are initial values, calibrated in tests or operation; changes are documented here.

| ID | Name | Initial value | Used in |
|---|---|---|---|
| PAR-01 | `batch_max` | 256 observations | WRT-02 |
| PAR-02 | `batch_wait` | 1 s | WRT-02 |
| PAR-03 | `queue_max` | 10,000 items [F-03] | WRT-01 |
| PAR-04 | `obs_payload_max` | 4 KiB of serialized attributes per observation [F-03] | CAP-03 |
| PAR-05 | `queue_bytes_max` | 16 MiB [F-03] | WRT-01 |
| PAR-06 | `busy_timeout` | 5 s | DBS-02 |
| PAR-07 | `retry_backoff` | exponential, 1 s to 5 min | WRT-04 |
| PAR-08 | `backup_pause_wait` | 30 s | BAK-03 |
| PAR-09 | `backup_pause_max` | 60 min | BAK-04, WRT-01 |
| PAR-10 | `shutdown_flush` | 10 s | WRT-06 |
| PAR-11 | `ops_interval` | 1 min | OPS-01 |
| PAR-12 | `write_stall` | 2 min | OPS-02 |
| PAR-13 | `source_grace` | 30 min | OPS-02, OPS-05 |
| PAR-14 | `silence_default` | 12 h | OPS-02 |
| PAR-15 | `silence_regular` | 30 min | OPS-02 |
| PAR-16 | `disk_min_free` | 1 GiB | DBS-08, OPS-02 |
| PAR-17 | `loss_hold` | 60 min | OPS-05 |
| PAR-18 | `startup_snapshot_max_wait` | 2 min | CAP-04 |
| PAR-19 | `queue_warn` | 80 % of `queue_max` or `queue_bytes_max` | OPS-05 |
| PAR-20 | `blueprint_wait` | 30 min | OPS-07 |
| PAR-115 | `event_hold` | 7 days | OPS-02 |
| PAR-21 | `status_min_interval` | 30 s | OPS-04 |
| PAR-22 | `pilot_observation` | 14 days | QAS-04, T-QAS-02 |
| PAR-23 | `report_heartbeat` | 5 min [F-08] | SRC-12 |
| PAR-24 | `import_window` | 1 day | HIS-05 |
| PAR-25 | `import_window_min` | 1 h | HIS-05 |
| PAR-26 | `import_lag` | 2 min | HIS-05 |
| PAR-27 | `csv_max_bytes` | 5 MiB | HIS-06 |
| PAR-28 | `csv_max_rows` | 20,000 | HIS-06 |
| PAR-29 | `odometer_tolerance` | 1 km | HIS-06 |

### 11.1 Parameters of the evaluation and the page

PAR-30 to PAR-49, 114 and 116 belong to trips and charging, 50 and 51 to the read API, 52 to 95, 104 to 106 to the energy, 96 to 98 to the area "Vehicle", 99 to 103 and 107 to the logbook, 108 to 113 to the statistics.

| ID | Name | Value | Basis |
|---|---|---|---|
| PAR-30 | `obs_max_interval` | 20 min | Three polls of 301 s plus jitter (15 min would miss three polls by seconds) |
| PAR-31 | `quarantine_confirm` | 24 h | Regressions never observed; long enough for several polls and restarts |
| PAR-32 | `max_speed` | 250 km/h | Physical upper bound |
| PAR-33 | `park_min` | 30 min | Changes within a movement at most about 20 min apart, parking at least about half an hour |
| PAR-34 | `unallocated_after` | 24 h | A combined segment longer than a day cannot be placed on a day (TRP-03) |
| PAR-35 | `departure_window` | 20 min | Departure reports came one to three polls before the first increase; three polls of 301 s exceed 15 min |
| PAR-36 | `boundary_lag` | 10 min | Reports 2–6 min after the app's start and end, at most about one poll |
| PAR-37 | `consolidate_after` | 24 h | Own late data arrives within a poll; imports invalidate explicitly |
| PAR-38 | `soc_spike_jump` | 10 points | No spike observed; drops of at most 3 points per change |
| PAR-39 | `soc_spike_max` | 30 min | Six polls |
| PAR-40 | `soc_lag` | 10 min | Prototype: about two polls (ENE-22) |
| PAR-41 | `hidden_charge_min_rise` | 2 points | Beyond the quantization band (ENE-08); rises of 1–2 points between trips never occurred |
| PAR-42 | `charge_merge_gap` | 30 min | Not observed yet; above a vehicle poll and the wallbox power cadence |
| PAR-43 | `link_tolerance` | 10 min | Vehicle side lags the wallbox by up to one poll |
| PAR-44 | `eval_debounce` | 1 min | All vehicle entities of a poll arrive within 50 ms; restarts come in bursts |
| PAR-45 | `eval_page_rows` | 5,000 rows | Short reads between writer batches |
| PAR-46 | `journey_gap` | 2 h | The app's merging of stops (section 1 of `spec-0.2.md`); validation only |
| PAR-47 | `eval_interval` | 15 min | Advances `open` and `provisional` without new changes |
| PAR-48 | `clock_offset` | 1 min | Pre-check of T-TRP-09: one app start less than a minute after the departure report (F-31) |
| PAR-49 | `outage_lag` | 20 min | Easee marks the wallbox offline after 17 min without contact, checked once a minute (F-32) |
| PAR-50 | `api_page_days` | 31 days | A week and a month fit on one page; a year loads in at most twelve |
| PAR-51 | `api_job_max` | 250 ms | Longest time one read job may occupy the writer; measured on 2026-12-26 with the synthetic year of T-TRP-08: at most 11 ms (T-LOG-08) |
| PAR-52 | `soc_settle` | 2 points | Observed: highest decrease between parking and departure |
| PAR-53 | `soc_full` | 98 % | ENE-08: anchors near 100 % |
| PAR-54 | – | – | Dropped in 0.5.2 |
| PAR-55 | `trip_energy_max` | 0.6 kWh/km | Assumed: far above the plausible band |
| PAR-56 | `trip_start_max` | 3 kWh | Assumed: heating a cold vehicle on a short trip |
| PAR-57 | `standby_max` | 20 W | Assumed: about ten times the expected value |
| PAR-58 | `climate_max` | 7 kW | Assumed: cabin and battery heating |
| PAR-59 | `charge_gap_max` | 30 min | Restarts and failed polls (section 1 of `spec-0.2.md`) |
| PAR-60 | `standby_expected` | 2 W | Assumed: real standby loss lies below the resolution of the SoC (ENE-22) |
| PAR-61 | `point_min_drop` | 2 points | Below it the rounding is as large as the value |
| PAR-62 | `trip_min_distance` | 5 km | ENE-18 |
| PAR-63 | `plausible_band` | 8–40 kWh/100 km | ENE-18 |
| PAR-64 | `eta_ac` | 0.80–0.98 | ENE-09, upper value raised after section 1 of `spec-0.3.md` |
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
| PAR-76 | `start_energy` | 0.15 ± 0.10 kWh | Simulated: the narrow value held a too high |
| PAR-77 | `rate_prior` | 0.2 ± 0.05 kWh/km | Same rate as PAR-60 uses; weak |
| PAR-78 | `start_distance_max` | 5 km per start | Assumed: the start values give 3.5 km at −10 °C; more would hide a fault in the data |
| PAR-79 | – | – | Dropped in 0.3.2, replaced by PAR-88 |
| PAR-80 | `start_cold` | 0.02 ± 0.02 kWh per °C | As PAR-76 |
| PAR-81 | `cold_limit` | 15 °C | Preliminary analysis; 10 and 20 °C fit about as well |
| PAR-82 | `temperature_max_age` | 3 h | Assumed: the outside air changes slowly |
| PAR-83 | `temperature_default` | 10 °C | Assumed: yearly mean in Central Europe |
| PAR-84 | `temperature_silence` | 24 h | Assumed: after that the source is taken as failed |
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
| PAR-96 | `curve_distances` | 5, 10 and 30 km | Assumed: errand, short and longer trip |
| PAR-97 | `change_shown` | 60 days | Simulated: the size is known 14 to 20 days after the detection in the median, after 31 days at most |
| PAR-98 | `history_shown` | 36 months, in the page | About 7 pixels per month at a width of 320; three winters |
| PAR-99 | `anchor_shift` | 1 km or mi | Resolution of the odometer |
| PAR-100 | `anchor_time` | 24 h | Assumption: later evidence moves the times of a trip by less. Chains with the same odometer values are told apart by LOG-22.3 |
| PAR-101 | `command_items` | 500 | Limits one transaction |
| PAR-102 | `name_max` | 50 characters | Assumption |
| PAR-103 | `note_max` | 500 characters | Assumption |
| PAR-104 | `tyre_prior_spread` | 0.02 kWh/km | Section 1 of `spec-0.4.md`; about a tenth of the usual consumption |
| PAR-105 | `receipt_max` | 300 kWh | Above any charge of a car; with several stops on one journey normally as well |
| PAR-106 | `eta_dc` | 0.90–1.00 | Assumption; the losses of the station are normally not billed. Checked with the first receipts |
| PAR-107 | `command_page` | 50 commands | Assumption; one page of `corrections` |
| PAR-108 | `boundary_share` | 5 % | Assumption: smaller than the differences one looks for |
| PAR-109 | `ratio_coverage` | 80 % | Section 1 of `spec-0.5.md`: error of about 6 % in an unfavourable case |
| PAR-110 | `sum_coverage` | 95 % | A missing share lowers a sum by about the same share |
| PAR-111 | `mean_years` | 5 | STA-04 |
| PAR-112 | `years_back` | 10 years | Limits the size of an answer |
| PAR-113 | `length_limits` | 10 and 50 km | Assumption: errand, regular trip, journey |
| PAR-114 | `idle_power_max` | 1.0 kW | Below the least power of a charge at a wallbox (6 A on one phase, 1.4 kW); seen on R after the end of a charge and while unplugging |
| PAR-116 | `eval_part_rows` | 250,000 rows | About three months of one vehicle and a wallbox; bounds the memory of a rebuild (measured on the synthetic year with two vehicles: 72 MiB instead of 657 MiB, two years 79 MiB) |
| PAR-117 | `base_speed` | 110 km/h | F-91 |
| PAR-118 | `drag_rate` | 10 ± 3 kWh/100 km for each (100 km/h)² | Published measurement and physics (section 1 of `spec-0.6.md`); the spread is assumed |
| PAR-119 | `base_min_speed` | 70 km/h | Assumption: below it stop-and-go counts more than drag |
| PAR-120 | `base_min_distance` | 50 km | F-93 |
| PAR-121 | `step_max` | 12.5 min | Between two and three polls of 5 minutes |
| PAR-122 | `part_min` | 9.5 min | Simulated: two polls less jitter |
| PAR-123 | `read_share` | 50 % | Assumption: more than half must be known |
| PAR-124 | `speed_error` | −(4 + 500 / D), +(5 + 600 / D) km/h, D the distance in km | Simulated |
| PAR-125 | `base_range_max` | 5 kWh/100 km | Assumption: a wider range says nothing about a trip |

## 12 Quality assurance

**QAS-01 Tools [D-21]**

- pytest in-process (place P) against `homeassistant` of the target version and Ruff (lint and format check). The Home Assistant test helpers come from the package `pytest-homeassistant`, which Home Assistant Core publishes with every release (D-21); it provides the fixtures `hass`, the registry fixtures (`device_registry`, `entity_registry`, `issue_registry`), `MockConfigEntry`, time control (`freezer`, `async_fire_time_changed`), recorder, diagnostics and repair helpers. It contains no backup helpers; backup tests set up the `backup` integration in-process and drive the hooks through its manager or call them directly. The pinned versions are recorded in `requirements_test.txt` and the support matrix.
- Home Assistant tests run on Linux only; Core does not support Windows, and Core 2026.12 needs Python ≥ 3.14.2. Locally, `scripts/check.ps1` runs Ruff, the private-data check (SEC-06) and pytest in a throwaway `python:3.14` Docker container with a cached virtual environment, which is rebuilt when `requirements_test.txt` changes (the Ubuntu of the development machine's WSL has only Python 3.12). No Home Assistant instance is started (F-11).
- GitHub Actions on every push and pull request, weekly and on demand: hassfest, Marketplace/HACS validation, private-data check, Ruff and pytest on Ubuntu with Python 3.14; on a release tag also the check that the tag equals the manifest version (QAS-05). Third-party actions are pinned to commit SHAs.
- No coverage quota, no obligation for comprehensive static type checking or generic test infrastructure in the first release.

> **As released:** Since 0.2.1 the test runner contained in Node.js and a test page in a browser check the page (places N and B, `spec-0.2.x.md`, section 6).

**QAS-02 Test strategy [F-11]**

- There is no second Home Assistant instance. Each test of chapter 21 names its place (P or R).
- P: integration tests against the real state machine and registries of the target version; Škoda and wallbox entities as registry fixtures with the verified roles (SRC-05, SRC-11), including a simulated second vehicle; fault injection for SQLite and the file system; tests on copies of data sets (migrations, restore start). Test data is synthetic (GRD-06). Stored values are checked against independent expectations; physical vehicle accuracy is not claimed.
- R: observation only. Role inventory and report profiles are read through the public API before the first installation; after the installation the status entities, repair issues, diagnostics and regular backups are checked. Never injected states on real entities (other automations read them), never fault injection, never direct database access (DBS-09).

**QAS-03 Load before own operation:** Short realistic normal and burst test in P with one and two vehicles and a wallbox: bounded buffer, plausible commit times, detectable errors. No mandatory latency or RSS targets, no long-term simulation, no large replay benchmarks.

**QAS-04 Own operation:** Report rate, database size, errors and gaps are observed on R through status entities and diagnostics, and the parameters are recalibrated if needed.

**QAS-05 Distribution:** Installation through the Marketplace ("Add from link" with the URL of the public repository); `hacs.json` is required, otherwise installed versions get no updates. The Marketplace validation (CI) requires brand assets (ARC-05), a repository description and topics, issues enabled, a licence and a valid `hacs.json` and manifest; it warns without `categories` in the manifest. Before a general release: installation, update and reinstallation with an existing data set; only tested versions are promised. The version in `manifest.json` equals the release tag (SemVer, tag `v<version>`), checked in CI on every tag; the informative `version` in `pyproject.toml` is kept equal by a test.

**QAS-06 Deployment to the reference installation [F-12, F-13]**

- The first installation on R happens only after all 0.1 tests of place P have passed and T-SRC-03 has been done on R.
- Every installation, update and the restart it needs requires the owner's approval each time. A first installation through the Marketplace needs no restart; updates do (R-06). Deployments are announced and not done during the nightly backup window or a charging session.
- Rollback: reinstall the previous release. Because no release opens a newer schema (DBS-06), a rollback across a migration needs a restore of the backup taken before the update.
- After each deployment: the self-check passes, the status is `recording`, no new repair issues, no blocking-call warnings in the log (T-ARC-01).

*Procedure*

| Step | Result |
|---|---|
| Source review (done for 2026.12.2, 23.1) | Role keys, entity set, event helpers, backup platform, subentries and versions verified; findings incorporated in 3.0 |
| Repository setup (phase 0, done) | Public repository, licence, CI (QAS-01), test helpers (D-21), private-data check (SEC-06), hub config flow without a database; findings incorporated in 3.1 |
| Technical prototype (done) | In P: events, binding by role key, SQLite, writer, backup hooks with test data. On R, read-only through the API: role inventory of the real vehicle (T-SRC-03); real report intervals and peak rates from the recorder history and a live subscription (basis for PAR-03, PAR-14/15); reporting at the start of, during and after charging (SoC cadence, latency, system boundary of `charging_power`) as a basis for ENE-08/09; whether the Škoda integration provides an outdoor temperature or a ready-to-drive state (not in 2026.12.2); when the SoC is updated after parking (lag, ENE-22); Easee report cadence, delay of the lifetime counter, reset behaviour of the session energy, system boundary. Raw measurement data stays outside the repository (GRD-06); findings incorporated in 3.2 |
| Recorder 0.1 | Vertical slice config flow → capture → writer → database → status → backup hooks; all 0.1 tests of place P (chapter 20) |
| First installation on R | With the owner's approval (QAS-06); T-BAK-01 and the R parts of the 0.1 tests; from now on real recording |
| Own operation | At least `pilot_observation`; T-QAS-02 |
| General release (only if needed) | QAS-05 |

**QAS-07 Update to a new Home Assistant version [D-21, D-26]**

1. Pin `homeassistant` and `pytest-homeassistant` in `requirements_test.txt` to the same new version. There is no separate lockfile: `pytest-homeassistant` pins pytest and its plugins exactly, and `homeassistant` pins its own dependencies exactly.
2. Run `scripts/check.ps1` (the container rebuilds its environment) and let CI run on the push.
3. On a new minor version: contract tests (T-SRC-08), then a row in the support matrix only for the passed combination; `hacs.json` (`homeassistant`) and the target platform in the header move only when support for the older minor version ends. Patch releases of a tested minor version count as tested (D-26).
4. If the Python requirement of Core rises, the container image and the CI Python version follow.
5. If `pytest-homeassistant` is missing for the new version, use the fallback of D-21.

**T-QAS-04 Rules for tests [F-42]** (`spec-0.3.md`, section 6.1): every numbered rule is named in the docstring of the test that decides it (`tests/test_rules.py`); every limit is tested just below, at and just above; what must not happen is asserted; known truth from simulated data instead of a copy of the formula; before a release `scripts/fault_sample.py` runs on the changed pure modules.

---

# Part B – Functional requirements for later releases

Not relevant for the 0.1 release; chapter 13 was implemented in 0.1.1 and merged from its implementation specification in 3.3. Designed on the basis of the recorded evidence; no speculative components or tables. Before a release is implemented, the affected requirements are refined on real data into an implementation specification of their own (chapter 0). Known technical risks of Part B are listed in 23.3.

## 13 History import (0.1.1, optional)

Released in 0.1.1 (D-32). The import is optional (HIS-01): recording runs independently of any import and keeps running while an import runs. Nothing in this release interprets data: states, trips, energy and positions are stored as evidence for later releases (GRD-05). The implementation specification `docs/spec-0.1.x.md` is merged into this chapter.

**HIS-01 Access and limits**

- Ongoing recording starts independently and before any import; without an import the recorder remains fully usable.
- Only explicitly consented roles and periods; sensitive positions consented separately.
- Only documented Home Assistant interfaces; no private recorder tables, no loopback with an admin token; other public history paths only after testing. The Home Assistant history is read only through the service `recorder.get_history`, called with a response [D-28].
- `recorder.get_history` returns states without attributes (`no_attributes=True`) with a capped start time; respect the result limit. Do not reconstruct parking coordinates from it; do not turn `home`/`not_home` into coordinates.
- `last_reported` repetitions are missing; the recorder retention (14 days on the reference installation, R-12) is no proof of completeness; purged history cannot be recovered. Until own recording starts, the user can raise the Home Assistant retention appropriately (check load and storage first).

**HIS-02 Import procedure:** Per role state the API semantics, attributes, limits and coverage. Bounded windows; reject truncation or make the window smaller. Boundary anchors with a provenance of their own; alias only with a proven binding epoch. Import cursor committed atomically with the data. If possible, repeat after the recorder lag (operation parameter). Keep or link uncertain overlaps, never count them as a second movement. Do not mark gaps as closed when only state changes are known. Never force changes to Home Assistant retention or excludes.

**HIS-03 Import of the MyŠkoda trip list [D-20, F-16, F-17]**

- The user can assign the CSV trip list of the MyŠkoda app (trip statistics export) to a vehicle and import it through an upload step in the vehicle options (HIS-06). There is no action with a file path. No access to manufacturer services (GRD-03).
- Fields taken per trip: start and end time, distance, mileage at start and end, driving and travel time, average speed, energy, SoC at start and end, public charging stops with SoC gain, short-trip flag, classification.
- **Privacy:** Start and destination addresses are always discarded during the import; start and end coordinates are kept only if the vehicle has the consent "location including historical data" (HIS-07) [F-16]. The VIN contained in the file name is neither stored nor logged; the file name is not read beyond its extension. A file is recognized only by a hash over the normalized rows. Real export files never enter the repository (GRD-06); test files are synthetic with the same format.
- **Semantics:** The app's energy values are derived from whole SoC percent (ENE-07) and are marked as SoC-derived, never as a measurement. Start and end SoC are SoC observations (evidence class A); the end SoC counts as provisional (ENE-22). Public charging stops are stored as a count with a SoC gain and without an energy measurement; they become charging segments in the evaluation (TRP).
- **Time:** The times have no time zone; they are read in the Home Assistant time zone; ambiguous and non-existent times at the clock change are marked.
- **Idempotence and overlap:** A trip is identified by (vehicle, start time, start mileage); repeated or overlapping imports create no duplicates. Different content for the same trip is a conflict; the first data stays. For periods with own recording, the own recording takes precedence; imported trips are flagged and never counted twice (HIS-02).
- **Plausibility:** Mileages are checked against existing recordings of the selected vehicle and against already imported trips; if they do not fit, a warning is raised and nothing is imported.
- A row without a start mileage has no complete identity: it is not imported and is counted as incomplete [D-31].
- Unknown formats (other columns or language) are rejected with a notice; known format variants are versioned.
- **Storage:** Tables of their own for import runs, imported trips and conflicts, with the raw row minus the discarded fields (GRD-05). This was the first schema change (HIS-04).
- Imported trips are learning data for the energy model (ENE-15), so the vehicle profile is available without months of own recording.

**HIS-04 Schema 2 and migration [DBS-06]**

- Schema 2 is schema 1 plus the tables `import_run`, `imported_state`, `imported_trip` and `trip_conflict` (DBS-06); no table or column of schema 1 changes.
- Release 0.1.1 accepts `user_version` 1 and 2:
  - It migrates 1 to 2 in the startup check (DBS-07) before the first write. Messages are buffered meanwhile.
  - It refuses every other version without writing (data set class, WRT-04).
  - Release 0.1.0 already refuses 2.
  - A new data set is created directly at schema 2.
- The migration is one transaction (`BEGIN IMMEDIATE` … `COMMIT`) with:
  - the `CREATE TABLE` statements;
  - `PRAGMA user_version = 2`;
  - the meta key `migrated_to_2` (value: time in µs UTC and integration version).

  On a database error it rolls back. The file is then unchanged with `user_version` 1, the error is a data set error, and the file is never re-initialized.
- After the migration `PRAGMA integrity_check` must return `ok`, and the rows of schema 1 must be unchanged; the migration test checks both.
- Before the update the owner is reminded to take a current Home Assistant backup: in the release notes and when the deployment is announced (QAS-06). A rollback to 0.1.0 needs the restore of that backup.

**HIS-05 Import of the Home Assistant history [F-18]**

- **Trigger:** the hub options are a menu: "Context sources" (as before) and "Import Home Assistant history". The import needs a loaded hub with an activated recording session; otherwise the flow ends with a notice.
- **Input:** start and end as date and time in the Home Assistant time zone.
  - The default end is the activation of the first recording session (start of own recording), the default start 30 days before it; Home Assistant simply returns nothing for purged days. After an error the input stays.
  - The end is at most now minus `PAR-26 import_lag`; the start must lie before the end.
- **Roles:** every binding of the hub that is active at the start of the import. Bindings exist only within the consents: vehicle roles within the vehicle's current consents, context roles as selected at the hub. The tracker is imported as a state only; coordinates are never imported from the history, and no coordinates are derived from `home`, `not_home` or a zone (HIS-01).
- **Epoch (D-30):**
  - The window per role starts no earlier than the `created_at` of the binding's entity registry entry.
  - A role is skipped with a reason: `unit_mismatch` (the registry unit differs from the binding's unit), `not_in_registry` (no registry entry with the binding's registry ID) or `newer_than_period` (the epoch starts at or after the end).
- **Preview:** per role group (vehicle, context) the number of roles, the skipped roles with their reasons, then start and end. No values, no entity IDs.
- **Windows:**
  - Calls per role in windows of `PAR-24 import_window`, oldest first. Each call starts 1 µs before the window, because the service treats a change exactly at its start time as the clamped start state.
  - If Home Assistant answers `max_records_exceeded`, or a window returns as many changes as the limit of the service (1,000, which may be cut without a notice), the window is halved down to `PAR-25 import_window_min`.
  - A window of at most `PAR-25 import_window_min` is requested with `allow_truncation`. If its result is cut (reported by the service or as full as the limit), it is stored and its cut-off time (end of the last interval returned) is recorded as partial coverage in the run (`partial_cutoffs`); the run ends `partial`.
- **Storage per interval:**
  - Each returned interval becomes an `imported_state` with `kind = 'changed'`, `at` = `start`.
  - The clamped first interval of the first window of a role becomes `kind = 'boundary'` with `at` = the window start (its own provenance; never a change, T-HIS-02). If the role's window starts at its registry `created_at` instead of the requested start, no boundary is stored: the state before belongs to an earlier entity (D-30).
  - Clamped first intervals of later windows repeat a known state and are dropped.
- **Cursor:** the import cursor (per binding, the end of the last committed window; canonical JSON in `import_run.cursor`) is committed with the data of the window in one transaction (HIS-02). A run that did not end is `failed`: also after a closed dialog, and after a stop of Home Assistant at the next start; what it has stored counts. When the same period is requested again and its last run has failed, a new run continues after that cursor.
- **Idempotence:**
  - `UNIQUE (binding_id, kind, at)`; an identical row is skipped and counted as a duplicate.
  - The same identity with another state is not stored; it is counted as a conflict in the run (first data stays).
- **Overlap with own recording:**
  - If an observation of the same binding has the same state and `ha_last_updated_at` within 1 µs of `at`, `matches_seq` points to it.
  - If `at` lies inside a recording session (`activated_at` up to `ended_at`, else `last_commit_at`, else now), `own_coverage = 1`.

  Imported states never close a gap and are never counted as a second change (HIS-02, COV-03).
- **Execution:**
  - The service is called on the event loop in a background task started by the options flow.
  - Each window is written through the writer thread as a job of its own (ARC-04) and waits at most five minutes for the writer; if that runs out, the run fails and continues later from its cursor.
  - Writing waits during a confirmed backup pause (BAK-02).
  - Live recording keeps priority: a job never holds a transaction longer than one window.
- **Result:** the flow shows a progress step and ends with a notice that distinguishes done, partial and failed, with the counts of roles, imported states, states linked to own observations (`matched`), duplicates and conflicts. A failed run keeps its committed windows and its cursor.

**HIS-06 Import of the MyŠkoda trip export [F-17]**

- **Trigger:**
  - The vehicle's reconfiguration is a menu: "Label and consents" (as before) and "Import MyŠkoda trips".
  - The upload uses the file selector (`accept: .csv`) and `file_upload.process_uploaded_file` in an executor job. Home Assistant deletes the uploaded file at the end of the step. Without the `file_upload` integration the flow ends with a notice.
  - The file name is never read beyond its extension, stored or logged (VIN).
- **Limits:** at most `PAR-27 csv_max_bytes` and `PAR-28 csv_max_rows`; otherwise the file is rejected (`file_too_large`), the size before it is read.
- **Format `myskoda-trips-en-1`:**
  - The header must equal the 20 known column names in their order, after trimming and removing a BOM.
  - Comma, double quotes, CRLF or LF; empty rows are ignored.
  - Any other header (column set, order or language) or an unreadable file is rejected with the notice `unknown_format`, with no partial import.
  - New variants get a new format version.
- **Parsing per row:**
  - **Times:** `DD.MM.YYYY hh:mm` in the Home Assistant time zone; the end must not precede the start.
    - An ambiguous time (autumn change) is read with `fold = 0` and marked ambiguous.
    - A non-existent time (spring change) is normalized by `zoneinfo` and marked non-existent.
  - **Numbers:** decimal point. Distance, odometer and minutes are integers ≥ 0; energy is ≥ 0; SoC is 0–100; the SoC gain is ≥ 0 and is not capped at 100. Average speed, average consumption and the start SoC may be empty.
  - **Short trip:** `true`/`false`.
  - **Classification:** raw text or empty.
  - **Coordinates:** `lat,lon` within ±90/±180 or empty. Every row is checked, so an invalid pair rejects the row even without HIS-07; the values are kept only under HIS-07.
  - **Rejected rows:** a row with an invalid value or the wrong number of columns is rejected with a reason code. A row without a start odometer value is counted as `incomplete` (D-31). Neither is stored.
  - **Consistency flag:** `end odometer − start odometer ≠ distance` (more than `PAR-29 odometer_tolerance`) marks the row as `inconsistent`; it is still stored.
- **Identity:**
  - A trip is (vehicle, start time UTC, start odometer), `UNIQUE` in `imported_trip`.
  - The same identity with the same content is a duplicate and is skipped.
  - The same identity with other content is a conflict: the first data stays, and the new row goes into `trip_conflict`.
- **Plausibility against the vehicle:** the file is rejected as a whole (`odometer_mismatch`) if either check fails. Both use own `sensor.mileage` observations of the vehicle (numeric, km) and already imported trips of the same vehicle, with tolerance `PAR-29`.
  - Recorded mileage: any trip ending before a recorded mileage value has a higher end odometer than that value, or any trip starting after it has a lower start odometer.
  - Imported trips: the odometer range or the time range of a new trip overlaps that of another imported trip of the vehicle with a different identity.

  A file with no reference data is accepted; the preview says that no plausibility check was possible. A rejected file ends the flow with the notice before any preview.
- **File identity:**
  - SHA-256 over the normalized rows: every row of the file with trimmed cells, without addresses and coordinates, in a canonical order.
  - The hash is stored in the run.
  - The same hash again after a finished run is reported in the preview as "already imported" and still imports nothing twice.
- **Preview:** before writing, the flow shows:
  - the number of trips: new, duplicate, conflict, rejected, incomplete, and with a marked time (ambiguous or non-existent);
  - the period as two dates;
  - whether a plausibility check was possible;
  - whether the file was already imported;
  - whether coordinates will be kept (HIS-07).

  Writing starts only on confirmation.
- **Storage:** one transaction per file through the writer thread, with the run (counts: new, duplicate, conflict, incomplete, rejected by reason, marked times, plausibility). Addresses are always discarded (F-16), and coordinates are discarded without HIS-07. `raw` keeps the parsed row minus all discarded fields (GRD-05).
- **Semantics:** these labels are stored as columns; their evaluation is later work (ENE, TRP).
  - The energy is stored with `energy_basis = 'soc_derived'` (never a measurement, ENE-07).
  - Start and end SoC are SoC observations of evidence class A, and the end SoC is provisional (ENE-22).
  - Public charging stops are stored as count and SoC gain without energy.
- **Overlap with own recording:** `own_coverage = 1` if the trip interval overlaps a recording session. The own recording takes precedence in every later evaluation, and no trip is counted twice (HIS-03).

**HIS-07 Consent "location including historical data" [F-16]**

- A per-vehicle toggle in the vehicle consents. It requires the location consent: setting it without location is a form error, and revoking location revokes it too.
- It does not change any binding and causes no reload: it is stored in the subentry as `history_location: true`.
- Effect: only with it does a MyŠkoda import keep the start and end coordinates. Revoking it affects later imports; stored coordinates stay until the offline deletion (SEC-03, SEC-04).
- `docs/offline-deletion.md`:
  - The location block also clears the coordinates in `imported_trip` and the coordinate fields in `raw`.
  - The vehicle block also deletes its imported states, runs, trips and conflicts.

**HIS-08 Privacy of the import [SEC-01]**

- Logs, diagnostics, flow texts and repair issues contain only counts, status, reason codes and dates of whole days. They never contain addresses, coordinates, file names, VINs, raw rows or entity IDs.
- The uploaded file is never copied into the configuration directory.
- Diagnostics show the latest import runs with kind, status, format and counts, and the row counts of the import tables.

## 14 Analysis foundation and output (from 0.2)

**ANA-01 Replaceable evaluation**

- Reads only committed inputs through a stable input state `(restore generation, upper sequence, configuration state)`; initially a deterministic full recalculation with short paginated reads; no long read transaction in the recorder path.
- The restore generation is introduced with this evaluation; on introduction, recalculate completely from the data set.
- Publish results only when fully consistent; until then mark the previous view as current or outdated; never publish outdated generations or obsolete results.
- Deletion, late inputs and changed parameters invalidate the affected evaluations.
- Incremental checkpoints, shadow revisions and a second database only with measured need; no assumptions about shared transactions or FKs between databases.

> **As released:** ANA-05 (`spec-0.2.md`) makes this precise: runs over the changed time only, a rebuild if something fundamental changes, one publication per run in one transaction; since 0.5.4 a rebuild works in parts that together give the same rows. The restore generation is a counter raised by migration, offline deletion and a request for a rebuild; a restore itself is not detected [D-35]. Everything lives in one database [D-34]; T-ARC-03 was not needed.

**ANA-02 Versioned inputs:** Capacity and battery parameters, place definitions, time zone, external observations, manual entries, training selection, model parameters and used non-deterministic suggestions are versioned – each only when needed – with their business validity and entry time. Evaluation tables are replaceable; deletion or restore invalidates old input states.

> **As released:** The capacity is one value per vehicle for the whole data set, without a time of validity [F-37]. Entries of the user are commands with their time (LOG-20).

**ANA-03 Reproducibility:** The same versioned inputs, algorithms and parameters give the same result within a defined tolerance; another model version creates a new revision. No new weather or AI queries on recalculation. Store publication metadata and significant corrections according to a documented retention; archive models only as far as promised reproduction requires. No byte-exact reproduction of old Home Assistant or Python versions. Large model changes with visible effects, no silent statistics revisions. Deletion may deliberately end reproducibility.

> **As released:** No revisions are kept: a published run replaces the one before, and the learned model of a month is computed again from the published rows [D-54, D-61].

**ANA-04 Domain sensors:** Only for implemented functions: from 0.2 known distance, detected trips/sections, last trip, unexplained distance; from 0.3 estimated driving and charging energy, consumption, energy coverage, unexplained energy, and selected learned vehicle coefficients (ENE-21); from 0.4 driver coverage, open assignments; per day/week/month/year/total where suitable. No zero placeholders, no sensors per filter combination. Revisable aggregates not as `total_increasing`; Home Assistant long-term statistics are not authoritative. Document units, device classes and definitions.

> **As released:** ANA-06, ANA-07 (`spec-0.2.md`), ANA-09 (`spec-0.3.md`), ANA-10 (`spec-0.3-model.md`), ANA-11 (`spec-0.4.md`). Differences: energy coverage and unexplained energy are attributes, unassigned wallbox energy is a sensor; of the logbook there is the assigned distance for month, year and total and the number of trips without a driver, both from the earliest assigned trip on [F-65]; past periods are not written into the Home Assistant statistics.

## 15 Trips and charging (0.2)

Detailed rules: TRP-06 to TRP-15, ANA-05 to ANA-07 in [`spec-0.2.md`](spec-0.2.md).

**TRP-01 Odometer segments**

- Disjoint segments of the same vehicle and unit epoch; continuity across a proven unit conversion is allowed. A valid positive difference is evidence of movement.
- Account for quantization and delayed values; integer differences may be uncertain by ±1 km; short trips may stay unobserved.
- Put negative or implausible jumps in quarantine, re-evaluate them with later anchors, never discard them permanently; no artificial trip.
- Known distance = assigned + unexplained distance; manual corrections separate.
- Classification `unallocated`, `combined_segment`, `candidate_trip`, `confirmed_manual`. No competition between live and synthetic trip booking.

**TRP-02 Segmentation:** With parking, charging and climate evidence; separate state dimensions for movement, charging, source quality, processing. An unknown parking position is no proof of movement, an unchanged position no proof of standstill. Indistinguishable sequences give one combined movement section with an unknown number of trips; no artificial splitting or driver identity. Debounce defined only on real data and validated by recalculation. A timer marks processing, not trip time.

> **As released:** Movement is found from the mileage alone; a change of range or SoC marks the departure, charging and a connected cable prove parking. Climate, lock, doors and tracker are not used [D-37]. TRP-09 fixes the sections: stops shorter than PAR-33 stay inside; a section in which a gap could hide a parking is a `combined_segment`.

**TRP-03 Time reference and revision**

- Observation interval ≠ trip interval; Home Assistant time is no physical boundary. Without a proven source time, open boundaries or a clearly marked assumption.
- Distance that cannot be assigned reliably stays in a separate category of the total; no forced monthly assignment.
- Segment state open / provisional / consolidated / revised; energy state independent.
- Late observations invalidate time windows up to suitable anchors; recalculation window based on real data and load; older conflicts visible as `needs_rebuild`, processed in bounded background jobs without user maintenance; if resources do not suffice, the outdated view remains with its state. Recalculations and restarts are idempotent.
- Validation against a voluntary pilot reference: precision/recall, merge/split errors, abstention rate; accuracy only claimed with a reference.

> **As released:** Boundaries are intervals with a basis (TRP-09). A section counts fully for the period of the upper bound of its start and is not divided at a period boundary [F-28]; uncertain ones are marked. A row is `revised` when a run changes one that was already consolidated. The app's trips are journeys that may contain stops and are compared as such (TRP-14, F-20).

**TRP-04 Charging segments and routes:** Charging segments are segments of their own next to movement segments, with start and end from charging state, cable state and charging power, including boundary uncertainty. AC/DC only when reported. Interrupted charging is split or merged according to a documented rule. Hidden charging (SoC rise without a charging message) is detected as a derived segment (ENE-08). A charging segment overlapping a movement segment is a visible conflict. If a wallbox is included, its counter increase, power and status (with a versioned mapping of the vendor's status values, D-23) refine start and end of charging at the wallbox; unknown status values count as unknown. Check the system boundary of the charging power. No exact separation of driving, standby and climate energy without suitable data; no forced positive consumption from standstill. Unknown duration: no speed estimate. MAY: group recurring routes by a consented start/destination area and distance, without a route.

> **As released:** Interruptions below PAR-42 without unplugging are merged (TRP-11). The wallbox session gives boundaries (TRP-12); its energy follows in ENE-28.

**TRP-05 SoC preparation and reconstruction**

- Short SoC spikes, e.g. 67 % → 100 % → 54 % within a short time, go into quarantine as outliers; the raw value is kept (GRD-05). The time limit is an operation parameter.
- Small SoC rises without charging are interpreted neither as recuperation nor as charging; only a rise beyond the quantization band counts as possible hidden charging (ENE-08).
- Trips rebuilt from mileage increases carry the flag `reconstructed`. Filling in missing trips is idempotent and does not change existing trips.

> **As released:** Rules TRP-10 and TRP-13. An SoC spike is a value that differs from both neighbours (PAR-38, PAR-39).

## 16 Energy and SoC reconstruction (0.3)

Detailed rules: ENE-23 to ENE-34, ANA-08, ANA-09 in [`spec-0.3.md`](spec-0.3.md) (balance), ENE-35 to ENE-38, ANA-10 in [`spec-0.3-model.md`](spec-0.3-model.md) (learned consumption), ENE-39 to ENE-41 in [`spec-0.4.md`](spec-0.4.md) (markers, receipts, manual link), ENE-42 to ENE-44 in [`spec-0.6.md`](spec-0.6.md) (consumption at 110 km/h).

**ENE-01 SoC interpolation (core function):** Produces **model-based allocations**, not measurements. For connected, sufficiently observed windows without double-counted end-point losses: common balance, intermediate anchors, charging, standby and unexplained energy. With unproven preconditions, unknown or only as a reference model. A constant SoC means neither zero consumption nor necessarily a positive estimate. No artificial splitting of inseparable trips.

**ENE-02 Quantization model**

- Model assumptions versioned. With ideal rounding, for a displayed value q: s ∈ [q − 0.5; q + 0.5] ∩ [0; 100]. Truncation or hysteresis assumptions by sensitivity analysis; the user does not have to guess the rounding.
- E(s) ≈ C · s / 100, C = 77 kWh nominal; exact linearity is not guaranteed.
- For k percentage points of difference, constant C and fresh synchronous anchors, conditionally ΔE ∈ [C/100 · (k − 1); C/100 · (k + 1)], i.e. [0.77 · (k − 1); 0.77 · (k + 1)] kWh; possibly narrower near 0 %/100 %.
- No confidence interval, no comprehensive error band. Latency, BMS, capacity, standby/charging and distance quantization separately; without proven limits no narrow interval.

> **As released:** C is entered per vehicle; without it there is no energy [F-37].

**ENE-03 Net battery balance:** E_start − E_end + Σ L_k = Σ F_i + Σ S_j + R

| Symbol | Meaning |
|---|---|
| E_start, E_end | Battery energy at the window anchors |
| L_k | Net energy change of the battery in charging segment k (positive = inflow; battery side, never wallbox energy); consumption during charging is included (ENE-08) |
| F_i | Signed net withdrawal during driving segment i |
| S_j | Standby and climate withdrawal |
| R | Unexplained remainder incl. unmodelled BMS effects |

System boundary and anchors explicit; V2X with supporting evidence as a negative L_k. The balance also holds across charging (16.1). Do not use R to force a result; document conflicts. Individual F_i are generally not identifiable. Do not reject negative net energy in principle; claim no recuperation amount.

> **As released:** There is no item R: a free remainder would hide conflicts. Instead a full charge may be followed by a correction of the display (PAR-73), and a rise of up to 2 points while parked is no charge (ENE-24). A contradiction is a conflict (ENE-29).

**ENE-04 Reference algorithm**

1. Disjoint windows with proven anchors; split or bridge charging segments as in ENE-08; with inseparable driving/standby energy, net windows first.
2. With a plausible common driving energy T: F_i = T · d_i / Σd as a **model-based point value** (B1), after activation model-weighted (B3, ENE-14); the compatibility range (ENE-13) is always shown.
3. Check all suitable intermediate SoC observations; with a contradiction, partial windows or unknown instead of global normalization.
4. Optionally a provisional reference estimate d · c_ref / 100, marked separately; never added to the balanced energy.

| Level | Content |
|---|---|
| B0 | Odometer/SoC difference and conditional net battery window |
| B1 | Distance-proportional allocation – only with plausibly bounded disturbance energy and a suitable time relation, otherwise scenario model or abstention |
| B2 | Separate optional reference estimate; never a balance item or training truth |
| B3 | Model-weighted distribution with compatibility range (ENE-13 to ENE-16); active only after passed validation, otherwise B1 |

Suitable anchor: same vehicle/battery/unit epoch, valid consistent values, proven time relation or marked assumption, defined gap boundary, common system boundary, charging in the window excluded or captured as a charging segment (ENE-08), comprehensible bounds for standby and remainder. A missing charging message is no proof of zero charging. Uncertainty in a common window is correlated. No obligation for optimizers; more complex methods only with proven added value (SHOULD). No AI for the energy balance. Freeze minimum distance, suitability thresholds and reference windows before validation; no forced priors.

> **As released:** B1 and B3 are one method: the energy of a run is divided by distance plus a start allowance (ENE-27, ENE-33). SoC values during a trip are not used as anchors, because the display runs behind while driving. B2 comes from the vehicle's own trips around it and is cut to the range (ENE-32, F-39).

**ENE-05 Regression example (idealized):** C = 77 kWh, no charging/standby/BMS; SoC 80.0 % → 78.0 %.

| Trip | Distance | Display afterwards | Allocation A (distance-proportional) | Allocation B |
|---|---|---|---|---|
| 1 | 1.5 km | 80 % | 0.231 kWh | 0.077 kWh |
| 2 | 2.5 km | 79 % | 0.385 kWh | 0.385 kWh |
| 3 | 2.0 km | 79 % | 0.308 kWh | 0.077 kWh |
| 4 | 4.0 km | 78 % | 0.616 kWh | 1.001 kWh |
| **Σ** | **10.0 km** | | **1.54 kWh** | **1.54 kWh** |

Both are compatible; neither may count as measured. Without exactly known end points the total energy is about 0.77–2.31 kWh (ENE-02, k = 2). Regression test for abstention and provenance, not a proof of accuracy.

**ENE-06 Output:** Per trip/window the energy provenance (native measurement / net window / model-based allocation / reference estimate / manual / unknown), system boundary, range where robust, coverage, revision, reasons. No consumption per 100 km with a denominator near zero or unknown energy. Per charging segment: L_k with provenance and interval (ENE-09), grid-side energy if available and the implied efficiency interval, sources separate. No capacity or state-of-health calibration without an independent measurement. Charging loss, cost, PV only with an additional source (SHOULD; charging loss as in ENE-09).

> **As released:** Since 0.5.2 the energy of a trip is never negative, neither as a value nor as a bound. The sums follow ENE-30, the standing consumption is shown on its own (ENE-34, F-44).

**ENE-07 Training and validation:** Independent target and system boundary defined beforehand; own model energies and driver labels are no training truth, long SoC windows are not automatically independent driving energy. The energy values of the MyŠkoda trip list are no independent reference: they are multiples of 0.77 kWh, i.e. whole SoC percent times 77 kWh (in the examined export, for the large majority of trips exactly the SoC difference), and count as a SoC observation, never as a validation target. Chronological validation grouped by energy window, without leakage. Compare baseline and complex method at the same coverage with MAE/bias/interval criteria fixed beforehand; disclose gaps and selection bias. Temperature, cold start, route length only with proven benefit; the driver is never an energy predictor. Do not visualize model assumptions as empirical effects.

> **As released:** Validation of the learned consumption happens once per release on hidden readings (T-ENE-27, D-66).

### 16.1 Balance across charging

**ENE-08 Charging segments in the balance (core function)**

- An energy window may contain any number of charging segments; charging does not end the ability to balance. Each charging segment k enters the balance with L_k as in ENE-03.
- Determination in a fixed order of precedence:
  1. **Bracket anchors:** If suitable SoC anchors lie immediately before and after the charging segment, the window is split there. L_k = E(s_after) − E(s_before) is an observation-bound net value with the quantization band of ENE-02. The windows before and after are balanced separately; their shared anchors remain correlated.
  2. **Bridging:** If a bracket anchor is missing, L_k is inserted as an interval from a charging energy source (ENE-09), and the window is balanced across the charging. The range of L_k is carried over fully into the ranges of F, S and R.
  3. **Abstention:** Without bracket anchors and charging energy, only the parts separated from the charging segment by anchors can be balanced. Trips mixed with L_k get energy "unknown", never 0 or a negative value; their distance is kept.
- **Charging start anchor:** the last fresh SoC after parking and before the proven start of charging; otherwise the first SoC during charging with a latency allowance [0; P_max · Δt], where P_max is the highest proven charging power (reported or by charge type) and Δt the time between the proven start of charging and the SoC message. The **charging end anchor** is determined symmetrically.
- **Charging exclusion:** A window counts as free of charging only if charging is excluded for the whole window by evidence, e.g. a continuously observed charging state "not charging" or a disconnected cable without a coverage gap. Otherwise E_start − E_end is only a lower bound of the net withdrawal (L_k ≥ 0); only the lower bound or a scenario model is output, no point value.
- **Hidden charging:** If the SoC rises beyond the quantization band without a reported charging, a derived charging segment with open time boundaries is created, L_k ≥ C/100 · (Δk − 1), with the note "hidden charging".
- **Consumption during charging:** L_k is net. Consumption on the cable (e.g. preconditioning, battery temperature control) is included and not booked again as S_j.
- **Anchors near 100 %:** SoC anchors immediately after charging near 100 % or at the charge limit are marked as less robust (saturation, possible corrections of the SoC display); later display jumps go into R.

> **As released:** Rules ENE-23, ENE-25, ENE-28. The start anchor uses the last value before the charge and the first one during it together. If charging is not excluded but the SoC did not rise, a point value is given and marked as an assumption [F-41]. A trip mixed with a charge has no value, but bounds.

**ENE-09 Charging energy sources**

| Provenance | Basis | Representation |
|---|---|---|
| SoC bracket | SoC anchors before and after charging | Net value with quantization and latency band; evidence class B |
| Battery-side measurement | Independent source with a proven system boundary | Measurement; class C |
| Grid-side measurement | Wallbox energy W, assigned to the vehicle as in ENE-11 | L_k ∈ [η_min · W; η_max · W]; η as a versioned model assumption per charge type (ANA-02), initial assumption AC 0.80–0.95; never a point value as a measurement |
| Integrated charging power | `charging_power` over time | Only with a system boundary proven in the prototype and sufficiently dense reports; interval from sampling and system boundary |
| Manual entry (from 0.4) | e.g. kWh from a charging station receipt | Class F; system boundary of the entry with η interval |
| Unknown | – | Abstention as in ENE-08 |

- Several sources are not averaged: the intersection of the intervals applies. If it is empty, a conflict is shown; the affected trips get a scenario model or "unknown".
- Wallbox energy is never L_k; grid-side and battery-side charging energy are shown separately.
- SHOULD: With both a SoC bracket and a wallbox measurement, the implied efficiency interval L_k / W is shown as a diagnosis – not as a measurement. It does not change η without independent validation.

> **As released:** Rules ENE-28, ENE-38, ENE-40. AC efficiency 0.80–0.98 (PAR-64), DC 0.90–1.00 for receipts (PAR-106). If the sources exclude each other, the trips keep the values from the SoC, and the charge carries `source_conflict`. A manual entry is the energy a charging station has billed for a charge that was found [F-64]; in doubt receipts are left out before the wallbox.

**ENE-10 Regression example across charging (idealized):** C = 77 kWh; no standby or BMS effects outside the charging. Trip A (20 km) from 80 % to 76 %, AC charging to 90 %, wallbox 12.4 kWh, trip B (30 km) from 90 % to 84 %.

| Variant | Trip A | Charging L | Trip B |
|---|---|---|---|
| Bracket anchors 76 % and 90 % present | 2.31–3.85 kWh | 10.01–11.55 kWh (SoC bracket); implied η ≈ 0.81–0.93 | 3.85–5.39 kWh |
| No SoC at start of charging, wallbox present | 1.45–4.85 kWh (bridging: 80 % → 90 % plus η · W with η 0.80–0.95) | 9.92–11.78 kWh (grid side) | 3.85–5.39 kWh |
| No SoC at start of charging, no charging measurement | unknown (abstention) | unknown | 3.85–5.39 kWh |

The example tests splitting, bridging, abstention and range propagation. It is not a proof of accuracy.

> **As released:** Computed with the limits of PAR-52 to PAR-73, the figures differ from the idealized ones; T-ENE-06 states them.

**ENE-11 Assignment of wallbox energy**

- Wallbox energy W per charging session comes primarily from the end value of `wallbox_session_energy` and is checked against the difference of `wallbox_energy_total` within a meter epoch. The end value of the session energy can miss the last minutes of charging and then counts as a lower bound (SRC-11). Use the total counter as an end anchor only after a lag (operation parameter), because it may be updated late (Easee: about hourly). The counter resolution enters as a band. If both values contradict each other, a conflict is shown and the interval is formed from both.
- A wallbox charging session is a connected period with charging power or the status mapped to "charging" (D-23); without these roles the energy increase counts. Its boundaries carry the uncertainty of the Home Assistant times; the delayed total counter determines no time boundaries.
- W is assigned to a vehicle only if exactly one charging segment of this vehicle (TRP-04) overlaps the wallbox session and there is no contradiction (e.g. another vehicle is charging at the same time according to its Škoda data). No location data is needed for this; a tracker zone only supports it with consent.
- If both vehicles charge overlapping, or the assignment is otherwise ambiguous, W stays "unassigned". In the balance, W may then serve at most as a common sum constraint of both vehicles. A time-proportional split is allowed only with sufficiently proven boundaries.
- Wallbox energy without a matching charging segment (guest vehicle, the wallbox's own consumption, undetected charging) is shown as unassigned wallbox energy and forced on no vehicle. If it coincides with a hidden charging of a vehicle (ENE-08), it is only marked as a candidate.
- Charging segments without wallbox energy count as charging elsewhere (e.g. public); W is unknown there.
- From 0.4 the assignment can be corrected manually (LOG-03).

> **As released:** Rules ENE-28.5 to 28.8 and, for the manual link, ENE-41 and LOG-30.8. Without a proof that the wallbox was online the place of a charge is unknown [F-32].

### 16.2 Energy model

The model combines the results of research on consumption models and on existing Home Assistant integrations (hass-ev-trip-logger, EV Assistant, Cardata Analytics). It stays deterministic, linear in its parameters and explainable and needs no AI. Without data it falls back to B1 without a break.

**ENE-12 Model structure**

| Layer | Task | Requirements |
|---|---|---|
| 1 Preparation | SoC spikes, trips, charging segments, plausibility | TRP-01 to TRP-05, ENE-08 |
| 2 Balance windows | Anchors, charging bridging, quantization bands | ENE-02, ENE-03, ENE-08 to ENE-11 |
| 3 Distribution | Compatibility range (always) and model point (B1 or B3) | ENE-13, ENE-14 |
| 4 Learning | Vehicle-specific coefficients from single-trip, standby and multi-trip windows; adaptation over time | ENE-15, ENE-19, ENE-20 |
| 5 Validation | Pseudo windows, activation rule for B3 | ENE-16 |
| 6 Charging diagnosis | C/η, charging power, efficiency | ENE-17 |
| 7 Output | Point, range, provenance, flags, learned vehicle profile | ENE-06, ENE-18, ENE-21 |

The optimization problems per window are small (few trips). How they are solved is decided before 0.3 (R-09) [D-15].

> **As released:** R-09 is decided: closed-form interval arithmetic, no solver [D-51, D-52].

**ENE-13 Compatibility range (model-free)**

- For each trip of a window, the smallest and largest values compatible with all anchors, quantization bands (ENE-02), charging intervals (ENE-08/09) and physical limits are determined (two linear programs each).
- The physical limits per trip are versioned model parameters (ANA-02): a lower limit that allows net recovery downhill, and an upper limit from consumption per kilometre plus a start allowance. Their initial values are set in operation.
- The range needs no consumption model, is always shown and is already the answer when it is narrow enough.

> **As released:** Rules ENE-24 and ENE-26. The lower limit is 0: net recovery on a descent is not shown.

**ENE-14 Model-weighted distribution (B3)**

- For each trip i there is a model expectation μ_i from vehicle-specific coefficients (ENE-19): base consumption and speed share per km, auxiliary power per driving hour, and a temperature-dependent start allowance per trip start, reduced by preconditioning. Inputs are distance d_i, driving time τ_i, outdoor temperature T_i and preconditioning pre_i.
- For standby phases j there is an expectation of the standby loss: s(T_j) · parking time_j.
- Variance σ_i² = σ_0² + κ · μ_i, i.e. proportional to the expected energy [D-16]. With σ_0 = 0 and μ_i ∝ d_i, B3 is therefore exactly B1; the base method is a special case.
- The model point minimizes Σ ((F_i − μ_i) / σ_i)² + Σ ((S_j − μ_Sj) / σ_Sj)² subject to the balance (ENE-03), all intermediate anchors and the limits of ENE-13. It therefore always lies within the compatibility range.
- If a feature is missing, its term is dropped: without outdoor temperature c is constant, without a robust driving time b = 0, without learned parameters μ_i ∝ d_i (= B1).
- A model range in addition to the compatibility range is shown only if ENE-16 proves its calibration.

*Example with the data of ENE-05 (C = 77 kWh, total energy 1.54 kWh); simplified model values for B3 for illustration: base consumption 0.12 kWh/km, start allowance 0.15 kWh, other coefficients zero*

| Trip | Distance | Compatibility range | B1 | B3 |
|---|---|---|---|---|
| 1 | 1.5 km | 0–0.385 kWh | 0.231 kWh | 0.282 kWh |
| 2 | 2.5 km | 0–1.155 kWh | 0.385 kWh | 0.385 kWh |
| 3 | 2.0 km | 0–0.770 kWh | 0.308 kWh | 0.334 kWh |
| 4 | 4.0 km | 0.385–1.155 kWh | 0.616 kWh | 0.539 kWh |

B3 shifts energy from the long trip to the short ones (start allowance) while satisfying all anchors. Both values are model points, not measurements; the range shows how little the data alone determines.

> **As released:** Released with three coefficients instead of seven: energy of a trip = a(T) + b · distance, a(T) = a + g · degrees below PAR-81 [F-49]. Driving time, speed, preconditioning and standby have no term. Without learned values the start values PAR-76, 77 and 80 apply [F-43, D-57]. The figures of the example hold for its own values.

**ENE-15 Vehicle-specific parameter learning [D-17, D-18, D-19]**

- Each vehicle has its own parameter set θ_v (ENE-19). Data of one vehicle never flows into the parameters of the other, except with an explicitly chosen sharing (ENE-19).
- Learning is done in SoC percent instead of kWh. Learning is thus independent of the capacity assumption, and battery ageing shows as a drift of the coefficients (ENE-20). For display, values are converted with C (ENE-02, ENE-17).
- Learning data: (1) **single-trip windows** – exactly one trip between neighbouring anchors, charging excluded, end anchor as in ENE-22 – give an interval label per trip; sources are own recording and imported trip lists (HIS-03). (2) **Standby windows** without a trip and charging give labels for s(T). (3) **Multi-trip windows** give sum labels for Σ μ_i.
- Loss function interval-censored: zero inside the label interval, robust (Huber) outside. Older windows are down-weighted over time (ENE-20). Regularization towards the vehicle prior (ENE-19); with little data the model therefore stays close to the prior or B1.
- Physical constraints: k_0 > 0; k_v, P_aux, c_start and s ≥ 0; ρ ∈ [0; 1]. The problem stays convex (linear terms, constraints as bounds) and is solved deterministically.
- **Release per coefficient:** A coefficient is estimated freely only if its data basis suffices and its uncertainty is below a threshold. Otherwise it stays at the prior and is shown as "not learned yet". Initial minimum data: k_0 from 20 single-trip windows; k_v from 30 windows with proven duration and a spread of average speed; P_aux and c_start per temperature support point from 5 windows; s from 10 standby windows; ρ from 5 trips each with and without preconditioning.
- Excluded from learning: windows with a conflict, possible or hidden charging, anchors near 100 %, BMS jumps, reconstructed trips with uncertain boundaries, and own model outputs (ENE-07).
- Re-estimation as a batch over all weighted data in bounded background jobs (initially daily and after every 10 new learning windows). Each estimate is a versioned parameter revision (ANA-02/03) and becomes active only after ENE-16; if it scores worse, the previous revision stays active.

> **As released:** Replaced by ENE-35: the relation is fitted to whole sections between departures over one year, in kWh [D-62], by least squares with the covariance of the rounding; negative coefficients are set to 0 and the others fitted again. A coefficient counts as learned from PAR-85 intervals on, a and g if their uncertainty is clearly below that of the start value, b below PAR-89 (ENE-35.6).

**ENE-16 Validation and activation**

- **Pseudo windows:** Consecutive single-trip windows are combined into multi-trip windows whose intermediate anchors are hidden. B1 and B3 then distribute, and the result is compared with the hidden intervals. This gives a reference from own data without additional hardware.
- Metrics: hit rate (point within the true interval), mean distance to the interval, bias, each also by temperature and distance class.
- Chronological separation of learning and test data, grouped by window, without leakage; criteria frozen before the evaluation (ENE-07).
- B3 is activated only if it beats B1 by these criteria; otherwise B1 applies. It must be disclosed that pseudo windows do not exactly match the distribution of real multi-trip windows.

> **As released:** No running validation and no activation in operation [D-66]: the start values are cautious, and every release that changes the model is validated on hidden readings (T-ENE-27).

**ENE-17 Charging diagnosis**

- **Identifiability:** With SoC and wallbox alone, usable capacity C and charging efficiency η cannot be determined separately, only their ratio C/η.
- Diagnosis: median of W / ΔSoC · 100 over charging sessions with a SoC bracket and at least 30 % ΔSoC, from 5 sessions; gives the grid-side effective capacity C/η. With nominal C this yields η_eff. Shown as a diagnosis, not as a capacity or state-of-health calibration (ENE-06).
- SHOULD: After validation an own η range (quantiles of the diagnosis) replaces the initial assumption of ENE-09; the change creates a new model version.
- Charging power: derived charging sessions with an implied power above the configured maximum charging power of the vehicle (plus tolerance) are a conflict. They are not discarded but excluded from learning.
- Integrated charging power (ENE-09) counts only with at least 3 measuring points over at least 50 % of the charging time.

> **As released:** Rule ENE-38: ratio of the sums over PAR-90, not the median; it replaces no limit of the balance. No maximum charging power is entered; the conflict of the charging power is ENE-28.9, and such charges count here.

**ENE-18 Quality flags and exclusions**

- Per trip: `implausible` for consumption outside a plausibility band (initially 8–40 kWh/100 km, after learning own quantiles); trips under 5 km excluded. This is only a flag; nothing is discarded or clamped.
- Further flags: `reconstructed`, `combined_segment`, `charge_bridged`, `possible_hidden_charge`, model version and method (B1/B3).
- Explicitly not adopted: the pessimistic maximum of several energy sources, distance × average consumption as a trip value (only as a marked reference estimate B2), fixed consumption limits, and the interpretation of small SoC rises as recuperation.

> **As released:** The band stays at PAR-63 also after learning. Flags: ENE-27, ENE-29.

### 16.3 Learning vehicle model

**ENE-19 Vehicle coefficients and prior**

The model of ENE-14 is described per vehicle by the following coefficients (units in SoC percent; display additionally in kWh):

| Coefficient | Meaning | Learned from | Vehicle-dependent because of |
|---|---|---|---|
| k_0 | Base consumption per km | All single-trip and multi-trip windows | Mass, tyres, drivetrain efficiency |
| k_v | Additional consumption per km with the square of the average speed | Trips with proven duration and different speeds | Air resistance (cW · A) |
| P_aux(T) | Power of auxiliary consumers, mainly heating/air conditioning, per hour of driving | Trips with proven duration at different temperatures | Heat pump or resistance heating, thermal management |
| c_start(T) | Allowance per trip start (heating cabin and battery) | Short trips, especially in the cold | Heating concept, thermal mass |
| ρ | Share of c_start avoided by preconditioning on the cable | Trips with and without preconditioning on the cable shortly before departure | Thermal management |
| s(T) | Standby loss per hour of parking | Standby windows | 12 V supply, telematics, battery temperature control |

- Model expectation per trip: μ_i = d_i · (k_0 + k_v · v̄_i²) + τ_i · P_aux(T_i) + c_start(T_i) · (1 − ρ · pre_i). Here v̄_i = d_i / τ_i is the average speed including stops (only an approximation) and pre_i = 1 with proven preconditioning on the cable. P_aux, c_start and s are piecewise linear over temperature support points (initially −10, 0, 10, 20, 30 °C) with a smoothing penalty.
- Missing features drop their terms (ENE-14). Without duration k_v and P_aux are dropped; without temperature P_aux, c_start and s are constant.
- **Vehicle profile (prior):** When setting up the vehicle, the user may enter data sheet values: rated consumption, heat pump yes/no, usable capacity, maximum AC/DC charging power. Weak priors are derived from them; without entries a general EV prior applies. The profile is a versioned input (ANA-02).
- MAY: The ratio of manufacturer range and SoC (a consumption learned by the vehicle itself) serves as an additional weak prior for k_0. It is never a label (GRD-04) and is used only if ENE-16 shows an advantage.
- MAY: If two vehicles share the same model, the user can choose a partial sharing of the prior. The parameters stay separate.

> **As released:** No data sheet values, no profile, no sharing between vehicles [F-48]. Coefficients: a, g, b, and d for winter tyres (ENE-39). The table stays as the list of candidates; they are examined again after a recorded winter [F-49]. Standby loss and climate control while parked are not learned [F-50].

**ENE-20 Adaptation over time [D-19]**

- **Forgetting:** Learning windows are weighted with w = 0.5^(age / half-life) (initially 120 days). The coefficients thus follow ageing, software updates and habits without a single winter dominating the model; the temperature dependence is in the coefficients themselves.
- **Drift detection:** For each new single-trip window the deviation from the active model (normalized to the range) is monitored continuously, e.g. with a CUSUM method. With persistent deviation: notice "vehicle behaviour has changed", stronger down-weighting of data before the detected break and an earlier re-estimation.
- **Event markers (from 0.4):** The user can mark events such as a tyre change (summer/winter), a software update or a workshop visit. Data before them is down-weighted more for the affected coefficients. Summer and winter tyres can be kept as epochs of their own with separate k_0 (MAY).
- **Fallback:** If a new revision scores worse than the active one in validation (ENE-16), the active revision stays; two failures in a row create a notice.
- Published trip values change only with an activated revision and are recognizable as revised (ANA-03); no silent statistics revisions.

> **As released:** No half-life: a window of one year, from the begin of a detected change on (ENE-35.5, ENE-36, D-63); one model per month instead of stored revisions [D-61]. A gradual loss of capacity cannot be told apart from a growing consumption. Event markers: winter tyres get a coefficient of their own, the other markers change nothing (ENE-39, F-63).

**ENE-21 Transparency of the learned model**

- The learned vehicle profile is shown per vehicle: each coefficient in an understandable unit (e.g. base consumption in kWh/100 km, heating power at 0 °C in kW, start allowance in kWh, standby loss in % per day), with uncertainty, data basis, state (prior / learned) and history across revisions.
- The curves P_aux(T) and c_start(T) are shown with their support points. Conclusions such as "the heat pump works" are not drawn; the model describes, it does not explain causes (STA-03).
- Selected coefficients are available as Home Assistant sensors with attributes (ANA-04).

> **As released:** The area "Vehicle" shows base consumption, energy per start and per cold degree, efficiency and the usual consumption over the temperature for three distances; only the base consumption has a history, one model per month (LOG-17 to LOG-19 in [`spec-0.3-model-views.md`](spec-0.3-model-views.md), F-53 to F-56).

**ENE-22 SoC lag after the end of a trip**

- The SoC reported at or shortly after parking counts as provisional. The end anchor of a trip is the first SoC after a lag (operation parameter) or, if earlier, the SoC at the next start of driving or charging. A window formed this way contains the trip and the following standby time; the standby loss is modelled through s(T) (ENE-19).
- A window with a provisional end anchor is not used for learning; in the display it is marked as provisional.
- The same applies to charging start anchors (ENE-08): a SoC immediately after parking is no fresh anchor.
- Finding from a MyŠkoda trip export of the reference vehicle: when a short trip of 5–12 km showed no SoC drop (about one in eight such trips), the SoC fell by 1.6 points on average during the following standby time, after trips with a 1–3 % drop only by 0.1–0.2 points. For standby times over 24 hours the median drop was 0 % per day. Part of the consumption therefore appears only after the trip; real standby loss lies below the resolution.
- Finding of the prototype (live and from 14 days of recorder history on the reference installation): at about three quarters of the trip ends the SoC changed in the same poll as the mileage; a later change while parked was rare and came one poll later; other later changes came with the next departure. A lag of about two polls is therefore sufficient.

> **As released:** Rule ENE-23. An unsettled SoC at the start of a charge is an anchor with a wider band and `start_unsettled`, not a missing one.

## 17 Logbook and corrections (0.4)

Detailed rules: LOG-04 to LOG-09 in [`spec-0.2.x.md`](spec-0.2.x.md) (API and page), LOG-10 in `spec-0.3.md`, LOG-11 to LOG-15 in [`spec-0.3.x.md`](spec-0.3.x.md) (energy on the page), LOG-16 to LOG-19 in `spec-0.3-model.md` and `spec-0.3-model-views.md`, LOG-20 to LOG-29, SEC-07, DBS-10 in [`spec-0.4.md`](spec-0.4.md) (corrections), LOG-30 to LOG-37 in [`spec-0.4.x.md`](spec-0.4.x.md) (entering on the page), LOG-38 to LOG-42 in [`spec-0.5.x.md`](spec-0.5.x.md) (statistics on the page), LOG-43 and LOG-44 in [`spec-0.6.md`](spec-0.6.md) (consumption at 110 km/h).

**LOG-01 Interface (0.4/0.5):** Responsive interface shipped with the integration, English and German, light/dark; no separate accounts, no build on the user's side, no external assets. Prefer standard mechanisms; panel or card after a usability and feasibility test. Areas: overview, logbook, statistics, drivers, charging, data quality. An API of its own only as far as needed, as in SEC-05, with paginated revision-bound lists. Setup, unload and frontend lifecycle tested.

> **As released:** A page of its own in the sidebar [F-33], built area by area since 0.2.1. Areas: overview, trips, charging, statistics, vehicle, entries, data quality.

**LOG-02 Operating functions:** Create/rename/deactivate drivers (stable IDs); single and bulk assignment, undo, note, manual trip, split/merge, hide/restore, conflict preview. Voluntary filter for unassigned trips, no mandatory inbox; a default driver is only a guess; reminders optional and off. Details show evidence, model and revision changes, estimated values marked, missing values never shown as zero. SHOULD: local place names, saved filters. Usable on mobile, accessible input, charts with a data table.

> **As released:** Not built: joining by hand [F-60], a default driver and reminders [F-59], the journeys of the app [F-67], saved filters. The logbook is the area "Trips" [F-68]; a conflict is shown after the attempt, with the present value [D-89].

**LOG-03 Correction commands**

- Idempotent authoritative commands with `command_id`, expected revision and correction state, actor, times, evidence anchors, field-related input; success only after commit.
- With a parallel correction or an outdated projection: conflict or a provably unambiguous rebase; undo as a counter-command.
- Lineage and evidence interval are decisive, not the trip ID; corrections are separate terms, raw data is never rewritten.

| Case on recalculation | Behaviour |
|---|---|
| Unchanged evidence | Confirmed overrides stay; slight boundary shifts only with documented unambiguous equivalence |
| Split | Do not copy confirmed values blindly to all parts; keep an override spanning them |
| Merge | Only with consistent, fully confirmed evidence; otherwise a conflict |
| Vanished trip | Command kept as `orphaned` |
| Manual trip with later overlap | Conflict or link proposal; no double counting |
| Hide | Filters the display, not the energy balance |

Unresolved cases require no mandatory action (GRD-02).

> **As released:** Rules LOG-20 to LOG-27. A command carries the expected state of the field, not a revision [D-76]; an entry belongs to an interval of the odometer with times [D-75].
>
> | Case | Released |
> |---|---|
> | Split | The entry names who drove these kilometres, so all parts count as assigned |
> | Merge | Up to 1 km without an entry is tolerated at each end and inside; different drivers give "several drivers", which counts as not assigned [F-66] |
> | Vanished trip | `orphaned` and listed, unless a later entry has replaced it |
> | Manual trip with later overlap | The recorded trip takes its place, the manual one is listed |

## 18 Statistics and comparisons (0.5)

Detailed rules: STA-06 to STA-12 in [`spec-0.5.md`](spec-0.5.md), the page LOG-38 to LOG-42 in [`spec-0.5.x.md`](spec-0.5.x.md); the consumption at 110 km/h, STA-13 and LOG-44, in [`spec-0.6.md`](spec-0.6.md).

**STA-01 Filters and periods:** Uniform filter (vehicle, period, driver state, distance class, temperature source, data quality). Periods free, day, ISO week, month, quarter, year, rolling, seasons; winter belongs to the year of January/February (winter 2027 = Dec 2026 – Feb 2027). IANA time zone, half-open intervals, DST and leap years correct. Trips with a proven time are assigned to the start period; no falsely exact split across midnight; uncertain transitions separate; the known total stays.

> **As released:** Filters are vehicle, period and either the driver or the length of the trip [F-79, D-98]; the source of the temperature and the data quality stand beside the figures. A rolling period is a free one. Allocation to periods: see TRP-03.

**STA-02 Metrics:** Known odometer distance incl. unexplained segments; single trips and combined sections separately (number of trips possibly unknown); driving energy and net windows strictly separate, standby/charging energy by system boundary; charging energy battery-side and grid-side separately; unassigned wallbox energy separate. Consumption = 100 · Σ qualified driving energy / Σ **the same** qualified distance; no averaging of trip ratios; missing energy never as 0. Coverage per metric (qualified/total known distance, unexplained distance, source gaps, model share, driver state); name an unknown total distance; coverage is not accuracy. Reference estimates not as measurements; overlapping windows not summed twice.

> **As released:** Unassigned wallbox energy belongs to no vehicle and stands in the data quality. Source gaps show as unexplained distance and as the share with energy.

**STA-03 Evidence classes and views**

| Class | Content |
|---|---|
| A | Observed odometer and SoC values |
| B | Conditionally derived net windows |
| C | Independent driving measurement |
| D | Model allocation |
| E | Pure reference estimate |
| F | Manual entry |

A/B are no C measurement; no mixed energy ratio as the default. Two separate views: observation-bound or measured (for net windows no pure driving energy) and model-based; the default view explains share and basis. Per metric show denominator, unknown total, imputation share and model version; do not average shared window errors as independent. Temperature, driver and route comparisons only on robust evidence or marked as model-dependent; no causal conclusions or rankings from biased labels. Driver statistics from confirmed assignments, unknown/assumed separate; the total statistics contain everything.

> **As released:** The view close to the evidence is `used` (STA-08): the energy taken from the battery between two charges, divided by the model only at the ends of the period. Both views are cards of one page [F-86]. Per driver: distance, number of trips, driving energy and consumption, no ranking [F-80].

**STA-04 Previous-year and long-term comparison (core function)**

- Bars current/previous year side by side; dashed line for the respective period mean; same unit, scale, filter; tooltip and table with reference years, n, coverage, provenance, model version. No zero bars, no interpolation over missing buckets, no misleading future.
- Up to five suitable earlier years, without the current one; "long-term mean" from three years per bucket (product convention), named differently with one or two years.
- Average quantities over comparable periods; efficiency pooled = 100 · ΣE_ref / Σd_ref as a kilometre-weighted reference; optionally equally weighted annual values, median, range, labelled separately.
- Example: 1,000/2,000/3,000 km with 250/440/630 kWh → mean 2,000 km, 440 kWh; pooled 22.0 kWh/100 km; equally weighted (25.0/22.0/21.0) ≈ 22.7 kWh/100 km.

> **As released:** One dashed line per part, none for days [F-89, D-99]. Median, range and equally weighted yearly values are not shown, the single years are. Provenance and model version stand at the figure and once for the area.

**STA-05 Comparability:** Partial periods/YTD against the same local time span (cut-off day, time; leap year: common calendar days); full against full periods. DST fold/gaps with a documented ambiguity rule; do not split unclear boundaries. No difference with a missing or incompatible basis or a zero denominator. Same model/system boundary and filter, otherwise block or mark as not comparable; recalculate all periods with a uniform model where possible. Suitability thresholds per metric from operation before the analysis release (incl. time/anchor quality, imputation, unknowns); leave out unsuitable periods with a reason. Distance comparison also without energy history. Accessible, data table, mobile.

> **As released:** A running period ends in every year at the same date and time, a week at the same weekday and time; 29 February stays in the current side (STA-10.2). Reasons and limits: STA-09, PAR-108 to PAR-110. A difference counts as certain only if the ranges do not overlap and nothing rests on a charge that is only assumed absent (STA-10.8, F-82).

## 19 Driver assignment (optional)

**DRV-01 Principle and baseline:** No provider framework in 0.1; ANA-02 allows a later extension. First manual assignment (LOG-02), then a local rule- and frequency-based classification from confirmed trips, weekday/time window, consented place zones and distance. Respect missing time/place quality; abstain with similar patterns, an unknown driver or drift. No mandatory AI, no manufacturer or smartphone dependency.

**DRV-02 Training and assignment:** Only confirmed labels as training data. Beforehand: a time-separated validation data set, minimum sample, precision/misassignment rate, coverage per driver; no assignment with low certainty. Suggestions by default; automatic provisional assignment only after opt-in and proven quality. Confirmed entries and rejections are protected. No energy or distance changes by AI. Store non-deterministic results versioned; no new queries on recalculation (ANA-03).

**DRV-03 Ollama (optional):** Only with demonstrable added value over the baseline and explicit opt-in. Strictly configured local address and model; no redirects or cloud fallbacks; time, request, response and resource limits; no tools or write rights; a LAN is no security guarantee. Only minimized pseudonymous features; no VIN, coordinates, tokens or raw history. Validate the output structurally (known driver ID or `unknown`, evidence, no free command); never execute foreign text as an instruction; explanations only from deterministically computed metrics. On an outage, capture and statistics run unchanged; suggestions later in bounded jobs, outdated jobs discarded. Validate model changes.

---

# Part C – Release and evidence

## 20 Releases

| Release | Scope | Required tests |
|---|---|---|
| 0.1 | Recorder (Part A) | **Before the first installation on R:** all place-P tests of T-ARC (except T-ARC-03), T-SRC (except T-SRC-08), T-CAP, T-WRT, T-COV, T-DBS, T-BAK, T-OPS (T-OPS-04 only if implemented), T-SEC, T-QAS-01, and T-SRC-03 on R (read-only). **At the first installation on R (QAS-06):** T-BAK-01 and the R parts of T-ARC-01, T-ARC-02, T-SRC-09, T-DBS-01, T-SEC-02, T-QAS-03 (installation). **During own operation:** T-QAS-02 |
| General release of 0.1 (if needed) | Marketplace distribution | T-QAS-03 (update, reinstallation), T-SRC-08 |
| 0.1.1 (optional) | History import from Home Assistant and the MyŠkoda trip list; schema 2 (chapter 13) | T-HIS-01 to T-HIS-06 |
| 0.2 | Distance segments, trip and charging evidence, recalculation, abstention | T-TRP-01 to T-TRP-09, T-ANA-01 to T-ANA-04; T-ARC-03 was not needed; since 0.2.1 T-LOG-03 to T-LOG-11 |
| 0.3 | SoC reconstruction B0–B3 incl. balance across charging, wallbox assignment, learning vehicle model and charging diagnosis | T-ENE-01, 02, 05 to 09, 12, 16 to 27, T-ANA-05 to T-ANA-08, T-LOG-12 to T-LOG-20, T-QAS-04; R-09 decided (D-51) |
| 0.4 | Logbook, corrections, permissions, responsive operation | T-LOG-01, 02, 04, 21 to 29, T-SEC-03, T-SEC-05, T-DBS-05, T-ENE-28, T-ENE-29, T-ANA-09 |
| 0.5 | Statistics and comparisons | T-STA-01 to T-STA-09, T-ANA-03, T-LOG-30 to T-LOG-32 |
| 0.6 | Consumption at 110 km/h | T-ENE-30 to T-ENE-32, T-STA-10, T-LOG-33, T-LOG-34 |
| optional | Driver assignment / Ollama | T-DRV-01, T-DRV-02 |
| 1.0 | Core functions by business criteria; unattended own operation; tested restore and correction path; no AI requirement | T-GRD-01; every open R part of the tests above |

## 21 Test catalogue

Results: the tests of place P of 0.1 and 0.1.x pass in CI on every commit; the docstring of each test names the IDs it covers. The state of the tests of place R and of the 0.2 tests is tracked in `docs/roadmap.md`. DBS-09 is an operating rule without an automated test: the tests of place R read only through the API, status entities and diagnostics. Several tests may be combined in one test run. "Place" as defined in chapter 0: P = in-process, R = reference installation (observation only, QAS-02). Test data in P is synthetic (GRD-06).

### 21.1 Recorder 0.1

| ID | Covers | Place | Check | Expectation |
|---|---|---|---|---|
| T-ARC-01 | ARC-04 | P, R | P: capture under burst load with Home Assistant's blocking-call detection enabled. R: log after deployment | No blocking-call report; no SQLite access in the event loop |
| T-ARC-02 | ARC-02, ARC-03, ARC-05 | P, R | P: set up the hub (manifest without external dependencies, start after the Škoda integration), add two vehicles, remove one, reload, restart. R: one vehicle, the restart of the deployment | Exactly one runtime object and one writer; the runtime ends with the hub; data is kept |
| T-SRC-01 | SRC-01 | P | First setup; remove and re-add a vehicle; reinstallation with an existing data set; second vehicle with the same Škoda device | Stable vehicle UUID; re-attachment only after confirmation; double binding rejected |
| T-SRC-02 | SRC-02, SRC-03 | P | Two simulated vehicles; entity rename; reuse of an entity ID by another device; unit change; unclear binding | No mixing; rename without a new binding; unit change → new binding; unclear role suspended, the rest continues |
| T-SRC-03 | SRC-04, SRC-05 | P, R | P: setup with missing/disabled roles. R: role inventory of the real vehicle through the API (read-only, redacted, stored outside the repository) | Correct display; a missing role blocks nothing; the inventory confirms the role table |
| T-SRC-04 | SRC-06, SRC-07 | P | Recording per consent level; attributes with licence plate, token, URL and Easee fields (site key, network name, charger ID) | Coordinates only with location consent; context only with consent; excluded fields never stored |
| T-SRC-05 | SRC-08 | P | Simulate a new role, a new attribute, a vanished role, a known exclusion | One repair issue per change, only name and type; none for known exclusions |
| T-SRC-06 | GRD-03 | P | Whole test suite with a spy on service calls and network access | No service calls (in particular `update_entity`), no network access |
| T-SRC-07 | SRC-09 | P | Start on a different minor version; missing interface simulated; `unique_id` in an unexpected form | Passed self-check: recording + single repair issue; failed: error state, no private APIs; unexpected `unique_id` form: role suspended |
| T-SRC-08 | SRC-09, QAS-05, QAS-07 | P | Contract tests on a new Home Assistant minor version before committing to it, with `homeassistant` and `pytest-homeassistant` pinned to that version (QAS-07) | Support matrix only for passed combinations |
| T-SRC-09 | SRC-10, SRC-11, SRC-12 | P, R | P: include a wallbox at the hub: select an Easee device (check the proposals); attribute with a charger ID; entity with a wrong unit or device class; two active vehicles; unit change; falling counter; power sensor with unchanged reports every 5 s; attribute with an RFID tag. R: proposals for the real Easee device at the first installation | Easee entities proposed correctly; charger ID never stored; wrong selection rejected; one observation per message at installation level; new binding on a unit change; reset stored and reported; changes complete, unchanged reports at most per heartbeat; RFID never stored |
| T-SRC-10 | SRC-02 | P | Role keys from `unique_id` `<VIN>_<key>`: `lock` and `parking_position` without `translation_key`, `remaining_electric_range` with a different `translation_key`, `air_conditioning` as `binary_sensor` and `climate`; database, logs and diagnostics searched for the fixture VIN | Correct role per entity; both `air_conditioning` entities bound separately; the VIN and the `unique_id` appear nowhere |
| T-CAP-01 | CAP-01, CAP-02 | P | Real state machine: state change, attributes only, force update, unchanged report, removal | Correct kind; identical values stored repeatedly |
| T-CAP-02 | CAP-05 | P | Time fields against independently produced expectations | All time fields correct |
| T-CAP-03 | CAP-03 | P | Mutate the state after queuing; oversized attributes; non-serializable attribute | Stored values unchanged; `attrs_oversize`/`copy_error` set and counted |
| T-CAP-04 | CAP-04 | P | Home Assistant start with restored states; Škoda and wallbox integrations loading late; bound entity without a state | Listeners active before the snapshot; snapshot after loading or at the limit; flag `restored`; `absent` observation |
| T-CAP-05 | CAP-06 | P | Context source with two active vehicles; queue overflow | Exactly one observation per message at installation level; ordinal gaps match discarded messages |
| T-WRT-01 | WRT-03 | P | Inject errors during `COMMIT` (all/nothing/partly written; different content) | Retry without duplicates; partial presence → warning without blind writing; different content → integrity error |
| T-WRT-02 | WRT-01, WRT-05 | P | Fill the queue by items and by bytes | Newest message discarded, counter, repair issue, gap; existing entries kept |
| T-WRT-03 | WRT-04 | P | Locked database, full disk, unwritable single observation, damaged file | Reaction per error class; continuation after the fix; single observation isolated |
| T-WRT-04 | WRT-06 | P | Stop, unload and reload under load | Queue written within the deadline; session `clean`; event loop not blocked |
| T-WRT-05 | WRT-07 | P | Simulate a hanging writer | No second writer; `error`; repair issue |
| T-COV-01 | COV-01, COV-02 | P | Simulated hard end: session left open, process state discarded, restart on the same file | Previous session `unclean`; gap from the last commit; data set readable |
| T-COV-02 | COV-02, COV-03 | P | Source outage and overflow in one session | Gaps with cause; historical and acute display separate |
| T-DBS-01 | DBS-01, DBS-02 | P, R | P: create a new database. R: diagnostics after the first installation | Path, permissions, effective PRAGMAs, `application_id`, `user_version` correct |
| T-DBS-02 | DBS-06, DBS-07 | P | Missing database with an existing setup; foreign file; unknown or newer `user_version`; damaged file | Repair issue; no overwriting; no empty fallback; newer schema not written |
| T-DBS-03 | DBS-03, DBS-04, DBS-05 | P | FK violation, invalid kind, NaN/Inf, deleting the highest row | Constraint applies; no numeric value; no sequence reuse |
| T-DBS-04 | DBS-08 | P | Simulate free storage below the threshold | Repair issue; no truncation |
| T-BAK-01 | BAK-01, BAK-05, BAK-06, BAK-08 | R, P | R: the next regular automatic backup after the first installation, taken during recording; `observations.db` taken from it (an unencrypted copy or one decrypted with Home Assistant means) onto a local disk. P: `PRAGMA integrity_check` and the integration's startup check on that copy, start on it as after a restore | `observations.db` contained; copy consistent; bindings kept; a new session begins; recording runs. A full restore of Home Assistant is not rehearsed (R-07) |
| T-BAK-02 | BAK-02, BAK-03 | P | Writer blocked longer than `backup_pause_wait`; error in the hook | No exception to Home Assistant; backup continues; repair issue; no late pause |
| T-BAK-03 | BAK-03 | P | Cancellation during preparation | Cancellation propagates; request withdrawn |
| T-BAK-04 | BAK-04 | P | Missing, double and late `async_post_backup` | Continuation after the maximum with a repair issue; repeated calls harmless |
| T-BAK-05 | BAK-02, OPS-05 | P | Normal pause with a simultaneous overflow | No stall alarm because of the pause; overflow visible, `degraded` before `backup_paused` |
| T-BAK-06 | BAK-06, BAK-07 | P | Restore without a database; deliberate fresh start with an existing and a damaged data set | Repair issue; the fresh start renames the old data set, overwrites nothing |
| T-OPS-01 | OPS-01, OPS-02, OPS-03 | P | Write stall, missing core source, Škoda entry disabled, silence, wallbox counter unavailable | Repair issues within the deadlines, once per condition; recovery removes the issue |
| T-OPS-02 | OPS-02 | P | SoC outside 0–100, negative odometer jump, values constant for days | Repair issue on a conspicuous value, raw value stored; no alarm on constancy |
| T-OPS-03 | OPS-04, OPS-05 | P | Combinations of conditions | Status according to the priority table; update rate limited |
| T-OPS-04 | OPS-07 | P, R | P: blueprint as an automation against simulated status entities (setup failure, Home Assistant start, normal backup pause). R: the blueprint imports and loads | Notifies once after `blueprint_wait`; no notification on a normal pause; loads on R |
| T-SEC-01 | SEC-03 | P | Revoke the location consent during recording | No coordinates from the change on; existing ones kept; binding ends |
| T-SEC-02 | SEC-01, SEC-02, OPS-06 | P, R | P: debug logs and diagnostics against patterns of sensitive data. R: downloaded diagnostics after the first installation, checked locally | No VIN, licence plate, tokens, coordinates, zone names, registry IDs, `unique_id`s, charger or site identifiers |
| T-SEC-03 | SEC-04 | P | Run the documented offline deletion path on a copy | Target data removed; `integrity_check` and FK check passed |
| T-SEC-04 | SEC-06, GRD-06 | P | In a throwaway git repository with the check as its pre-commit hook: commit a fixture with a valid-check-digit VIN, precise coordinates and a denylist entry; run the check in CI mode with the denylist from `PRIVATE_DENYLIST`; synthetic data; no denylist at all, with and without `--require-denylist` | The commit and the CI mode reject it without printing the value; synthetic data passes; without a denylist only the generic patterns apply, with a notice, and the required mode fails; the CI workflow and the hook call the check, the workflow in the required mode |
| T-QAS-01 | QAS-02, QAS-03, WRT-02 | P | Normal and burst load with two vehicles and a wallbox (charging with a dense report rate) through fixtures of the verified roles | Batches according to `batch_max`/`batch_wait`; no unnoticed losses; plausible commit times |
| T-QAS-02 | GRD-01, GRD-05, QAS-04 | R | Report rate, storage, gaps and repair issues in own operation through status entities and diagnostics | Observation target `pilot_observation`; database growth within the estimate of R-05 or the estimate revised |
| T-QAS-03 | QAS-05, QAS-06 | R | Marketplace installation, update, reinstallation with an existing data set (each with the owner's approval) | Existing data set used unchanged |

### 21.2 Later releases

All in place P unless stated otherwise. The tests T-HIS-01 to T-HIS-06 belong to release 0.1.1; all test data is synthetic (GRD-06), and the MyŠkoda fixtures are generated files in the export format with invented addresses and coordinates.

The implementation specifications restate the tests T-TRP, T-ANA, T-ENE, T-LOG and T-STA of this table for the released rules and add T-TRP-05 to T-TRP-09, T-ANA-04 to T-ANA-09, T-ENE-17 to T-ENE-32, T-LOG-05 to T-LOG-34, T-STA-05 to T-STA-10, T-SEC-03 (extended), T-SEC-05, T-DBS-05 and T-QAS-04; there the newest wording counts. T-ENE-03, 04, 11 and 15 belong to functions that were not built (validation in operation, activation, data sheet values); T-ENE-27 takes their place. T-ENE-10, 13 and 14 are replaced by T-ENE-23 to T-ENE-26. Which test has passed where stands in `support-matrix.md`.

| ID | Covers | Check | Expectation |
|---|---|---|---|
| T-HIS-01 | HIS-01, HIS-02, HIS-05, CAP-06 | Live, history and snapshot observation with the same value and time; repeated import of the same period; import across a period with own recording; wall clock stepped back during the import | Imported states are linked by `matches_seq` and `own_coverage`, never written to `observation`; a repeated import adds no row; identity uses Home Assistant times only |
| T-HIS-02 | HIS-01, HIS-02, HIS-05 | `recorder.get_history` with the recorder in-process: tracker with coordinates; state set before the window (boundary); more than 1,000 states in a window; purged period; entity recreated with the same ID; unit mismatch. R: read-only inventory (23.1) | No coordinates stored; one boundary per role and run, never a change; the window is halved, then partial and recorded; the old entity's history is not imported; role skipped with its reason |
| T-HIS-03 | HIS-03, HIS-06, HIS-08 | Synthetic export; the same file again; an overlapping file; a conflicting row; a file of another vehicle (mileages do not fit); unknown header; German header; ambiguous and non-existent local times; row without start odometer; oversized file | No addresses, coordinates (without HIS-07), file name or VIN stored or logged; no duplicates; conflict in `trip_conflict`; foreign and unknown files rejected as a whole; times marked; `energy_basis = 'soc_derived'` |
| T-HIS-04 | HIS-04, DBS-06 | Data set of schema 1 produced by the 0.1.0 writer path with sessions, gaps, bindings and observations; migration; fault injected inside the migration; `user_version` 3 | Schema-1 rows identical before and after; `integrity_check` ok; after a fault the file is unchanged at version 1 and a data set error is reported; version 3 refused without writing; the 0.1.0 startup check refuses version 2 |
| T-HIS-05 | HIS-07, SEC-03 | Toggle without location consent; import with and without the toggle; revocation of location | Form error; coordinates only with the toggle; revocation clears the toggle and keeps stored data |
| T-HIS-06 | HIS-05, HIS-06 | Both flows through the frontend HTTP API, including the upload and the progress step | Preview, confirmation and result as specified; no service call other than `recorder.get_history` (T-SRC-06 spy) |
| T-ARC-03 | ARC-01, QAS-03 | With demonstrated need: A/B one vs two databases with a representative projection load (candidate 10 million rows) and report peaks during recording, replay, backup, UI; measure capture latency, oldest message, drops, WAL, RSS, restore/publication, loop latency | Decision by criteria documented beforehand |
| T-TRP-01 | TRP-01, TRP-02 | Round trip vs several short trips with identical end points | No unambiguous trip count; total distance exactly once |
| T-TRP-02 | TRP-03, ANA-01 | Late mileage/SoC report across midnight and the recalculation boundary | No unfounded time boundary; invalidation visible; unexplained distance in the sum |
| T-TRP-03 | TRP-04 | AC charging at home, DC charging on the road, interrupted charging, SoC rise without a charging message, charging without a SoC message, charging segment overlapping movement, unknown wallbox status value | Segments with boundaries and boundary uncertainty; hidden charging as a derived segment; overlap as a conflict; unknown status value counts as unknown |
| T-TRP-04 | TRP-05 | SoC spike 67 % → 100 % → 54 %; small SoC rise while parked; rebuilt trip; run the fill-in twice | Spike in quarantine, raw value kept; neither recuperation nor charging claimed; flag `reconstructed`; the second fill-in changes nothing |
| T-ANA-01 | ANA-01, ANA-03 | Recalculation during recording and on a generation change; long reads | Consistent or marked-outdated revision; recording runs; publication from an old generation rejected |
| T-ANA-02 | ANA-02, ANA-03 | Recalculation with a changed time zone, place definition, capacity, weather/model version | Same input state → same result within tolerance; new version → new revision |
| T-ANA-03 | ANA-04 | Historical downward correction, month change, restore | Correct sensors; no `total_increasing` resets; no time means as consumption; stable IDs |
| T-ENE-01 | ENE-02, ENE-06 | SoC 0/100, same display, rounding/truncation, capacity variants, asynchronous anchors | Conditional bands correct; no narrow interval with unproven timing |
| T-ENE-02 | ENE-01 to ENE-06, TRP-04 | Allocations from ENE-05; hidden charging, standby climate, negative net energy, BMS jump, contradictions, unclear time, denominator near zero | B0/B1/B2 correct; consistency or conflict recognizable; no forced driving energy, recuperation or double counting |
| T-ENE-03 | ENE-07 | Baseline vs complex method with an independent reference, chronological, same coverage, frozen criteria | No activation without added value |
| T-ENE-04 | ENE-07 | Train/test with a shared window, model-estimated labels, selective window choice | Leakage tests fail on a wrong split |
| T-ENE-05 | ENE-01, ENE-04, ENE-06 | SoC interpolation of several short trips across later anchors with unknown standby energy | No double booking on revision; reference separate; provenance traceable |
| T-ENE-06 | ENE-03, ENE-08, ENE-09, ENE-10 | All variants of ENE-10; charging start anchor only during charging (latency allowance); preconditioning on the cable; two charging sources with disjoint intervals; charging to the limit with a later SoC jump | Results as in ENE-10; no double-booked consumption during charging; conflict visible; mixed trips "unknown", never 0 or negative |
| T-ENE-07 | ENE-08 | Window with a coverage gap without charging exclusion; hidden charging between two anchors | Only a lower bound or scenario, no point value; hidden charging reported with an L_k lower bound |
| T-ENE-08 | ENE-09, ENE-11 | One vehicle charges at the wallbox; both vehicles charge overlapping; guest vehicle; public charging without wallbox energy; counter reset during charging; the wallbox's own consumption while idle; total counter updated only minutes after the end of charging; session energy and total counter contradict | Unambiguous cases assigned; ambiguous ones not; guest and idle energy shown separately; no negative energy; no W for public charging; time boundaries not from the delayed total counter; contradiction as a conflict with an interval |
| T-ENE-09 | ENE-12, ENE-13, ENE-14 | Data from ENE-05; window with bridged charging; model without temperature and duration | Ranges and model points as in the example of ENE-14; the model point always within the range and consistent with all anchors; with μ ∝ d, B3 = B1 |
| T-ENE-10 | ENE-15 | Synthetic trips with known parameters and 1 % rounding; little data; outliers; window with a conflict | Parameters recovered within tolerance; close to the prior with little data; outliers of limited effect; conflict windows not in learning |
| T-ENE-11 | ENE-16, ENE-07 | Pseudo-window validation, once correctly chronological, once with a deliberately wrong split | The leakage test fails on the wrong split; B3 active only with a proven advantage |
| T-ENE-12 | ENE-17, ENE-18 | Wrongly assumed capacity; derived charging with implausible power; trip with 45 kWh/100 km over 20 km; short trip of 3 km with 50 kWh/100 km | η diagnosis shifts and is marked as a diagnosis; the charging is a conflict, not in learning; only the 20 km trip marked `implausible` |
| T-ENE-13 | ENE-15, ENE-19 | Two simulated vehicles with different coefficients (heat pump vs resistance heating, different base consumption), 1 % rounding, rare SoC reports | Coefficients per vehicle recovered within tolerance; no mixing; coefficients with a weak data basis stay at the prior and are marked so; no negative values |
| T-ENE-14 | ENE-20 | Simulated break: base consumption +8 % after a tyre change; gradual capacity loss; event marker set or not set | Drift detected and reported; adaptation within a number of windows fixed beforehand; faster with a marker; a worse revision does not become active |
| T-ENE-15 | ENE-19, ENE-21 | Vehicle profile with and without data sheet values; manufacturer range as a prior with and without a validation advantage; display of the profile | The prior acts only weakly and fades with a growing data basis; range used only with an advantage and never as a label; profile shown with uncertainty, state and history |
| T-ENE-16 | ENE-22, ENE-08 | Trips with a delayed SoC update after parking (drop only hours later); charging shortly after parking; window with a still provisional end anchor | End anchor only after the lag or at the next start of driving or charging; no charging start anchor from a provisional SoC; provisional windows not in learning, marked in the display; learned coefficients without systematic bias |
| T-LOG-01 | LOG-02, LOG-03 | Merge of different drivers, split of a corrected trip, vanished trip, manual trip with a later overlap | No lost commands; no double counting; conflict/orphan/undo traceable |
| T-LOG-02 | LOG-03, SEC-05 | Two simultaneous commands with the same revision; publication in between; lost acknowledgement | At most the admissible change; idempotent retry; no last-writer-wins |
| T-LOG-03 | ANA-01, LOG-01 | Paginated queries across publication and restore | Same revision or an explicit restart; no duplicate or missing rows |
| T-LOG-04 | LOG-01, LOG-02, SEC-05 | Responsive UI, installation/reload/removal, light/dark, bulk assignment, undo, manual trip; the R part with the owner's approval | No mandatory interaction; server-side authorization |
| T-STA-01 | STA-02, STA-03 | 90 of 100 km qualified plus an unbounded gap; only reference estimates | No claimed full coverage; no empirical delta |
| T-STA-02 | STA-03 to STA-05, ENE-07 | Synthetic data with identical consumption and a temperature-dependent model; non-comparable periods/models | No effect claims from model assumptions; coupled errors respected; unknowns visible |
| T-STA-03 | STA-01, STA-04, STA-05 | Calendar fixture: ISO week, DST, winter, leap year, partial month/YTD, missing bucket, n = 2/3/5 | Correct pooled mean and coverage; no future; real gaps; no zero imputation |
| T-STA-04 | STA-04, STA-05, LOG-01 | Previous year and n-year mean as bars/line | Identical filters; coverage and provenance visible; accessible table |
| T-DRV-01 | DRV-01, DRV-02 | Same patterns of different drivers, a new driver, few labels, drift | The baseline abstains; confirmed labels protected; metrics measured per driver |
| T-DRV-02 | DRV-03, GRD-03 | Offline, timeout, oversized/wrong response, redirect, unknown ID, prompt injection, model change | Recorder unchanged; no unauthorized communication or write action |
| T-GRD-01 | GRD-01 to GRD-06, QAS-01, QAS-04 | Real unattended own operation with representative use (R) | A missing driver, AI or cloud does not stop capture; update, restore of the database copy and correction path verified; no personal data in the repository |

## 22 Decisions

### 22.1 Owner decisions

F-01 to F-09 confirmed on 2026-12-11, F-10 to F-25 on 2026-12-12, F-26 to F-30 on 2026-12-13, F-31 on 2026-12-19, F-32 to F-47 on 2026-12-26, F-48 to F-74 on 2026-12-27, F-75 to F-90 on 2026-12-28, F-91 to F-97 on 2026-12-30. The alternatives that were offered stand in the implementation specifications.

| ID | Question | Decision | Affects |
|---|---|---|---|
| F-01 | Configuration model: one config entry per vehicle, or a hub with vehicle subentries? | Hub + subentries. Database, writer and fresh start depend on exactly one entry; the installation-wide status has a natural device. | ARC-02, OPS-04, SRC-01 |
| F-02 | Deliberate fresh start with an existing data set | Allowed in the config flow with confirmation; rename the old data set instead of deleting it | BAK-07 |
| F-03 | Limits for payload and queue | 4 KiB per observation, 10,000 items, 16 MiB in total; confirmed against the measured rates in the prototype (23.1) | PAR-03/04/05 |
| F-04 | Default and scope of optional sources | Vehicle sources: optional ones off, consents per vehicle. Context sources are selected at the hub (SRC-10). | SRC-06 |
| F-05 | Attributes that cannot be copied | Store the observation with an error flag instead of discarding it | CAP-03 |
| F-06 | Behaviour on untested Home Assistant versions | Continue with a passed self-check, single repair issue | SRC-09 |
| F-07 | Licence | MIT – fewest obligations, common for custom integrations. Code taken from Home Assistant Core keeps its Apache-2.0 notice. | 1.1 |
| F-08 | Throttling of unchanged reports of context sources | Yes: changes complete, unchanged reports at most every 5 min; vehicle roles unthrottled | SRC-12, PAR-23 |
| F-09 | Wallbox | Easee, included in Home Assistant, lifetime counter available. Vendor-neutral roles with the Easee profile as a default; one wallbox per installation | SRC-10, SRC-11, ENE-11 |
| F-10 | Repository and language | Public repository; everything in it in English, including this specification; user interface in English with a German localization; strictly no personal data in the repository | 1.1, GRD-06, SEC-06 |
| F-11 | Test environment | No separate Home Assistant instance. Tests in-process (P) and observation on the production installation as the reference installation (R) | 1.2, QAS-01, QAS-02, chapter 21 |
| F-12 | Deployments to the reference installation | Every installation, update and restart only with the owner's approval each time | QAS-06 |
| F-13 | Time of the first installation on the reference installation | Only after all 0.1 tests of place P have passed; from then on real recording, schema changes only as migrations | DBS-03, DBS-06, QAS-06, chapter 20 |
| F-14 | Private-data check in CI without the denylist secret | Fail on pushes, scheduled and manual runs and pull requests from this repository; only pull requests from forks, which get no secrets, run with the generic patterns and a notice | SEC-06, T-SEC-04, R-14 |
| F-15 | Phase order | The history import (0.1.x) starts during own operation, before `pilot_observation` has passed | Chapter 20, roadmap |
| F-16 | Historical positions from the MyŠkoda export | Start and end coordinates are kept with a consent of their own ("location including historical data"); addresses are always discarded | HIS-03, HIS-07 |
| F-17 | Import path for the MyŠkoda export | Upload in the UI with a preview and confirmation; no action with a file path | HIS-03, HIS-06 |
| F-18 | Scope and trigger of the Home Assistant history import | All bound roles within their consents; once on request in the hub options, repeatable without duplicates | HIS-05 |
| F-19 | Phase order: implement 0.2 before `pilot_observation` (PAR-22) has passed? | Implement in P now; re-check the parameters on R after `pilot_observation` and before the release (T-TRP-09); install only then | Roadmap, T-TRP-09 |
| F-20 | Unit of a detected trip | Leg: a movement section between two parkings of at least `park_min`. Journeys as in the app are a view for the logbook (0.4); the comparison with the app is done at journey level | TRP-09, TRP-14, ANA-06 |
| F-21 | May the times of a linked MyŠkoda trip narrow the boundaries of own movement sections? | Yes, only for an unambiguous link, marked with the basis `myskoda`; distances always from own odometer values | TRP-09, TRP-13 |
| F-22 | Do imported trips and imported history count in the known distance and the sensors? | Yes, with the source on every segment: the known distance starts at the oldest evidence of the vehicle, own or imported; gaps between the sources appear as unexplained distance | TRP-13, ANA-06, ANA-07 |
| F-23 | Which domain sensors in 0.2 (ANA-04: "per day/week/month/year/total where suitable") | Totals and the last trip, and in addition per day, week, month and year (against the recommendation to leave periods to 0.5) | ANA-06, ANA-07 |
| F-24 | Release charging segments in 0.2 although only one session has been observed? | Yes, with the unobserved values marked "unverified" in the mappings, after a read-only check on R of the home sessions recorded until then (at least three, at least one with unplugging) | TRP-11, TRP-12, T-TRP-09 |
| F-25 | Pilot reference for the validation (TRP-03) | The MyŠkoda export: the integration computes the comparison on R and shows rates in the diagnostics; the owner imports a fresh export after `pilot_observation` | TRP-14 |
| F-26 | Release 0.2.0 with runs that read the whole history? | No: only once a run reads a bounded range (D-39, ANA-05 scope); measured with the real reporting policy `all` (T-TRP-08) | ANA-05, T-TRP-08 |
| F-27 | Fewer than three home sessions with an unplugging by `pilot_observation`? | The check T-TRP-09 and the release wait until they are observed; charging is not released unchecked | F-24, T-TRP-09 |
| F-28 | A section whose start interval crosses a period boundary | It counts in the period of its upper start bound and is marked: its distance also appears in `uncertain_distance` and `uncertain_sections` of that period | ANA-07 |
| F-29 | A persistent odometer regression (instrument cluster replaced, another vehicle on the same entry) | A new chain of the same vehicle: the segment key contains the chain (D-38) | TRP-08, D-38 |
| F-30 | A persistently failing evaluation | A repair issue `evaluation_failed` with the reason code, removed by the next published run | ANA-05 |
| F-31 | An app time just outside the own boundary interval (pre-check of T-TRP-09: a start less than a minute after the departure report) | Allowed as a clock offset of up to `PAR-48 clock_offset`: narrowing and the boundary deviation of TRP-14 tolerate it; only beyond it a finding | TRP-13, TRP-14 |
| F-32 | The Easee wallbox never reports `unavailable`; an outage looks like an unchanged state and a home charge could get `site = elsewhere` | Solved before the release of 0.2.0: an optional role `wallbox_online`; `elsewhere` needs a provably observed wallbox, otherwise `unknown`; an outage raises the wallbox repair issue | SRC-11, OPS-02, TRP-07, TRP-11, TRP-12 |
| F-33 | Panel or card (LOG-01)? | A page of its own in the sidebar, built after the draft | LOG-06 |
| F-34 | Who sees it? | Administrators only for now; other users with the permissions of 0.4 | LOG-04, LOG-06 |
| F-35 | Languages | Code and base language English, localized to German; every text exists in both languages | LOG-07 |
| F-36 | Style of the texts | Simple and compact: labels instead of sentences, without a second meaning | LOG-07 |
| F-37 | Where does the battery capacity come from? | Entered per vehicle in its settings (usable capacity in kWh). Without it there are no energy values from the SoC; the first start after the update asks for it with a repair issue. **Consequence:** a new capacity changes all past energy values and makes a jump in Home Assistant's statistics; an ageing battery is not represented. | ENE-31 |
| F-38 | Which energy sensors? | Driving energy, charging energy and consumption, each in total and per day, week, month and year like the distance (F-23); at the hub the wallbox energy without a vehicle. **Consequence:** 15 more sensors per vehicle, 20 with F-44. | ANA-09 |
| F-39 | How is energy allocated to trips, and how is an uncertain value shown? | **Principle of the owner (2026-12-26):** the energy is distributed over the trips where that makes sense; a trip without a measurement of its own gets an interpolated value. Every value has its range and its method. Consumption per 100 km only from 5 km for a trip and 20 km for a period. If the display falls by less than 2 points over a whole run, or a charge cannot be separated, the trip shows an estimate from the trips around it, marked as such. **Consequence:** estimates never enter the balance or its sums; they stand beside them | ENE-27, ENE-30, ENE-32 |
| F-40 | To what does the energy belong that the vehicle shows only after parking? | To the trip before it. Standby loss is counted separately only as far as the data prove it. **Consequence:** after plugging in at once the display is not yet settled; the value of that trip then rests on the reported charging power, and it is marked | ENE-23, ENE-27 |
| F-41 | Trips from the MyŠkoda export and before gaps in the recording: charging in between cannot be excluded | A value is shown if the SoC did not rise in between, marked as an assumption. Otherwise only a lower bound. **Consequence:** all values from the MyŠkoda export are only assumed. | ENE-25 |
| F-42 | How strict are the tests? | The rules of T-QAS-04: a test for every rule, cases at every limit, and a sample of injected faults before each release. They stand in `AGENTS.md` for all later stages. No target for line coverage | T-QAS-04 |
| F-43 | Does a trip have a fixed share of energy besides the one per km? | **Yes, as agreed with the owner:** energy = a + b · distance, and a grows in the cold. The start value of a is 0.2 kWh plus 0.02 kWh per degree below 15 °C; it follows the vehicle's own trips month by month. A journey from the MyŠkoda export with stops counts as two starts. b always comes from the energy to be distributed. The temperature comes from the sensors chosen in the hub options. **Consequence:** short trips get more and long ones less than by distance alone, more so in winter; the sum of a run stays the same, a day can shift if midnight lies inside a run. | ENE-27.2, ENE-32, ENE-33 |
| F-44 | Is the energy lost while parked shown separately? | **Yes, in 0.3.0:** as a value of its own with its range, in total and per day, week, month and year, climate control while parked included. The expected 2 W stay; the real value, also over the temperature, is learned in stage E. **Consequence:** the range is wide, and energy that climate control took while parked mostly counts to the trips until then. | ENE-34, ANA-09 |
| F-45 | How is the uncertainty of a value written? | As words with both bounds: "between 40.1 and 43.2 kWh". | LOG-11 |
| F-46 | How do values and estimates of a trip differ? | A value is "approx. 2.5 kWh", like the times on the page, because it is allocated and not measured (ENE-27.4). An estimate is "approx. 7.3 kWh estimated", never without that word, with the reason why there is no value in the opened row. In the overview the estimate stands beside the sum and is not added to it. **Consequence:** the estimates of the rows do not add up to that of the overview, because a trip with a change of the display that is too small shows an estimate, but counts in the sum with its allocated value (ENE-27.3) | LOG-11, LOG-12, LOG-13 |
| F-47 | A chart of the energy or consumption per day? | Not in this stage. On many days the car drives too little for a consumption (less than 20 km), and energy belongs to several days at once. Charts for energy come with the statistics (stage J, 0.5.x). | LOG-12 |
| F-48 | Does the user enter data sheet values (rated consumption, heat pump, charging power)? | **No.** The only entry stays the battery capacity. **Consequence:** in the first weeks general start values apply; the energy per start needs a winter. | ENE-35 |
| F-49 | How is the consumption found? | **Principle of the owner (2026-12-27):** the energy between two charges is the sum of a(T) + b · distance over its trips; a(T) and b are found over many sections from the SoC. They are common to all trips, because values of its own for each trip cannot be determined. **Consequence:** the relation describes the usual consumption, not the reasons of a single trip. Driving time, speed and a share per km that depends on the temperature are examined again after a recorded winter | ENE-35, ENE-37 |
| F-50 | Is the standby consumption learned, also over the temperature (announced with F-44)? | **No.** With a battery level in whole percent it cannot be seen for this vehicle. The expected 2 W and the standby consumption of 0.3.0 with its range stay. | ENE-34 (unchanged) |
| F-51 | Which new sensors? | Two per vehicle: base consumption and charging efficiency. The energy per start is an attribute. | ANA-10 |
| F-52 | How is a changed consumption reported? | As attributes of the sensor of the base consumption, and on the page with stage F. No repair issue: a change of tyres is not a fault. **Consequence:** until stage F only those see it who look at the sensor or use it in an automation; in rare cases a very cold season is reported as a change. | ENE-36, ANA-10 |
| F-53 | Where does the model stand? | **In an area of its own, "Vehicle"**, between charging and data quality, without the filter for the period. | LOG-18 |
| F-54 | How is the influence of temperature and distance shown? | **As a chart of the usual consumption over the temperature, one line each for trips of 5, 10 and 30 km**, with a table like the other chart. **Consequence:** it appears only after the vehicle has been driven in the cold, and shows only the effect of the start. A higher consumption per km in the cold or with air conditioning is not in the model (F-49); if there is one, long trips in the cold are shown too low. | LOG-18.7 |
| F-55 | Where does a changed consumption appear? | **In the area "Vehicle", and for 60 days after its detection also at the top of the overview.** No notification and no repair issue (F-52). **Consequence:** a false report is just as visible. Simulated, they concern less than 1 % to about 4 % of the vehicles within two years, with strong shared influences such as weather up to 26 %; a loss of capacity looks the same. | LOG-18.6, LOG-19.3 |
| F-56 | Does a trip show what is usual? | **In the opened row, beside its own energy, from 5 km on**, without a mark or a judgement: a single trip deviates by about 30 % for reasons the model does not know. **Consequence:** the energy of a trip is distributed with the same model, so trips look more usual than they were, short ones most of all. | LOG-19.1 |
| F-57 | Who may enter and correct? | **Administrators only**, as for reading. This narrows F-34, which announced rights for other users with 0.4. **Consequence:** another person cannot assign their own trips. | SEC-07 |
| F-58 | What is a driver? | **A name of its own, entered in the integration**, without a link to a Home Assistant person or user. **Consequence:** nobody is assigned automatically. The name appears only in the logbook, never in sensors or diagnostics. | LOG-21 |
| F-59 | Default driver and reminders? | **Neither.** A trip without an entry stays "not assigned"; many trips can be assigned in one step. **Consequence:** such a step can only be undone as a whole, and no longer once one of its trips was changed. Suggestions are the optional stage K. | LOG-23 |
| F-60 | Split and join trips? | **Split only.** The parts have distance and driver; the energy stays with the whole trip. **Consequence:** two recorded trips cannot be shown as one. | LOG-25 |
| F-61 | What can a manual trip be? | **An explanation of unexplained distance**: part or all of it, with times. **Consequence:** the known distance never changes and nothing counts twice, but a trip outside the recorded odometer values cannot be entered. If the trip is recorded later after all, for example by an import, the recorded one replaces it. | LOG-26 |
| F-62 | Do corrections change existing sensors and sums? | **No**, except energy after a receipt, a wallbox link or a tyre change. Splitting, hiding and manual trips change only the logbook. **Consequence:** the number of trips in the logbook can differ from the sensor. | LOG-20.5, ANA-11 |
| F-63 | What does a tyre change do? | **Winter tyres get a consumption of their own** (section 1 of `spec-0.4.md`). **Consequence:** every change must be entered, otherwise the model mixes both, as today, and can report a changed consumption. The base consumption jumps on the day of the change. After the very first change it is unknown for one to two months, until enough trips on the new tyres exist; from the second year on both are known. Software update and workshop visit are only notes beside a detected change. | ENE-39 |
| F-64 | What does the energy from a receipt do? | **It narrows the energy of a charge that was found**, like the wallbox. If it contradicts the SoC, it is shown but not used. **Consequence:** a charge that was not found cannot be entered, and for several stops inside one app journey the sum of all receipts is needed. | ENE-40 |
| F-65 | From when do trips count as "not assigned"? | **From the earliest trip with a driver on.** Without an entry the sensors stay unknown. **Consequence:** whoever assigns one trip from years ago gets all later ones as open. | ANA-11 |
| F-66 | What happens if a new evaluation merges trips of different drivers? | **The merged trip shows "several drivers" and counts as not assigned**; all entries are kept, and a split settles it. This happens only when an import adds or replaces evidence. | LOG-23.3 |
| F-67 | Show several trips as one journey, as the app does? | **Not now.** F-20 planned this view for the logbook; own trips end at every parking of half an hour, and shorter pauses do not separate them. | – |
| F-68 | Where does the logbook stand? | **In the area "Trips"**: one list, with driver and entries at the trips. **Consequence:** the list shows the entries, so its trips can be split or hidden and differ in number from the overview (F-62). | LOG-32 |
| F-69 | Where do drivers and earlier entries stand? | **In a sixth area "Entries"**: what needs a look, the drivers, all entries with undo. Receipts and wallbox are entered at the charge, tyre changes and other events in the area "Vehicle". **Consequence:** the statistics of 0.5 will be the seventh area; on a phone the row of areas scrolls. An entry for several trips of which only some no longer exist stays listed; it can only be undone as a whole under "All entries". | LOG-36, LOG-37 |
| F-70 | How is something entered? | **In the opened row, without a separate window.** A tap on a driver stores at once; everything with an input has "Save". After each entry "Undo" stands at the lower edge. **Consequence:** a wrong tap is stored, but undone with one more. While an input is open, the page does not refresh; leaving the area with "Back" or closing the page loses its text. | LOG-31, LOG-32 |
| F-71 | How are many trips assigned? | **"Select" shows a box at every trip, and "All without driver" takes all such trips of the period**, at most 500 at once. Trips with one or several drivers are never taken by it, only by ticking them singly. **Consequence:** the step can only be undone as a whole, and no longer once one of its trips was changed (F-59). A long history takes one step per 500 trips and at least one per year, the longest period. | LOG-33 |
| F-72 | When does a trip say "No driver"? | **Only while there is an active driver.** Whoever keeps no logbook sees no more than today. | LOG-32.2 |
| F-73 | How visible are hidden trips? | **They are missing from the list; the day says "1 hidden · 12 km".** A switch shows them, marked, with "Show again". Sums keep them (LOG-27.3). | LOG-32.5 |
| F-74 | Are wallbox sessions without a charge shown? | **Only on request**, by a switch in "Charging". With a second car at the wallbox they would otherwise fill the list. **Consequence:** with a second Škoda in the integration, a session linked to it is not listed for the first one; it has to be released there first. | LOG-35.4 |
| F-75 | Which consumption is compared? | **The one with parking**: all energy taken from the battery per 100 km. It is observed, except at the ends of the period, and has the smaller range. The driving consumption of the overview stands beside it. **Consequence:** two consumptions with different numbers; the one with parking is higher, most of all if the car stands a lot. Both use the capacity entered today for all years, so an ageing battery looks like a higher consumption (F-37). | STA-08 |
| F-76 | From when on is a consumption compared? | **From 80 % of the distance with energy on**, otherwise the reason is named. **Consequence:** periods with long journeys from the app export often have no comparison of the consumption, whole years as well. The distance is always compared if the recording covers the period. Own recording has the battery level before and after public charges and does not have this gap. | STA-09 |
| F-77 | Which periods? | **Week, month, quarter, season, year, all years, and from–to.** Seasons are whole months; winter 2027 is December 2026 to February 2027. "The last twelve months" is a from–to. | STA-06 |
| F-78 | How is a running period compared? | **With the same part of the earlier years**, up to the time of the last mileage the vehicle has reported: the same date and time, for a week the same weekday and time. **Consequence:** in a leap year the current side has one day more from March on. | STA-10 |
| F-79 | Which filters? | **Driver and length of the trip** (below 10, 10 to 50, from 50 km), one at a time. Instead of filters for data quality and source of the temperature (STA-01), each figure says how much of it is imported, assumed or without energy. | STA-11 |
| F-80 | What is shown per driver? | **Distance, number of trips, driving energy and driving consumption.** No ranking and no computed difference between drivers. **Consequence:** differences look smaller than they are (section 1 of `spec-0.5.md`). | STA-11 |
| F-81 | New sensors? | **None.** Comparisons are shown on the page; sensors for distance, energy and consumption per period exist. | – |
| F-82 | When is a difference called certain? | **Only if the two ranges do not overlap and no energy rests on the assumption that nothing was charged in between.** The difference itself is shown whenever both sides can be compared. **Consequence:** for the consumption this is rare (section 1 of `spec-0.5.md`), and never the case with the app export; for the distance it is usual. | STA-10.8 |
| F-83 | Where do the statistics stand? | **In a seventh area "Statistics" between "Charging" and "Vehicle"**, with its own period. The overview stays as it is. **Consequence:** the row of areas scrolls on a phone, as announced with F-69. | LOG-38 |
| F-84 | What is shown first? | **The current year with its months, compared with the same part of the last year.** A year evens out weather and holidays the most. **Consequence:** in the first days of January the page is nearly empty, and years with long journeys from the app export often have a comparison of the distance only (F-76). | LOG-38.3 |
| F-85 | Which figures stand large at the top? | **Distance, consumption with parking, energy used, energy into the battery**, each with the difference to the last year and to the mean. All others stand below. **Consequence:** against years from the app export often only the distance has a comparison; a single public charge in it is enough to exclude the energy into the battery. With own recording on both sides all four have one. | LOG-39 |
| F-86 | How are readings and modelled figures separated? | **As two cards one below the other**: "From readings" and "Distributed by the model", each with one sentence on what it rests on. **Consequence:** two consumptions on one page, "with parking" and "while driving", each in its own card. | LOG-41 |
| F-87 | How is a difference shown that is not certain? | **With its value and the word "uncertain"**, in the same colour. No difference is coloured green or red: more distance is neither good nor bad. **Consequence:** most differences of the consumption say "uncertain". | LOG-39.3 |
| F-88 | What does the chart show if one side cannot be compared? | **Only the bar of the period itself**, without the year before and without the mean; the table and the short text at the bar name the reason. **Consequence:** the chart has gaps although values are known. | LOG-40.4 |
| F-89 | Is a mean of earlier years shown for single days? | **No**, only from months on; days are set against the same day of the last year. **Consequence:** the mean of a week or month stands in the tiles only. | LOG-40.5 |
| F-90 | Do the numbered rules, schemas and test cases of the releases move into this document? | **No**, they stay in the implementation specifications. **Consequence:** this document stays readable; for the details of a function the implementation specification named in its chapter has to be read as well. | Chapter 0 |
| F-91 | Which speed are consumptions converted to? | **110 km/h, fixed**, as the reference consumption of ABRP | ENE-43 |
| F-92 | Is the temperature converted as well? | **No.** **Consequence:** the converted value is higher in winter than the reference of ABRP, which holds for mild weather without wind. | ENE-43 |
| F-93 | From which distance on? | **50 km.** Below it the speed improved nothing in the trial. | ENE-43.1 |
| F-94 | Do trips from the app export get a converted value? | **No**, because only their average speed is known. **Consequence:** two years can be compared only if both were recorded by this integration. | ENE-43.1, STA-13 |
| F-95 | Does the speed change how energy is distributed over trips? | **No**, and no existing value changes. | ENE-43.6 |
| F-96 | Is the additional consumption by speed learned at once? | **Not yet.** At first 10 ± 3 kWh/100 km for each (100 km/h)² applies to every vehicle. **Consequence:** trips far from 110 km/h have a wide range. | PAR-118 |
| F-97 | Where is the converted consumption shown? | **In the opened trip and in the statistics**, there also per driver. Neither in the closed row nor in the overview, and no sensor. | LOG-43, LOG-44 |

### 22.2 Open questions

None at present.

### 22.3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-01 | Times as INTEGER µs UTC | Compact, sortable, lossless |
| D-02 | `STRICT` tables, CHECK constraints, `application_id` | Type safety in the database; recognition of foreign files |
| D-03 | `PRAGMA quick_check` at every start in the writer thread | Detect damage early without loading the event loop |
| D-04 | Role key = (entity domain, source key); the source key is the part of the `unique_id` after the first underscore; `translation_key` is not used; the `unique_id` is never stored (revised in 3.0) | Verified on 2026.12.2: `translation_key` is missing for `lock` and `parking_position` and differs for the ranges; `air_conditioning` exists in two domains; the `unique_id` contains the VIN |
| D-05 | Separate control channel; level-triggered pause | Control works with a full queue; no late pause from races |
| D-06 | Ordinal on receipt | Losses within a session provable without extra bookkeeping |
| D-07 | Coverage from sessions; `gap` only for losses and unclean ends | No gap noise from orderly restarts |
| D-08 | Isolation of unwritable single observations | One bad record does not stop months of recording |
| D-09 | No external dependencies; `after_dependencies: skoda` | Less update risk; ordered start |
| D-10 | Defined states and priorities for both status entities | Unambiguous automations and tests |
| D-11 | Writer as a daemon thread, join through an executor with a timeout | No hang on Home Assistant stop, no blocking of the loop |
| D-12 | Context sources once at the hub instead of a fan-out per vehicle | No double wallbox energy with two vehicles; assignment is evaluation, not capture |
| D-13 | Vendor-neutral wallbox roles through device class and unit | Works with any wallbox integration without vendor code |
| D-14 | Easee profile only as a default for the roles; energy per session from the session energy, total counter as a check | Convenient setup without vendor logic in the core; a delayed total counter does not distort time boundaries |
| D-15 | Small linear and quadratic programs per window; the solver is chosen before 0.3 (R-09) (replaced by D-51: closed form, no solver) | Few variables per window; no dependency risk for Home Assistant |
| D-16 | Variance proportional to the expected energy | B1 is an exact special case of B3; seamless fallback |
| D-17 | Interval-censored, robust loss function with regularization towards the B1 prior (replaced for the released model by ENE-35: least squares) | Uses rounded SoC data without false precision; stable with little data |
| D-18 | Learning in SoC percent instead of kWh (replaced by D-62: kWh) | Independent of the capacity assumption; ageing visible as drift |
| D-19 | Weighted batch re-estimation with a half-life instead of an online filter (replaced by D-61 and D-63: one model per month from a window of one year) | Reproducible (ANA-03), versionable, easy to check |
| D-20 | Imported trips in tables of their own instead of as Home Assistant observations | Trip records are composite entries; the observation table stays reserved for Home Assistant messages |
| D-21 | Test helpers from `pytest-homeassistant`, the package Home Assistant Core builds from `packages/pytest-homeassistant` of the Core repository and publishes with each release; pinned to exactly the Core version under test (QAS-07); never installed together with `pytest-homeassistant-custom-component`. Fallback if a release is missing or late: wait (normally it appears together with Core) and test on the previous pin meanwhile; if it stays missing, install it from the archive of the Core tag (`https://github.com/home-assistant/core/archive/refs/tags/<version>.tar.gz#subdirectory=packages/pytest-homeassistant`) with `homeassistant` pinned separately; only if Core stops providing it, generate the helpers from the Core tag with a repository script (revised in 3.1) | Same source, version and Apache-2.0 licence as Core; one release for every Core release including betas and patches since 2026.11.0b4, uploaded in the same publish job; no generator to maintain. `pytest-homeassistant-custom-component` still ended at 0.13.375 (Home Assistant 2026.10.4) on 2026-12-12. The fallback from the tag archive was verified with 2026.12.2 (23.1) |
| D-22 | Compact schema: integer session key in observations, unit only in the binding, no vehicle capture time columns | Smaller rows and indexes for a data set that is never truncated (R-05); no source provides a capture time (verified on 2026.12.2); a column is added by migration when one does |
| D-23 | The recorder stores wallbox status values as raw text; their interpretation (connected, charging) is a versioned mapping in the evaluation | The Easee integration has 24 status values, not 6; mappings change with vendor versions, raw data does not |
| D-24 | No pseudo role for the config entry state of the source integration; its state is monitored (OPS-01/02) and outages are recorded as gaps with the cause `source_outage` | No observation without an entity; entities become `unavailable` anyway when their entry is not loaded |
| D-25 | Nothing but the writer opens the live `observations.db`; no access over a network share | SQLite locking is unreliable on network file systems; a reader can roll back a hot journal |
| D-26 | Support matrix per Home Assistant minor version | Monthly minor releases are tested by contract tests; patch releases do not raise repair issues |
| D-27 | The start snapshot waits for the config entries of all bound sources | The wallbox and temperature integrations may load after the Škoda integration |
| D-28 | Home Assistant history is read only through the service `recorder.get_history`, called by the integration with a response | Named in HIS-01 and documented; truncation is detected by Home Assistant itself. It is not a call to a vehicle or wallbox entity (GRD-03). The Python history functions of the recorder are not a documented interface |
| D-29 | Imported Home Assistant states go into a table of their own (`imported_state`), not into `observation` | An observation is identified by its capture ID (session, ordinal; CAP-06), which an imported state does not have; the provenance stays visible in the table itself (HIS-02) |
| D-30 | The binding epoch of a historical state is proven by the entity registry entry of the binding: only states not older than the entry's `created_at` are imported | The recorder follows registry renames of an entity ID, but a deleted and recreated entity may leave history of another entity under the same ID (alias only with a proven epoch, HIS-02) |
| D-31 | A MyŠkoda row without a start odometer value is not imported and is counted as incomplete | The trip identity (vehicle, start time, start odometer) is not complete; deriving the value from end odometer and distance would be an interpretation |
| D-32 | Release 0.1.1, not 0.2.0 | Chapter 20 planned the history import as 0.1.x; the schema change is recorded by `user_version`, not by the version number |
| D-33 | The evaluation reads only through the writer: read jobs of at most `PAR-45 eval_page_rows` rows each (`Writer.query`). It computes in an executor job and publishes through one writer transaction. No second connection | D-25 and DBS-09 allow nothing but the writer to open the file; a reader in `journal_mode=DELETE` would block commits (ARC-01: short paginated reads) |
| D-34 | Evaluation tables live in `observations.db` (schema 3); they are replaceable and may be dropped and rebuilt by a later migration | ARC-01: one primary database; no measured need for a second one (T-ARC-03 not needed) |
| D-35 | The restore generation is a counter in `meta` (`generation`), raised by the migration to schema 3, by the documented offline deletion and by a rebuild request. A restore needs no detection | The evaluation tables are restored together with their inputs, so a restored file is consistent; sensors are always derived from the published tables at start |
| D-36 | One run evaluates all vehicles and the wallbox together | Linking a wallbox session needs the charging segments of all vehicles (ENE-11) |
| D-37 | Movement evidence is the mileage alone; departure evidence is a change of range or SoC before the first mileage change; charging and a connected cable are parking evidence. Lock, doors, windows, trunk, bonnet, lights, climate and tracker are not used in 0.2 | Section 1 of `spec-0.2.md`: the activity roles showed no signal around trips; the tracker has no real data yet; zone names are sensitive |
| D-38 | A movement or unallocated segment is identified by (vehicle, unit, chain, odometer start value); a charging segment or wallbox session by its first evidence (sequence or import ID) | Odometer ranges of one chain are disjoint, so the key is stable across recalculations with unchanged evidence (T-ANA-03, later LOG-03); a persistent regression starts a new chain (F-29), imported MyŠkoda segments form the chain `myskoda` |
| D-39 | Incremental runs recompute only the tail after the consolidation point; late inputs mark a range invalid, which a rebuild recomputes in bounded read jobs. Runs pause while an import runs | TRP-03: bounded recalculation windows; an import commits window by window and would otherwise discard every run |
| D-40 | The vehicle charging state is interpreted by a versioned mapping like the wallbox status (D-23) | The enum may gain values with the Škoda integration (R-02); raw values stay unchanged |
| D-41 | 0.2 links wallbox sessions to vehicle charging segments and uses the link for boundaries only; `W` and its assignment are 0.3 | TRP-04 needs the refinement now; ENE-11 is part of the energy release |
| D-42 | The public charging stops of a MyŠkoda trip become one imported charging segment per trip, with stop count and SoC gain and the trip interval as open boundaries | The export carries only the count and the summed gain; single stops are unknown (HIS-03) |
| D-43 | Logs, diagnostics and repair issues of the evaluation contain only counts, rates, states and reason codes; no times, distances, odometer or SoC values | SEC-01; diagnostics are attached to public issues (GRD-06) |
| D-44 | Plain JavaScript modules and CSS in `custom_components/skoda_analytics/frontend/`, no framework, no bundler, no package manager | LOG-01: no build and no external assets; what is in the repository is what runs |
| D-45 | The page uses only the documented properties of a custom panel (`hass`, `narrow`, `route`, `panel`), the theme's CSS variables with fallbacks, and the event `hass-toggle-menu`; no internal elements such as `ha-card` | Internal elements change with the monthly releases (R-10) |
| D-46 | The interface is optional for the recorder: `frontend`, `http`, `panel_custom` and `websocket_api` are `after_dependencies`, which only order the set-up; the set-up checks that `frontend` and `http` are running; if one is missing or the registration fails, a warning is logged and recording continues | GRD-01: recording must not depend on the interface |
| D-47 | A revision is an opaque string of a random token per runtime start, the published run and the time zone | Run numbers can repeat after a restore; the token makes a restart explicit (T-LOG-03) |
| D-48 | Texts live in `strings.json` and `translations/` under `config_panel` | One source for all texts and the fallback of Home Assistant (section 1 of `spec-0.2.x.md`) |
| D-49 | Lists are paged by whole days, not by rows | A day's distance and strip are complete on one page; no ties in the order |
| D-50 | Live state from memory, content from the database | The page must explain a pause or a stopped writer, when the database cannot be read |
| D-51 | R-09 is decided: closed-form arithmetic in pure Python; no solver, no `numpy` | The anchors of a vehicle form a chain in time, and the items between two neighbouring anchors only add up. On such a chain the ranges of ENE-13 follow exactly from one forward and one backward pass (ENE-26); two independent enumerations of random chains agree |
| D-52 | The point value is the exact minimum of Σ u²/w under all bands and all item limits (ENE-27). The same method gives B3 of stage E: only the weights change | Each item has the value clip(w · k, lower limit, upper limit) with a common factor k that changes only where a band holds. Tried on thousands of random chains: no feasible exchange improves the result; B1 and B3 of ENE-14 are reproduced. The shortest path through the bands of draft 0.1 ignored the item limits and put impossible energy into parkings |
| D-53 | Computation in SoC percentage points; kWh limits (PAR-55 to PAR-58, P · Δt, wallbox) are converted to points with the capacity | The displayed SoC is the measurement (D-18). Ranges depend on the capacity through these limits, so a new capacity recomputes everything |
| D-54 | Energy values are not stored. They are a pure function of the published evaluation rows and the capacity, computed with each publication and at the start, and kept in memory | A later charge can change an earlier value, far beyond the scope of a bounded run. 3,000 trips with regular charges took about 0.1 s; the time grows with the square of the trips between two charges (1,500 without any charge: 4 s), hence the executor. No second publication, no stale rows |
| D-55 | The additional evidence is stored in the existing JSON column `evidence` of `segment`, `charging_segment` and `wallbox_session`. The schema stays at 3 | A changed algorithm version already rebuilds everything (ANA-05), and going back to 0.2.x does the same. Stage E brings schema 4 with the parameter revisions |
| D-56 | Energy conflicts are part of the computed result, not rows of `finding` | The CHECK of `finding.kind` would need a schema change; a conflict follows from the same rows |
| D-57 | Only the ratio of a to b, the **start distance** in km, enters the allocation: the weight of a trip is distance + start distance | With fixed ends, minimizing Σ u²/w gives the same result for w and for any multiple of it (D-52). Tried on an export of real trips with hourly outdoor temperatures, in the order of time and with the SoC between the trips hidden: the error for trips under 5 km fell by about half, below 8 °C, on few trips, to about a sixth; the squared error over all trips fell by 1 to 7 % depending on the measure, which is not proven. The cold share of a was clearly proven (more than four standard errors). A share per km that depends on the temperature (a + b · d + c(T) · d, proposed by the owner) explains less than the cold share of a, is not distinguishable from 0 beside it and improves no allocation; the general level of a cold season is in b anyway, which comes from the energy to be distributed. A free fit without start values was worse on small data. The app joins legs with stops between them into one journey: counting such a journey as two starts lowered the squared error when distributing by about 4 %, clearly different from 0 over all data; on later data held back the direction was the same, but not proven by them alone |
| D-58 | The API gets only values that the energy computation already has: the state of the energy, the energy of the last trip and the two wallbox sums of the installation | The page must be able to say why there is no energy; the sums exist only as a sensor so far |
| D-59 | Energies, consumption and bounds always have one decimal place, shares and efficiency none | "52.0" next to "41.3" reads as equally exact; a second decimal place would suggest an accuracy that no value has |
| D-60 | The range is always taken from the answer, never derived from flags or from the value | The bounds are exact (ENE-26.3) and not symmetrical |
| D-61 | The model of a month is a pure function of the published rows, the capacity and the temperatures, like all energy (D-54). There are no stored parameter revisions and no schema 4 | It uses only sections that ended before the month, so every earlier state can be computed again. It changes only with a new month or changed data. A stored revision could contradict the rows it came from |
| D-62 | Learning stays in kWh with the entered capacity | One capacity for the whole data set (F-37) makes both units equal up to a factor. The start values are energies, so a new capacity can slightly change states and reports |
| D-63 | No down-weighting by age; the window PAR-88 and the begin of a detected change limit the basis | A window of a year always contains each season once, which the energy per start in the cold needs |
| D-64 | The rounding belongs to a reading, not to a drop: neighbouring intervals share it with opposite sign | Only then does the sum of a section have the small error it really has. The covariance is tridiagonal; the fit stays in closed form and needs one pass per section |
| D-65 | A change is looked for in the sums of the sections, not in single trips | The sums are independent of each other and the rounding nearly disappears in them. Tried: at the same rate of false reports much more is found, also a decrease |
| D-66 | No running comparison of the distribution with one by distance (ENE-16) | A vehicle without an energy per start gets a ≈ 0 and g ≈ 0 from the fit, and the distribution is then one by distance. A switch between both changed back and forth in simulations and made estimates wrong. Any further term still needs the proof of ENE-16 before it is built |
| D-67 | The range of a coefficient and of the size of a change is the value ± twice the uncertainty, written "probably between … and …". The API delivers it. If both bounds are written alike, there is no range | Unlike the ranges of energies, which are exact limits, it is statistical and holds in about 95 % of the cases. One standard error, as in the attributes of the sensor, would be left by the truth in about a third |
| D-68 | A coefficient that is `uncertain` has no number on the page | The sensor has none either (ANA-10.1). The number would mostly be the start value |
| D-69 | Curve, limits and minimum numbers come from the API; the page contains none of them, except how many months it draws (PAR-98) and the conversion of `cold` to 10 °C (LOG-18.4) | One place for the formula and the parameters; the page computes nothing (LOG-11) |
| D-70 | The curve covers only temperatures at which the vehicle was driven, and has no range | Outside of them the straight line is an assumption. The uncertainty stands at the coefficients; three overlapping bands would hide the lines |
| D-71 | Energies per start have two decimal places, and the increase in the cold is given per 10 °C | One decimal place would show most of them as 0.0 or 0.1 (exception to D-59); per °C even two would hide the range |
| D-72 | A change is not marked in the chart over the months | The months follow a change only after it was detected and the basis began anew. A mark at its begin would stand before a step that comes months later |
| D-73 | The log of the commands is the only stored truth. The state of the corrections is folded from it and kept in memory | A stored state could contradict the log. ANA-02 asks for versions with entry time; the log has them by itself |
| D-74 | Corrections lie over the published rows when these are read or the energy is computed. The evaluation does not know them | The evaluation stays replaceable (D-34) and gives the same rows with and without corrections. An energy entry needs only the recomputation that a new capacity already uses (ENE-31.3) |
| D-75 | An entry for a trip belongs to an interval of the odometer with its times, not to a row or a key as D-38 intended for LOG-03 | Section 1 of `spec-0.4.md`. Split and merge on recalculation need no special case: the entry stays on its kilometres |
| D-76 | The expected state is the number of the last command on the same field of the same row, not the revision of the read API | The revision changes with every run, at least every PAR-47; every entry would then fail for no reason |
| D-77 | Names of drivers are not in the log and have no history | A name is the only personal data here that can be renamed or deleted; one place is enough to do it (SEC-04) |
| D-78 | The logbook is a new read command; `trips` and `charges` keep their answers | The page of 0.3.3 keeps working unchanged until stage H |
| D-79 | The energy of a split trip is not distributed to its parts | A distribution would be an estimate beside a value (ENE-27). For statistics per driver, stage I decides |
| D-80 | The answer to a repeated command contains only what is stored: its number and new IDs, not the state of the rows | The rows can have changed since, and their opaque names do not survive a restart. The page reads them again anyway |
| D-81 | A receipt is always energy delivered by the station. "Battery" as a place of measurement (ENE-09) is not offered | Receipts show nothing else, and a value from the car's display uses the car's own capacity |
| D-82 | Whether an entry belongs to a row is decided by distance first and by time where at most 1 km is in question | Distance alone gives the driver of a trip of 1 km to its neighbour as soon as a boundary moves; time alone fails with uncertain times |
| D-83 | The page uses `logbook` instead of `trips` and `charge_entries` instead of `charges`; the two old commands are removed | Two answers for one list would have to be kept equal; nothing else uses them |
| D-84 | Limits, possible times and places, and charges that can be linked come from the API | One place for the rules (as D-69). The page contains no limits of its own; it refuses what lies beyond those delivered, everything else the server decides |
| D-85 | Only one input is open at a time, and while it is, the page does not refresh | Section 1 of `spec-0.4.x.md`. What has changed meanwhile the server notices at saving (LOG-24); so an input needs no rule for every change under it |
| D-86 | The page has its own version as a constant; a test compares it with `manifest.json` | Only so can new files notice an old program (section 1 of `spec-0.4.x.md`) |
| D-87 | The ID of a command is made with `crypto.getRandomValues` | Section 1 of `spec-0.4.x.md` |
| D-88 | "Undo" has no time limit | A message that vanishes by itself cannot be reached by everybody (keyboard, screen reader) |
| D-89 | A conflict is shown after the attempt, not before | A preview would need a request with every input and could be outdated the next moment |
| D-90 | Everything is computed from the published run when it is asked for. Nothing is stored | One run is computed with one version of the evaluation and of the energy. No year is therefore computed by another model than the others (STA-05), and a correction or import acts on all years at once |
| D-91 | The rows are read in one job of the writer thread; the sums are computed outside of it | Section 1 of `spec-0.5.md`: recording must not wait for statistics |
| D-92 | Two commands: one period with all figures, and one figure for all parts of a period | The page draws one figure at a time. All figures of 31 days in eleven years would be a large answer |
| D-93 | The range of a sum adds the worst cases; no error is averaged away | STA-03: neighbouring periods share a battery level, so their errors are not independent |
| D-94 | Whether a difference is certain is decided by the ranges, not by a statistical test | The ranges hold always (ENE-26.3), except where a charge was only assumed absent (STA-10.8); a test would need an assumption about the errors |
| D-95 | A parking is divided at the ends of a period as the standby energy is (ENE-34.2) | The energy taken from the battery is then exactly driving, unexplained and standby energy together. If it went to the trip before it, weeks of parking would count in the week of that trip |
| D-96 | A period is compared as far as the odometer is known, not up to now | One rule for a running period, a sleeping vehicle and a source that has fallen silent |
| D-97 | The API adds the dates of the period before and after, the drivers and the distance that cannot be assigned; nothing else of 0.5.0 changes | One place for the calendar, the names and the assignment (section 1 of `spec-0.5.x.md`) |
| D-98 | One list selects either a driver or a length | STA-11.1 allows one filter at a time; so two cannot be chosen at all |
| D-99 | The mean is a short dashed line at each bar, not one line through the chart | Section 1 of `spec-0.5.x.md` |
| D-100 | The period has the colour of its kind (LOG-09: trips, charging), the year before the neutral grey of the page | The data colours are fixed and checked; the past stands back |
| D-101 | A range from–to is entered in the input of LOG-31, but nothing is stored | It keeps typed dates and the focus |
| D-102 | For another speed only the difference in drag is added; the consumption is not multiplied by a ratio | Rolling, heating and electronics do not grow with the square of the speed (section 3 of `spec-0.6.md`) |
| D-103 | The evaluation stores the mileage readings of a trip, not a speed | `evidence.energy` contains measured values only (ANA-08.1); another parameter then needs no new evaluation |
| D-104 | The uncertainties of energy, speed and drag are added as squares, those of the speed of several trips plainly | The first three are independent; the speeds of the trips of one vehicle have the same upload interval and the same roads |
| D-105 | The share of the converted consumption refers to the trips from 50 km on | Short trips can never have a value |

## 23 Status and risks

### 23.1 Verified facts (2026-12-12)

Checked against the source code of Home Assistant Core 2026.12.2 and, read-only through the API, on the reference installation; the phase 0 facts also against PyPI, the Core repository at tag 2026.12.2, the CI runs and the files of this repository.

- **Reference installation:** Home Assistant OS 18.4, Core 2026.12.2, Python 3.14.10, SQLite 3.53.4. Automatic backups that include the configuration directory are set up. The recorder keeps 14 days of history.
- **Škoda integration (`skoda`, Core, quality scale bronze):** `cloud_polling` every 5 minutes with one API request per poll; documented quota 20 requests per hour per VIN, shared by all instances using the same API key (R-03). One config entry and one device per VIN. `unique_id` = `<VIN>_<key>`. Entities of the reference vehicle: 10 sensors (incl. `licence_plate`), 8 binary sensors, `climate`, `device_tracker`, `number`, `switch` – see SRC-05. Not created for the reference vehicle: `fuel_level`, `remaining_range`, auxiliary heating, `sunroof`. No vehicle capture time per value. The integration offers actions (charging, charge limit, climate); the recorder never calls them (GRD-03).
- **Easee integration (`easee`, community, version 2026.11.0):** `cloud_push`. Keys and units as in SRC-11; `unique_id` = `<product ID>_<key>`, device identifier = product ID (source of `nordicopen/easee_hass` at version 2026.11.0); 24 status values; attributes contain charger, circuit and site identifiers, a site key, network names and addresses (SRC-07: no attribute is stored).
- **Home Assistant interfaces:** `async_track_state_change_event` and `async_track_state_report_event` present; config subentries with subentry flows present; the backup platform hooks run for core backups and, on Home Assistant OS, through the Supervisor's `backup/start`/`backup/end`; an exception in a hook makes the backup fail (BAK-03).
- **Context sources:** Several outdoor temperature sensors with device class `temperature` and state class `measurement` exist on the reference installation.
- **Distribution:** The Marketplace (formerly HACS) installs from a public repository URL; `hacs.json` is required for updates; a first installation needs no restart, updates do. The Marketplace validation `hacs/action` 22.5.0 runs ten checks; it fails without brand assets, looking first for `custom_components/<domain>/brand/icon.png` and then in the Home Assistant brands repository, and warns about a manifest without `categories` (CI runs of this repository on 2026-12-12).
- **Test helpers (D-21):**
  - `pytest-homeassistant` lives in `packages/pytest-homeassistant` of the Core repository (Apache-2.0, `LICENSE.md` in the package); `tests/common.py` no longer exists at tag 2026.12.2, its helpers are `pytest_homeassistant.common`, and Core's own `tests/conftest.py` only adapts the package. The source carries version 0.0.0; the release script `packages/package_release.py` sets the Core version and pins `homeassistant==<version>`, and the publish job in `.github/workflows/builder.yml` uploads both packages to PyPI together.
  - On PyPI there is one release for every Core release from 2026.11.0b4 on, betas and patches included, uploaded about 5 to 15 seconds after `homeassistant`; the only exception was 2026.11.0, about 19 hours later. Core 2026.11.0b0 to b3 had no release. Release 2026.12.2 requires Python ≥ 3.14.2 and pins pytest 9.2.0, pytest-asyncio 1.5.0 and further test tools exactly. The name was used in 2020 by an unrelated project (versions 0.1.0 to 0.1.3); exact pins exclude it.
  - The package provides `hass`, registry fixtures, `MockConfigEntry`, `freezer` and `async_fire_time_changed`, recorder, diagnostics and repair helpers; it has no backup helpers (Core's `tests/components/backup/common.py` is not packaged). An in-process test with `pytest-homeassistant` 2026.12.2 set up the `backup` integration, registered a backup platform and saw its pre- and post-backup hooks called by the backup manager.
  - Installed from the archive of the Core tag 2026.12.2 instead of PyPI, the package reports version 0.0.0 and the test suite of this repository passes (fallback of D-21).
  - `pytest-homeassistant-custom-component` 0.13.375 (2026-10-25) pins Home Assistant 2026.10.4.
  - Core 2026.12.2 lists `numpy==2.3.2` in its package constraints but not as a dependency of the `homeassistant` package (R-09).
- **History import (HIS-05, HIS-06; read-only on R and on a MyŠkoda export provided by the owner, aggregated):**
  - Home Assistant history reaches back about 14 days (R-12). No bound role comes near the limit of 1,000 states of `recorder.get_history` in a daily window; the busiest bound role stays about an order of magnitude below it. Only state changes are kept; the five-minute repetitions (`last_reported`) are missing. Part of the Škoda entities were created only a few days before the inventory; earlier history does not exist for them. The tracker `device_tracker.parking_position` is excluded from the recorder on R and has no history at all.
  - `recorder.get_history` in Core 2026.12.2 (source review): an admin service with a response only. Per entity it returns a list of intervals `{start, end, state}`, where `start` is the `last_updated` of a state change, with microseconds. Changes of attributes only are not included and there are no attributes. Consecutive identical states are merged (restarts). The first interval of a window starts at the window start if the state was set before it (boundary), and a change exactly at the start time is returned as that clamped state. More than 1,000 states of one entity in the window raise `max_records_exceeded` unless truncation is allowed; at most 100 entities per call.
  - MyŠkoda trip export: CSV with a header row of 20 English column names, comma-separated, double quotes, UTF-8 without BOM, CRLF, newest trip first. Times are `DD.MM.YYYY hh:mm` without seconds and time zone; kilometres and minutes are integers; energy has one or two decimals. Every trip ends at the odometer value at which the next one starts, and end minus start odometer equals the distance exactly. Start odometer and start SoC may be empty in single rows, as may average speed, average consumption and the classification (otherwise `PERSONAL`). The public-charging SoC gain is a sum over the stops and can exceed 100; the short-trip flag is `true`/`false`. Every row contains start and end addresses and coordinates, and the file name contains the VIN.
- **Development environment:** Ubuntu 24.04 in WSL provides only Python 3.12, so local tests run in a throwaway `python:3.14` Docker container (QAS-01).
- **Battery percentage:** the `skoda` sensor `battery_percentage` has device class `battery` and no state class in 2026.12.2 (SRC-05). On the reference installation its state attributes, and those of `remaining_electric_range`, carry a state class from a local customization that the entity registry does not have (SRC-02).
- **Technical prototype (12, procedure; `prototype/`, `tests/prototype/`; aggregated findings in `docs/roadmap.md`):**
  - Place P: binding by role key, all message kinds of CAP-02, the copy in the callback, schema 1 with its constraints, the writer and the backup hooks work on the real state machine, registries and backup manager of 2026.12.2. `state_reported` passes the `State` object that Home Assistant mutates later, so the copy in the callback is required. SQLite stores NaN as NULL but keeps ±Inf (DBS-03). Writer throughput on a Linux file system in the container: about 12,500 observations per second in batches of 256, commit median 19 ms, 121 bytes per observation including the index (indicative only).
  - Role inventory on R (T-SRC-03): the key set of the reference vehicle equals SRC-05 plus the known exclusion; every Škoda and Easee `unique_id` has the form `<device identifier>_<key>`; the four Easee profile roles are present as in SRC-11.
  - Report cadence on R: the Škoda integration writes every entity on every poll, 301 s apart with jitter below a second, all entities of a poll within about 50 ms; unchanged values arrive as `reported`, the tracker as `forced`. A failed poll turns all vehicle entities `unavailable` at once, for one poll or, at most, about 20 minutes. The Easee profile roles are silent while idle; while charging `power` reports only on change every 5–15 minutes, `session_energy` every 5–6 minutes and `lifetime_energy` about hourly. Peak rates of one vehicle, the wallbox and several context sources: a few dozen messages per minute and a few hundred per hour; a restart writes one message per entity within a second, and restarts can occur several times a day.
  - State API: `state_reported` cannot be subscribed over the WebSocket API without an event filter, and the REST and WebSocket state API return a stale `last_reported` for unchanged states; report cadence is never derived from them. The recorder's filtered listeners (CAP-01) are unaffected.
  - Charging, one AC session on R: the wallbox goes from plug-in to `charging` within a minute, the vehicle shows cable, charging state, charge type and charging power together on its next poll, and the same at the end. While charging the SoC is reported on every poll and changes in whole percent at most once per poll. The vehicle `charging_power` was a few percent below the wallbox power (one session: a range, not a proven system boundary). Not observed: unplugging, a DC session, a session ending in `completed`, a second session, and the vehicle states `ready_for_charging`, `conserving` and `discharging`.

### 23.2 Open work

- `docs/roadmap.md` tracks the state of the releases, of the installation on R and of the open R parts of the tests.
- Not observed yet: a DC charge in the own recording, a wallbox outage, a second vehicle.
- To examine after a recorded winter: further coefficients of the consumption [F-49], energy of standing and of climate control while parked [F-50].
- Optional: suggestions for drivers (chapter 19). They need confirmed entries, which exist only after 0.4 has been in use on R.
- No accuracy statement without an independent reference.
- **Preliminary analysis of a MyŠkoda trip export of the reference vehicle:** From the trips without charging: base consumption 17.7 kWh/100 km; start allowance 0.11 kWh plus 0.025 kWh per degree below 15 °C; auxiliary consumers about 0.23 kW; speed share and standby loss not detectable. Temperature was only approximated by long-term monthly means. In a month-by-month forward check, the model hit 75 % of the trip intervals compared with 69 % for distribution by distance and halved the systematic underestimation. For distribution in pseudo windows, B1 was better (88.7 % vs 85.1 % hits); by ENE-16, B3 would stay deactivated for this.

### 23.3 Risks

| ID | Risk | Handling | Decided by |
|---|---|---|---|
| R-01 | The test helpers lag behind the target version or change. Reassessed in 3.1: low, because Core publishes `pytest-homeassistant` with every release (23.1); the package is young (since 2026.11) and may still change fixtures, arrive late or be discontinued | D-21: exact pins on the Core version, update per QAS-07, fallback from the Core tag archive (verified) and as a last resort a generator; contract tests on each new minor version (T-SRC-08) | Ongoing |
| R-02 | The Škoda integration is young (bronze) and changes its entity set between minor versions (binary sensors, tracker, switch and number arrived in 2026.12) | Role table with `roles_version`, repair issues for new or vanished keys (SRC-08), self-check of the `unique_id` form (SRC-09), contract tests per minor version | Ongoing |
| R-03 | Škoda API quota or cloud outage | The recorder is passive and uses no quota; outages show as `unavailable`, `source_status` and gaps | Accepted |
| R-04 | The Easee integration is a community project; keys, units or attributes may change; its attributes are sensitive | Selection by device class and unit, proposals only as defaults, empty attribute allowlist, repair issues on changes | Ongoing |
| R-05 | The data set grows without bound (GRD-05): about 12 observations per hour per bound vehicle entity (confirmed in the prototype), plus context sources; estimated at about 0.3 GB per year with the compact schema (D-22) and all consents; backups grow accordingly | Measured in own operation (T-QAS-02); storage repair issue (DBS-08); a decision on condensing, if ever, only as an owner decision with a migration | Own operation |
| R-06 | Every update needs a restart of the production Home Assistant | F-12: approval each time; deployments only at milestones; first installation without a restart | Accepted |
| R-07 | A full restore of Home Assistant is not rehearsed, because there is no second instance | T-BAK-01 checks the backup content and the database copy in P; the expert way (BAK-05) is documented | Accepted (1.3) |
| R-08 | Accessing the live database over the network share can corrupt it | D-25, DBS-09 | Accepted rule |
| R-09 | Solving the balance without additional dependencies | Decided with 0.3: closed-form interval arithmetic in pure Python (D-51, D-52); no solver, no `numpy` | Closed |
| R-10 | Monthly Home Assistant minor releases | D-26: support matrix per minor version, contract tests per minor version | Ongoing |
| R-11 | No vehicle capture time: all times are Home Assistant times; the SoC may lag (ENE-22) | Accepted by GRD-04; intervals instead of points in Part B | Accepted |
| R-12 | The recorder history of the reference installation covers only 14 days; data before the first installation is lost unless imported | HIS-03 (trip export) and HIS-05 (history import), both in 0.1.1; the retention can be raised by the owner before the import | Owner |
| R-13 | Personal data could slip into the public repository (fixtures, logs, issues, measurement data) | GRD-06, SEC-06, T-SEC-04; raw measurements and exports stay outside the repository | Ongoing |
| R-14 | Without a denylist the private-data check finds only generic patterns: pull requests from forks get no secret, an outdated secret misses new entries, and checkouts without the local `.private-denylist` pass real licence plates, charger IDs or zone names | F-14: CI fails without the secret except for pull requests from forks; the owner runs the check with the local denylist before every commit (`scripts/check.ps1`, git hook); pull requests from forks are checked locally before merging; the owner keeps the secret in step with the local file | Ongoing |

## 24 Glossary

| Term | Meaning |
|---|---|
| Home Assistant / Škoda integration | Home Assistant Core / the official Core integration `skoda` |
| Marketplace | Successor of HACS in Home Assistant since 2026.11 |
| Test helpers | The package `pytest-homeassistant` that Home Assistant Core publishes with each release (D-21) |
| Denylist | List of the owner's real identifiers for the private-data check; local file or CI secret, never in the repository (SEC-06) |
| Reference installation (R) / in-process (P) | The owner's production Home Assistant / pytest against the real state machine without a running instance (chapter 0) |
| Hub / vehicle subentry | Config entry of the installation / config subentry per vehicle |
| Recorder | Capture, persistence and operational monitoring |
| Home Assistant message / observation | Delivered Home Assistant event / stored allowed record; no guarantee of a new vehicle measurement |
| Raw data | Allowed unchanged Home Assistant evidence, not necessarily native manufacturer data |
| Role / role key / binding | Business meaning / (entity domain, source key) / versioned assignment to entity, vehicle and semantics |
| Consent level | Group of sources with a common recording consent (SRC-06) |
| Runtime object / writer | Runtime management of the hub / thread with the exclusive database connection |
| Control channel | Transfer of pause and stop separate from the data queue |
| Session / capture ID / ordinal | Period of one writer activation / (session, ordinal) / running receipt number |
| Context source | Vehicle-independent source at the hub (wallbox, outdoor temperature) |
| Wallbox charging session / meter epoch | Connected energy increase at the wallbox counter / counter section between two resets |
| Snapshot | Observation of the Home Assistant state machine at start or restart |
| Imported state / imported trip / import run | State of the Home Assistant history or trip of the MyŠkoda export stored with its own provenance, never as an observation / one execution of an import (HIS-05, HIS-06) |
| Boundary state | First interval of a history window that starts at the window start, because the state was set earlier; stored as `boundary`, never as a change (HIS-05) |
| Commit | Successful database transaction under qualified storage assumptions |
| Gap / coverage | Provable loss or uncertain end / period covered by sessions |
| Primary database / projection | Authoritative SQLite file / replaceable evaluation result |
| Sequence / restore generation / revision | Persisted order / counter that makes older results invalid (ANA-05, D-35) / result state |
| SoC / energy window | State of charge in percent / disjoint balance interval with anchors and system boundaries |
| Charging segment / bracket anchor | Period of a (possibly derived) charging / SoC anchor immediately before or after a charging segment |
| Data coverage | Share of qualified known data; not a measure of accuracy |
| B0–B3, A–F | Reference levels (ENE-04), evidence classes (STA-03) |
| Compatibility range / model point | Range of values of a trip compatible with all data / weighted distribution within that range (ENE-13/14) |
| Coefficient | Value of the energy model that is learned per vehicle, with a fixed start value (ENE-35) |
| Lag | Delay with which the SoC shows the trip consumption after parking (ENE-22) |
| Single-trip, standby, pseudo window | Window with exactly one trip / only standby / test window formed from single-trip windows with hidden intermediate anchors (ENE-15/16) |

## 25 References

- **Home Assistant Core 2026.12.2:** [event helpers](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/helpers/event.py), [state machine](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/core.py), [config entries and subentries](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/config_entries.py), [Škoda integration](https://github.com/home-assistant/core/tree/2026.12.2/homeassistant/components/skoda), [backup manager](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/components/backup/manager.py), [backup WebSocket commands](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/components/backup/websocket.py), [recorder actions](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/components/recorder/services.py), [package constraints](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/package_constraints.txt).
- **Home Assistant documentation:** [Škoda](https://www.home-assistant.io/integrations/skoda/), [Marketplace](https://www.home-assistant.io/integrations/marketplace/), [Recorder](https://www.home-assistant.io/integrations/recorder/), [Config entries](https://developers.home-assistant.io/docs/config_entries_index/), [Entity registry](https://developers.home-assistant.io/docs/entity_registry_index/), [Device registry](https://developers.home-assistant.io/docs/device_registry_index/), [Blocking operations](https://developers.home-assistant.io/docs/asyncio_blocking_operations/), [Backup platform](https://developers.home-assistant.io/docs/core/platform/backup/), [Backups](https://www.home-assistant.io/common-tasks/general/backups/), [Backup entities](https://www.home-assistant.io/integrations/backup/), [Blueprints](https://www.home-assistant.io/docs/automation/using_blueprints/), [Sensors](https://developers.home-assistant.io/docs/core/entity/sensor/), [Repairs](https://developers.home-assistant.io/docs/core/platform/repairs/).
- **Testing:** [pytest-homeassistant on PyPI](https://pypi.org/project/pytest-homeassistant/), [its source at Core 2026.12.2](https://github.com/home-assistant/core/tree/2026.12.2/packages/pytest-homeassistant), [release script](https://github.com/home-assistant/core/blob/2026.12.2/packages/package_release.py), [Core publish workflow](https://github.com/home-assistant/core/blob/2026.12.2/.github/workflows/builder.yml), [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) (no longer used).
- **Marketplace validation:** [hacs/action](https://github.com/hacs/action), [integration categories](https://contributors.home-assistant.io/core/integrations/categories/).
- **SQLite/Python:** [PRAGMA synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous), [WAL](https://www.sqlite.org/wal.html), [Atomic commit](https://www.sqlite.org/atomiccommit.html), [AUTOINCREMENT](https://www.sqlite.org/autoinc.html), [STRICT tables](https://www.sqlite.org/stricttables.html), [How to corrupt a database](https://www.sqlite.org/howtocorrupt.html) (network file systems), [Python sqlite3](https://docs.python.org/3/library/sqlite3.html).
- **Consumption models:** [De Cauwer et al. 2015](https://ideas.repec.org/a/gam/jeners/v8y2015i8p8573-8593d54101.html), [De Cauwer et al. 2017](https://econpapers.repec.org/RePEc:gam:jeners:v:10:y:2017:i:5:p:608-:d:97323), [Fiori et al. 2016 (VT-CPEM)](https://econpapers.repec.org/RePEc:eee:appene:v:168:y:2016:i:c:p:257-268), [Geotab: temperature and range](https://www.geotab.com/blog/ev-range).
- **Comparable integrations:** [hass-ev-trip-logger](https://github.com/boraita/hass-ev-trip-logger), [EV Assistant](https://github.com/weskona/ev_assistant), [Cardata Analytics](https://github.com/lemuba/cardata-analytics).
- **Wallbox (Easee):** [easee_hass (cloud)](https://github.com/nordicopen/easee_hass), [ha-easee-ble (Bluetooth)](https://github.com/parrel/ha-easee-ble).
- **AI:** [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs).

## 26 Change history

**3.4, maintenance (2026-12-30)** – The consumption at 110 km/h (0.6.0) taken over; no released function changes.

- Chapters 16 to 18: where its detailed rules stand. Chapter 11.1: PAR-117 to PAR-125. Chapter 22: owner decisions F-91 to F-97, developer decisions D-102 to D-105.

**3.4 (2026-12-28)** – The releases 0.2 to 0.5 taken over; no released function changes.

- Chapter 0: notes "As released", order of validity between the documents; the numbered rules stay in the implementation specifications [F-90].
- Chapters 2, 7, 9, 10, 12 and 14 to 18: notes "As released" with what the released functions do differently, from the lists of differences of the implementation specifications, and where the detailed rules stand.
- Chapter 11.1: parameters PAR-30 to PAR-114 and PAR-116. Chapter 12: T-QAS-04.
- Chapters 20 and 21.2: tests of the releases. Chapter 22: owner decisions F-19 to F-90, developer decisions D-33 to D-101; D-15 and D-17 to D-19 replaced; no open question.
- Chapter 23: open work; R-09 closed. Chapter 24: restore generation; half-life removed.

**3.3, maintenance (2026-12-13)** – Editorial corrections after an independent review; no requirement of a released function changes.

- Chapter 0: provisional values of Part B chapters become parameters with the implementation specification of their release; chapter 11 points to PAR-30 to PAR-47 in `spec-0.2.md`.
- Chapter 9: no write-stall report while the data set opens (startup check and migration).
- Chapter 12: QAS-06 before QAS-07. Chapter 21: the state of the results instead of "all open"; DBS-09 as an operating rule without an automated test.

**3.3 (2026-12-12)** – Implementation specification of the history import (0.1.1) merged into the specification and checked against the code; recorder 0.1 released and installed on R.

- Header, 23.2: status after the release of 0.1 and 0.1.1; chapter 0: a merged implementation specification keeps only a reference.
- Chapter 13: HIS-03 refined (upload only, addresses always discarded, rows without start odometer); new HIS-04 (schema 2 and migration), HIS-05 (Home Assistant history import), HIS-06 (MyŠkoda import), HIS-07 (consent "location including historical data"), HIS-08 (privacy of the import).
- DBS-06 and the informative schema 2 (`migration_2.sql`); SRC-01: hub options menu.
- Parameters PAR-24 to PAR-29; owner decisions F-15 to F-18; developer decisions D-28 to D-32; R-12 handling.
- Tests: T-HIS-01 to T-HIS-03 refined, T-HIS-04 to T-HIS-06 new; release 0.1.1 in chapter 20.
- 23.1: facts of the history interface and of the export format; glossary.

**3.2 (2026-12-12)** – Findings of the technical prototype incorporated (23.1); no requirement for 0.1 changed in substance.

- Header, procedure (12) and 23.2: technical prototype done.
- SRC-02: semantics from the role table, checks against the entity registry, not against state attributes.
- SRC-11: Easee counter behaviour (`lifetime_energy` about hourly, `session_energy` reset at plug-in and lower bound), `power` cadence, status raw text `unknown 0`.
- SRC-12, CAP-02, R-05, F-03: report cadence and volume confirmed; the tracker arrives as `forced`.
- DBS-03: schema 1 confirmed, with a CHECK for finite numbers.
- OPS-02: `silence_regular` applies to the core roles; no silence monitoring for wallbox roles.
- ENE-11, ENE-22: counter lag and SoC lag from the prototype.
- 23.1: facts of the prototype in P and on R.

**3.1 (2026-12-12)** – Findings of phase 0 (repository setup) incorporated; assumptions on manifest, config flow, localization, CI and packaging checked against the repository.

- Header and 23.2: phase 0 done, no recorder function yet.
- Chapter 0: place P runs on Linux only, in CI or in a throwaway `python:3.14` container.
- ARC-05: complete manifest (`single_config_entry`, `categories`, `dependencies`), brand assets, `hacs.json` with the minimum version, the three translation files kept in step by a test; package layout extended.
- SRC-05: `battery_percentage` without state class; `switch.active_ventilation` exists in 2026.12.2 but not on the reference vehicle.
- SEC-06: check script, local denylist and CI secret; new owner decision F-14: CI fails without the secret, except for pull requests from forks.
- QAS-01: test helpers from `pytest-homeassistant`, local container run, CI jobs; QAS-05: requirements of the Marketplace validation, version check of tag, manifest and `pyproject.toml`; new QAS-07: update to a new Home Assistant version.
- Procedure (12): repository setup as a done step.
- Tests: T-SEC-04 as tested in phase 0, plus the required mode of F-14; T-SRC-08 with the pins of QAS-07.
- D-21 revised: `pytest-homeassistant` pinned to the Core version, fallback from the Core tag archive, generator only as a last resort.
- 23.1: facts on `pytest-homeassistant`, the Marketplace validation, the Easee `unique_id` form, the development environment and `battery_percentage`; R-01 reassessed; new R-14 (check without a denylist).
- Glossary and references: test helpers, denylist, sources of the test helpers and of the Marketplace validation.

**3.0 (2026-12-12)** – English edition for the public repository; assumptions verified against Core 2026.12.2 and the reference installation; technical debt reduced.

- Owner decisions F-10 to F-13: public repository in English with German localization; no separate Home Assistant instance, tests in-process (P) and on the reference installation (R); approval per deployment; first installation only after all 0.1 tests of place P.
- New: places of verification (chapter 0), GRD-06 and SEC-06 (no personal data in the repository), DBS-09 (no access to the live file), QAS-06 (deployment), status and risks with verified facts and a risk register (23), tests T-SRC-10 and T-SEC-04, place column in the test catalogue.
- Changed: role key from `unique_id` and domain instead of `translation_key` (D-04); role table, allowlists and known exclusions from the verified entity set (SRC-05, SRC-07); Easee profile with the real status values and without attributes (SRC-11); wallbox status interpretation moved to the evaluation (D-23); no pseudo role for the config entry state (D-24); compact schema without vehicle capture time and per-observation unit (D-22); snapshot waits for all sources (D-27); support matrix per minor version (D-26); test helpers per D-21; backup evidence without a restore on the reference installation (T-BAK-01, R-07); migration and downgrade rules (DBS-06); solver for 0.3 left open as R-09.
- Removed: the owner's real figures from the preliminary analysis (number of trips, distance, period) and the trim of the reference vehicle – the corresponding functions (trip import, logbook, statistics) are unchanged; the ID mapping from versions 1.4/1.5.

**2.7 (2026-12-12)** – Import of the MyŠkoda trip list (HIS-03, D-20); SoC lag after the end of a trip (ENE-22); preliminary analysis of the app data.
**2.6 (2026-12-12)** – Learning vehicle model (ENE-19 to ENE-21), decisions D-18 and D-19.
**2.5 (2026-12-11)** – Energy model (16.2): compatibility range, B3 with B1 as a special case, parameter learning, pseudo-window validation, charging diagnosis; TRP-05.
**2.4 (2026-12-11)** – F-08 and F-09 confirmed; Easee as the reference wallbox (SRC-11, D-14, ENE-11).
**2.3 (2026-12-11)** – Wallbox as a context source at the hub (SRC-10 to SRC-12, ENE-11).
**2.2 (2026-12-11)** – Energy balance across charging (ENE-08 to ENE-10).
**2.1 (2026-12-11)** – Owner decisions F-01 to F-07; licence MIT.
**2.0 (2026-12-11)** – Technical revision with the current ID scheme.
**1.5 (2026-12-11)** – Editorial restructuring. **1.4** – Initial version.
