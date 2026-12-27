# Škoda Analytics – Implementation specification 0.4.1 (logbook views)

| | |
|---|---|
| **Version** | 0.1 (draft, not approved) |
| **Date** | 2026-12-27 |
| **Refines** | Stage H of `roadmap.md`: LOG-01 (logbook, drivers), LOG-02 (operation), the display of LOG-20 to LOG-29 and ENE-39 to ENE-41, the write part of T-LOG-04 of `specification.md` 3.3 |
| **Release** | 0.4.1: everything 0.4.0 can store can be entered on the page; no schema change, no new evaluation |
| **Status** | Draft. Earlier stage specifications stay in force; this document adds to them and replaces only what section 7 lists. |

Release 0.4.0 stores drivers, notes, splits, manual trips, receipts, wallbox
links and events, but only through the API. This stage puts them on the page.
The page decides nothing: what is allowed, what an entry means and what it
changes stays in 0.4.0.

Every rule of section 4 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Basis

Found in the code and in the documentation of browsers, not assumed:

- The page rebuilds all its elements on every refresh, at least with every
  publication. Text that is being entered would be lost.
- `crypto.randomUUID` exists only on pages served over HTTPS or from
  `localhost`. Home Assistant is commonly opened over plain HTTP in the home
  network; `crypto.getRandomValues` works there, too.
- The bounds of a trip are exact to the second or finer, an input field for a
  time to the minute. The minute in which a trip began lies partly before it.
- A note may contain line breaks but no other control characters. Text pasted
  from a table contains tabs.
- After an update the files of the page are new at once, the program only after
  the restart of Home Assistant. The version in the page's configuration is
  that of the program, so the page cannot notice this today.
- One command can have 500 targets; a page of `corrections` with 50 commands
  can therefore hold 25,000 of them, of which the page shows none singly.
- Not observed: entries by the owner. Which of them are frequent is an
  assumption: the driver often, everything else rarely.

## 2 Owner decisions

| ID | Question | Recommendation | Affects |
|---|---|---|---|
| F-68 | Where does the logbook stand? | **In the area "Trips"**: one list, with driver and entries at the trips. **Consequence:** the list shows the entries, so its trips can be split or hidden and differ in number from the overview (F-62). **Alternative:** an area of its own beside "Trips" with nearly the same list twice | LOG-32 |
| F-69 | Where do drivers and earlier entries stand? | **In a sixth area "Entries"**: what needs a look, the drivers, all entries with undo. Receipts and wallbox are entered at the charge, tyre changes and other events in the area "Vehicle". **Consequence:** the statistics of 0.5 will be the seventh area; on a phone the row of areas scrolls. **Alternative:** at the end of "Data quality" | LOG-36, LOG-37 |
| F-70 | How is something entered? | **In the opened row, without a separate window.** A tap on a driver stores at once; everything with an input has "Save". After each entry "Undo" stands at the lower edge. **Consequence:** a wrong tap is stored, but undone with one more. **Alternative:** "Save" for the driver as well: two taps more per trip | LOG-31, LOG-32 |
| F-71 | How are many trips assigned? | **"Select" shows a box at every trip and "All" takes the whole period**, for driver and hiding. At most 500 at once. **Consequence:** the step can only be undone as a whole (F-59). **Alternative:** only one trip at a time | LOG-33 |
| F-72 | When does a trip say "No driver"? | **Only once a driver exists.** Whoever keeps no logbook sees no more than today. **Alternative:** always | LOG-32.2 |
| F-73 | How visible are hidden trips? | **They are missing from the list; the day says "1 hidden · 12 km".** A switch shows them, marked, with "Show again". Sums keep them (LOG-27.3). **Alternative:** without the hint, the distance of the day would not match its trips | LOG-32.5 |
| F-74 | Are wallbox sessions without a charge shown? | **Only on request**, by a switch in "Charging". With a second car at the wallbox they would otherwise fill the list. **Alternative:** always | LOG-35.4 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-83 | The page uses `logbook` instead of `trips` and `charge_entries` instead of `charges`; the two old commands are removed | Two answers for one list would have to be kept equal; nothing else uses them |
| D-84 | Limits, possible times and places, and charges that can be linked come from the API | One place for the rules (as D-69). The page checks nothing that the server decides, it only shows it before |
| D-85 | An input keeps its elements across a refresh; it belongs to the trip by unit, kilometres and times, not by its key | A key changes with every restart, elements that are built anew lose text and cursor |
| D-86 | The page has its own version as a constant; a test compares it with `manifest.json` | Only so can new files notice an old program (section 1) |
| D-87 | The ID of a command is made with `crypto.getRandomValues` | Section 1 |
| D-88 | "Undo" has no time limit | A message that vanishes by itself cannot be reached by everybody (keyboard, screen reader) |
| D-89 | A conflict is shown after the attempt, not before | A preview would need a request with every input and could be outdated the next moment |

