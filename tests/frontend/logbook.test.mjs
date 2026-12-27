// What the areas show and offer about entries (T-LOG-28): rows as the interface
// delivers them, closed and opened, and the commands that the inputs make.
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { test } from "node:test";

import { charges } from "../../custom_components/skoda_analytics/frontend/charging.js";
import { entries, eventsCard } from "../../custom_components/skoda_analytics/frontend/entries.js";
import { createForm } from "../../custom_components/skoda_analytics/frontend/forms.js";
import { trips } from "../../custom_components/skoda_analytics/frontend/logbook.js";
import ENERGY from "./energy.json" with { type: "json" };
import { NOW } from "./hass.js";
import { CHARGE, context, listed, opened, plain, root, texts, TRIP } from "./page.js";

const ANNA = { driver: "A", name: "Anna", active: true, number: 7 };
const BEN = { driver: "B", name: "Ben", active: false, number: 8 };
const people = (...drivers) => ({
  drivers,
  driverName: (id) => drivers.find((d) => d.driver === id)?.name ?? "",
});
const MIN = 60_000_000;
const open = { open: new Set(["a"]) };
/** All buttons below the rows by their texts, with whether they are pressed. */
const buttons = (found) =>
  found.all("act").filter((b) => !["select"].includes(b.dataset.id)).map((b) =>
    plain(b.text) + (b.attributes["aria-pressed"] === "true" ? " *" : ""),
  );
const press = (found, text) =>
  found.all("act").find((b) => plain(b.text) === text).fire("click");

test("the marks of a closed trip", async () => {
  // LOG-32.2
  for (const [drivers, changes, wanted] of [
    [[ANNA], {}, ["No driver"]],
    [[BEN], {}, []], // only inactive ones
    [[], {}, []],
    [[ANNA], { driver: "A", driver_state: "assigned" }, ["Anna"]],
    [[BEN], { driver: "B", driver_state: "assigned" }, ["Ben"]],
    [[ANNA], { driver_state: "mixed" }, ["Several drivers"]],
    [[], { driver_state: "mixed" }, ["Several drivers"]],
    [[ANNA], { class: "unallocated", driver_state: null }, ["Unexplained distance"]],
    [[ANNA], { state: "open", places: null }, ["in progress"]],
    [[], { notes: ["x"], hidden: true }, ["Note", "Hidden"]],
    [[], { class: "confirmed_manual", manual: 4, source: null }, ["Entered by hand"]],
    [[], { class: "combined_segment" }, ["Several trips possible"]],
  ]) {
    const c = await context("en", people(...drivers));
    const found = listed(c, trips, [{ ...TRIP, ...changes }]);
    assert.deepEqual(texts(found.all("tag")), wanted, JSON.stringify(changes));
    assert.deepEqual(buttons(found), []); // nothing to press on a closed row
  }
});

