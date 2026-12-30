# Škoda Analytics – Implementation specification 0.4.1 (logbook views)

| | |
|---|---|
| **Version** | 1.0 (approved by the owner on 2026-12-27; reviewed twice by an independent reviewer, section 9); decisions and parameters taken over into `specification.md` 3.4, whose chapter 11 counts for the parameters |
| **Date** | 2026-12-27 |
| **Refines** | Stage H of `roadmap.md`: LOG-01 (logbook, drivers), LOG-02 (operation), the display of LOG-20 to LOG-29 and ENE-39 to ENE-41, the write part of T-LOG-04 of `specification.md` 3.3 |
| **Release** | 0.4.1: everything 0.4.0 can store can be entered on the page; no schema change, no new evaluation |
| **Status** | Binding. Earlier stage specifications stay in force; this document adds to them and replaces only what section 7 lists. |

Release 0.4.0 stores drivers, notes, splits, manual trips, receipts, wallbox
links and events, but only through the API. This stage puts them on the page.
The page decides nothing: what is allowed, what an entry means and what it
changes stays in 0.4.0.

Every rule of section 4 has a number and states one thing that a test can
decide, as in `spec-0.3.md`.

## 1 Basis

Found in the code and in the documentation of browsers, not assumed:

- The page rebuilds all its elements on every refresh, at least with every
  publication. Text that is being entered would be lost. Keeping the input
  field and moving it into the new page is not enough: tried in a browser, it
  loses the focus, which closes the keyboard of a phone.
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
- Tried with 0.4.0: an entry for three trips of which one vanished is listed
  as a whole under `attention`, and its undo takes the driver from the other
  two as well. A split trip that began shortly before midnight can have its
  second part on the next day. With two configured vehicles, "another vehicle"
  entered for one takes the wallbox energy from the other. Nobody could enter
  anything of this on the page so far; this stage corrects all three
  (LOG-30.4, 30.8, 30.9).

## 2 Owner decisions

Decided by the owner on 2026-12-27, each as recommended.

| ID | Question | Recommendation | Affects |
|---|---|---|---|
| F-68 | Where does the logbook stand? | **In the area "Trips"**: one list, with driver and entries at the trips. **Consequence:** the list shows the entries, so its trips can be split or hidden and differ in number from the overview (F-62). **Alternative:** an area of its own beside "Trips" with nearly the same list twice | LOG-32 |
| F-69 | Where do drivers and earlier entries stand? | **In a sixth area "Entries"**: what needs a look, the drivers, all entries with undo. Receipts and wallbox are entered at the charge, tyre changes and other events in the area "Vehicle". **Consequence:** the statistics of 0.5 will be the seventh area; on a phone the row of areas scrolls. An entry for several trips of which only some no longer exist stays listed; it can only be undone as a whole under "All entries". **Alternative:** at the end of "Data quality" | LOG-36, LOG-37 |
| F-70 | How is something entered? | **In the opened row, without a separate window.** A tap on a driver stores at once; everything with an input has "Save". After each entry "Undo" stands at the lower edge. **Consequence:** a wrong tap is stored, but undone with one more. While an input is open, the page does not refresh; leaving the area with "Back" or closing the page loses its text. **Alternative:** "Save" for the driver as well: one tap more per trip | LOG-31, LOG-32 |
| F-71 | How are many trips assigned? | **"Select" shows a box at every trip, and "All without driver" takes all such trips of the period**, at most 500 at once. Trips with one or several drivers are never taken by it, only by ticking them singly. **Consequence:** the step can only be undone as a whole, and no longer once one of its trips was changed (F-59). A long history takes one step per 500 trips and at least one per year, the longest period. **Alternative:** "All" includes trips with a driver, which are then overwritten | LOG-33 |
| F-72 | When does a trip say "No driver"? | **Only while there is an active driver.** Whoever keeps no logbook sees no more than today. **Alternative:** always | LOG-32.2 |
| F-73 | How visible are hidden trips? | **They are missing from the list; the day says "1 hidden · 12 km".** A switch shows them, marked, with "Show again". Sums keep them (LOG-27.3). **Alternative:** without the hint, the distance of the day would not match its trips | LOG-32.5 |
| F-74 | Are wallbox sessions without a charge shown? | **Only on request**, by a switch in "Charging". With a second car at the wallbox they would otherwise fill the list. **Consequence:** with a second Škoda in the integration, a session linked to it is not listed for the first one; it has to be released there first. **Alternative:** always | LOG-35.4 |