## 4 Requirements

### LOG-30 API [LOG-28, LOG-05; D-83, D-84]

1. **LOG-30.1** Every day of `logbook` gets `strip` as `trips` had it, and `listed`: the distance of the rows it delivers. A trip whose rows are all hidden is missing from the strip unless hidden ones are asked for. The filter for the driver does not change the strip.
2. **LOG-30.2** Every row gets `places` with `lo` and `hi`: the lowest and the highest whole number that `split` accepts as `at`, on unexplained distance the lowest `lo` and the highest `hi` that `manual_trip` accepts; null if there is none or the row has not ended. It also gets `times` with `lo` and `hi`: the earliest and the latest time these two commands accept, `lo` null without a limit.
3. **LOG-30.3** `splits` becomes an object with `start` and `end`: the number of the split that made this end, or null.
4. **LOG-30.4** In `corrections` every command has, instead of `targets`: `count` of its rows, charges or sessions (the charge of a `link` does not count), `distance` of its rows together, `start` of the earliest and `end` of the latest. `concerned` names the kind of the command in `concerns`.
5. **LOG-30.5** `charge_entries` accepts `sessions` (default false). A wallbox session without a charge is a row only if it is true.
6. **LOG-30.6** `session` of a charge is null or the session itself with the fields a session has as a row. Every session gets `candidates`: the charges that `link` accepts for it now, each with `target`, `start`, `soc_gain` and its number for `link`.
7. **LOG-30.7** `info` gets `limits` with PAR-101, 102, 103 and 105.
8. **LOG-30.8** `trips` and `charges` no longer exist. All other fields keep their name, meaning and rounding.

### LOG-31 Entering [LOG-20, LOG-24, LOG-29; F-70, D-85 to D-89]

