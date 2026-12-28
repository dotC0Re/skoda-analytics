# Škoda Analytics – Implementation specification 0.2.x (read API and panel)

| | |
|---|---|
| **Version** | 1.1 (document version; 1.0 revised after two rounds of an independent review on 2026-12-26); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-26 |
| **Refines** | LOG-01 (areas overview, trips, charging, data quality), SEC-05 (read part), T-LOG-03 and the read part of T-LOG-04 of `specification.md` 3.3 |
| **Release** | 0.2.1: first interface; no schema change |
| **Status** | Approved by the owner on 2026-12-26 with the decisions F-33 to F-36. Binding for stage B of the roadmap. Where this document and `specification.md` differ, this document wins for 0.2.x, and the difference is listed in section 9. |

Stage B shows what release 0.2.0 has evaluated: trips, charging and data
quality on one page of the Home Assistant sidebar. It reads only published
rows and existing status values. It adds no evaluation logic, changes no data
and shows no energy (0.3), no places and no drivers. Requirements below
continue the LOG numbering; tests continue the T-LOG numbering.

## 1 Basis

- **Usability test:** a clickable draft with invented data (outside the repository) was shown to the owner on 2026-12-26 on a wide and a narrow screen, light and dark. Accepted: the four areas, the period filter, the daily strips with uncertain times shown lighter, and expandable rows. Corrected: sentences were replaced by short labels, because one of them could be misread.
- **Feasibility test** with Core 2026.12.3 in the test environment and by reading the frontend package this Core version pins:
  - `panel_custom.async_register_panel` registers a page from a JavaScript module that the integration serves itself; `frontend.async_remove_panel` removes it; registering a page twice fails. Removing the open page makes the frontend leave it. With `require_admin` the page is not listed for other users, unless an administrator releases it.
  - `websocket_api.require_admin` rejects a command of a user without administrator rights with `unauthorized`.
  - The connection of a user who loses administrator rights stays open, and so does a running subscription.
  - Static files are served without a login and cached for 31 days.
  - The translation category `config_panel` is accepted by hassfest with freely nested keys and is loaded by the frontend with `hass.loadBackendTranslation`; Home Assistant falls back to English for a missing language. Core integrations use it for their own panels.
  - The event `hass-toggle-menu` opens the sidebar on narrow screens.

## 2 Owner decisions

| ID | Question | Decision (2026-12-26) | Affects |
|---|---|---|---|
| F-33 | Panel or card (LOG-01)? | A page of its own in the sidebar, built after the draft | LOG-06 |
| F-34 | Who sees it? | Administrators only for now; other users with the permissions of 0.4 | LOG-04, LOG-06 |
| F-35 | Languages | Code and base language English, localized to German; every text exists in both languages | LOG-07 |
| F-36 | Style of the texts | Simple and compact: labels instead of sentences, without a second meaning | LOG-07 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-44 | Plain JavaScript modules and CSS in `custom_components/skoda_analytics/frontend/`, no framework, no bundler, no package manager | LOG-01: no build and no external assets; what is in the repository is what runs |
| D-45 | The page uses only the documented properties of a custom panel (`hass`, `narrow`, `route`, `panel`), the theme's CSS variables with fallbacks, and the event `hass-toggle-menu`; no internal elements such as `ha-card` | Internal elements change with the monthly releases (R-10) |
| D-46 | The interface is optional for the recorder: `frontend`, `http`, `panel_custom` and `websocket_api` are `after_dependencies`, which only order the set-up; the set-up checks that `frontend` and `http` are running; if one is missing or the registration fails, a warning is logged and recording continues | GRD-01: recording must not depend on the interface |
| D-47 | A revision is an opaque string of a random token per runtime start, the published run and the time zone | Run numbers can repeat after a restore; the token makes a restart explicit (T-LOG-03) |
| D-48 | Texts live in `strings.json` and `translations/` under `config_panel` | One source for all texts and the fallback of Home Assistant (section 1) |
| D-49 | Lists are paged by whole days, not by rows | A day's distance and strip are complete on one page; no ties in the order |
| D-50 | Live state from memory, content from the database | The page must explain a pause or a stopped writer, when the database cannot be read |

## 4 Requirements