## 3 Developer decisions

| ID | Decision | Reason |
|---|---|---|
| D-83 | The page uses `logbook` instead of `trips` and `charge_entries` instead of `charges`; the two old commands are removed | Two answers for one list would have to be kept equal; nothing else uses them |
| D-84 | Limits, possible times and places, and charges that can be linked come from the API | One place for the rules (as D-69). The page contains no limits of its own; it refuses what lies beyond those delivered, everything else the server decides |
| D-85 | Only one input is open at a time, and while it is, the page does not refresh | Section 1. What has changed meanwhile the server notices at saving (LOG-24); so an input needs no rule for every change under it |
| D-86 | The page has its own version as a constant; a test compares it with `manifest.json` | Only so can new files notice an old program (section 1) |
| D-87 | The ID of a command is made with `crypto.getRandomValues` | Section 1 |
| D-88 | "Undo" has no time limit | A message that vanishes by itself cannot be reached by everybody (keyboard, screen reader) |
| D-89 | A conflict is shown after the attempt, not before | A preview would need a request with every input and could be outdated the next moment |

## 4 Requirements

### LOG-30 API [LOG-28, LOG-05; D-83, D-84]

1. **LOG-30.1** `logbook` lists the days that `trips` listed and every day with a row, each with `strip`. `distance` is the sum of the rows of the day, hidden ones included, and null without rows and without evidence. `listed` is the distance of the rows it delivers. A trip whose rows are all hidden is missing from the strip unless hidden ones are asked for. With a filter for the driver only days with a row are listed. The answer gets `hidden`, the number of hidden rows in the whole period, and `drivers` as the command `drivers` delivers them.
2. **LOG-30.2** Every row gets `places` with `lo` and `hi`: the lowest and the highest whole number that `split` accepts as `at`, on unexplained distance the lowest `lo` and the highest `hi` that `manual_trip` accepts; null if there is none, if the row has not ended or if no time is left for it. It also gets `times` with `lo` and `hi`: the earliest and the latest time these two commands accept, `lo` null without a limit. On unexplained distance the manual trips before and after it narrow `times`.
3. **LOG-30.3** `splits` becomes an object with `start` and `end`: the number of the split that made this end, or null.
4. **LOG-30.4** `group` is there only for the parts of a split and names the row that was split, a recorded or a manual trip: `key`, `distance`, `energy`, the last one on every part (null for a manual trip). All parts belong to the day on which the whole trip begins, also in the sensors of ANA-11. A manual trip and the unexplained distance left beside it have no `energy` (null), because the known one is that of both together.
5. **LOG-30.5** In `corrections` every command has, instead of `targets`: `count` of its rows, charges or sessions (the charge of a `link` does not count), `distance` of its rows together, `start` of the earliest and `end` of the latest. A command that removes, changes or undoes another one has these of the first command it goes back to, and `concerned` names the kind of the one in `concerns`.
6. **LOG-30.6** `charge_entries` accepts `sessions` (default false). A wallbox session without a charge is a row only if it is true, and never if it follows a charge (`after`, TRP-12).
7. **LOG-30.7** `session` of a charge is null or the session itself with the fields a session has as a row. Every session gets `candidates`: the charges that `link` accepts for it now, each with `target`, `start`, `soc_gain` and its number for `link`.
8. **LOG-30.8** "Another vehicle" (ENE-41.1) removes only the link to a charge of the vehicle it was entered for; an automatic link to another configured vehicle stays. A session linked to another configured vehicle is not delivered.
9. **LOG-30.9** An entry in `orphaned` has in `count`, `distance`, `start` and `end` only the targets that are orphaned (LOG-22.6), and `of` with the number of all its targets. Its `undo` is true only if none of its targets has a row.
10. **LOG-30.10** `info` gets `limits` with PAR-101, 102, 103 and 105.
11. **LOG-30.11** `trips` and `charges` no longer exist. All other fields keep their name, meaning and rounding.