1. **LOG-31.1** An entry is one command with a new `command_id`. The expected numbers are those of the row as it was shown when the input was opened, without an input when the button was pressed.
2. **LOG-31.2** Only one command runs at a time. Until its answer all buttons that store something are disabled.
3. **LOG-31.3 Stored:** the input closes, and a bar at the lower edge says what was stored, with "Undo" if the command can be undone. After an undo it offers "Redo", which undoes the undo. The bar stays until the next entry, a change of the area or "Close".
4. **LOG-31.4 Unclear** (`timeout`, `paused`, `no_writer`, `failed`, a lost connection and every code that LOG-29 does not list): the input stays with its text and says "Not confirmed" with the reason. "Try again" sends the same command with the same `command_id`. "Discard" closes the input and loads the area again. Until one of the two nothing else can be stored.
5. **LOG-31.5 Refused** (every other code of LOG-29.2): nothing is stored, the input stays with its text and names the reason. The next attempt has a new `command_id`.
6. **LOG-31.6 `conflict`:** as 31.5, with "Changed in the meantime" and the present value, if the answer has one. "Save anyway" sends the entry again with the present numbers.
7. **LOG-31.7 `outdated`:** if the trip of the input is one row again after loading (31.8), or exactly one row lies on its kilometres, the input moves there and says "Trip changed, please check"; nothing is sent by itself. Otherwise the input closes, and the bar says "Trip no longer exists"; the text of a note stands in it and can be copied.
8. **LOG-31.8** A refresh changes neither the text, the cursor nor the selection inside an input, nor whether it is open. After a refresh, also after a restart, an input belongs to the row with the same unit, kilometres and times. It keeps the numbers of 31.1.
9. **LOG-31.9** With another area, period, vehicle or filter an input with changed text is kept in memory and is there again with its row. It ends with "Cancel", with saving, or with the page. Several rows can have an input at once, each row one.
10. **LOG-31.10** Before sending, the page turns tabs in a note into spaces and removes other control characters except line breaks, and removes spaces around a name. A longer text than allowed cannot be entered.
11. **LOG-31.11 Numbers:** a comma and a point are both a decimal separator; everything else that is no number is refused by the page with "Enter a number".
12. **LOG-31.12 Times** are entered as date and time to the minute in the time zone of Home Assistant, whatever the browser has. A minute that contains the limit of LOG-30.2 stands for this limit. A time that exists twice on the day of a clock change is the first one that lies within the limits; one that does not exist is refused by the page with "Time does not exist".
13. **LOG-31.13** If the version of the page differs from that of `info`, nothing can be entered. The page says "New version installed" with "Refresh page" as before if the version of its configuration differs, too, otherwise "Restart Home Assistant" in place of the content.
14. **LOG-31.14** Results are announced to a screen reader. After an entry the focus is on the button it was opened with, or on the opened row if this button is gone. Escape does not discard a changed text.

### LOG-32 Area "Trips" [LOG-08, LOG-13, LOG-22 to LOG-27; F-68, F-70, F-72, F-73]

1. **LOG-32.1** The area shows the rows of `logbook` with everything the rows of `trips` showed. The heading of a day shows `distance`; with a filter for the driver it shows "{listed} of {distance}".
2. **LOG-32.2** A closed row names its driver, "Several drivers" for `mixed`, and "No driver" for `open` only if at least one driver exists. An unexplained distance and a running trip have none of the three. Further marks on it: "Note", "Entered by hand" for a manual trip, "Part of a trip" for a part, "Hidden".
3. **LOG-32.3** The opened row of an ended trip shows, below what it showed before: the driver as a choice of all active drivers and "None", with the present one marked, also if it is inactive; the notes in their order; and the buttons "Note", "Split" if `places` is not null, and "Hide" or "Show again". A tap on another driver stores it at once. Without any driver "Add driver" leads to the area "Entries".
4. **LOG-32.4** `wider_entry` is explained as "Entered for the whole trip".
5. **LOG-32.5** A day with hidden rows says how many and their distance. A day with nothing but hidden rows is listed with this line only.
6. **LOG-32.6** The filter for the driver offers "All", "Without driver" and every driver, inactive ones too; beside it stands the switch "Hidden trips". Both are missing as long as there is no driver and no hidden row in the period.
7. **LOG-32.7 Note:** a text field with the present note. Several notes are joined with line breaks, if they are short enough together, otherwise the first one stands in it and the others above it. An empty text removes the note.

### LOG-33 Several trips [LOG-20.6, LOG-23.1, LOG-27; F-71]

1. **LOG-33.1** "Select" shows a box at every ended trip and a bar at the lower edge with the number selected, "All", the drivers with "None", "Hide" and "Cancel". Rows without a box: running trips and unexplained distance. Rows cannot be opened meanwhile.
2. **LOG-33.2** "All" selects all trips of the period that fit the filters, loading the pages that are missing. Above the limit of LOG-30.7 it selects the newest ones up to it and says "{count} of {all} selected". At the limit no further box can be selected.
3. **LOG-33.3** A refresh keeps the selection; a row belongs to it as in LOG-31.8. Rows that no longer exist drop out, and the number follows. Another period, filter, vehicle or area ends it.
4. **LOG-33.4** "Show again" replaces "Hide" if all selected trips are hidden.
5. **LOG-33.5** With `conflict` or `outdated` nothing is stored. The trips concerned are taken out of the selection and stay marked "Changed in the meantime", and the bar says how many; the rest can be stored with the next tap.
6. **LOG-33.6** After storing, the selection ends, and the bar of LOG-31.3 names the number of trips.

