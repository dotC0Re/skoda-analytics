# Škoda Analytics – Implementation specification 0.2.x (read API and panel)

| | |
|---|---|
| **Version** | 1.0 (document version) |
| **Date** | 2026-12-26 |
| **Refines** | LOG-01 (areas overview, trips, charging, data quality), SEC-05 (read part), T-LOG-03 and the read part of T-LOG-04 of `specification.md` 3.3 |
| **Release** | 0.2.1: first interface; no schema change |
| **Status** | Draft, waiting for the owner's approval. Binding for stage B of the roadmap once approved. Where this document and `specification.md` differ, this document wins for 0.2.x, and the difference is listed in section 9. |

Stage B shows what release 0.2.0 has evaluated: trips, charging and data
quality on one page of the Home Assistant sidebar. It reads only published
rows and existing status values. It adds no evaluation logic, changes no data
and shows no energy (0.3), no places and no drivers. Requirements below
continue the LOG numbering; tests continue the T-LOG numbering.

## 1 Basis

- **Usability test:** a clickable draft with invented data (outside the repository) was shown to the owner on 2026-12-26 on a wide and a narrow screen, light and dark. Accepted: the four areas, the period filter, the daily strips with uncertain times shown lighter, and expandable rows. Corrected: sentences were replaced by short labels, because one of them could be misread.
- **Feasibility test** with Core 2026.12.3 in the test environment and by reading the frontend package this Core version pins:
  - `panel_custom.async_register_panel` registers a page from a JavaScript module that the integration serves itself; `frontend.async_remove_panel` removes it. With `require_admin` the page is not listed for other users.
  - `websocket_api.require_admin` rejects a command of a user without administrator rights with `unauthorized`.
  - Static files are served without a login and cached for 31 days.
  - The translation category `config_panel` is accepted by hassfest with freely nested keys and is loaded by the frontend with `hass.loadBackendTranslation`; Home Assistant falls back to English for a missing language. Core integrations use it for their own panels.
  - The event `hass-toggle-menu` opens the sidebar on narrow screens.

## 2 Owner decisions

| ID | Question | Decision (2026-12-26) | Affects |
|---|---|---|---|
| F-33 | Panel or card (LOG-01)? | A page of its own in the sidebar, built after the draft | LOG-06 |
| F-34 | Who sees it? | Administrators only for now; other users with the permissions of 0.4 (to be confirmed with this document) | LOG-04, LOG-06 |
| F-35 | Languages | Code and base language English, localized to German; every text exists in both languages | LOG-07 |
| F-36 | Style of the texts | Simple and compact: labels instead of sentences, without a second meaning | LOG-07 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-44 | Plain JavaScript modules and CSS in `custom_components/skoda_analytics/frontend/`, no framework, no bundler, no package manager | LOG-01: no build and no external assets; what is in the repository is what runs |
| D-45 | The page uses only the documented properties of a custom panel (`hass`, `narrow`, `route`, `panel`), the theme's CSS variables with fallbacks, and the event `hass-toggle-menu`; no internal elements such as `ha-card` | Internal elements change with the monthly releases (R-10) |
| D-46 | The interface is optional for the recorder: `frontend`, `panel_custom` and `websocket_api` are `after_dependencies`; if registration fails, a warning is logged and recording continues | GRD-01: recording must not depend on the interface |
| D-47 | A revision is an opaque string of a random token per runtime start and the published run | Run numbers can repeat after a restore; the token makes a restart explicit (T-LOG-03) |
| D-48 | Texts live in `strings.json` and `translations/` under `config_panel` | One source for all texts and the fallback of Home Assistant (section 1) |

## 4 Requirements

**LOG-04 Read API: authorization [SEC-05; F-34]**

- WebSocket commands `skoda_analytics/<name>`, registered once in `async_setup`. All are read-only.
- Every command checks on the server that the user of the connection is an active administrator. A missing user context grants nothing.
- A command for a vehicle takes its internal vehicle ID; an ID that is not configured gives `not_found`, never data. The schema rejects unknown keys and values.
- Error codes: `unauthorized`, `not_loaded` (hub not set up or no active writer), `not_found`, `invalid_format`, `revision_changed`, `timeout`. Error messages contain no data.
- Responses contain no VIN, licence plate, coordinates, zone names, addresses, entity IDs, registry IDs or evidence IDs. Requests and responses are never logged, also not at debug level.
- Reads go only through the writer (`Runtime.async_query`, D-33). During a confirmed backup pause they wait; the page then shows the pause.