### LOG-31 Entering [LOG-20, LOG-24, LOG-29; F-70, D-85 to D-89]

1. **LOG-31.1** An entry is one command with a new `command_id`. The expected numbers are those of the rows as they are shown when it is sent.
2. **LOG-31.2** Only one command runs at a time. Until its answer all buttons that store something are disabled. From sending until an answer that is not unclear (31.5) an input cannot be changed.
3. **LOG-31.3 Lower bar:** results stand in a bar at the lower edge that is visible wherever the page is scrolled to. It stays until the next entry, a change of area or vehicle, or "Close". The bar of a selection (LOG-33.1) takes its place; an unclear result goes before both.
4. **LOG-31.4 Stored:** the input closes, and the bar says what was stored, with "Undo" if the command can be undone. After an undo it offers "Redo", which undoes the undo.
5. **LOG-31.5 Unclear:** `timeout`, `paused`, `no_writer`, `failed`, `not_loaded`, `unauthorized`, a lost connection and every code LOG-29 does not list. The bar says "Not confirmed" with the reason and stays, also after a change of area. "Try again" sends the same command with the same `command_id`. Until an answer that is not in this list, or "Discard", nothing else can be stored. "Discard" closes the input and loads the page again.
6. **LOG-31.6 Refused** (every other code of LOG-29.2): nothing is stored, an input stays with its text, and the bar names the reason. The next attempt has a new `command_id`.
7. **LOG-31.7 `conflict`:** as 31.6, with "Changed in the meantime" and the present value, if the answer has one. "Save anyway" sends the entry again with the present numbers. For `undo` there is no "Save anyway".
8. **LOG-31.8 `outdated`:** nothing is stored, and the page is loaded again. An input opens again with its text on the row with the same unit, kilometres and times, or on the charge or session with the same times, and the bar says "Changed, please check". Without such a row the bar says "No longer available" and contains the text of a note, so that it can be copied.
9. **LOG-31.9 One input:** while an input is open, nothing on the page is loaded or built anew, neither by a publication nor by the live state or another width. What was left out is made up for when it closes. The rest of the page can be read and scrolled.
10. **LOG-31.10** If its text was changed, everything on the page that would close the input (another row or button, area, period, vehicle, filter) leaves it open, shows it and says "Save or cancel first". Only "Cancel", saving and leaving close it; "Back" to another area is leaving, and the text is lost. Escape does the same as "Cancel" as long as nothing was changed.
11. **LOG-31.11** Before sending, the page turns tabs in a note into spaces and removes other control characters except line breaks, and removes spaces around a name. A longer text than allowed cannot be entered.
12. **LOG-31.12 Numbers:** a comma and a point are both a decimal separator. What is no number, or not a whole one where LOG-25 and LOG-26 ask for it, the page refuses with "Enter a number" or "Enter a whole number"; what lies beyond `places` or `limits` with "Possible: … to …".
13. **LOG-31.13 Times** are entered as date and time to the minute in the time zone of Home Assistant, whatever the browser has. A minute that contains a limit of LOG-30.2 stands for this limit. A time that exists twice on the day of a clock change is the first one that lies within the limits and, for an end, after the start. One that does not exist is refused by the page with "Time does not exist".
14. **LOG-31.14** If the version of the page differs from that of `info`, nothing can be entered, and the page says "New version installed" with "Refresh page" if the version of its configuration differs from `info`, too, otherwise "Restart Home Assistant" in place of the content.
15. **LOG-31.15** Results are announced to a screen reader. After an entry the focus is on the button it was made with. If this is gone, it is on the opened row, then on the row that took its place, then on the heading of the area.