### LOG-34 Splitting and trips by hand [LOG-25, LOG-26]

1. **LOG-34.1 Split** asks for the distance of the first part as a whole number and, optionally, for the time of the stop. The first part ends at the whole kilometre of the odometer that lies this distance after the start of the trip, rounded to a whole number. Before saving both distances are shown as they will be.
2. **LOG-34.2** The parts of a trip stand together, with the line "Parts of one trip" and its distance and energy, once. A part has the line "Whole trip" instead of an energy.
3. **LOG-34.3** A part with a split at its start offers "Join with the part before", which removes this split.
4. **LOG-34.4 Trip by hand:** an opened unexplained distance offers "Enter trip" if `places` is not null, with distance, unexplained distance before it, start and end. At first the distance is all of it, the distance before it 0, the times empty. The page names the possible times.
5. **LOG-34.5** A manual trip offers "Remove".

### LOG-35 Area "Charging" [LOG-14, LOG-28.5, ENE-40, ENE-41; F-74]

1. **LOG-35.1** The area shows the charges of `charge_entries` with everything the rows of `charges` showed.
2. **LOG-35.2 Receipt:** the opened row of an ended charge offers "Receipt" with the delivered energy in kWh. With several stops it says "All receipts together". A stored one is shown with its value and can be changed or removed. If it is not used, the row says why: "Contradicts the battery level" or "Recorded charges count".
3. **LOG-35.3 Wallbox:** the opened row names the time of its session and whether it was linked by hand, and offers "Other vehicle" and every other charge of `candidates`; a link by hand also offers "Automatic".
4. **LOG-35.4** The switch "Wallbox without charge" adds the sessions without a charge as rows, with their time and, if entered, "Other vehicle". Opened, such a row offers its `candidates`, "Other vehicle" and, with a link by hand, "Automatic".
5. **LOG-35.5** An imported charge offers no link.

### LOG-36 Area "Entries" [LOG-21, LOG-28.3, LOG-28.4; F-69]

1. **LOG-36.1** The page has a sixth area `entries` between `vehicle` and `quality`, without a period. It shows in this order: "Needs a look", "Drivers", "All entries".
2. **LOG-36.2 Needs a look** lists the entries of `attention` with kind, value, date and distance and the reason: "No matching trip" (`orphaned`), "Trip was recorded" (`superseded`), the reasons of LOG-35.2 and "Several for one charge" (`unused`), and the trips with "Several drivers" (`mixed`). Each entry that can be undone offers it. Without any the card is missing. Nothing else on the page points to it (GRD-02).
3. **LOG-36.3 Drivers** lists all, inactive ones last, with "Rename" and "Deactivate" or "Activate", and offers "Add driver". These entries have no undo.
4. **LOG-36.4 All entries** lists the commands of the vehicle, latest first, in pages: what was entered, for which trip or how many, when and by whom. An undone one is marked "Undone". "Undo" stands at every command with `undo`; if it is refused with `overlap` or `outside`, the reason is shown at it. Commands `undo` say what they concerned.
5. **LOG-36.5** `corrections` is read only in this area. With `revision_changed` it is loaded again like the other lists.

### LOG-37 Events in the area "Vehicle" [ENE-39, LOG-18; F-63, F-69]

1. **LOG-37.1** The area gets the card "Events" below "Changed consumption": all markers, the latest first, with kind, date and note, each with "Change" and "Remove", and "Add event". It is shown in every state of the energy.
2. **LOG-37.2** The input has kind, date and time (at first now) and a note.
3. **LOG-37.3** While the vehicle has no tyre marker, the input for one says: "Then enter every tyre change. Base consumption unknown for 1 to 2 months".