test("what an opened trip offers", async () => {
  // LOG-32.3, LOG-32.4, LOG-34.3 to LOG-34.5
  const byHand = { class: "confirmed_manual", manual: 4, source: null };
  const part = { key: "a", distance: 20, energy: null };
  for (const [drivers, changes, wanted] of [
    [[ANNA, BEN], {}, ["Anna", "None *", "Note", "Split", "Hide"]],
    [[ANNA, BEN], { driver: "B", driver_state: "assigned" }, ["Anna", "Ben *", "None", "Note", "Split", "Hide"]],
    [[ANNA], { driver_state: "mixed" }, ["Anna", "None", "Note", "Split", "Hide"]],
    [[BEN], {}, ["Add driver", "Note", "Split", "Hide"]],
    [[BEN], { driver: "B", driver_state: "assigned" }, ["Ben *", "None", "Add driver", "Note", "Split", "Hide"]],
    [[ANNA], { places: null, hidden: true }, ["Anna", "None *", "Note", "Show again"]],
    [[ANNA], { state: "open", places: null }, []],
    [[ANNA], { splits: { start: 9, end: null }, group: part },
      ["Anna", "None *", "Note", "Split", "Join with the part before", "Hide"]],
    [[ANNA], { splits: { start: null, end: 9 }, group: part }, ["Anna", "None *", "Note", "Split", "Hide"]],
    [[ANNA], byHand, ["Anna", "None *", "Note", "Split", "Hide", "Remove"]],
    [[ANNA], { ...byHand, splits: { start: null, end: 9 }, group: part }, ["Anna", "None *", "Note", "Split", "Hide"]],
    [[ANNA], { class: "unallocated", driver_state: null }, ["Enter trip"]],
    [[ANNA], { class: "unallocated", driver_state: null, places: null }, []],
  ]) {
    const c = await context("en", { ...open, ...people(...drivers) });
    const found = listed(c, trips, [{ ...TRIP, ...changes }]);
    assert.deepEqual(buttons(found), wanted, JSON.stringify(changes));
    const reading = listed({ ...c, canEnter: false }, trips, [{ ...TRIP, ...changes }]);
    assert.deepEqual(buttons(reading), []);
  }
  const c = await context("en", people(ANNA));
  assert.equal(opened(c, trips, { ...TRIP, wider_entry: true }).Driver, "Entered for the whole trip");
  assert.equal(opened(c, trips, TRIP).Driver, undefined);
  const found = opened(c, trips, { ...TRIP, ...byHand });
  assert.deepEqual([found.Source, found.Distance], ["Entered by hand", "20 km"]);
  const notes = listed({ ...c, ...open }, trips, [{ ...TRIP, notes: ["one", "two <b>"] }]);
  assert.deepEqual(texts(notes.all("text")), ["one", "two <b>"]);
});

test("the commands of the buttons at a trip", async () => {
  // LOG-31.1, LOG-32.3, LOG-34.3, LOG-34.5
  const stored = [];
  const c = await context("en", {
    ...open, ...people(ANNA), store: (fields) => stored.push(fields),
  });
  const trip = { ...TRIP, manual: 4, splits: { start: 9, end: null } };
  const found = listed(c, trips, [trip]);
  for (const text of ["Anna", "None", "Hide", "Join with the part before", "Remove"]) {
    press(found, text);
  }
  press(listed(c, trips, [{ ...TRIP, hidden: true }]), "Show again");
  const at = (expected) => [{ target: "T", expected }];
  assert.deepEqual(stored, [
    { kind: "assign", targets: at(1), driver: "A" }, // "None" is what it is now
    { kind: "hide", targets: at(2) },
    { kind: "remove_split", concerns: 9 },
    { kind: "remove_manual_trip", concerns: 4 },
    { kind: "restore", targets: at(2) },
  ]);
  // while a command runs nothing more is stored
  const waiting = listed({ ...c, busy: () => true }, trips, [trip]);
  press(waiting, "Anna");
  assert.equal(stored.length, 5);
  const storing = waiting.querySelectorAll("[data-stores]");
  assert.equal(storing.length, 5);
  assert.ok(storing.every((b) => b.attributes["aria-disabled"] === "true"));
});

test("days with hidden trips and a filter", async () => {
  // LOG-32.1, LOG-32.5
  const c = await context("en", people(ANNA));
  const hidden = { hidden: { rows: 2, distance: 12.5 } };
  const day = (rows, changes, more = {}) => listed({ ...c, ...more }, trips, rows, { day: changes });
  const some = day([TRIP], hidden);
  assert.ok(plain(some.text).includes("2 hidden · 12.5 km"));
  assert.equal(some.all("track").length, 1);
  const only = day([], { ...hidden, distance: 12.5 });
  assert.equal(plain(only.all("day")[0].text), "Thursday, January 112.5 km2 hidden · 12.5 km");
  assert.equal(only.all("track").length, 0);
  assert.ok(!day([TRIP], {}).text.includes("hidden"));
  assert.equal(day([], { distance: null }).all("dayhead")[0].children[1].text, "No data");
  const filtered = { filter: { ...c.filter, driver: "A" } };
  const head = day([TRIP], { distance: 32, listed: 20 }, filtered).all("dayhead")[0];
  assert.equal(plain(head.children[1].text), "20 km of 32 km");
});