### LOG-32 Area "Trips" [LOG-08, LOG-13, LOG-22 to LOG-27; F-68, F-70, F-72, F-73]

1. **LOG-32.1** The area shows the rows of `logbook` with everything the rows of `trips` showed. The heading of a day shows `distance`; with a filter for the driver it shows "{listed} of {distance}".
2. **LOG-32.2** A closed row names its driver, "Several drivers" for `mixed`, and "No driver" for `open` only while there is an active driver. An unexplained distance and a running trip have none of the three. Further marks on it: "Note", "Entered by hand" for a manual trip, "Hidden".
3. **LOG-32.3** The opened row of an ended trip shows, below what it showed before: the driver as a choice of all active drivers and "None", with the present one marked, also if it is inactive; the notes in their order; and the buttons "Note", "Split" if `places` is not null, and "Hide" or "Show again". A tap on another driver stores it at once. Without an active driver "Add driver" leads to the area "Entries".
4. **LOG-32.4** `wider_entry` is explained as "Entered for the whole trip".
5. **LOG-32.5** A day with hidden rows says how many and their distance. A day with nothing but hidden rows is listed with this line only.
6. **LOG-32.6** The filter for the driver offers "All trips", "Without driver" and every driver, inactive ones too; it is missing without any driver. The switch "Hidden trips" stands beside it if the period has hidden rows or the switch is on.
7. **LOG-32.7 Note:** a text field with the present note. Several notes are joined with line breaks, if they are short enough together; otherwise the first one stands in it and the others above it. An empty text removes the note.

### LOG-33 Several trips [LOG-20.6, LOG-23.1, LOG-27; F-71]

1. **LOG-33.1** "Select" shows a box at every ended trip and in the lower bar the number selected, one button for all, the active drivers with "None", "Hide" and "Cancel". Rows without a box: running trips and unexplained distance. Rows cannot be opened meanwhile.
2. **LOG-33.2** While there is an active driver and no filter for a driver, the button is called "All without driver" and selects the trips of the period that are `open`. Otherwise it is called "Select all" and selects all trips that fit the filter. Trips already ticked stay selected. It loads the pages that are missing. Above the limit of LOG-30.10 it selects the newest ones up to it, and the bar says "{count} of {all} selected". At the limit no further box can be ticked.
3. **LOG-33.3** If `assigned` or `mixed` trips are selected, the bar says "{count} with driver".
4. **LOG-33.4** A refresh keeps the selection. A row belongs to it if unit, kilometres and times are the same; others drop out, and the number follows. Another period, filter, vehicle or area ends it.
5. **LOG-33.5** "Show again" replaces "Hide" if all selected trips are hidden.
6. **LOG-33.6** With `conflict` or `outdated` nothing is stored, and the page is loaded again. The trips concerned are taken out of the selection; the bar says how many, and those that still exist are marked "Changed in the meantime". The rest can be stored with the next tap.
7. **LOG-33.7** After storing, the selection ends, and the bar names the number of trips.

### LOG-34 Splitting and trips by hand [LOG-25, LOG-26]

1. **LOG-34.1 Split** asks for the distance of the first part as a whole number and, optionally, for the time of the stop. The place of the split is the odometer value at the start of the trip plus this distance, rounded to a whole number. Before saving both distances are shown as they will be.
2. **LOG-34.2** The parts of a trip stand together under the line "Parts of one trip" with the distance of `group` and its energy, once, also if some of them are filtered out or hidden. A part itself shows no energy.
3. **LOG-34.3** A part with a split at its start offers "Join with the part before", which removes this split.
4. **LOG-34.4 Trip by hand:** an opened unexplained distance offers "Enter trip" if `places` is not null, with distance, unexplained distance before it, start and end. At first the distance is all of `places`, the distance before it 0, the times empty. The page names the possible times.
5. **LOG-34.5** A manual trip that is not split offers "Remove".