**LOG-04 Read API: authorization [SEC-05; F-34]**

- WebSocket commands `skoda_analytics/<name>`, registered once in `async_setup`. All are read-only.
- Every command checks on the server that the user of the connection is an active administrator. A missing user context grants nothing. A running subscription checks it again before every event and ends when the right is gone.
- A command for a vehicle takes its internal vehicle ID; an ID that is not configured gives `not_found`, never data.
- Error codes: `unauthorized`, `not_loaded` (the hub is not set up), `not_found`, `invalid_format`, `revision_changed`, `paused` (confirmed backup pause), `no_writer` (the writer has stopped), `timeout`. The command schema checks only types and lengths; values are checked in the handler, whose messages are fixed texts without the input. Home Assistant itself repeats the input in its message for a schema error; that is the sender's own input.
- Responses contain no VIN, licence plate, coordinates, zone names, addresses, entity IDs, registry IDs or evidence IDs. The integration's own loggers never contain requests or responses, also not at debug level. The debug log of Home Assistant's WebSocket component contains all traffic of all integrations; the README says so.
- Reads go only through the writer (`Runtime.async_query`, D-33). A request that meets a backup pause fails with `paused` instead of waiting for its end (a mode of its own: the evaluation keeps waiting); a writer that stops during a request ends it within a second with `no_writer`.

**LOG-05 Read API: commands [LOG-01, ANA-01; D-47, D-49, D-50]**

| Command | Request | Response |
|---|---|---|
| `info` | – | Integration version, vehicles (ID, label), time zone, live state, revision and time of publication |
| `overview` | vehicle, granularity (`week`, `month`, `year`), a date in the period | Period start and end; whether earlier or later data exists; the quantities of ANA-07 for this and the previous period; one bar per day (year: per month); number of charges and of those at the wallbox; last trip |
| `trips` | vehicle, granularity, date, optional `revision` and `cursor` | Day records, newest first; time of publication; `cursor` of the next page |
| `charges` | as `trips` | Day records with the charges that begin on the day, newest first; time of publication; `cursor` |
| `quality` | vehicle | Live state; source status and age of the newest report of the core roles; wallbox connection; active repair issues; findings; unassigned wallbox sessions; TRP-14 rates; last MyŠkoda import |
| `subscribe` | – | The live state at once and after every real change, and a notice of every publication |

- **Live state** comes from memory, never from the database: hub loaded or not, recording status, pause (a field of its own, because `degraded` hides it), view state, time zone. `info`, `quality` and `subscribe` therefore answer during a pause and after a writer error; their database part is then `null` with the reason `paused`, `no_writer` or `timeout`.
- **Subscription:** held per connection at the level of the integration, not of the hub, so that it survives a reload of the hub; while the hub is not set up the state is "not loaded". Events contain neither rows nor a revision. Equal states are not sent twice.
- **Same numbers as the sensors:** periods, allocation, uncertainty and evidence follow ANA-07 and use `periods.py`. Only segments in the unit of the newest segment count, as in the sensors; every response names this `unit`, and the number of segments of the period in another unit is given as `other_unit`. The sum of the day distances equals the known distance of the period.
- **Allocation:** a trip belongs to the local day of `start_hi`; a charge to the day of the first known bound of `start_hi`, `start_lo`, `end_lo`, `end_hi` (as in the evaluation).
- **Day record:** `date`, `rows` (what begins on this day) and in `trips` also the bounds of the day, `distance` (known distance; `null` without evidence, 0 with evidence and no movement) and `strip`: the segments and charges whose days include this one.
- **Days of an item:** from the day it is allocated to until the day of its end, that is `end_lo`, or `end_hi` if `end_lo` is unknown; never before the first day. An earlier `start_lo` or a later `end_hi` adds no day: parked days before a trip without a departure report, and the days after a charge without a known end, are not listed because of it. A day is listed if it has rows or strip items.
- **Pages** hold at most `PAR-50 api_page_days` listed days and never split a day. The cursor is the date of the last day of the page.
- **Row of a trip:** `key`, `class`, `state`, `source`, `distance`, start and end (each `lo`, `hi`, `basis`), `soc_start`, `soc_end`, and the marks `coverage_gap`, `reconstructed`, `contains_stops`, `charging_conflict`.
- **Row of a charge** (one `charging_segment`, called "charge" on the page): `key`, `kind`, `state`, `site`, `charge_type`, start and end, `soc_start`, `soc_end`, `soc_gain`, `stop_count` (an `imported_public` row may stand for several stops), `peak_power_kw`, and the marks `coverage_gap`, `reconstructed`, `interrupted`, `mixed_type`, `charging_conflict`.
- **Key:** opaque and stable while the hub runs, a keyed hash of the identity in D-38 with the token of D-47. Row IDs are reused by later runs and never leave the server.
- **Quality fields:**
  - Repair issues: the keys of this vehicle and of the installation, including `evaluation_failed`, without vehicle IDs and placeholders; not those of the other vehicle.
  - Findings: number and newest time by kind and state, of the vehicle and of the installation (marked).
  - Wallbox connection: `online`, `offline` or `unknown`; `unknown` also without the role `wallbox_online`; `null` without a wallbox.
  - Unassigned wallbox sessions: number of published sessions with the link `none` or `ambiguous` (TRP-12), for the installation.
  - Rates: as published by the run; `null` if the vehicle cannot be assigned to them because the bindings changed since that run.
  - Last import: end of the newest MyŠkoda import run with the status `done` or `partial`.