test("filter, switch and selection above the list", async () => {
  // LOG-32.6, LOG-33.1
  const at = async (drivers, hidden, filter, more = {}, rows = [TRIP]) => {
    const c = await context("en", people(...drivers));
    const all = { ...c, ...more, filter: { ...c.filter, ...filter } };
    const [tools] = listed(all, trips, rows, { page: { hidden } }).all("tools");
    return [...(tools?.all("option") ?? []), ...(tools?.all("switch") ?? []), ...(tools?.all("end") ?? [])]
      .map((e) => plain(e.text));
  };
  const everyone = ["All trips", "Without driver", "Anna", "Ben"];
  assert.deepEqual(await at([], 0, {}), ["Select"]);
  assert.deepEqual(await at([ANNA, BEN], 0, {}), [...everyone, "Select"]);
  assert.deepEqual(await at([], 1, {}), ["Hidden trips", "Select"]);
  assert.deepEqual(await at([], 0, { hidden: true }), ["Hidden trips", "Select"]);
  assert.deepEqual(await at([], 0, {}, { canEnter: false }), []);
  assert.deepEqual(await at([], 0, {}, {}, [{ ...TRIP, state: "open" }]), []);
});

test("the parts of a trip stand together", async () => {
  // LOG-34.2
  const c = await context("en", people(ANNA));
  const group = { key: "a", distance: 20, energy: ENERGY.trips.window };
  const part = (key, changes) => ({ ...TRIP, key, group, distance: 8, ...changes });
  const other = { ...TRIP, key: "z" };
  const found = listed(c, trips, [other, part("b"), part("a"), { ...other, key: "y" }]);
  assert.deepEqual(texts(found.all("group")), [
    "Parts of one trip20 kmapprox. 3.1 kWh · 15.4 kWh/100 km",
  ]);
  assert.equal(found.all("part").length, 2);
  assert.equal(found.all("e").length, 0);
  // also if only one of them is shown; a trip entered by hand has no energy
  const one = listed(c, trips, [part("b", { group: { ...group, energy: null } })]);
  assert.deepEqual(texts(one.all("group")), ["Parts of one trip20 km"]);
  const two = listed(c, trips, [part("b"), part("x", { group: { ...group, key: "x" } })]);
  assert.equal(two.all("group").length, 2);
});

// ------------------------------------------------------------------ inputs

async function form(kind, item, changes = {}) {
  const c = await context("en", { now: () => NOW, ...changes });
  const made = createForm(c, kind, item, { cancel() {}, save() {} });
  const set = (values) => {
    made.values = values;
    return made.read() ?? plain(made.warning.text);
  };
  return { made, set, said: () => plain(made.preview.text) };
}

test("the input of a note", async () => {
  // LOG-32.7, LOG-31.11
  const targets = [{ target: "T", expected: 3 }];
  for (const [notes, value, above] of [
    [[], "", []], [["one"], "one", []], [["one", "two"], "one\ntwo", []],
    [["a".repeat(249), "b".repeat(250)], `${"a".repeat(249)}\n${"b".repeat(250)}`, []],
    [["🚗".repeat(249), "b".repeat(250)], `${"🚗".repeat(249)}\n${"b".repeat(250)}`, []],
    [["a".repeat(250), "b".repeat(250)], "a".repeat(250), ["b".repeat(250)]],
  ]) {
    const { made } = await form("note", { ...TRIP, notes });
    assert.equal(made.values.note, value);
    assert.deepEqual(texts(made.element.all("text")), above);
  }
  const { made, set } = await form("note", { ...TRIP, notes: ["one"] });
  assert.ok(!made.changed);
  assert.deepEqual(set({ note: "" }), { kind: "note", targets, note: "" });
  assert.ok(made.changed);
  assert.equal(set({ note: "a\tb\u0000\nc" }).note, "a b\nc");
  // a longer text cannot be entered
  const [input] = made.element.all("textarea");
  input.value = "🚗".repeat(501);
  input.fire("input");
  assert.equal([...input.value].length, 500);
  // in a full note a key stroke in front takes nothing away
  const full = await form("note", { ...TRIP, notes: ["b".repeat(500)] });
  const [text] = full.made.element.all("textarea");
  Object.assign(text, { value: `a${"b".repeat(500)}`, selectionEnd: 1 });
  text.fire("input", { isComposing: true });
  assert.equal(text.value.length, 501); // not before the character is final
  text.fire("compositionend");
  assert.deepEqual([text.value, text.selectionEnd], ["b".repeat(500), 0]);
  assert.equal((await form("note", { ...TRIP, class: "unallocated" })).made, null);
});