### LOG-35 Area "Charging" [LOG-14, LOG-28.5, ENE-40, ENE-41; F-74]

1. **LOG-35.1** The area shows the charges of `charge_entries` with everything the rows of `charges` showed.
2. **LOG-35.2 Receipt:** the opened row of an ended charge offers "Receipt" with the delivered energy in kWh. With several stops it says "All receipts together". A stored one is shown with its value and can be changed or removed. If it is not used, the row says why: "Contradicts the battery level" or "Recorded charges used". The origin of an energy with a receipt says so.
3. **LOG-35.3 Wallbox:** the opened row names the time of its session and whether it was linked by hand, and offers "Other vehicle" and every other charge of `candidates`; a link by hand also offers "Automatic".
4. **LOG-35.4** The switch "Wallbox without charge" adds the sessions without a charge as rows, with their time and, if entered, "Other vehicle". Opened, such a row offers its `candidates`, "Other vehicle" and, with a link by hand, "Automatic". A charge without a session that may have been at the wallbox (`wallbox_candidate`) offers to turn the switch on.
5. **LOG-35.5** An imported charge offers no link.

### LOG-36 Area "Entries" [LOG-21, LOG-28.3, LOG-28.4; F-69]

1. **LOG-36.1** The page has a sixth area `entries` between `vehicle` and `quality`, without a period. It shows in this order: "Needs a look", "Drivers", "All entries".
2. **LOG-36.2 Needs a look** lists the entries of `attention` with kind, value, date and distance and the reason: "No matching trip" (`orphaned`), "Trip was recorded" (`superseded`), the reasons of LOG-35.2 and "Several for one charge" (`unused`), and the trips with "Several drivers" (`mixed`). If only some trips of an entry are meant, it says "{count} of {of} trips". An entry with `undo` offers it. Without any the card is missing. Nothing else on the page points to it (GRD-02).
3. **LOG-36.3 Drivers** lists all, inactive ones last, with "Rename" and "Deactivate" or "Activate", and offers "Add driver". These entries have no undo.
4. **LOG-36.4 All entries** lists the commands of the vehicle, latest first, in pages: what was entered, for which trip or how many, when and by whom. An undone one is marked "Undone". "Undo" stands at every command with `undo`; if it is refused with `overlap` or `outside`, the reason is shown at it. Commands `undo` say what they concerned.
5. **LOG-36.5** `corrections` is read only in this area. Its pages and `revision_changed` are handled like those of the other lists.

### LOG-37 Events in the area "Vehicle" [ENE-39, LOG-18; F-63, F-69]

1. **LOG-37.1** The area gets the card "Events" below "Changed consumption": all markers, the latest first, with kind, date and note, each with "Change" and "Remove", and "Add event". It is shown in every state of the energy, also where LOG-18.2 shows one card in place of all others.
2. **LOG-37.2** The input has kind, date and time (at first now) and a note.
3. **LOG-37.3** While the vehicle has no tyre marker, the input for one says: "Then enter every tyre change. Base consumption unknown for 1 to 2 months".

### Texts

F-36 applies. "Not possible" stands for `not_allowed`, "Not saved" for
`invalid_format`, `not_found` and `command_reused`; `not_ended` uses the text
of a running trip.

