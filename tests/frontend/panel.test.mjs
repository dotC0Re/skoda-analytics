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
/** Choose something in a select. */
async function choose(page, id, value) {
  const select = page.find(id);
  select.value = value;
  select.fire("change");
  await settled();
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
    ["timeout", "Takes too long"], ["paused", "Backup running"], ["no_writer", "Recording stopped"],
    ["not_loaded", "Integration not running"], ["unauthorized", "Administrators only"],
    ["failed", ""], [3, "No answer"], ["unheard_of", ""],
  ]) {
    const page = await open("trips");
    const trip = await openTrip(page);
    await page.tap(`note-${trip.key}`);
    page.type("note", "text");
    page.backend.answers = [{ code, lost: true }, code];
    await page.save();
    const bar = ["Not confirmed", says].filter(Boolean).join(" · ");
    assert.equal(page.bar(), bar);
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
    assert.equal(page.bar(), bar);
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
  assert.ok(page.all("text").some((p) => p.text === "text")); // it was stored after all
  assert.equal(page.focus(), `note-${trip.key}`); // LOG-31.15
});

test("a refused entry keeps its input", async () => {
  // LOG-31.6
  const page = await open("trips");
  const trip = await openTrip(page);
  await page.tap(`note-${trip.key}`);
  page.type("note", "text");
  for (const [code, says] of [
    ["invalid_format", "Not saved"], ["not_found", "Not saved"], ["command_reused", "Not saved"],
    ["name_taken", "Name taken"], ["driver_inactive", "Driver inactive"],
    ["not_ended", "in progress"], ["not_allowed", "Not possible"],
    ["outside", "Out of range"], ["overlap", "Overlaps another entry"],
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
  assert.equal(page.bar(), "Changed meanwhile · theirs");
  assert.deepEqual(page.offers(), ["anyway", "close"]);
  page.type("note", "mine, later"); // what stands there now counts
  await page.tap("anyway");
  assert.equal(page.bar(), "Saved · Note: mine, later");
  const notes = page.rows().find((r) => r.key === trip.key).notes;
  assert.deepEqual(notes, ["mine, later"]);
  assert.equal(page.focus(), `note-${trip.key}`); // LOG-31.15
  // refused, the input stays and has the focus
  await page.tap(`note-${trip.key}`);
  page.type("note", "more");
  const second = page.rows().find((r) => r.key === trip.key);
  elsewhere(page, "note", { targets: at(second, "note"), note: "theirs" });
  await page.save();
  page.backend.answers = ["not_allowed"];
  await page.tap("anyway");
  assert.equal(page.focus(), "field-note");
  // given up, it cannot be stored from the bar any more
  await page.save();
  assert.deepEqual(page.offers(), ["anyway", "close"]);
  await page.tap("cancel");
  assert.equal(page.bar(), "");
  // a tap; and an undo that cannot be forced
  const present = page.rows().find((r) => r.key === trip.key);
  const anna = driver(page);
  await page.tap(`driver-${trip.key}-${anna}`);
  const later = page.rows().find((r) => r.key === trip.key);
  assert.notEqual(later.numbers.driver, present.numbers.driver);
  elsewhere(page, "assign", { targets: at(later, "driver"), driver: null });
  await page.tap("undo");
  assert.equal(page.bar(), "Changed meanwhile");
  assert.deepEqual(page.offers(), ["close"]);
  // after a new version nothing can be forced any more (LOG-31.14)
  await page.tap(`driver-${trip.key}-${anna}`);
  await page.tap(`driver-${trip.key}-none`);
  elsewhere(page, "assign", {
    targets: at(page.rows().find((r) => r.key === trip.key), "driver"), driver: anna,
  });
  await page.tap(`driver-${trip.key}-${anna}`);
  assert.deepEqual(page.offers(), ["anyway", "close"]);
  page.backend.options.version = "0.0.1";
  page.hass.connection.dispatchEvent(new Event("ready"));
  await settled();
  assert.deepEqual(page.offers(), ["close"]);
});

test("the present value for every field", async () => {
  // LOG-31.7
  const page = await open("trips");
  const trip = await openTrip(page);
  const anna = driver(page);
  const now = () => page.rows().find((r) => r.key === trip.key);
  const other = page.backend.store.command({ command_id: "c", kind: "create_driver", name: "Cleo" });
  for (const [kind, field, change, button, says] of [
    ["assign", "driver", { driver: other.driver }, `driver-${trip.key}-${anna}`, "Cleo"],
    ["assign", "driver", { driver: null }, `driver-${trip.key}-${anna}`, "No driver"],
    ["hide", "hidden", {}, `hide-${trip.key}`, "Hidden"],
  ]) {
    elsewhere(page, kind, { targets: at(now(), field), ...change });
    await page.tap(button);
    assert.equal(page.bar(), `Changed meanwhile · ${says}`);
    assert.ok(page.offers().includes("anyway"));
  }
  const drivers = await open("entries");
  elsewhere(drivers, "rename_driver", { driver: anna, expected: drivers.backend.store.drivers[0].number, name: "Annabel" });
  await drivers.tap(`active-${anna}`);
  assert.equal(drivers.bar(), "Changed meanwhile · Annabel");
});

test("Home Assistant takes the page away for a while", async () => {
  // LOG-31.10, LOG-33.4: it does so after some minutes in the background
  const away = async (page, meanwhile = () => {}) => {
    page.panel.isConnected = false;
    page.panel.disconnectedCallback();
    meanwhile();
    await settled();
    page.panel.isConnected = true;
    page.panel.connectedCallback();
    await settled();
  };
  const page = await open("trips");
  const trip = await openTrip(page);
  await page.tap(`note-${trip.key}`);
  page.type("note", "half a sen");
  await away(page);
  assert.equal(page.text("note"), "half a sen");
  await page.save();
  assert.equal(page.bar(), "Saved · Note: half a sen");
  await page.tap("select");
  await page.tap(trip.key);
  const before = page.loads();
  await away(page);
  assert.equal(page.bar(), "1 selected");
  assert.ok(page.loads() > before);
  // another version meanwhile: nothing can be stored any more (LOG-31.14)
  await away(page, () => (page.backend.options.version = "0.0.1"));
  assert.equal(page.bar(), "");
  assert.ok(plain(page.all("banner")[0].text).startsWith("New version"));
});

test("what was left out while an input is open", async () => {
  // LOG-31.9, LOG-31.14
  const page = await open("trips", { pageDays: 3 });
  const trip = await openTrip(page);
  const days = () => page.all("day").length;
  // further days were on their way when the input opened
  const button = page.find("more");
  button.fire("click");
  await page.tap(`note-${trip.key}`);
  assert.equal(days(), 3);
  await page.tap("cancel");
  assert.equal(days(), 6);
  page.backend.publish();
  await settled();
  assert.equal(days(), 6); // as many as before
  // so was the version after a restart
  page.backend.options.version = "0.0.1";
  page.hass.connection.dispatchEvent(new Event("ready"));
  await page.tap(`note-${trip.key}`);
  assert.equal(page.all("banner").length, 0);
  await page.tap("cancel");
  assert.ok(plain(page.all("banner")[0].text).startsWith("New version"));
});

test("two vehicles", async () => {
  // LOG-31.3, LOG-31.4, LOG-31.10, LOG-33.4
  const vehicles = [{ id: "car-a", label: "A" }, { id: "car-b", label: "B" }];
  const page = await open("trips", { vehicles });
  const trip = await openTrip(page);
  const anna = driver(page);
  await page.tap(`note-${trip.key}`);
  page.type("note", "text");
  await choose(page, "vehicle", "car-b");
  assert.deepEqual([page.text("note"), page.find("vehicle").value], ["text", "car-a"]);
  page.type("note", "");
  await choose(page, "vehicle", "car-b");
  assert.equal(page.all("form").length, 0);
  await page.tap("select");
  await choose(page, "vehicle", "car-a");
  assert.equal(page.bar(), "");
  if (!page.find(`note-${trip.key}`)) await page.tap(trip.key);
  await page.tap(`driver-${trip.key}-${anna}`);
  assert.ok(page.bar());
  await choose(page, "vehicle", "car-b");
  assert.equal(page.bar(), "");
  // the answer comes when the other vehicle is shown: "Undo" still means the first
  await choose(page, "vehicle", "car-a");
  if (!page.find(`note-${trip.key}`)) await page.tap(trip.key);
  page.find(`driver-${trip.key}-none`).fire("click");
  await choose(page, "vehicle", "car-b");
  assert.equal(page.bar(), "Saved · Driver: None");
  await page.tap("undo");
  assert.equal(page.bar(), "Undone");
  assert.equal(page.sent().at(-1).vehicle, "car-a");
});

test("results are read out, the same one again too", async (t) => {
  // LOG-31.15; the page's delay ends on demand, however slow the computer is
  const waiting = [];
  const timer = globalThis.setTimeout;
  t.after(() => (globalThis.setTimeout = timer));
  globalThis.setTimeout = (done, ms) => (ms === 100 ? waiting.push(done) : timer(done, ms));
  const page = await open("trips");
  const voice = page.all("voice")[0];
  const read = () => {
    for (const done of waiting.splice(0)) done();
    return plain(voice.text);
  };
  assert.equal(voice.attributes.role, "status");
  const trip = await openTrip(page);
  for (const next of [trip, await openTrip(page, -3)]) {
    await page.tap(`driver-${next.key}-${driver(page)}`);
    assert.equal(voice.text, ""); // emptied, so that it changes in any case
    assert.equal(read(), "Saved · Driver: Anna <b>B.</b> & Co");
  }
  await page.tap("close");
  assert.equal(read(), "");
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
  assert.equal(page.bar(), "No longer there: to copy");
  // split elsewhere into two
  await input("again");
  const now = page.rows().find((r) => r.key === trip.key);
  elsewhere(page, "split", { targets: at(now, "split"), at: now.places.lo + 1, time: null });
  await page.save();
  assert.equal(page.bar(), "No longer there: again");
  // the answer comes when another area is shown
  const left = page.rows().find((r) => r.key === trip.key);
  await page.tap(`note-${left.key}`);
  page.type("note", "elsewhere");
  once(() => {});
  page.all("form")[0].fire("submit");
  page.go("charges");
  await settled();
  assert.equal(page.bar(), "Changed, please check: elsewhere");
  page.go("trips");
  await settled();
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
    [() => (store.charges.find((c) => c.key === charge.key).end.hi += MIN), "No longer there", undefined],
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

test("the selection on its way", async () => {
  // LOG-31.2, LOG-33.4, LOG-33.7
  const page = await open("trips", { pageDays: 6 });
  await page.tap("select");
  const keys = page.root.querySelectorAll("[role=checkbox]").map((b) => b.dataset.id);
  const [one, two] = [keys.at(-1), keys.at(-2)];
  await page.tap(one);
  // a new day moves the oldest one to the next page
  page.backend.options.pageDays = 5;
  page.backend.publish();
  await settled();
  assert.equal(page.bar(), "1 selected");
  page.find("select-hide").fire("click");
  assert.equal(page.find("select-none").attributes["aria-disabled"], "true");
  page.find(two).fire("click"); // too late for this entry
  page.find("select-all").fire("click");
  assert.equal(page.find(two).attributes["aria-checked"], "false");
  await settled();
  assert.equal(page.bar(), "Saved · Hidden · 1 trip");
  assert.equal(page.sent()[0].targets.length, 1);
  assert.ok(page.find("more"));
  page.find("undo").fire("click");
  assert.equal(page.find("undo").attributes["aria-disabled"], "true");
  await settled();
  // "All" is given up if the other pages cannot be read
  await page.tap("select");
  page.backend.failure = "timeout";
  await page.tap("select-all");
  page.backend.failure = null;
  page.backend.publish();
  await settled();
  assert.equal(page.bar(), "0 selected");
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
  assert.equal(page.bar(), "2 selected · 1 changed meanwhile");
  assert.ok(page.root.querySelector(`[data-row="${two.key}"]`).text.includes("Changed meanwhile"));
  assert.equal(page.root.text.split("Changed meanwhile").length, 2); // only there
  await page.tap(two.key); // ticked again with its present number
  page.backend.publish();
  await settled();
  assert.equal(page.bar(), "3 selected · 1 with driver");
  await page.tap("select-hide");
  assert.equal(page.bar(), "Saved · Hidden · 3 trips");
  await page.tap("filter-hidden");
  await page.tap("select");
  for (const row of [one, two]) await page.tap(row.key);
  assert.equal(plain(page.find("select-hide").text), "Show");
  page.backend.answers = ["not_allowed"];
  await page.tap("select-hide");
  assert.equal(page.bar(), "2 selected · 1 with driver · Not possible");
  page.backend.answers = ["timeout"];
  await page.tap("select-hide");
  assert.equal(page.bar(), "Not confirmed · Takes too long"); // before the selection
  await page.tap("again");
  assert.equal(page.bar(), "Saved · Shown · 2 trips");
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
  // published between two pages, before the page has heard of it: once more
  const { call } = page.backend;
  page.backend.call = function (message) {
    if (message.cursor) {
      this.revision += 1;
      this.call = call;
    }
    return call.call(this, message);
  };
  const before = read(page).length;
  await page.tap("more");
  assert.equal(shown(), Math.min(9, all));
  assert.equal(read(page).length, before + 2 + Math.ceil(Math.min(9, all) / 3));
  const revisions = new Set(read(page).slice(-2).map((c) => c.revision));
  assert.deepEqual([...revisions], [String(page.backend.revision)]);
});

test("undone and restored in the list", async () => {
  // LOG-36.1, LOG-36.4, LOG-32.3
  const page = await open("trips");
  const areas = page.root.querySelectorAll("nav button").map((b) => b.dataset.id.slice(5));
  assert.deepEqual(areas, ["overview", "trips", "charges", "statistics", "vehicle", "entries", "quality"]);
  const trip = await openTrip(page);
  await page.tap(`driver-${trip.key}-${driver(page)}`);
  await page.tap("undo");
  await page.tap("undo");
  await page.tap("undo");
  await page.tap("area-entries");
  const lines = () => page.all("item")
    .filter((e) => /^entry-/.test(e.attributes["data-row"]))
    .map((e) => plain(e.all("b")[0].text));
  assert.deepEqual(lines().slice(0, 3), ["Undone: Driver", "Restored: Driver", "Undone: Driver"]);
  const [last] = page.backend.store.log();
  await page.tap(`undo-${last.command}`);
  assert.equal(page.bar(), "Restored");
  // why an undo was refused stands at its entry
  page.backend.answers = ["overlap"];
  const [now] = page.backend.store.log();
  await page.tap(`undo-${now.command}`);
  const at = page.root.querySelector(`[data-row="entry-${now.command}"]`);
  assert.deepEqual(at.all("problem").map((p) => plain(p.text)), ["Overlaps another entry"]);
  // without a driver the trips lead here
  for (const d of page.backend.store.drivers) d.active = false;
  await page.tap("area-trips"); // the trip is still open
  await page.tap(`drivers-${trip.key}`);
  assert.ok(page.root.text.includes("All entries"));
});

test("versions of files, program and configuration", async () => {
  // LOG-31.14, D-86
  const other = "0.0.1";
  for (const [version, config, enter, says, content] of [
    [VERSION, VERSION, true, null, true],
    [VERSION, other, true, null, true],
    [other, VERSION, false, "New version", true],
    [other, "0.0.2", false, "New version", true],
    [other, other, false, "Restart Home Assistant", false],
  ]) {
    const page = await open("trips", { version, config });
    const name = `${version} ${config}`;
    const banner = page.all("banner").map((b) => plain(b.text));
    assert.equal(banner.length, says ? 1 : 0, name);
    if (says) assert.ok(banner[0].startsWith(says), name);
    assert.equal(page.find("reload") !== null, says === "New version", name);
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
  // an entry whose button is gone: its row
  const none = await open("entries");
  const [marked] = none.backend.store.commands.filter((c) => c.kind === "note");
  await none.tap(`undo-${marked.command}`);
  assert.equal(none.root.activeElement.dataset.row, `entry-${marked.command}`);
  // no row left: the heading of the area
  const former = page.backend.store.drivers.find((d) => !d.active).driver;
  await choose(page, "filter-driver", former);
  const [last] = page.root.querySelectorAll("[data-row]").map((r) => r.dataset.row);
  await page.tap(last);
  await page.tap(`driver-${last}-${driver(page)}`);
  assert.equal(page.root.querySelectorAll("[data-row]").length, 0);
  assert.equal(page.root.activeElement, page.all("area")[0]);
});

test("an event on its way", async () => {
  // LOG-31.2, LOG-31.10, LOG-31.13, LOG-31.14
  const page = await open("vehicle");
  await page.tap("marker-new");
  const [form] = page.all("form");
  const kind = page.find("field-marker");
  page.backend.answers = [{ code: "timeout", lost: true }];
  await page.save(); // as it was offered, so nothing is changed
  assert.equal(kind.disabled, true);
  form.fire("keydown", { key: "Escape" });
  await page.tap("cancel");
  assert.equal(page.all("form").length, 1);
  await page.tap("discard");
  assert.equal(page.all("form").length, 0);
  // times are those of Home Assistant, not of this device
  await page.tap("marker-new");
  page.type("at", "2031-05-01T10:00");
  await page.save();
  assert.equal(page.sent().at(-1).at, Date.UTC(2031, 4, 1, 8) * 1000);
  assert.deepEqual(page.offers(), ["undo", "close"]);
  // a new version meanwhile: nothing to undo from here
  page.backend.options.version = "0.0.1";
  page.hass.connection.dispatchEvent(new Event("ready"));
  await settled();
  assert.deepEqual(page.offers(), ["close"]);
});

test("the switch for sessions without a charge", async () => {
  // LOG-35.4
  const page = await open("charges");
  const asks = () => page.backend.calls.findLast((c) => /(logbook|entries)$/.test(c.type));
  assert.equal(asks().sessions, undefined);
  await page.tap("filter-sessions");
  assert.equal(asks().sessions, true);
  assert.equal(page.find("filter-sessions").attributes["aria-checked"], "true");
});

test("from a charge to the sessions that may belong to it", async () => {
  // LOG-35.4, TRP-12
  const page = await open("charges");
  const charge = page.backend.store.chargeEntries().charges
    .find((r) => !r.session && r.state !== "open" && page.find(r.key));
  const energy = page.backend.energy;
  page.backend.energy = (value) =>
    energy(value?.flags ? { ...value, flags: ["wallbox_candidate"] } : value);
  page.backend.publish();
  await settled();
  await page.tap(charge.key);
  await page.tap(`sessions-${charge.key}`);
  assert.equal(page.find("filter-sessions").attributes["aria-checked"], "true");
  assert.equal(page.find(`sessions-${charge.key}`), null);
});

test("another connection is subscribed to at once", async () => {
  // LOG-06
  const page = await open("trips");
  const old = page.hass.connection;
  const calls = [];
  const connection = {
    addEventListener: (type) => calls.push(`listen ${type}`),
    removeEventListener: () => {},
    subscribeMessage: (...args) => {
      calls.push("subscribe");
      return old.subscribeMessage(...args);
    },
  };
  page.panel.hass = { ...page.hass, connection };
  page.panel.hass = { ...page.hass, connection }; // the same one: nothing to do
  await settled();
  assert.deepEqual(calls, ["listen ready", "subscribe"]);
});

test("a page without a vehicle is not loading", async () => {
  // LOG-06
  const page = await open("trips", { vehicles: [] });
  const [main] = page.root.all("main");
  assert.equal(main.attributes["aria-busy"], "false");
  assert.match(main.textContent, /No vehicle/);
});

test("an open list is not drawn over", async (t) => {
  // LOG-31.15
  const vehicles = [{ id: "car-a", label: "A" }, { id: "car-b", label: "B" }];
  const page = await open("trips", { vehicles });
  const list = page.find("vehicle");
  const publish = async () => {
    page.backend.publish();
    await settled();
  };
  list.focus();
  await publish(); // only focused: drawn, and the focus is kept
  const next = page.find("vehicle");
  assert.notEqual(next, list);
  next.focus();
  next.fire("pointerdown");
  await publish();
  assert.equal(page.find("vehicle"), next);
  next.fire("focusout");
  assert.notEqual(page.find("vehicle"), next);
  // choosing draws, too
  const last = page.find("vehicle");
  last.focus();
  last.fire("keydown", { key: "ArrowDown" });
  await choose(page, "vehicle", "car-b");
  assert.equal(page.find("vehicle").all("option")[1].attributes.selected, "");
  // closed without a choice: nothing tells, the page goes on after a while
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const shut = page.find("vehicle");
  shut.focus();
  shut.fire("pointerdown");
  t.mock.timers.tick(29_999);
  assert.equal(page.find("vehicle"), shut);
  t.mock.timers.tick(1);
  assert.notEqual(page.find("vehicle"), shut);
});

test("texts that did not arrive are asked for again", async (t) => {
  // LOG-06
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const panel = new (elements.get("skoda-analytics-panel"))();
  const hass = createHass(new Backend(), TEXTS);
  const load = hass.loadBackendTranslation;
  let calls = 0;
  hass.loadBackendTranslation = async (...args) => {
    calls += 1;
    if (calls === 1) throw new Error("lost");
    return load(...args);
  };
  const quiet = async () => {
    for (let i = 0; i < 20; i += 1) await null;
  };
  panel.hass = hass;
  await quiet();
  assert.equal(panel.shadowRoot.all("h1").length, 0);
  t.mock.timers.tick(5000);
  await quiet();
  assert.equal(panel.shadowRoot.all("h1").length, 1);
});

// ------------------------------------------------------------- statistics

const PAIR = ["statistics", "statistics_parts"];
/** What was asked for since then: [command, fields without the vehicle]. */
const asks = (page, since = 0) =>
  page.backend.calls.slice(since).filter((c) => c.type.includes("/statistics"))
    .map(({ type, vehicle, ...fields }) => [type.split("/")[1], fields]);
const TODAY = "2031-05-21";

test("every period, filter and figure is one pair of requests", async () => {
  // LOG-38.2, LOG-38.3, LOG-38.4, LOG-38.6, LOG-40.1
  const page = await open("statistics");
  const once = async (action) => {
    const since = page.backend.calls.length;
    await action();
    return asks(page, since);
  };
  const pair = (whole, parts, figure = "distance") => [
    ["statistics", whole], ["statistics_parts", { ...whole, parts, figure }],
  ];
  assert.deepEqual(asks(page), pair({ kind: "year", date: TODAY }, "month"));
  for (const [kind, parts] of [
    ["week", "day"], ["month", "day"], ["quarter", "month"], ["season", "month"], ["all", "year"], ["year", "month"],
  ]) {
    const found = await once(() => choose(page, "stats-kind", kind));
    assert.deepEqual(found, pair({ kind, date: TODAY }, parts), kind);
  }
  await choose(page, "stats-figure", "used");
  assert.deepEqual(
    await once(() => page.tap("earlier")), pair({ kind: "year", date: "2030-01-01" }, "month", "used"),
  );
  await choose(page, "stats-figure", "distance");
  await choose(page, "stats-kind", "year");
  // another period keeps filter and figure, another kind begins with today
  assert.deepEqual(await once(() => page.tap("earlier")), pair({ kind: "year", date: "2030-01-01" }, "month"));
  const anna = page.backend.store.drivers.find((d) => d.active).driver;
  const by = { kind: "year", date: "2030-01-01", driver: anna };
  assert.deepEqual(await once(() => choose(page, "stats-filter", `driver:${anna}`)), pair(by, "month"));
  assert.deepEqual(await once(() => choose(page, "stats-figure", "driving")), pair(by, "month", "driving"));
  const short = { kind: "year", date: "2030-01-01", length: "short" }; // never two filters
  assert.deepEqual(
    await once(() => choose(page, "stats-filter", "length:short")), pair(short, "month", "driving"),
  );
  assert.deepEqual(
    await once(() => choose(page, "stats-kind", "month")),
    pair({ kind: "month", date: TODAY, length: "short" }, "day", "driving"),
  );
  // a figure that does not exist with a filter gives way, and comes back
  await choose(page, "stats-filter", "");
  await choose(page, "stats-figure", "charged");
  const with_ = await once(() => choose(page, "stats-filter", "driver:open"));
  assert.equal(with_[1][1].figure, "distance");
  const without = await once(() => choose(page, "stats-filter", ""));
  assert.equal(without[1][1].figure, "charged");
  // the choice stays while the page is open, and no other area has it
  await page.tap("area-trips");
  assert.equal(page.backend.calls.at(-1).granularity, "month");
  assert.deepEqual((await once(() => page.tap("area-statistics")))[0], ["statistics", { kind: "month", date: TODAY }]);
});

test("a group sets the filter", async () => {
  // LOG-42.2, LOG-31.15
  const page = await open("statistics");
  await page.tap("by-length:middle");
  assert.equal(asks(page).at(-1)[1].length, "middle");
  assert.equal(page.focus(), "stats-filter");
  assert.equal(page.all("groups").length, 0);
});

test("both answers are of one state", async () => {
  // LOG-38.2, LOG-38.10
  /** The parts are of another state so many times. */
  const mixed = (times, field, value) => {
    let left = times;
    return (name, answer) =>
      name === "statistics_parts" && left > 0 ? ((left -= 1), { ...answer, [field]: value }) : answer;
  };
  for (const [field, value] of [["revision", "0"], ["energy_state", "capacity_missing"]]) {
    for (const [times, pairs, works] of [[0, 1, true], [1, 2, true], [2, 3, true], [3, 3, false]]) {
      const page = await open("statistics", { alter: mixed(times, field, value) });
      assert.deepEqual(asks(page).map(([name]) => name), Array(pairs).fill(PAIR).flat(), `${field} ${times}`);
      assert.equal(page.all("tile").length > 0, works);
      assert.equal(page.all("banner").length, works ? 0 : 1);
      if (!works) assert.ok(plain(page.all("banner")[0].text).startsWith("No answer"));
    }
  }
  // without energy the chart falls back to the distance, and stays there
  const page = await open("statistics");
  await choose(page, "stats-figure", "used");
  page.backend.energyState = "capacity_missing";
  page.backend.publish();
  await settled();
  assert.equal(asks(page).at(-1)[1].figure, "distance");
  assert.equal(page.all("banner").length, 0);
  assert.equal(page.all("svg").length, 1);
  // and from then on it is one pair again, until the capacity is back
  let since = page.backend.calls.length;
  await choose(page, "stats-kind", "month");
  assert.equal(asks(page, since).length, 2);
  page.backend.energyState = "ready";
  since = page.backend.calls.length;
  await choose(page, "stats-kind", "quarter");
  assert.deepEqual(asks(page, since).map(([, f]) => f.figure).filter(Boolean), ["distance", "used"]);
});

test("a publication keeps what was chosen and opened", async () => {
  // LOG-38.9
  const page = await open("statistics");
  await choose(page, "stats-kind", "month");
  await choose(page, "stats-figure", "trips");
  await page.tap("stats-row-distance");
  await page.tap("table-stats");
  const since = page.backend.calls.length;
  page.backend.publish();
  await settled();
  const whole = { kind: "month", date: TODAY };
  assert.deepEqual(asks(page, since), [
    ["statistics", whole], ["statistics_parts", { ...whole, parts: "day", figure: "trips" }],
  ]);
  assert.equal(page.find("stats-row-distance").attributes["aria-expanded"], "true");
  assert.equal(page.all("svg").length, 0);
});

test("a range from–to", async () => {
  // LOG-38.5, LOG-31.9
  const page = await open("statistics");
  const since = page.backend.calls.length;
  await choose(page, "stats-kind", "range");
  assert.deepEqual([page.text("first"), page.text("last")], ["2030-05-22", TODAY]);
  assert.deepEqual(page.all("form")[0].all("button").map((b) => plain(b.text)), ["Show", "Cancel"]);
  assert.equal(page.find("save").hasAttribute("data-stores"), false);
  // it is neither rebuilt nor loaded over
  const input = page.find("field-first");
  page.type("first", "2031-02-10");
  page.backend.publish();
  page.backend.setLive({ paused: true });
  page.backend.setLive({ paused: false });
  page.panel.offsetWidth = 1000;
  ResizeObserver.measure();
  await settled();
  assert.equal(page.find("field-first"), input);
  assert.deepEqual(asks(page, since), []);
  for (const [first, last, says] of [
    ["", TODAY, "Enter a date"], ["2031-02-10", "", "Enter a date"], ["12031-02-10", TODAY, "Enter a date"],
    ["0031-02-10", TODAY, "Enter a date"], ["1989-12-31", TODAY, "Enter a date"],
    ["1990-01-01", "2200-01-01", "Enter a date"], ["2031-02-10", "2031-02-09", "End before start"],
  ]) {
    page.type("first", first);
    page.type("last", last);
    await page.save();
    assert.equal(page.warning(), says, `${first} ${last}`);
  }
  page.find("field-last").validity = { badInput: true }; // half typed: its value is empty
  await page.save();
  assert.equal(page.warning(), "Enter a date");
  page.find("field-last").validity = null;
  assert.deepEqual(asks(page, since), []);
  page.type("first", "2031-02-10");
  page.type("last", "2031-02-10"); // one day is a range as well
  await page.save();
  assert.deepEqual(asks(page, since), [["statistics", { kind: "range", date: "2031-02-10", to: "2031-02-10" }]]);
  assert.equal(page.all("form").length, 0);
  assert.equal(page.all("svg").length, 0); // LOG-40.7
  assert.equal(page.sent().length, 0);
  assert.equal(page.bar(), "");
  // again, with what is shown; giving up leaves it
  await page.tap("range-new");
  assert.equal(page.text("first"), "2031-02-10");
  page.type("first", "2031-01-01");
  await page.tap("cancel");
  assert.equal(page.focus(), "range-new");
  assert.equal(page.find("earlier"), null);
  await page.tap("range-new");
  assert.equal(page.text("first"), "2031-02-10");
  // whatever else closes it does so without a question
  for (const [close, wanted] of [
    [() => choose(page, "stats-kind", "week"), "week"],
    [() => page.tap("area-trips"), null],
  ]) {
    await choose(page, "stats-kind", "range");
    page.type("first", "2031-03-03");
    await close();
    assert.equal(page.all("form").length, 0);
    if (wanted) assert.equal(asks(page).at(-1)[1].kind, wanted);
  }
  // the whole span that the API accepts
  await page.tap("area-statistics");
  await choose(page, "stats-kind", "range");
  page.type("first", "1990-01-01");
  page.type("last", "2199-12-31");
  await page.save();
  assert.deepEqual(asks(page).at(-1)[1], { kind: "range", date: "1990-01-01", to: "2199-12-31" });
  // a publication held back by the form is made up for by the choice that closes it
  await choose(page, "stats-kind", "year");
  await choose(page, "stats-kind", "range");
  page.backend.publish();
  await settled();
  const held = page.backend.calls.length;
  await choose(page, "stats-kind", "week");
  assert.equal(asks(page, held).length, 2);
  // and by what loads nothing itself
  await choose(page, "stats-kind", "range");
  page.backend.publish();
  await settled();
  const kept = page.backend.calls.length;
  await page.tap("stats-row-distance");
  assert.equal(asks(page, kept).length, 2);
  assert.equal(page.find("stats-row-distance").attributes["aria-expanded"], "true");
  // given up at the first time: the kind before
  const fresh = await open("statistics");
  await choose(fresh, "stats-kind", "range");
  fresh.type("first", "2031-03-03");
  fresh.all("form")[0].fire("keydown", { key: "Escape" });
  await settled();
  assert.equal(fresh.all("form").length, 0);
  assert.equal(asks(fresh).length, 2);
  assert.equal(fresh.focus(), "stats-kind");
  assert.ok(fresh.find("earlier"));
});

test("a filter ends with its vehicle and its driver", async () => {
  // LOG-38.6
  const vehicles = [{ id: "car-a", label: "A" }, { id: "car-b", label: "B" }];
  const page = await open("statistics", { vehicles });
  await choose(page, "stats-filter", "length:long");
  await choose(page, "stats-figure", "driving");
  await choose(page, "vehicle", "car-b");
  const last = page.backend.calls.at(-1);
  assert.deepEqual([last.vehicle, last.length, last.figure], ["car-b", undefined, "driving"]);
  // the vehicle vanishes
  await choose(page, "stats-filter", "length:long");
  page.backend.options.vehicles = vehicles.slice(0, 1);
  page.hass.connection.dispatchEvent(new Event("ready"));
  await settled();
  assert.deepEqual([page.backend.calls.at(-1).vehicle, page.backend.calls.at(-1).length], ["car-a", undefined]);
  // the driver is gone
  await choose(page, "stats-filter", `driver:${driver(page)}`);
  assert.equal(page.all("tile").length, 4);
  page.backend.store.drivers = [];
  page.backend.publish();
  await settled();
  assert.equal(asks(page).at(-1)[1].driver, undefined);
  assert.equal(page.all("banner").length, 0);
  assert.ok(!page.find("stats-filter").all("option").some((o) => /driver/.test(o.attributes.value)));
});

test("the statistics cannot be read", async () => {
  // LOG-38.10
  for (const [code, says] of [
    ["not_loaded", "Integration not running"], ["timeout", "Takes too long"], ["paused", "Backup running"],
    ["unknown_command", "No answer"], ["not_found", "No answer"],
  ]) {
    const page = await open("statistics");
    page.backend.failure = code;
    await choose(page, "stats-kind", "month");
    assert.ok(plain(page.all("banner")[0].text).startsWith(says), code);
    assert.equal(page.all("tile").length, 0); // those of the year are not of a month
    page.backend.failure = null;
    await page.tap("retry");
    assert.equal(page.all("banner").length, 0);
    assert.equal(asks(page).at(-1)[1].kind, "month");
    // the same figures stay when they only cannot be read again
    page.backend.failure = code;
    page.backend.publish();
    await settled();
    assert.equal(page.all("banner").length, 1);
    assert.equal(page.all("tile").length, 4);
  }
});

test("only a driver that is gone loses the filter", async () => {
  // LOG-38.6
  const page = await open("statistics");
  const [one, two] = page.backend.store.drivers.map((d) => `driver:${d.driver}`);
  page.backend.failure = "timeout";
  await choose(page, "stats-filter", one);
  page.backend.failure = null;
  await page.tap("retry");
  assert.equal(`driver:${asks(page).at(-1)[1].driver}`, one);
  // a late "not found" of the first choice does not touch the second
  await choose(page, "stats-filter", "");
  let left = 2; // both answers to the first choice
  page.backend.options.alter = (name, answer) => {
    if (left-- > 0) throw { code: "not_found" };
    return answer;
  };
  const select = page.find("stats-filter");
  select.value = one;
  select.fire("change");
  await choose(page, "stats-filter", two);
  assert.equal(`driver:${asks(page).at(-1)[1].driver}`, two);
  assert.equal(page.find("stats-filter").all("option").find((o) => o.hasAttribute("selected")).attributes.value, two);
});

test("today is the day of Home Assistant", async () => {
  // LOG-38.3
  const now = Date.now;
  Date.now = () => Date.UTC(2031, 4, 21, 22, 30); // half past midnight there
  try {
    const page = await open("statistics");
    assert.equal(asks(page)[0][1].date, "2031-05-22");
  } finally {
    Date.now = now;
  }
});
