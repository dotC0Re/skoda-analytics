// Entering on the page (T-LOG-27): the whole page with a simulated Home
// Assistant that stores. A browser checks focus, keyboard and display.
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { VERSION } from "../../custom_components/skoda_analytics/frontend/version.js";
import { Backend, createHass, NOW } from "./hass.js";
import { Node, plain } from "./page.js";

const url = "../../custom_components/skoda_analytics/translations/en.json";
const TEXTS = JSON.parse(readFileSync(new URL(url, import.meta.url), "utf8"));
const MIN = 60_000_000;

// as much of a browser as the page uses besides its elements
const elements = new Map();
Object.assign(globalThis, {
  HTMLElement: class extends Node {
    offsetWidth = 400;
    isConnected = false;
    dispatchEvent() {}
  },
  ResizeObserver: class {
    constructor(measure) {
      ResizeObserver.measure = measure;
    }
    observe() {}
    disconnect() {}
  },
  customElements: { get: (name) => elements.get(name), define: (name, e) => elements.set(name, e) },
  history: { pushState: (_, __, address) => (globalThis.address = address) },
  window: { dispatchEvent: () => globalThis.route() },
  CSS: { escape: (text) => text },
});
Date.now = () => NOW / 1000;
await import("../../custom_components/skoda_analytics/frontend/panel.js");

/** Until nothing has been asked for a while. */
let asked = null;
const settled = async () => {
  for (let quiet = 0; quiet < 3; quiet = asked?.pending ? 0 : quiet + 1) {
    await new Promise((done) => setTimeout(done, 1));
  }
};

/** The page in an area, and what a user does with it. */
async function open(area, options = {}) {
  const backend = new Backend({ entries: true, ...options });
  asked = backend;
  const panel = new (elements.get("skoda-analytics-panel"))();
  const go = (name) => (panel.route = { path: `/${name}` });
  globalThis.route = () => go(globalThis.address.split("/").at(-1));
  panel.panel = { config: { version: options.config ?? VERSION } };
  go(area);
  const hass = createHass(backend, TEXTS);
  panel.hass = hass;
  panel.isConnected = true;
  panel.connectedCallback();
  await settled();
  const root = panel.shadowRoot;
  const find = (id) => root.querySelector(`[data-id="${id}"]`);
  const page = {
    backend, panel, hass, go, find, root,
    all: (what) => root.all(what),
    async tap(id) {
      const button = find(id);
      assert.ok(button, `no ${id}`);
      button.focus();
      button.fire("click");
      await settled();
    },
    /** Change the text of an input. */
    type(name, value) {
      const input = find(`field-${name}`);
      input.value = value;
      input.fire("input");
    },
    async save() {
      root.all("form")[0].fire("submit");
      await settled();
    },
    text: (name) => find(`field-${name}`)?.value,
    bar: () => (root.all("foot")[0].hidden ? "" : plain(root.all("foot")[0].children[0].text)),
    offers: () => root.all("foot")[0].all("button").map((b) => b.dataset.id),
    warning: () => plain(root.all("form")[0]?.all("problem")[0].text ?? ""),
    sent: () => backend.calls.filter((c) => c.type.endsWith("/command")),
    loads: () => backend.calls.filter((c) => /(logbook|entries)$/.test(c.type)).length,
    focus: () => root.activeElement?.dataset.id,
    rows: () => backend.store.rows(),
  };
  return page;
}

/** An ended trip without entries, opened. */
async function openTrip(page, i = -2) {
  const free = page
    .rows()
    .filter((r) => r.class === "candidate_trip" && r.state !== "open" && !r.numbers.driver && r.distance > 5)
    .filter((r) => !r.numbers.note && !r.numbers.hidden && !r.numbers.split && page.find(r.key));
  const trip = free.at(i);
  await page.tap(trip.key);
  return trip;
}
const driver = (page) => page.backend.store.drivers.find((d) => d.active).driver;