test("the input for splitting", async () => {
  // LOG-34.1, LOG-31.12, LOG-31.13
  const start = Date.UTC(2031, 4, 21, 6, 0, 30) * 1000;
  const trip = {
    ...TRIP, odometer: { start: 100.4, end: 105 }, places: { lo: 101, hi: 104 },
    times: { lo: start, hi: start + 60 * MIN },
  };
  const { set, said } = await form("split", trip);
  const whole = { distance: "2", time: "" };
  assert.deepEqual(set(whole), {
    kind: "split", targets: [{ target: "T", expected: 4 }], at: 102, time: null,
  });
  assert.equal(said(), "First part 1.6 km · Second part 3 km"); // as they will be
  for (const [distance, wanted] of [
    ["0", "Possible: 1 to 4"], ["1", 101], ["4", 104], ["5", "Possible: 1 to 4"],
    ["1,5", "Enter a whole number"], ["", "Enter a whole number"],
  ]) {
    const found = set({ ...whole, distance });
    assert.equal(found.kind ? found.at : found, wanted, distance);
    assert.equal(said() !== "", typeof wanted === "number", distance);
  }
  const possible = "Possible: May 21, 2031, 08:00 AM to May 21, 2031, 09:00 AM";
  for (const [time, wanted] of [
    ["2031-05-21T08:00", start], ["2031-05-21T08:30", start + 29.5 * MIN],
    ["2031-05-21T09:00", start + 60 * MIN], ["2031-05-21T07:59", possible],
    ["2031-05-21T09:01", possible], ["2031-03-30T02:30", "Time does not exist"],
  ]) {
    const found = set({ ...whole, time });
    assert.equal(found.time ?? found, wanted, time);
  }
  // half a time has no value, but was meant
  const half = await form("split", trip);
  const time = half.made.element.all("input")[1];
  assert.ok(!half.made.changed);
  time.validity = { badInput: true };
  assert.ok(half.made.changed);
  assert.equal(half.set(whole), "Enter date and time");
  assert.equal(time.attributes["aria-invalid"], "true");
  assert.equal((await form("split", { ...trip, places: null })).made, null);
});

test("the input for a trip by hand", async () => {
  // LOG-34.4, LOG-31.12, LOG-31.13
  const hi = Date.UTC(2031, 4, 21, 8, 0) * 1000;
  const lost = {
    ...TRIP, class: "unallocated", places: { lo: 100, hi: 110 },
    times: { lo: null, hi }, numbers: { manual: 6 },
  };
  const { made, set } = await form("manual", lost);
  assert.deepEqual(made.values, { distance: "10", before: "0", start: "", end: "" });
  assert.ok(plain(made.element.text).includes("before May 21, 2031, 10:00 AM"));
  const all = { ...made.values, start: "2031-05-21T09:00", end: "2031-05-21T09:30" };
  assert.deepEqual(set(all), {
    kind: "manual_trip", targets: [{ target: "T", expected: 6 }], lo: 100, hi: 110,
    start: hi - 60 * MIN, end: hi - 30 * MIN,
  });
  for (const [changes, wanted] of [
    [{ before: "3", distance: "7" }, [103, 110]], [{ before: "9", distance: "1" }, [109, 110]],
    [{ before: "3", distance: "8" }, "Possible: 1 to 7"], [{ before: "10" }, "Possible: 0 to 9"],
    [{ distance: "0" }, "Possible: 1 to 10"], [{ distance: "11" }, "Possible: 1 to 10"],
    [{ start: "" }, "Enter date and time"], [{ end: "" }, "Enter date and time"],
    [{ end: "2031-05-21T09:00" }, "Possible: May 21, 2031, 09:00 AM to May 21, 2031, 10:00 AM"],
    [{ end: "2031-05-21T10:00" }, [100, 110]],
    [{ end: "2031-05-21T10:01" }, "Possible: May 21, 2031, 09:00 AM to May 21, 2031, 10:00 AM"],
  ]) {
    const found = set({ ...all, ...changes });
    assert.deepEqual(found.kind ? [found.lo, found.hi] : found, wanted, JSON.stringify(changes));
  }
  assert.equal((await form("manual", { ...lost, places: null })).made, null);
  assert.equal((await form("manual", TRIP)).made, null);
});