**LOG-05 Read API: commands [LOG-01, ANA-01; D-47]**

| Command | Request | Response |
|---|---|---|
| `info` | – | Vehicles (ID, label), `revision`, view state, time of publication, time zone |
| `overview` | vehicle, granularity (`week`, `month`, `year`), a date in the period | Period start and end, whether earlier or later data exists, the quantities of ANA-07 for this and the previous period, one bar per day (year: per month), number of charging segments and of those at the wallbox, last trip |
| `trips` | vehicle, granularity, date, optional `revision` and `cursor` | One page of odometer segments, newest first, with the charging segments that overlap their days; `cursor` of the next page |
| `charges` | as `trips` | One page of charging segments, newest first; `cursor` |
| `quality` | vehicle | Recording and source status with the time of the last report, wallbox connection, active repair issues by key, view state, findings by kind and state with count and newest time, TRP-14 rates and the time of the last MyŠkoda import |
| `subscribe` | – | An event with revision, view state and recording status on every change; no other content |

- **Same numbers as the sensors:** periods, allocation by `start_hi`, uncertainty and evidence follow ANA-07 and use `periods.py`. The sum of a period's list equals its quantities.
- **Units and times:** times as UTC microseconds, distances in the binding unit. Every boundary comes as its interval with its basis; a missing bound is `null`.
- **Missing values** are `null`, never 0. A day without evidence is `null`; a day with evidence and no movement is 0.
- **Pages** hold at most `PAR-50 api_page_rows` rows. The cursor is the key of the last row (`start_hi`, row ID).
- **Revision:** every response carries the revision it was read from, determined in the same read job as the rows. A request with a `cursor` must carry its `revision`; if it is no longer the published one, the command fails with `revision_changed` and the page starts again at the first page. Old revisions are not kept.

**LOG-06 Page: lifecycle [LOG-01; F-33, D-44 to D-46]**

- One page `skoda-analytics` in the sidebar, title "Škoda Analytics", icon `mdi:car-electric`, `require_admin`. It is registered when the hub is set up and removed when the hub is unloaded, disabled or deleted. A reload leaves exactly one page.
- Files are served below a path that contains the version, so an update never mixes old and new files. They contain code only, no data.
- The page keeps nothing in browser storage. The address contains only the area, never a vehicle, a date or a value.
- Everything is requested from the own Home Assistant; there is no request to another host.
- Text reaches the page only as text nodes, never as HTML (SEC-05: XSS).
- The page subscribes to changes and refreshes the visible area in place: the scroll position and open rows stay. State changes of unrelated entities cause no work.
- After a lost connection it subscribes again. Errors show a short text and "Retry".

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
  | Before: {distance} | Davor: {distance} |
  | Time uncertain | Zeit unsicher |
  | approx. | ca. |
  | Unknown (wallbox offline) | Unbekannt (Wallbox offline) |
  | No trips | Keine Fahrten |

**LOG-08 Page: areas [LOG-01, LOG-02; F-33]**

- **Frame:** title, four areas, and a vehicle selection only with two vehicles. The filter week, month, year with back and forward applies to overview, trips and charging and keeps its value between them.
- **Overview:** four tiles (known distance with the previous period, unexplained distance, trips with the average distance, charging sessions with the number at the wallbox), a bar chart of the known distance with a table view, last trip, recording status.
- **Trips:** per day the date, the distance and a strip of 24 hours (23 or 25 on DST days) with trips and charging, below it one row per segment.
  - A row shows the times, the distance and the SoC before and after; opened it shows the departure and arrival interval with their source, the distance and the state.
  - `combined_segment` is marked as several possible trips, `unallocated` as unexplained distance; an open or provisional segment is marked.
  - A segment appears on the day of its `start_hi` (F-28) and is clipped at the end of that day's strip.