test("a tap stores the driver, with undo and redo", async () => {
  // LOG-31.1, LOG-31.3, LOG-31.4, LOG-32.3
  const page = await open("trips");
  const trip = await openTrip(page);
  const anna = driver(page);
  const button = `driver-${trip.key}-${anna}`;
  await page.tap(button);
  const [sent] = page.sent();
  assert.deepEqual(sent.targets, [{ target: trip.target, expected: 0 }]);
  assert.equal(page.rows().find((r) => r.key === trip.key).driver, anna);
  assert.equal(page.bar(), "Saved · Driver: Anna <b>B.</b> & Co");
  assert.deepEqual(page.offers(), ["undo", "close"]);
  assert.equal(page.find(button).attributes["aria-pressed"], "true");
  assert.equal(page.focus(), button);
  await page.tap(button); // the present one is not stored again
  assert.equal(page.sent().length, 1);
  for (const [says, driven] of [["Undone", null], ["Restored", anna], ["Undone", null]]) {
    await page.tap("undo");
    assert.equal(page.bar(), says);
    assert.equal(page.rows().find((r) => r.key === trip.key).driver, driven);
    assert.equal(page.focus(), "undo");
  }
  await page.tap("close");
  assert.equal(page.bar(), "");
  // a change of the area ends the bar as well
  await page.tap(button);
  await page.tap("area-charges");
  assert.equal(page.bar(), "");
});

test("an open input is neither rebuilt nor loaded over", async () => {
  // LOG-31.9
  const page = await open("trips");
  const trip = await openTrip(page);
  await page.tap(`note-${trip.key}`);
  page.type("note", "half a sen");
  const input = page.find("field-note");
  const before = page.loads();
  page.backend.publish();
  page.backend.setLive({ paused: true });
  page.backend.setLive({ paused: false });
  page.backend.setLive({ loaded: false });
  page.backend.setLive({ loaded: true });
  page.panel.offsetWidth = 1000;
  ResizeObserver.measure();
  page.panel.narrow = true;
  page.panel.hass = { ...page.hass, language: "de" };
  page.hass.connection.dispatchEvent(new Event("ready"));
  await settled();
  assert.equal(page.find("field-note"), input);
  assert.equal(page.text("note"), "half a sen");
  assert.equal(page.loads(), before);
  await page.tap("cancel");
  assert.ok(page.loads() > before);
  assert.equal(page.find("menu") !== null, true);
  assert.equal(page.focus(), `note-${trip.key}`);
  // nothing left out: nothing loaded
  const now = page.loads();
  await page.tap(`note-${trip.key}`);
  await page.tap("cancel");
  assert.equal(page.loads(), now);
});

test("a changed text is never closed by something else", async () => {
  // LOG-31.10
  const page = await open("trips", { pageDays: 5 });
  const trip = await openTrip(page);
  const others = [
    `driver-${trip.key}-${driver(page)}`, trip.key, `split-${trip.key}`, `hide-${trip.key}`,
    "area-overview", "g-week", "earlier", "select", "more", "filter-hidden",
  ];
  for (const id of others) {
    await page.tap(`note-${trip.key}`);
    page.type("note", "text");
    await page.tap(id);
    assert.equal(page.text("note"), "text", id);
    assert.equal(page.warning(), "Save or cancel first", id);
    assert.equal(Node.shown, page.all("form")[0], id);
    page.type("note", "");
    assert.equal(page.warning(), "", id);
    page.all("form")[0].fire("keydown", { key: "Escape" }); // nothing changed any more
    await settled();
    assert.equal(page.all("form").length, 0, id);
  }
  assert.equal(page.sent().length, 0);
  // the choice of a driver goes back to what is shown
  await page.tap(`note-${trip.key}`);
  page.type("note", "text");
  const filter = page.find("filter-driver");
  filter.value = "open";
  filter.fire("change");
  assert.equal(filter.value, "");
  page.all("form")[0].fire("keydown", { key: "Escape" });
  assert.equal(page.text("note"), "text");
  // "Back" is leaving
  page.go("overview");
  await settled();
  assert.equal(page.all("form").length, 0);
  page.go("trips");
  await settled();
  assert.equal(page.all("form").length, 0);
  // unchanged, it gives way
  await page.tap(`note-${trip.key}`);
  await page.tap(`split-${trip.key}`);
  assert.ok(page.find("field-distance"));
  await page.tap("area-quality");
  assert.equal(page.all("form").length, 0);
});