| English | German |
|---|---|
| Entries | Einträge |
| Save or cancel first | Erst speichern oder abbrechen |
| Changed, please check | Geändert, bitte prüfen |
| No longer available | Nicht mehr vorhanden |
| Enter a whole number | Ganze Zahl eingeben |
| Driver is inactive | Fahrer ist deaktiviert |
| Not possible | Nicht möglich |
| Not saved | Nicht gespeichert |
| All trips | Alle Fahrten |
| All without driver / Select all | Alle ohne Fahrer / Alle auswählen |
| {count} with driver | {count} mit Fahrer |
| {count} of {of} trips | {count} von {of} Fahrten |
| Battery level and receipt | Akkustand und Beleg |
| Battery level, wallbox and receipt | Akkustand, Wallbox und Beleg |
| Wallbox and receipt | Wallbox und Beleg |
| Driver / No driver / None | Fahrer / Kein Fahrer / Keiner |
| Several drivers | Mehrere Fahrer |
| Add driver | Fahrer hinzufügen |
| Entered for the whole trip | Für die ganze Fahrt eingetragen |
| Without driver | Ohne Fahrer |
| Hidden trips | Ausgeblendete Fahrten |
| {count} hidden · {distance} | {count} ausgeblendet · {distance} |
| {listed} of {distance} | {listed} von {distance} |
| Hide / Show again | Ausblenden / Wieder anzeigen |
| Note | Notiz |
| Split | Aufteilen |
| First part / Second part | Erster Teil / Zweiter Teil |
| Time of the stop (optional) | Zeit des Halts (optional) |
| Parts of one trip | Teile einer Fahrt |
| Join with the part before | Mit dem Teil davor verbinden |
| Enter trip | Fahrt nachtragen |
| Unexplained before it | Davor ungeklärt |
| Possible: {lo} to {hi} | Möglich: {lo} bis {hi} |
| Entered by hand | Nachgetragen |
| Remove | Entfernen |
| Select / Cancel | Auswählen / Abbrechen |
| {count} selected | {count} ausgewählt |
| {count} of {all} selected | {count} von {all} ausgewählt |
| {count} changed in the meantime | {count} inzwischen geändert |
| Save / Discard / Try again / Close | Speichern / Verwerfen / Erneut versuchen / Schließen |
| Saved / Undone | Gespeichert / Rückgängig gemacht |
| Undo / Redo | Rückgängig / Wiederherstellen |
| Not confirmed | Nicht bestätigt |
| Changed in the meantime | Inzwischen geändert |
| Save anyway | Trotzdem speichern |
| Enter a number | Zahl eingeben |
| Time does not exist | Zeit gibt es nicht |
| Outside the possible range | Außerhalb des möglichen Bereichs |
| Overlaps another entry | Überschneidet einen anderen Eintrag |
| Name already used | Name schon vergeben |
| Receipt | Beleg |
| Delivered energy | Geladene Energie laut Beleg |
| All receipts together | Alle Belege zusammen |
| Contradicts the battery level | Widerspricht dem Akkustand |
| Recorded charges used | Aufgezeichnete Ladungen verwendet |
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
| T-LOG-26 | LOG-30 | P: the cases of `trips` and `charges` from T-LOG-07 on the new commands, a day without evidence among them; hidden trip, part of a trip hidden, trip over midnight, each with and without hidden ones; driver filter; a trip just before midnight and at the end of a month, split with and without a time, each part hidden or filtered out; manual trip over all and a part of the unexplained distance, also on a day of its own during an outage and with no time left beside it, split itself, two of them side by side; `places` and `times` sent back as the command they belong to: lowest, highest and one beyond, for trips of 1, 2 and 3 km, whole and fractional odometer values, a start without a lower bound, a running trip; commands with 1 and 500 targets, one, some and all of them without a row; removal, change, undo of an undo; a session with no, one and two charges in reach, one linked by hand, an imported one; two vehicles, the session linked to either, "another vehicle" entered for each | What the API offers is accepted, one beyond refused; distances and energies of a trip once; the other vehicle keeps its energy; every field in `shapes.json` | An offer that the command refuses; an undo in `attention` that changes a trip that is not listed |
| T-LOG-27 | LOG-31, LOG-33 | N, with a simulated backend: every code of LOG-29 and an unknown one, a lost connection, each for an input, a tap, a selection and an undo; after an unclear answer every code again, among them `not_loaded`; change of area with an unclear entry; second tap while a command runs; publication, live state, restart and another width with an open input; `outdated` with the same trip, other times, two trips, none, for a trip and a charge; typing after an unclear answer; "Back" with a changed text; 499, 500 and 501 trips on several pages, with one, several and no drivers, some ticked before, "All without driver" twice; tab, NUL, line break, emoji at the limit of the length; "12,5", "12.5", "1.234,5", "", "abc", 0; both days of a clock change in the time zone of Home Assistant while the browser has another, a trip over the hour that exists twice; first and last minute of a trip; version of page, program and configuration in all combinations | The named reaction; the same `command_id` only for a repetition | A second command after an unclear answer; a trip with a driver taken by "All without driver"; a lost text |
| T-LOG-28 | LOG-32, LOG-34 to LOG-37 | N: every field of the answers in every value on a row, closed and opened; no driver, only inactive ones; days with hidden rows only; parts whose first one is filtered out; every source, reason and code has a text in both languages; examples from answers of the API | Exactly the lines and buttons named by the rule; those that must not appear are asserted too | A button for a command that is not allowed; a key instead of a text |
| T-LOG-29 | LOG-09, LOG-31 to LOG-37 | B: `check.html` with six areas and a simulated backend that stores: assign, select, undo, note, split, trip by hand, receipt, link, driver, event, each once by touch and once by keyboard; a publication while typing; assigning with the filter "Without driver"; English and German, light and dark, 320, 390 and 1,100 pixels; HTML characters in names and notes; a page without `crypto.randomUUID` | As T-LOG-09; focus, text and cursor survive; the focus is never lost to the page; the bar covers neither the last row nor the input | Executed markup; anything in browser storage |
| T-LOG-04 (write part) | LOG-31 to LOG-37 | R, after the update with the owner's approval: the owner makes and undoes one entry of each kind they need, a note on a phone among them; the check afterwards is read-only | The entry is there and gone again; no error in the log; sensors equal to before | – |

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
| Order and states of the area "Vehicle" (LOG-18.2) | Four parts, or one card | A fifth part, always shown | LOG-37.1 |
| `trips`, `charges` (LOG-05, D-78) | Commands of the API | Replaced | D-83 |
| Distance of a day in "Trips" (LOG-05) | From the recorded segments | The sum of the rows, with manual trips on their own day | After an outage the unexplained distance stands on its last day, the trips entered for it on theirs. The chart of the overview stays as it is |
| Day of a part of a trip (LOG-28.1, ANA-11.1) | By its own start | The day of the whole trip | Otherwise the parts could stand on two days or in two months |
| Energy of a split trip (LOG-25.3), of a manual trip and beside it | Once for the group; reason `split` | On every part; none | LOG-30.4. The page shows it once |
| "Another vehicle" (ENE-41.1) | Precedence over every automatic link | Not over one to another configured vehicle | LOG-30.8 |
| Undo in `attention` (LOG-28.4) | Of the whole command | Only if none of its targets has a row | LOG-30.9 |
| `splits`, `targets` (LOG-28) | List; every target | LOG-30.3, LOG-30.5 | Nobody else uses them |
| Conflict preview (LOG-02) | Before storing | After the attempt, with the present value | D-89 |
| The page (LOG-08) | Shows only | Stores entries | This stage |
| "Restart Home Assistant" (LOG-18.2) | Only in the area "Vehicle" | For the whole page | D-86 |