test("the input of a receipt", async () => {
  // LOG-35.2, LOG-31.12
  const { made, set } = await form("receipt", CHARGE);
  const targets = [{ target: "C", expected: 5 }];
  assert.deepEqual(set({ kwh: "41,5" }), { kind: "receipt", targets, kwh: 41.5 });
  for (const [kwh, wanted] of [
    ["300", 300], ["300.1", "Possible: 0.1 to 300.0"], ["0", "Possible: 0.1 to 300.0"],
    ["0.1", 0.1], ["-1", "Possible: 0.1 to 300.0"], ["", "Enter a number"], ["1.234,5", "Enter a number"],
  ]) {
    const found = set({ kwh });
    assert.equal(found.kwh ?? found, wanted, kwh);
  }
  assert.ok(!made.element.text.includes("All receipts"));
  const stops = { ...CHARGE, stop_count: 2, receipt: { command: 3, kwh: 41.5 } };
  const several = await form("receipt", stops);
  assert.ok(several.made.element.text.includes("All receipts together"));
  assert.equal(several.made.values.kwh, "41.5");
  assert.equal((await form("receipt", { ...CHARGE, state: "open" })).made, null);
});

test("the inputs of an event and a driver", async () => {
  // LOG-37.2, LOG-37.3, LOG-36.3, LOG-31.11
  const tyres = "Then enter every tyre change. Base consumption unknown for 1 to 2 months";
  const { made, set, said } = await form("marker", null);
  assert.equal(made.values.at, "2031-05-21T17:30");
  assert.equal(said(), tyres);
  assert.deepEqual(set({ marker: "workshop", at: "2031-05-01T10:00", note: "x" }), {
    kind: "marker", marker: "workshop", at: Date.UTC(2031, 4, 1, 8) * 1000, note: "x",
  });
  assert.equal(set({ note: "a\tb" }).note, "a b");
  assert.equal(said(), "");
  assert.deepEqual(texts(made.element.all("option")), [
    "Summer tyres", "Winter tyres", "Software update", "Workshop",
  ]);
  const old = { command: 4, number: 6, marker: "tyres_winter", at: NOW - 1, note: "" };
  const change = await form("marker", old, { markers: [old] });
  assert.equal(change.said(), "");
  const software = { ...old, marker: "software" };
  const first = await form("marker", software, { markers: [software] });
  first.set({ marker: "tyres_summer" });
  assert.equal(first.said(), tyres);
  assert.deepEqual(change.set({ note: "y" }), {
    kind: "change_marker", concerns: 4, expected: 6, marker: "tyres_winter", at: NOW - 1, note: "y",
  }); // its seconds stay
  const add = await form("driver", null);
  assert.deepEqual(add.set({ name: " \tAnna " }), { kind: "create_driver", name: "Anna" });
  assert.equal(add.set({ name: "  " }), "Enter a name");
  const rename = await form("driver", ANNA);
  assert.deepEqual(rename.set({ name: "Anne" }), {
    kind: "rename_driver", driver: "A", expected: 7, name: "Anne",
  });
});

// ----------------------------------------------------------------- charging

const SESSION = {
  target: "S", state: "final", start: { lo: 0, hi: 0 }, end: { lo: MIN, hi: MIN },
  automatic: "linked", link: null, numbers: { link: 9 },
  candidates: [
    { target: "C", start: { lo: 0, hi: 0, basis: "poll" }, soc_gain: 14, number: 6 },
    { target: "D", start: { lo: 60 * MIN, hi: 60 * MIN, basis: "poll" }, soc_gain: 20, number: 2 },
  ],
};