- **Charging:** per segment the times, the place (wallbox, elsewhere, unknown), AC or DC, the SoC before and after as text and bar, and the highest power the vehicle reported. Hidden and imported segments are marked. Energy is not mentioned before 0.3.
- **Data quality:** the content of `quality`, with a symbol and a text for each state.
- **Uncertain times:** the certain part runs from `start_hi` to `end_lo`; the spans up to the outer bounds are lighter. Without a certain part only the lighter span is shown. A time is written with "approx." unless its basis is `myskoda`; with an unknown bound only the known one is given.
- **No data:** a new vehicle, an empty period and a missing import each have a short text.

**LOG-09 Page: display and accessibility [LOG-01, LOG-02]**

- Usable from 320 pixels width without horizontal scrolling; tables may scroll inside their card.
- Colours follow the theme for surfaces and text. Trips and charging have one fixed colour each, checked for contrast and colour vision deficiency in light and dark. Meaning is never carried by colour alone.
- Fully usable by keyboard with a visible focus; touch targets of at least 40 pixels; the chart has a table; expandable rows report their state. Reduced motion is respected.

## 5 Parameters

| ID | Name | Value | Reason |
|---|---|---|---|
| PAR-50 | `api_page_rows` | 100 rows | More than a usual week; a month loads in few pages |
| PAR-51 | `api_job_max` | 250 ms | Provisional: longest time one read job may occupy the writer with the synthetic year of T-TRP-08; measured in T-LOG-08 |

## 6 Tests

Place P means the test environment, R the production instance (read-only).

| ID | Requirement | Test | Passed when |
|---|---|---|---|
| T-LOG-03 | LOG-05 | P: page through lists while a run is published, after a rebuild and after a restart with a restored file | Same revision or `revision_changed`; no duplicate or missing row |
| T-LOG-04 (read part) | LOG-06, LOG-08 | P: set up, reload, disable, remove. R, with the owner's approval after the update: open all areas on a computer and a phone | One page or none, never two; areas load; recording unaffected |
| T-LOG-05 | LOG-04 | P: every command as administrator, as a normal and a read-only user, for an unknown vehicle, with malformed input, with the hub unloaded | Only the administrator gets data; the listed error codes; a command without this test fails the test |
| T-LOG-06 | LOG-07 | P: compare keys and placeholders of the three files; collect the keys used by the page; format numbers, dates and plurals in both languages | Same keys and placeholders; every used key exists, every key is used; no visible text in the code |
| T-LOG-07 | LOG-05 | P: sums of the lists against the period sensors, with DST days, uncertain transitions, imported data and days without evidence | Equal; `null` and 0 kept apart |
| T-LOG-08 | LOG-04, LOG-05 | P: all commands on the synthetic year while observations are written | Within PAR-51; no stall (`write_stall`), no observation lost |
| T-LOG-09 | LOG-06, LOG-08, LOG-09 | P: a test page with synthetic data, English and German, light and dark, 320, 390 and 1,100 pixels wide; texts with HTML characters in labels | No overflow, no missing text, no executed markup; keyboard operation; no request to another host |
| T-LOG-10 | LOG-04, SEC-01 | P: responses, logs at debug level and the static files against patterns of sensitive data | Nothing found |

The logic of the page without a display (formatting, daily strips, uncertain
times) is tested with the test runner contained in Node.js, without packages,
in a CI job of its own. There is no second Home Assistant instance (F-11):
the real Home Assistant frontend is seen first in the R part of T-LOG-04.

## 7 Order of implementation

1. Read functions and commands with T-LOG-03, T-LOG-05, T-LOG-07, T-LOG-08 and T-LOG-10.
2. Page frame, lifecycle and texts with T-LOG-04 (P) and T-LOG-06.
3. The four areas with T-LOG-09.
4. README and support matrix, release 0.2.1, update on R with the owner's approval after a current backup (F-12, QAS-06), then T-LOG-04 (R).

## 8 Not in this stage

- Any change of data: corrections, notes and assignment are 0.4.
- Energy (0.3), statistics beyond the running filter (0.5), export, places, map.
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