Found while building:

| Topic | Approved text | Now | Reason |
|---|---|---|---|
| Fields of the answers (LOG-30.11) | All others unchanged | Every row, command and entry in question also has `unit` | Otherwise the page could not name a distance if a vehicle changed between km and mi |
| `concerned` of an undo (LOG-30.5) | The kind of the command in `concerns` | The kind of the first command that is not an undo; new `redone` tells whether it took effect again | After undo, redo and undo the page called everything restored |
| Mark "Undone" (LOG-36.4) | Every command without effect | New field `undone`; only undone ones | Joined splits and removed trips were called undone |
| Leaving the page (LOG-31.10) | Closes the input | Not when Home Assistant takes the page away after minutes in the background and puts it back | A text was lost without a word |
| Texts of the page, the sensors, the setup and the repair issues (all stage specifications) | Tables and examples in the documents | From 0.4.2 on the translation files alone are binding; the tables show the texts of their release | The owner asked on 2026-12-27 for shorter and catchier texts everywhere |
| Full note (LOG-31.11) | Nothing more can be entered | What is typed in front does not push out the end | The end of the note was lost |

## 8 Not in this stage

- Suggestions for drivers (K), distance per driver and other sums (I, J), export.
- Entries by users who are not administrators (F-57), a default driver (F-59).
- Assigning a driver in the overview.
- Local place names and saved filters (SHOULD in LOG-02).