test("an unclear answer: the same command until it is clear", async () => {
  // LOG-31.2, LOG-31.5
  for (const [code, says] of [
    ["timeout", "Takes too long"], ["paused", "Paused for backup"], ["no_writer", "Recording stopped"],
    ["not_loaded", "Integration not running"], ["unauthorized", "Administrators only"],
    ["failed", "No data received"], [3, "No data received"], ["unheard_of", "No data received"],
  ]) {
    const page = await open("trips");
    const trip = await openTrip(page);
    await page.tap(`note-${trip.key}`);
    page.type("note", "text");
    page.backend.answers = [{ code, lost: true }, code];
    await page.save();
    assert.equal(page.bar(), `Not confirmed · ${says}`);
    assert.deepEqual(page.offers(), ["again", "discard"]);
    assert.equal(page.find("field-note").readOnly, true);
    await page.save();
    await page.tap("cancel");
    await page.tap(`driver-${trip.key}-${driver(page)}`);
    await page.tap(trip.key);
    assert.equal(page.warning(), "Save or cancel first");
    assert.equal(page.sent().length, 1);
    await page.tap("again"); // unclear once more
    assert.deepEqual(page.offers(), ["again", "discard"]);
    page.go("charges"); // it stays in another area
    await settled();
    assert.equal(page.bar(), `Not confirmed · ${says}`);
    await page.tap("again");
    assert.equal(page.bar(), "Saved · Note: text");
    const ids = new Set(page.sent().map((m) => JSON.stringify(m)));
    assert.deepEqual([page.sent().length, ids.size], [3, 1]);
    const stored = page.backend.store.commands.filter((c) => c.fields.note === "text");
    assert.equal(stored.length, 1);
  }
  // giving up closes the input and shows what is there
  const page = await open("trips");
  const trip = await openTrip(page);
  await page.tap(`note-${trip.key}`);
  page.type("note", "text");
  page.backend.answers = [{ code: "timeout", lost: true }];
  await page.save();
  await page.tap("discard");
  assert.equal(page.all("form").length, 0);
  assert.equal(page.bar(), "");
  assert.ok(page.root.text.includes("text")); // it was stored after all
});

test("a refused entry keeps its input", async () => {
  // LOG-31.6
  const page = await open("trips");
  const trip = await openTrip(page);
  await page.tap(`note-${trip.key}`);
  page.type("note", "text");
  for (const [code, says] of [
    ["invalid_format", "Not saved"], ["not_found", "Not saved"], ["command_reused", "Not saved"],
    ["name_taken", "Name already used"], ["driver_inactive", "Driver is inactive"],
    ["not_ended", "in progress"], ["not_allowed", "Not possible"],
    ["outside", "Outside the possible range"], ["overlap", "Overlaps another entry"],
  ]) {
    page.backend.answers = [code];
    await page.save();
    assert.equal(page.bar(), says, code);
    assert.deepEqual(page.offers(), ["close"], code);
    assert.equal(page.text("note"), "text", code);
    assert.ok(!page.find("field-note").readOnly, code);
  }
  await page.save();
  assert.equal(page.bar(), "Saved · Note: text");
  assert.equal(new Set(page.sent().map((m) => m.command_id)).size, 10);
  assert.equal(page.all("form").length, 0);
});

/** Something is entered elsewhere, without the page noticing. */
function elsewhere(page, kind, fields) {
  const { followers } = page.backend;
  page.backend.followers = new Set();
  page.backend.store.command({ command_id: `other-${Math.random()}`, kind, ...fields });
  page.backend.followers = followers;
}
const at = (row, name) => [{ target: row.target, expected: row.numbers[name] }];

test("a conflict shows the present value and can be stored", async () => {
  // LOG-31.7
  const page = await open("trips");
  const trip = await openTrip(page);
  await page.tap(`note-${trip.key}`);
  page.type("note", "mine");
  elsewhere(page, "note", { targets: at(trip, "note"), note: "theirs" });
  await page.save();
  assert.equal(page.bar(), "Changed in the meantime · theirs");
  assert.deepEqual(page.offers(), ["anyway", "close"]);
  page.type("note", "mine, later"); // what stands there now counts
  await page.tap("anyway");
  assert.equal(page.bar(), "Saved · Note: mine, later");
  const notes = page.rows().find((r) => r.key === trip.key).notes;
  assert.deepEqual(notes, ["mine, later"]);
  // a tap; and an undo that cannot be forced
  const present = page.rows().find((r) => r.key === trip.key);
  const anna = driver(page);
  await page.tap(`driver-${trip.key}-${anna}`);
  const later = page.rows().find((r) => r.key === trip.key);
  assert.notEqual(later.numbers.driver, present.numbers.driver);
  elsewhere(page, "assign", { targets: at(later, "driver"), driver: null });
  await page.tap("undo");
  assert.equal(page.bar(), "Changed in the meantime");
  assert.deepEqual(page.offers(), ["close"]);
});