test("a charge with receipt and session", async () => {
  // LOG-35.1 to LOG-35.3, LOG-35.5
  const c = await context("en", open);
  const shown = (changes, more = {}) => listed({ ...c, ...more }, charges, [{ ...CHARGE, ...changes }]);
  const to = "To Thu, Jan 1, 02:00 AM · +20%";
  const receipt = { command: 3, kwh: 41.5 };
  for (const [changes, wanted] of [
    [{}, ["Receipt"]],
    [{ state: "open" }, []],
    [{ kind: "imported_public" }, ["Receipt"]],
    [{ receipt }, ["Receipt", "Remove receipt"]],
    [{ session: SESSION }, ["Receipt", to, "Other vehicle"]],
    [{ session: { ...SESSION, link: { command: 8, to: "charge" } } },
      ["Receipt", to, "Other vehicle", "Automatic"]],
    [{ session: { ...SESSION, state: "open", candidates: [] } }, ["Receipt"]],
  ]) {
    assert.deepEqual(buttons(shown(changes)), wanted, JSON.stringify(changes));
    assert.deepEqual(buttons(shown(changes, { canEnter: false })), []);
  }
  for (const [state, wanted] of [
    ["used", "41.5 kWh"], [null, "41.5 kWh"],
    ["conflict", "41.5 kWh · Contradicts the battery level"],
    ["not_counted", "41.5 kWh · Recorded charges used"],
  ]) {
    const energy = { ...ENERGY.charges.elsewhere, receipt: state };
    assert.equal(opened(c, charges, { ...CHARGE, receipt, energy }).Receipt, wanted);
  }
  assert.equal(opened(c, charges, CHARGE).Receipt, undefined);
  assert.equal(opened(c, charges, CHARGE)["Wallbox session"], undefined);
  assert.equal(opened(c, charges, { ...CHARGE, session: SESSION })["Wallbox session"], "01:00 AM – 01:01 AM");
  const byHand = { ...SESSION, link: { command: 8, to: "charge" } };
  assert.ok(opened(c, charges, { ...CHARGE, session: byHand })["Wallbox session"].endsWith(" · Linked by hand"));
  // the origin of an energy with a receipt
  for (const [name, wanted] of [
    ["soc_receipt", "Battery level and receipt"], ["all_sources", "Battery level, wallbox and receipt"],
    ["wallbox_receipt", "Wallbox and receipt"], ["receipt", "Receipt"],
  ]) {
    assert.equal(opened(c, charges, { ...CHARGE, energy: ENERGY.charges[name] })["Based on"], wanted);
  }
});

test("sessions without a charge and the commands of a link", async () => {
  // LOG-35.3, LOG-35.4
  const stored = [];
  const c = await context("en", {
    open: new Set(["S", "a"]), store: (fields) => stored.push(fields),
  });
  const row = { ...SESSION, type: "session" };
  const other = { ...row, link: { command: 8, to: "other" } };
  const found = listed(c, charges, [row]);
  assert.equal(found.all("tag").length, 0);
  assert.equal(buttons(found).length, 3); // both charges and "Other vehicle"
  const away = listed(c, charges, [other]);
  assert.deepEqual(texts(away.all("tag")), ["Other vehicle"]);
  assert.deepEqual(buttons(away).slice(2), ["Automatic"]);
  press(found, "Other vehicle");
  press(away, "Automatic");
  press(listed(c, charges, [{ ...CHARGE, session: SESSION }]), "To Thu, Jan 1, 02:00 AM · +20%");
  press(listed(c, charges, [{ ...CHARGE, receipt: { command: 3, kwh: 4 } }]), "Remove receipt");
  const targets = [{ target: "S", expected: 9 }];
  assert.deepEqual(stored, [
    { kind: "link", targets, to: "other" },
    { kind: "link", targets, to: "automatic" },
    { kind: "link", targets, to: "charge", charge: { target: "D", expected: 2 } },
    { kind: "receipt", targets: [{ target: "C", expected: 5 }], kwh: null },
  ]);
  const [toggle] = found.all("switch");
  assert.deepEqual([plain(toggle.text), toggle.attributes["aria-checked"]], ["Wallbox without charge", "false"]);
});