- **Units and times:** times as UTC microseconds, distances in `unit`; a missing bound or value is `null`, never 0.
- **Revision:** the responses with database content carry the revision they were read from, determined in the same read job as the content: runtime token, published run and time zone. A request with a `cursor` must carry its `revision`; if that is no longer current, the command fails with `revision_changed`. Old revisions are not kept. The revision changes with every run, also without new data, at least every `PAR-47 eval_interval`.

**LOG-06 Page: lifecycle [LOG-01; F-33, D-44 to D-46]**

- One page `skoda-analytics` in the sidebar, title "Škoda Analytics", icon `mdi:car-electric`, `require_admin`. It is registered when the hub is set up and no page exists yet, stays during a reload (removing it would throw the user off the open page), and is removed when the hub is disabled or deleted. There is never more than one page.
- Files are served below a path that contains the version, registered once per Home Assistant start. They contain code only, no data. If the version in `info` differs from that of the open page, the page asks for a reload.
- An administrator can release the page for other users in Home Assistant. The data stays protected by LOG-04; the page then shows "No access".
- The page keeps nothing in browser storage. The address contains only the area, never a vehicle, a date or a value.
- Everything is requested from the own Home Assistant; there is no request to another host.
- Text reaches the page only as text nodes, never as HTML (SEC-05: XSS).
- **Refresh:** after a publication, a `revision_changed`, a change of the time zone, or when the content becomes readable again (pause over, writer running, hub loaded), the page loads as many pages of the visible area as were open and then replaces them in one step. Scroll position and open rows stay, matched by `key`. If the revision changes again meanwhile, it tries at most three times and keeps the old content until then.
- State changes of unrelated entities cause no work.
- During a pause, after a writer error and while the hub is not loaded, the page keeps what it shows and names the state. After a lost connection it subscribes again and refreshes. Other errors show a short text and "Retry".

**LOG-07 Page: languages and texts [LOG-01; F-35, F-36, D-48]**

- The language of the user's Home Assistant profile applies: German for `de`, otherwise English.
- No visible text and no accessible name is written in the code; a missing key is a test failure, not a blank.
- `strings.json`, `en.json` and `de.json` contain the same keys and the same placeholders. English is written first and German translated from it, by meaning, not word for word.
- Numbers, dates and times follow the number and time format of the profile. Weekday and month names come from the browser's `Intl`. All times are shown in the time zone of Home Assistant, so that they fit the periods.
- Plurals have their own keys (one, other).
- Texts are labels of a few words. Examples:

  | English | German |
  |---|---|
  | All assigned | Alles zugeordnet |
  | Previous week / month / year: {distance} | Vorwoche / Vormonat / Vorjahr: {distance} |
  | Time uncertain | Zeit unsicher |
  | approx. | ca. |
  | Place unknown | Ort unbekannt |
  | No trips | Keine Fahrten |

**LOG-08 Page: areas [LOG-01, LOG-02; F-33]**