### Texts

F-36 applies.

| English | German |
|---|---|
| Entries | Einträge |
| Driver / No driver / None | Fahrer / Kein Fahrer / Keiner |
| Several drivers | Mehrere Fahrer |
| Add driver | Fahrer hinzufügen |
| Entered for the whole trip | Für die ganze Fahrt eingetragen |
| All / Without driver | Alle / Ohne Fahrer |
| Hidden trips | Ausgeblendete Fahrten |
| {count} hidden · {distance} | {count} ausgeblendet · {distance} |
| {listed} of {distance} | {listed} von {distance} |
| Hide / Show again | Ausblenden / Wieder anzeigen |
| Note | Notiz |
| Split | Teilen |
| First part / Second part | Erster Teil / Zweiter Teil |
| Time of the stop (optional) | Zeit des Halts (optional) |
| Parts of one trip | Teile einer Fahrt |
| Whole trip | Ganze Fahrt |
| Join with the part before | Mit dem Teil davor verbinden |
| Enter trip | Fahrt nachtragen |
| Unexplained before it | Davor ungeklärt |
| Possible: {lo} to {hi} | Möglich: {lo} bis {hi} |
| Entered by hand | Nachgetragen |
| Remove | Entfernen |
| Select / All / Cancel | Auswählen / Alle / Abbrechen |
| {count} selected | {count} ausgewählt |
| {count} of {all} selected | {count} von {all} ausgewählt |
| {count} changed in the meantime | {count} inzwischen geändert |
| Save / Discard / Try again / Close | Speichern / Verwerfen / Erneut versuchen / Schließen |
| Saved / Undone | Gespeichert / Rückgängig gemacht |
| Undo / Redo | Rückgängig / Wiederherstellen |
| Not confirmed | Nicht bestätigt |
| Changed in the meantime | Inzwischen geändert |
| Save anyway | Trotzdem speichern |
| Trip changed, please check | Fahrt geändert, bitte prüfen |
| Trip no longer exists | Fahrt gibt es nicht mehr |
| Enter a number | Zahl eingeben |
| Time does not exist | Zeit gibt es nicht |
| Outside the possible range | Außerhalb des möglichen Bereichs |
| Overlaps another entry | Überschneidet einen anderen Eintrag |
| Name already used | Name schon vergeben |
| Receipt | Beleg |
| Delivered energy | Geladene Energie laut Beleg |
| All receipts together | Alle Belege zusammen |
| Contradicts the battery level | Widerspricht dem Akkustand |
| Recorded charges count | Aufgezeichnete Ladungen zählen |
| Several for one charge | Mehrere für einen Ladevorgang |
| Linked by hand | Von Hand zugeordnet |
| Other vehicle / Automatic | Anderes Fahrzeug / Automatisch |
| Wallbox without charge | Wallbox ohne Ladevorgang |
| Needs a look | Bitte ansehen |
| No matching trip | Keine passende Fahrt |
| Trip was recorded | Fahrt wurde aufgezeichnet |
| All entries | Alle Einträge |
| Rename / Deactivate / Activate | Umbenennen / Deaktivieren / Aktivieren |
| Events / Add event | Ereignisse / Ereignis hinzufügen |
| Summer tyres / Winter tyres | Sommerreifen / Winterreifen |
| Software update / Workshop | Software-Update / Werkstatt |
| Then enter every tyre change. Base consumption unknown for 1 to 2 months | Danach jeden Reifenwechsel eintragen. Grundverbrauch 1 bis 2 Monate unbekannt |

## 5 Tests

The rules of section 6.1 of `spec-0.3.md` apply; `tests/test_rules.py` reads
this document as well once it is implemented. P, N and B as in
`spec-0.2.x.md`. No new parameters.