// ------------------------------------------------------------------ entries

const DAY = 86_400_000_000;
const ENTRY = {
  command: 5, kind: "hide", at: 40 * DAY, user: "Test", driver: null, concerns: null,
  concerned: null, fields: {}, count: 1, distance: 12, unit: "km", start: 30 * DAY,
  end: 30 * DAY + MIN, redone: false,
  effective: true, undone: false, undo: true,
};
const NONE = { orphaned: [], superseded: [], unused: [], mixed: [] };
const log = (c, commands, attention = NONE) =>
  root(entries({ ...c, pages: [{ commands, attention, cursor: null }] }));

test("every kind of entry in words", async () => {
  // LOG-36.4
  const c = await context("en", people(ANNA, BEN));
  for (const [changes, wanted] of [
    [{ kind: "assign", driver: "A" }, "Driver: Anna"], [{ kind: "assign" }, "Driver: None"],
    [{}, "Hidden"], [{ kind: "restore" }, "Shown again"],
    [{ kind: "note", fields: { note: "<b>x" } }, "Note: <b>x"],
    [{ kind: "note", fields: { note: "" } }, "Note: removed"],
    [{ kind: "split", fields: { at: 5, time: null } }, "Split"],
    [{ kind: "manual_trip", fields: { lo: 3, hi: 8, start: 0, end: 1 }, unit: "mi" }, "Entered by hand · 5 mi"],
    [{ kind: "remove_split", concerned: "split" }, "Joined"],
    [{ kind: "remove_manual_trip", concerned: "manual_trip" }, "Trip removed"],
    [{ kind: "receipt", fields: { kwh: 41.5 } }, "Receipt: 41.5 kWh"],
    [{ kind: "receipt", fields: { kwh: null } }, "Receipt: removed"],
    [{ kind: "link", fields: { to: "charge" } }, "Wallbox: Linked by hand"],
    [{ kind: "link", fields: { to: "other" } }, "Wallbox: Other vehicle"],
    [{ kind: "link", fields: { to: "automatic" } }, "Wallbox: Automatic"],
    [{ kind: "marker", fields: { marker: "software", at: 0, note: "n" } }, "Event: Software update · Jan 1, 1970 · n"],
    [{ kind: "change_marker", fields: { marker: "workshop", at: 0, note: "" } }, "Event changed: Workshop · Jan 1, 1970"],
    [{ kind: "remove_marker", concerned: "marker" }, "Event removed"],
    [{ kind: "undo", concerned: "assign" }, "Undone: Driver"],
    [{ kind: "undo", concerned: "assign", redone: true }, "Restored: Driver"],
  ]) {
    const found = log(c, [{ ...ENTRY, ...changes }]);
    assert.equal(plain(found.all("item").at(-1).all("b")[0].text), wanted);
  }
});

test("which entries can be undone, and for what they were", async () => {
  // LOG-36.4
  const undone = [];
  const c = await context("en", {
    ...people(), undo: (entry) => undone.push(entry.command),
    refusedUndo: (no) => (no === 6 ? "Overlaps another entry" : ""),
  });
  const last = (changes) => log(c, [{ ...ENTRY, ...changes }]).all("item").at(-1);
  assert.equal(
    plain(last({}).text),
    "HiddenJan 31, 1970 · 12 kmFeb 10, 1970, 01:00 AM · TestUndo",
  );
  assert.ok(plain(last({ count: 3, end: 32 * DAY }).text).includes("3 trips · Jan 31, 1970 – Feb 2, 1970 · 12 km"));
  assert.ok(!last({}).text.includes("trip"));
  assert.deepEqual(texts(last({ effective: false, undone: true, undo: false }).all("tag")), ["Undone"]);
  // joined or removed again is not undone
  assert.equal(last({ effective: false }).all("tag").length, 0);
  assert.deepEqual(buttons(last({ undo: false })), []);
  press(last({ command: 6 }), "Undo");
  assert.deepEqual(undone, [6]);
  assert.deepEqual(texts(last({ command: 6 }).all("problem")), ["Overlaps another entry"]);
  assert.equal(last({}).all("problem").length, 0);
  const event = { kind: "marker", fields: { marker: "software", at: 0, note: "" } };
  const none = { count: 0, distance: null, unit: null, start: null, end: null, user: "" };
  assert.equal(plain(last({ ...event, ...none }).text), "Event: Software update · Jan 1, 1970Feb 10, 1970, 01:00 AMUndo");
});