test("a trip that changed under an input", async () => {
  // LOG-31.8
  const page = await open("trips");
  const base = page.backend.trips;
  const trip = await openTrip(page);
  const recorded = base.find((t) => t.lo === trip.odometer.start);
  const input = async (text) => {
    if (!page.find(`note-${trip.key}`)) await page.tap(trip.key);
    await page.tap(`note-${trip.key}`);
    page.type("note", text);
  };
  const outdated = { stored: false, code: "outdated", targets: [trip.target], rows: [] };
  const answer = page.backend.store.command;
  const once = (change) => {
    page.backend.store.command = (message) => {
      page.backend.store.command = answer;
      change();
      return { ...outdated, targets: message.targets.map((t) => t.target) };
    };
  };
  // the same trip: the input opens again with its text
  await input("kept");
  once(() => {});
  await page.save();
  assert.equal(page.bar(), "Changed, please check");
  assert.equal(page.text("note"), "kept");
  await page.save();
  assert.equal(page.bar(), "Saved · Note: kept");
  // other times: it is another trip now, the text stands in the bar
  await input("to copy");
  once(() => (recorded.end = { ...recorded.end, hi: recorded.end.hi + MIN }));
  await page.save();
  assert.equal(page.all("form").length, 0);
  assert.equal(page.bar(), "No longer available: to copy");
  // split elsewhere into two
  await input("again");
  const now = page.rows().find((r) => r.key === trip.key);
  elsewhere(page, "split", { targets: at(now, "split"), at: now.places.lo + 1, time: null });
  await page.save();
  assert.equal(page.bar(), "No longer available: again");
  // a tap without an input
  const part = page.rows().find((r) => r.key === trip.key);
  once(() => {});
  await page.tap(`hide-${part.key}`);
  assert.equal(page.bar(), "Changed, please check");
});

test("a charge that changed under an input", async () => {
  // LOG-31.8
  const page = await open("charges");
  const { store } = page.backend;
  const charge = store.chargeEntries().charges.findLast((c) => c.kind === "reported" && !c.receipt);
  for (const [change, says, value] of [
    [() => {}, "Changed, please check", "12,5"],
    [() => (store.charges.find((c) => c.key === charge.key).end.hi += MIN), "No longer available", undefined],
  ]) {
    if (!page.find(`receipt-${charge.key}`)) await page.tap(charge.key);
    await page.tap(`receipt-${charge.key}`);
    page.type("kwh", "12,5");
    const answer = store.command;
    store.command = () => {
      store.command = answer;
      change();
      return { stored: false, code: "outdated", targets: [charge.target], rows: [] };
    };
    await page.save();
    assert.equal(page.bar(), says);
    assert.equal(page.text("kwh"), value);
    if (value) await page.tap("cancel");
  }
});

test("a selection over all pages, up to the limit", async () => {
  // LOG-33.1 to LOG-33.3, LOG-33.7
  const page = await open("trips", { pageDays: 4, items: 20 });
  await page.tap("g-year");
  await page.tap("select");
  assert.equal(page.bar(), "0 selected");
  const boxes = page.root.querySelectorAll("[role=checkbox]");
  const rows = page.root.querySelectorAll("[data-row]");
  assert.ok(boxes.length > 0 && boxes.length < rows.length); // one is in progress
  assert.equal(page.all("chev").length, 0);
  const anna = driver(page);
  const withDriver = page.rows().find((r) => r.driver === anna && page.find(r.key));
  await page.tap(withDriver.key);
  assert.equal(page.bar(), "1 selected · 1 with driver");
  const free = page.rows().filter((r) => r.driver_state === "open" && r.state !== "open" && !r.hidden);
  await page.tap("select-all");
  assert.equal(page.bar(), `20 of ${free.length + 1} selected · 1 with driver`);
  await page.tap(free[0].key); // no further one at the limit
  assert.equal(page.find(free[0].key).attributes["aria-disabled"], "true");
  assert.ok(page.bar().startsWith("20 of"));
  await page.tap(withDriver.key); // not that one
  await page.tap(`select-${anna}`);
  assert.equal(page.bar(), "Saved · Driver: Anna <b>B.</b> & Co · 19 trips");
  const [sent] = page.sent();
  assert.deepEqual(
    sent.targets.map((t) => t.target).sort(),
    free.slice(-19).map((r) => r.target).sort(),
  );
  assert.equal(page.root.querySelectorAll("[role=checkbox]").length, 0);
  await page.tap("undo");
  assert.equal(page.bar(), "Undone");
  // with a filter everything that fits is taken, and a change ends it
  const filter = page.find("filter-driver");
  filter.value = anna;
  filter.fire("change");
  await settled();
  await page.tap("select");
  assert.equal(plain(page.find("select-all").text), "Select all");
  await page.tap("select-all");
  assert.equal(page.bar(), "2 selected · 2 with driver");
  await page.tap("g-month");
  assert.ok(page.find("select") && !page.find("select-all"));
});