- **Frame:** title, four areas, and a vehicle selection only with two vehicles. The filter week, month, year with back and forward applies to overview, trips and charging and keeps its value between them.
- **Overview:** four tiles (known distance with the previous period, unexplained distance, trips with the average distance, charges with the number at the wallbox), a bar chart of the known distance with a table view, last trip, recording status.
- **Trips:** per day the date, the distance and a strip of 24 hours (23 or 25 on DST days) with trips and charging, below it one row per segment.
  - A row shows the times, the distance and the SoC before and after; opened it shows the departure and arrival interval with their source, the distance and the state.
  - `combined_segment` is marked as several possible trips, `unallocated` as unexplained distance, in the strip in a neutral colour; an open or provisional segment, a recording gap and a charging conflict are marked.
  - The row stands on the day of `start_hi` (F-28). The strip shows an item on its days (LOG-05), clipped at both ends of the day; the full interval stands in the opened row.
- **Charging:** per charge the times, the place (wallbox, elsewhere, unknown), AC or DC, the SoC before and after as text and bar, and the highest power the vehicle reported. Hidden and imported charges, several stops, mixed AC and DC and a conflict with a movement are marked. Energy is not mentioned before 0.3.
- **Data quality:** the content of `quality`, with a symbol and a text for each state.
- **Uncertain times:** the certain part runs from `start_hi` to `end_lo`, if both are known and in this order; the spans up to the outer bounds are lighter. Otherwise everything between the first and the last known bound is lighter. An unknown `start_lo` adds nothing to the left. An open item without `end_hi` is drawn lighter up to the time of publication or the end of its last day. A time is written with "approx." unless its basis is `myskoda`; with only one known bound it is "before" or "after" that time.
- **No data:** a new vehicle, an empty period, a missing import and rows in another unit each have a short text.

**LOG-09 Page: display and accessibility [LOG-01, LOG-02]**

- Usable from 320 pixels width without horizontal scrolling; tables may scroll inside their card.
- Colours follow the theme for surfaces and text. Trips and charging have one fixed colour each, checked for contrast and colour vision deficiency in light and dark. Meaning is never carried by colour alone.
- Fully usable by keyboard with a visible focus; touch targets of at least 40 pixels; the chart has a table; expandable rows report their state. Reduced motion is respected.

## 5 Parameters

| ID | Name | Value | Reason |
|---|---|---|---|
| PAR-50 | `api_page_days` | 31 days | A week and a month fit on one page; a year loads in at most twelve |
| PAR-51 | `api_job_max` | 250 ms | Longest time one read job may occupy the writer; measured on 2026-12-26 with the synthetic year of T-TRP-08: at most 11 ms (T-LOG-08) |

## 6 Tests

Place P means pytest in the test environment, R the production instance (read-only); N and B are explained below the table.