test("what needs a look", async () => {
  // LOG-36.1, LOG-36.2
  const c = await context("en", people(ANNA));
  const heads = (found) => texts(found.all("h2"));
  assert.deepEqual(heads(log(c, [])), ["Drivers", "All entries"]);
  assert.ok(log(c, []).text.includes("No entries"));
  const receipt = { ...ENTRY, kind: "receipt", fields: { kwh: 4 }, distance: null, unit: null, undo: false };
  const found = log(c, [], {
    orphaned: [{ ...ENTRY, count: 1, of: 3, undo: false }, { ...ENTRY, of: 1 }, { ...receipt, of: 1 }],
    superseded: [{ ...ENTRY, kind: "manual_trip", fields: { lo: 0, hi: 12 } }],
    unused: ["conflict", "not_counted", "several"].map((reason) => ({ ...receipt, reason })),
    mixed: [{ ...TRIP, driver_state: "mixed" }],
  });
  assert.deepEqual(heads(found), ["Needs a look", "Drivers", "All entries"]);
  const items = found.all("card")[0].all("item");
  assert.deepEqual(items.map((x) => plain(x.all("reason")[0].text)), [
    "No matching trip", "No matching trip", "No matching charge", "Trip was recorded", "Contradicts the battery level",
    "Recorded charges used", "Several for one charge", "Several drivers",
  ]);
  assert.deepEqual(items.map((x) => buttons(x).length), [0, 1, 0, 1, 0, 0, 0, 0]);
  assert.ok(items[0].text.includes("1 of 3 trips") && !items[1].text.includes(" of "));
  assert.equal(plain(items.at(-1).all("b")[0].text), "Jan 1, 1970, 01:00 AM");
});

test("drivers and events", async () => {
  // LOG-36.3, LOG-37.1
  const stored = [];
  const markers = [
    { command: 1, marker: "tyres_winter", at: 0, note: "", number: 1 },
    { command: 2, marker: "workshop", at: DAY, note: "<i>brakes", number: 4 },
  ];
  const c = await context("en", {
    ...people(BEN, ANNA), markers, store: (fields) => stored.push(fields),
  });
  const [drivers] = log(c, []).all("card");
  assert.deepEqual(texts(drivers.all("b")), ["Anna", "Ben"]); // inactive ones last
  assert.deepEqual(buttons(drivers), ["Rename", "Deactivate", "Rename", "Activate", "Add driver"]);
  assert.deepEqual(texts(drivers.all("tag")), ["inactive"]);
  press(drivers, "Deactivate");
  press(drivers, "Activate");
  const card = eventsCard(c);
  assert.deepEqual(texts(card.all("b")), ["Workshop", "Winter tyres"]); // the latest first
  assert.deepEqual(texts(card.all("text")), ["<i>brakes"]);
  assert.deepEqual(buttons(card), ["Change", "Remove", "Change", "Remove", "Add event"]);
  press(card, "Remove");
  assert.deepEqual(stored, [
    { kind: "set_driver_active", driver: "A", expected: 7, active: false },
    { kind: "set_driver_active", driver: "B", expected: 8, active: true },
    { kind: "remove_marker", concerns: 2, expected: 4 },
  ]);
  const reading = { ...c, canEnter: false };
  assert.deepEqual([...buttons(eventsCard(reading)), ...buttons(log(reading, [ENTRY]))], []);
});