test("a selection keeps up with changes", async () => {
  // LOG-33.4 to LOG-33.6
  const page = await open("trips");
  await page.tap("select");
  const free = page.rows().filter(
    (r) => page.find(r.key)?.attributes.role === "checkbox" && r.driver_state === "open" && !r.numbers.driver,
  );
  const [one, two, three] = free;
  for (const row of [one, two, three]) await page.tap(row.key);
  elsewhere(page, "assign", { targets: at(two, "driver"), driver: driver(page) });
  await page.tap("select-none");
  assert.equal(page.bar(), "2 selected · 1 changed in the meantime");
  assert.ok(page.root.querySelector(`[data-row="${two.key}"]`).text.includes("Changed in the meantime"));
  assert.equal(page.root.text.split("Changed in the meantime").length, 2); // only there
  await page.tap(two.key); // ticked again with its present number
  page.backend.publish();
  await settled();
  assert.equal(page.bar(), "3 selected · 1 with driver");
  await page.tap("select-hide");
  assert.equal(page.bar(), "Saved · Hidden · 3 trips");
  await page.tap("filter-hidden");
  await page.tap("select");
  for (const row of [one, two]) await page.tap(row.key);
  assert.equal(plain(page.find("select-hide").text), "Show again");
  page.backend.answers = ["not_allowed"];
  await page.tap("select-hide");
  assert.equal(page.bar(), "2 selected · 1 with driver · Not possible");
  page.backend.answers = ["timeout"];
  await page.tap("select-hide");
  assert.equal(page.bar(), "Not confirmed · Takes too long"); // before the selection
  await page.tap("again");
  assert.equal(page.bar(), "Saved · Shown again · 2 trips");
});

test("the list of all entries", async () => {
  // LOG-36.5
  const read = (page) => page.backend.calls.filter((c) => c.type.endsWith("/corrections"));
  for (const area of ["overview", "trips", "charges", "vehicle", "quality"]) {
    assert.equal(read(await open(area)).length, 0, area);
  }
  const page = await open("entries", { pageCommands: 3 });
  const all = page.backend.store.log().length;
  const shown = () => page.all("item").filter((e) => /^entry-/.test(e.attributes["data-row"])).length;
  assert.ok(all > 6);
  assert.equal(shown(), 3);
  await page.tap("more");
  assert.equal(shown(), 6);
  assert.ok(read(page).at(-1).cursor);
  page.backend.revision += 1; // published before the page has heard of it
  await page.tap("more");
  assert.equal(shown(), Math.min(9, all));
  const revisions = new Set(read(page).slice(-2).map((c) => c.revision));
  assert.deepEqual([...revisions], [String(page.backend.revision)]);
});

test("versions of files, program and configuration", async () => {
  // LOG-31.14, D-86
  const other = "0.0.1";
  for (const [version, config, enter, says, content] of [
    [VERSION, VERSION, true, null, true],
    [VERSION, other, true, null, true],
    [other, VERSION, false, "New version installed", true],
    [other, "0.0.2", false, "New version installed", true],
    [other, other, false, "Restart Home Assistant", false],
  ]) {
    const page = await open("trips", { version, config });
    const name = `${version} ${config}`;
    const banner = page.all("banner").map((b) => plain(b.text));
    assert.equal(banner.length, says ? 1 : 0, name);
    if (says) assert.ok(banner[0].startsWith(says), name);
    assert.equal(page.find("reload") !== null, says === "New version installed", name);
    assert.equal(page.all("day").length > 0, content, name);
    assert.equal(page.find("select") !== null, enter, name);
    if (!content) continue;
    page.root.all("row").forEach((_, i) => page.root.all("row")[i].fire("click"));
    assert.equal(page.root.querySelectorAll("[data-stores]").length > 0, enter, name);
  }
});

test("the focus after an entry", async () => {
  // LOG-31.15
  const page = await open("trips");
  const filter = page.find("filter-driver");
  filter.value = "open";
  filter.fire("change");
  await settled();
  // the trip leaves the list: the row that took its place
  const trip = await openTrip(page, 3);
  const keys = page.root.querySelectorAll("[data-row]").map((r) => r.dataset.row);
  const next = keys[keys.indexOf(trip.key) + 1];
  await page.tap(`driver-${trip.key}-${driver(page)}`);
  assert.equal(page.find(trip.key), null);
  assert.equal(page.focus(), next);
  assert.equal(page.root.all("foot")[0].children[0].attributes.role, "status");
  // nothing left: the heading of the area
  const none = await open("entries");
  const [marked] = none.backend.store.commands.filter((c) => c.kind === "note");
  await none.tap(`undo-${marked.command}`);
  assert.equal(none.root.activeElement.dataset.row, `entry-${marked.command}`);
});