| ID | Requirement | Test | Passed when | Fault it must reject |
|---|---|---|---|---|
| T-LOG-26 | LOG-30 | P: the cases of `trips` and `charges` from T-LOG-07 on the new commands; hidden trip, part of a trip hidden, trip over midnight, each with and without hidden ones; driver filter; `places` and `times` sent back as the command they belong to: lowest, highest and one beyond, for trips of 1, 2 and 3 km, a start without a lower bound, a running trip; three parts; commands with 1 and 500 targets; undo of an undo; a session with no, one and two charges in reach, one linked by hand, an imported one | What the API offers is accepted, one beyond refused; every field in `shapes.json` | An offer that the command refuses |
| T-LOG-27 | LOG-31, LOG-33 | N, with a simulated backend: every code of LOG-29 and an unknown one, a lost connection, each for an input, a tap and a selection; repetition after an unclear answer; second tap while a command runs; refresh, restart and new evaluation with an open input; expected numbers after a refresh in between; 499, 500 and 501 trips on several pages; tab, NUL, line break, emoji at the limit of the length; "12,5", "12.5", "1.234,5", "", "abc"; both days of a clock change in the time zone of Home Assistant while the browser has another; first and last minute of a trip; version of page, program and configuration in all combinations | The named reaction; the same `command_id` only for a repetition | A second command after an unclear answer; an entry with numbers the user has not seen; a lost text |
| T-LOG-28 | LOG-32, LOG-34 to LOG-37 | N: every field of the answers in every value on a row, closed and opened; no driver, only inactive ones; days with hidden rows only; parts whose first one is filtered out; texts in both languages; examples from answers of the API | Exactly the lines and buttons named by the rule; those that must not appear are asserted too | A button for a command that is not allowed |
| T-LOG-29 | LOG-09, LOG-31 to LOG-37 | B: `check.html` with six areas and a simulated backend that stores: assign, select, undo, note, split, trip by hand, receipt, link, driver, event, each once by touch and once by keyboard; refresh while typing; English and German, light and dark, 320, 390 and 1,100 pixels; HTML characters in names and notes; a page without `crypto.randomUUID` | As T-LOG-09; text and cursor survive; the bar covers neither the last row nor the input | Executed markup; anything in browser storage |
| T-LOG-04 (write part) | LOG-31 to LOG-37 | R, after the update with the owner's approval: the owner makes and undoes one entry of each kind they need; the check afterwards is read-only | The entry is there and gone again; no error in the log; sensors equal to before | – |

## 6 Order of work

1. API with T-LOG-26; the tests of `trips` and `charges` move to the new commands.
2. Entering without a view: commands, inputs, times, selection (T-LOG-27).
3. Trips with driver, note, hiding, selection; then splitting and trips by hand.
4. Area "Entries", charging, events (T-LOG-28).
5. T-LOG-29 in a browser, independent review of the code, README and support matrix, release 0.4.1 with the owner's approval, update on R after a current backup.

The page can be released after step 3 with the area "Entries" of step 4; the
rest could follow as 0.4.2 if the owner wants to use the drivers earlier.

## 7 Differences

| Topic | So far | Here | Reason |
|---|---|---|---|
| Areas of the page (LOG-18) | Five | Six | F-69 |
| `trips`, `charges` (LOG-05, D-78) | Commands of the API | Replaced | D-83 |
| Distance of a day in "Trips" (LOG-05) | The distance driven on this day | The distance of the trips that began on it | It is the sum of the rows below it. Differs only for a trip over midnight; the chart of the overview keeps the other one |
| `splits`, `targets` (LOG-28) | List; every target | LOG-30.3, LOG-30.4 | Nobody else uses them |
| Conflict preview (LOG-02) | Before storing | After the attempt, with the present value | D-89 |
| The page (LOG-08) | Shows only | Stores entries | This stage |
| "Restart Home Assistant" (LOG-18.2) | Only in the area "Vehicle" | For the whole page | D-86 |

## 8 Not in this stage

- Suggestions for drivers (K), distance per driver and other sums (I, J), export.
- Entries by users who are not administrators (F-57), a default driver (F-59).
- Assigning a driver in the overview.
- Local place names and saved filters (SHOULD in LOG-02).