## 9 Review

An independent reviewer compared draft 0.1 with the code and the binding
documents on 2026-12-27 and tried the cases with synthetic data.

| Finding | Result |
|---|---|
| Undo of an entry that needs a look took the driver from other trips | LOG-30.9, LOG-36.2 |
| `not_loaded` after an unclear answer counted as not stored | LOG-31.5 |
| Undecided to which row an input belongs after a refresh; focus and keyboard lost | D-85, LOG-31.8 to 31.10: one input, no refresh meanwhile |
| Trips by hand shown as parts of one trip; parts on two days; energy of a split trip missing | LOG-30.4, LOG-34.2 |
| "Other vehicle" took energy from a second vehicle | LOG-30.8 |
| Wrong statement about the distance of a day, 0 instead of no data | LOG-30.1, section 7 |
| Unclear state invisible; no focus after a trip leaves the list; "Save anyway" for an undo | LOG-31.3, 31.5, 31.7, 31.15 |
| "All" took the same trips twice and overwrote drivers | F-71, LOG-33.2, 33.3 |
| Possible times beside a manual trip, fractional odometer values | LOG-30.2, LOG-34.4 |
| Hidden rows of a long period, entry behind a removal, unknown driver | LOG-30.1, 30.5 |
| Clock change, versions, vehicle change, further texts, missing tests | LOG-31.3, 31.13, 31.14, texts, section 5 |

The same reviewer checked draft 0.2 on the same day and found the structure
right. Changed:

| Finding | Result |
|---|---|
| A manual trip during an outage had no day | LOG-30.1, section 7 |
| "All without driver" took trips with several drivers | F-71, LOG-33.2, 33.3 |
| An entry can stay under "Needs a look"; reassigned trips counted as orphaned | F-69, LOG-30.9 |
| Text typed after sending was lost; "Back" undecided | F-70, LOG-31.2, 31.10 |
| Input could open again on a trip where it is not allowed | LOG-31.8 |
| No time left beside a manual trip; two contents for the lower bar; trips already ticked | LOG-30.2, 31.3, 33.2 |
| Consequences missing in the decisions | F-70, F-71, F-74 |

After the implementation an independent reviewer examined the code on
2026-12-27, with experiments and faults put into the page. Fixed, each with a
test:

| Finding | Result |
|---|---|
| Text and selection lost when Home Assistant took the page away for a while | LOG-31.10 |
| "Undo" after a change of the vehicle went to the other one | LOG-31.4 |
| Half a date was stored as none | LOG-31.12 |
| Typing in a full note removed its end | LOG-31.11 |
| Reading `info` and "Show more" forgotten when an input opened | LOG-31.9 |
| A selection could still store after a new version | LOG-31.14 |
| Focus lost after "Try again", "Save anyway" and "Discard"; the same result not announced twice | LOG-31.15 |
| Trips could be ticked while the selection was being stored, or dropped out when a new day began | LOG-33.4 |
| Restored entries, joined splits and removed trips named wrongly | LOG-36.4 |
| Rules without a test that decides them | Section 5; faults put into the page are found |