| ID | Requirement | Test | Passed when |
|---|---|---|---|
| T-LOG-03 | LOG-05 | P: page through a year while a run is published, after a rebuild, after a restart with a restored file and after a change of the time zone; publications that reuse row IDs, with two vehicles | Same revision or `revision_changed`; no duplicate or missing day; a `key` stays with its row and never moves to another |
| T-LOG-04 (read part) | LOG-06, LOG-08 | P: set up, reload, disable, remove, checked on the registered pages, with a stand-in for `frontend`, whose files the test environment does not contain; without `http`, without `frontend` and with a failing registration. R, with the owner's approval after the update: open all areas on a computer and a phone | One page, also during and after a reload; none after disabling and removing; without the interface a warning and unchanged recording; areas load |
| T-LOG-05 | LOG-04 | P: every command as administrator, as a normal and a read-only user, for an unknown vehicle, with malformed input, with the hub unloaded; an administrator loses the right during a subscription | Only the administrator gets data; the listed error codes; no event after the loss; a command without this test fails the test |
| T-LOG-06 | LOG-07 | P: compare keys and placeholders of the three files; collect the keys used by the page; compare the keys built from values (issues, states, classes, kinds, bases, marks, error codes) with the constants of the code. N: numbers, dates and plurals in both languages | Same keys and placeholders; every used key exists, every key is used; no visible text in the code |
| T-LOG-07 | LOG-05 | P: day sums against the period sensors for the current and previous period, and against independently given values for older ones; DST days, uncertain transitions, imported data, two units, charges without `start_hi`, days without evidence; parked days before a trip without a departure report, items over midnight, an open charge | Equal; `null` and 0 kept apart; every item on exactly its days |
| T-LOG-08 | LOG-04, LOG-05 | P: all commands on the synthetic year while observations are written | Within PAR-51; no stall (`write_stall`), no observation lost |
| T-LOG-09 | LOG-06, LOG-08, LOG-09 | N: daily strips and uncertain times for every combination of missing bounds. B: test page with synthetic data, English and German, light and dark, 320, 390 and 1,100 pixels wide; labels with HTML characters; refresh with open rows; lost connection; pause and its end; many unrelated state changes; keyboard; reduced motion | No overflow, no missing text, no executed markup; scroll position and open rows kept; a new subscription and a refresh after the connection returns; no work for unrelated states; nothing in browser storage; no request to another host; contrast of the colours computed; touch targets measured |
| T-LOG-10 | LOG-04, SEC-01 | P: responses, the integration's own loggers at debug level and the static files against patterns of sensitive data | Nothing found |
| T-LOG-11 | LOG-04, LOG-05, D-50 | P: backup pause and stopped writer before and during a request; subscription across a reload of the hub, a pause and a publication; evaluation runs without new data | Live state always available; `paused` and `no_writer` within a second; the subscription goes on after the reload; no equal live state twice, exactly one notice per publication; the evaluation still waits for the end of a pause |

- **N** is the test runner contained in Node.js, without packages. `scripts/check.ps1` runs it in a throwaway `node` container, CI in a job of its own; it joins the checks before every commit in `AGENTS.md`.
- **B** is a browser on the development machine that opens a test page in `tests/frontend/` with a simulated `hass` object; the developer runs it before every release that changes the page and notes the result in the support matrix. It starts no Home Assistant.
- There is no second Home Assistant instance (F-11): the page is seen in the real Home Assistant frontend first in the R part of T-LOG-04.

## 7 Order of implementation

1. Read functions and commands with T-LOG-03, T-LOG-05, T-LOG-07, T-LOG-08, T-LOG-10 and T-LOG-11.
2. Page frame, lifecycle and texts with T-LOG-04 (P) and T-LOG-06.
3. The four areas with T-LOG-09.
4. README and support matrix, release 0.2.1, update on R with the owner's approval after a current backup (F-12, QAS-06), then T-LOG-04 (R).

## 8 Not in this stage

- Any change of data: corrections, notes and assignment are 0.4.
- Energy (0.3), statistics beyond the running filter (0.5), export, places, map.
- A list of the wallbox sessions: the page gives only the number of unassigned ones. Coverage as a metric (0.5): gaps appear as marks on the rows.
- Access for users without administrator rights (0.4).
- Journeys as in the MyŠkoda app (F-20): the logbook of 0.4.
- A wallbox outage history and the interval of the vehicle's reports, which the draft showed: there is no evaluated value for them. The page shows the present connection and the time of the last report instead.

## 9 Differences from `specification.md` 3.3

| Topic | Specification | Here | Reason |
|---|---|---|---|
| Phase of the interface (LOG-01) | 0.4/0.5 | Read part after 0.2.0 | Owner request of 2026-12-20 (`roadmap.md`) |
| Later interfaces (SEC-05) | From 0.4 | Read API from 0.2.1, administrators only | Same |
| No detail API and no panel (SEC-01) | Recorder 0.1 | Both from 0.2.1 | Applies to 0.1 only |
| Areas (LOG-01) | Also logbook, statistics, drivers | Follow with 0.4 and 0.5 | Their evaluation does not exist yet |
| Package (ARC-05) | `after_dependencies: ["skoda"]` | Also `frontend`, `http`, `panel_custom`, `websocket_api` | D-46 |
| Test tools (QAS-01) | pytest and Ruff | Also the Node.js test runner and a browser check | The page is JavaScript |
| Validation rates (TRP-14 in `spec-0.2.md`) | In the diagnostics | Also on the page | F-33 |
| Read API (`roadmap.md`, stage B) | Also wallbox sessions and coverage | Number of unassigned sessions; gaps as marks | Section 8 |
