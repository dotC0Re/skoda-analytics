// Energy on the page (T-LOG-14 N, T-LOG-15 N). The examples of energy.json are
// answers of the balance, written by tests/test_examples.py.
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  between,
  energyCard,
  energyLine,
  energyState,
  energyTiles,
} from "../../custom_components/skoda_analytics/frontend/energy.js";
import { createFormat } from "../../custom_components/skoda_analytics/frontend/format.js";
import { charges } from "../../custom_components/skoda_analytics/frontend/charging.js";
import { trips } from "../../custom_components/skoda_analytics/frontend/logbook.js";
import {
  overview,
  quality,
} from "../../custom_components/skoda_analytics/frontend/views.js";
import ENERGY from "./energy.json" with { type: "json" };
import { Backend } from "./hass.js";
import { CHARGE, context, listed, opened, plain, root, texts, TRIP } from "./page.js";

test("numbers of energy: one decimal place, no signed zero", () => {
  // LOG-11.5 and LOG-11.6
  const de = createFormat({ language: "de" }, "Europe/Berlin");
  const en = createFormat({ language: "en" }, "Europe/Berlin");
  for (const [value, wanted] of [
    [52, "52.0"], [0, "0.0"], [-0, "0.0"], [-0.04, "0.0"], [-0.06, "-0.1"],
    [0.04, "0.0"], [0.05, "0.1"], [1234.56, "1,234.6"],
  ]) {
    assert.equal(en.tenth(value), wanted, String(value));
  }
  assert.equal(de.energy(1234.56), "1.234,6 kWh");
  assert.equal(en.consumption(17), "17.0 kWh/100 km"); // also with miles
  const none = createFormat({ language: "en", number_format: "none" }, "UTC");
  assert.equal(none.tenth(1234.5), "1234.5");
});

test("a range in words, compared after rounding", async () => {
  // LOG-11.4
  const [en, de] = [await context(), await context("de")];
  const q = (value, lo, hi) => ({ value, lo, hi });
  for (const [quantity, english, german] of [
    [null, "", ""],
    [q(1, null, null), "", ""],
    [q(1, 0, null), "at least 0.0 kWh", "mindestens 0,0 kWh"],
    [q(null, null, 2), "at most 2.0 kWh", "höchstens 2,0 kWh"],
    [q(41.3, 40.1, 43.2), "40.1 to 43.2 kWh", "40,1 bis 43,2 kWh"],
    [q(null, -0.25, 0.9), "-0.3 to 0.9 kWh", "-0,3 bis 0,9 kWh"],
    [q(null, -0.04, 0.9), "0.0 to 0.9 kWh", "0,0 bis 0,9 kWh"],
    [q(2, 2.01, 2.04), "", ""], // as written equal to the value
    [q(2, 2.11, 2.14), "2.1 kWh", "2,1 kWh"],
    [q(null, 2, 2), "2.0 kWh", "2,0 kWh"],
    [{ lo: 2, hi: 2 }, "2.0 kWh", "2,0 kWh"],
    [q(0, 0, 0), "", ""],
  ]) {
    const name = JSON.stringify(quantity);
    assert.equal(between(en, quantity, en.f.energy, en.f.tenth), english, name);
    assert.equal(between(de, quantity, de.f.energy, de.f.tenth), german, name);
  }
});

test("a value that the page does not know is shown by its key", async () => {
  // LOG-11.7
  const c = await context();
  assert.ok(energyState(c, "new_state").text.includes("new_state"));
  const energy = { ...ENERGY.trips.window, reason: null, method: "new_method" };
  energy.flags = ["new_flag"];
  const text = opened(c, trips, { ...TRIP, energy });
  assert.deepEqual([text["Based on"], text["Notes on energy"]], ["new_method", "new_flag"]);
  delete globalThis.missingTexts;
});

const TILES = ["Consumption", "Driving energy", "Into battery", "Standby consumption"];

/** Title, value and lines of the four tiles, and the marks below them. */
function tiles(c, current, previous = null) {
  const found = root(
    energyTiles(
      { ...c, period: { granularity: "month" } },
      { current: { energy: current }, previous: { energy: previous }, energy_state: "ready" },
    ),
  );
  assert.deepEqual(texts(found.all("l")), TILES);
  return [
    ...found.all("tile").map((tile) => [...texts(tile.all("v")), ...texts(tile.all("d"))]),
    texts(found.all("tag")),
  ];
}

test("the tiles of a period: these lines, in this order, and no others", async () => {
  // LOG-12.1 to LOG-12.6 and LOG-12.9
  const c = await context();
  const { month, estimated, parked, short, steady, nothing } = ENERGY.periods;
  assert.deepEqual(tiles(c, month, estimated), [
    ["17.1 kWh/100 km", "13.6 to 21.9", "for 93% of the distance", "Previous month: 20.5"],
    ["26.5 kWh", "21.1 to 33.9 kWh", "for 93% of the distance", "+ 1.9 kWh unexplained"],
    ["10.8 kWh", "10.0 to 11.6 kWh", "1 charge without value", "Wallbox in total: 12.4 kWh"],
    ["0.1 kWh", "0.0 to 0.5 kWh", "for 84% of the parked time"],
    ["Energy provisional"],
  ]);
  assert.deepEqual(tiles(c, estimated, nothing).slice(0, 3), [
    ["20.5 kWh/100 km", "19.7 to 22.2", "for 95% of the distance", "Previous month: no data"],
    ["37.0 kWh", "35.4 to 40.0 kWh", "for 95% of the distance", "+ approx. 2.3 kWh estimated"],
    ["–", "1 charge without value"],
  ]);
  // no trips: 0 is a value, and the distance is not "too short"
  assert.deepEqual(tiles(c, parked), [
    ["–", "Previous month: no data"], ["0.0 kWh"], ["0.0 kWh"], ["–", "No data"], [],
  ]);
  // one of two sessions with an unknown energy; more than one charge
  const partly = { ...ENERGY.periods.partly, charging: nothing.charging, charges_without_energy: 2 };
  assert.deepEqual(tiles(c, partly)[2], [
    "–", "2 charges without value", "Wallbox in total: at least 12.4 kWh",
  ]);
  // values, but less than 20 km
  assert.deepEqual(tiles(c, short).slice(0, 2), [
    ["–", "Too little distance", "Previous month: no data"],
    ["2.3 kWh", "1.5 to 4.6 kWh", "for 100% of the distance"],
  ]);
  // no sum: reason, no share; the estimate then covers all trips
  assert.deepEqual(tiles(c, { ...steady, estimated: 1.21 }).slice(0, 2), [
    ["–", "Previous month: no data"],
    ["–", "0.0 to 3.1 kWh", "Battery level hardly changed", "approx. 1.2 kWh estimated"],
  ]);
  // without a value the bounds, the unexplained energy and the marks stay
  const standby = { value: null, lo: 0, hi: 0.3 };
  const found = tiles(c, { ...steady, unexplained: 1.5, standby });
  assert.equal(found[1].at(-1), "+ 1.5 kWh unexplained");
  assert.deepEqual(found.slice(3), [["–", "0.0 to 0.3 kWh"], ["Energy provisional"]]);
  const { driving } = steady;
  assert.deepEqual(tiles(c, { ...nothing, driving, reason: "conflict" })[1], [
    "–", "0.0 to 3.1 kWh", "Battery level contradictory",
  ]);
  assert.deepEqual(tiles(c, nothing), [
    ["–", "Previous month: no data"], ["–", "No data"], ["–", "No data"], ["–", "No data"], [],
  ]);
  // sums that would read 0.0 have no line; every flag of a period is a mark
  const flags = ["provisional", "assumed_uncharged", "start_unsettled"];
  const last = tiles(c, { ...month, estimated: 0.04, unexplained: -0.04, flags });
  assert.deepEqual(last[1].slice(1), ["21.1 to 33.9 kWh", "for 93% of the distance"]);
  assert.deepEqual(last[4], [
    "Energy provisional",
    "Assumed: not charged",
    "Battery level at start uncertain",
  ]);
});

const area = (c, view, item, energy_state = "ready") =>
  listed(c, view, [item], { page: { energy_state } });

const FROM_TRIP = ["Energy", "Possible", "Consumption", "Based on", "Notes on energy"];

test("every kind of trip", async () => {
  // LOG-13.1 to LOG-13.5
  const c = await context();
  const NONE = undefined;
  for (const [name, changes, closed, ...lines] of [
    ["window", {}, "approx. 3.1 kWh · 15.4 kWh/100 km", "approx. 3.1 kWh",
      "2.3 to 3.9 kWh", "15.4 kWh/100 km", "Battery level before and after", NONE],
    ["allocated", {}, "approx. 4.2 kWh · 14.1 kWh/100 km", "approx. 4.2 kWh",
      "3.9 to 6.9 kWh", "14.1 kWh/100 km", "Share of several trips", "Energy provisional"],
    ["assumed", {}, "approx. 2.7 kWh · 13.4 kWh/100 km", "approx. 2.7 kWh",
      "1.5 to 3.1 kWh", "13.4 kWh/100 km", "Share of several trips",
      "Energy provisional, Assumed: not charged"],
    ["estimate", {}, "approx. 1.1 kWh estimated",
      "approx. 1.1 kWh estimated · Battery level hardly changed",
      "0.0 to 1.5 kWh", NONE, "From other trips", NONE],
    ["replaced", {}, "approx. 2.3 kWh estimated",
      "approx. 2.3 kWh estimated · Charge not separable",
      NONE, NONE, "From other trips", "Includes a charge"],
    ["conflict", {}, "Energy unknown", "Unknown · Battery level contradictory",
      NONE, NONE, NONE, "Energy provisional"],
    ["possible", {}, "Energy unknown", "Unknown · Maybe charged in between",
      "at least 0.7 kWh", NONE, NONE, NONE],
    // still running: that is the reason, with and without an estimate
    ["nothing", { state: "open" }, "Energy unknown", "Unknown · in progress",
      "0.0 to 15.0 kWh", NONE, NONE, "Energy provisional"],
    ["estimate", { state: "open" }, "approx. 1.1 kWh estimated",
      "approx. 1.1 kWh estimated · in progress",
      "0.0 to 1.5 kWh", NONE, "From other trips", NONE],
    ["surrounding", {}, "Energy unknown", "Unknown · Charge not separable",
      "16.2 to 23.1 kWh", NONE, NONE,
      "Includes a charge, Battery level at start uncertain"],
    ["after_full", {}, "approx. 3.1 kWh · 15.4 kWh/100 km", "approx. 3.1 kWh",
      "2.3 to 5.0 kWh", "15.4 kWh/100 km", "Battery level before and after",
      "Energy provisional, Full or at charge limit"],
    ["unexplained", { class: "unallocated" }, "approx. 3.1 kWh", "approx. 3.1 kWh",
      "2.3 to 3.9 kWh", NONE, "Share of several trips", "Energy provisional"],
  ]) {
    const trip = { ...TRIP, ...changes, energy: ENERGY.trips[name] };
    assert.deepEqual(texts(area(c, trips, trip).all("e")), [closed], name);
    const found = opened(c, trips, trip);
    assert.deepEqual(FROM_TRIP.map((n) => found[n]), lines, name);
  }
  // 0 is a value; the energy stands above the battery level
  const zero = { ...ENERGY.trips.window, value: 0, lo: 0, consumption: 0 };
  const still = area(c, trips, { ...TRIP, energy: zero }).all("row")[0].text;
  assert.ok(plain(still).includes("approx. 0.0 kWh · 0.0 kWh/100 kmBattery 80%"), still);
  assert.equal(opened(c, trips, { ...TRIP, energy: zero }).Energy, "approx. 0.0 kWh");
  // only a hardly plausible consumption is a mark of the closed row
  for (const [name, wanted] of [
    ["implausible", ["Consumption implausible"]], ["assumed", []], ["replaced", []],
    ["allocated", ["Consumption implausible"]],
  ]) {
    const energy = { ...ENERGY.trips[name] };
    if (name === "allocated") energy.flags = ["implausible"]; // with any method
    const found = area(c, trips, { ...TRIP, energy });
    assert.deepEqual(texts(found.all("tag")), wanted, name);
  }
});

test("the consumption of a long trip at the base speed", async () => {
  // LOG-43.2, LOG-43.3, LOG-43.4; T-LOG-33
  const energy = ENERGY.trips.long;
  const label = "At 110 km/h";
  for (const [lang, unit, name, value] of [
    ["en", "km", label, "approx. 20.0 kWh/100 km17.7 to 22.7 kWh/100 kmSpeed that counts for drag: approx. 90 km/h"],
    ["en", "mi", "At 68 mph", "approx. 20.0 kWh/100 km17.7 to 22.7 kWh/100 kmSpeed that counts for drag: approx. 56 mph"],
    ["de", "km", "Bei 110 km/h", "ca. 20,0 kWh/100 km17,7 bis 22,7 kWh/100 kmFür den Luftwiderstand zählt: ca. 90 km/h"],
  ]) {
    const c = await context(lang);
    const found = opened(c, trips, { ...TRIP, unit, energy });
    assert.equal(plain(found[name]), value);
    const names = Object.keys(found); // right below the consumption as driven
    assert.equal(names.indexOf(name), names.indexOf(c.t("energy.consumption")) + 1);
    // the closed row says nothing about it
    assert.ok(!area(c, trips, { ...TRIP, unit, energy }).all("row")[0].text.includes("110"));
  }
  const c = await context();
  for (const [name, other] of Object.entries(ENERGY.trips)) {
    assert.equal(label in opened(c, trips, { ...TRIP, energy: other }), name === "long", name);
  }
  // a part of a trip has no energy; the heading of the trip does not show it either
  const group = { key: "g", distance: 120, energy };
  assert.doesNotMatch(area(c, trips, { ...TRIP, group, energy: null }).text, /110 km/);
});

const FROM_CHARGE = [
  "Into battery", "Possible", "Based on", "From wallbox",
  "Charging efficiency", "Later on the cable, e.g. heating", "Notes on energy",
];

test("every kind of charge", async () => {
  // LOG-14.1 to LOG-14.5
  const c = await context();
  const NONE = undefined;
  for (const [name, changes, closed, ...lines] of [
    ["wallbox", {}, "approx. 10.8 kWh", "approx. 10.8 kWh", "10.0 to 11.6 kWh",
      "Battery level and wallbox", "12.4 kWh", "81% to 93%", "0.2 to 0.3 kWh", NONE],
    ["elsewhere", {}, "approx. 10.8 kWh", "approx. 10.8 kWh", "10.0 to 11.6 kWh",
      "Battery level", NONE, NONE, NONE, NONE],
    ["contradiction", {}, "approx. 10.8 kWh", "approx. 10.8 kWh", "10.0 to 11.6 kWh",
      "Battery level", "20.0 kWh", "50% to 58%", NONE, "Battery contradicts wallbox"],
    ["hidden", { kind: "hidden" }, "Energy unknown", "Unknown · Charge not observed",
      "at least 6.9 kWh", "Battery level", NONE, NONE, NONE, "Maybe at the wallbox"],
    ["public", { kind: "imported_public" }, "Energy unknown", "Unknown · Only the gain is known",
      "21.6 to 24.6 kWh", "Battery level", NONE, NONE, NONE, NONE],
    ["covered", { kind: "imported_public" }, "Energy unknown", "Unknown · Battery level missing",
      NONE, NONE, NONE, NONE, NONE, NONE],
    // "Includes a charge" would be wrong for a charge
    ["inside", {}, "Energy unknown", "Unknown · Charge not separable",
      "9.2 to 14.6 kWh", "Battery level", NONE, NONE, NONE,
      "Battery level at start uncertain, Charging power does not match"],
    ["wallbox_only", {}, "Energy unknown", "Unknown · Battery level missing",
      "9.9 to 12.3 kWh", "Wallbox", "12.4 to 12.6 kWh", NONE, NONE,
      "Wallbox counters contradictory"],
    ["full", {}, "approx. 10.8 kWh", "approx. 10.8 kWh", "10.0 to 11.2 kWh",
      "Battery level", NONE, NONE, NONE, "Full or at charge limit"],
    ["open_end", {}, "Energy unknown", "Unknown · End of charge uncertain",
      "9.2 to 10.9 kWh", "Battery level", NONE, NONE, NONE, NONE],
    ["open_end", { state: "open" }, "Energy unknown", "Unknown · in progress",
      "9.2 to 10.9 kWh", "Battery level", NONE, NONE, NONE, NONE],
  ]) {
    const charge = { ...CHARGE, ...changes, energy: ENERGY.charges[name] };
    const shown = area(c, charges, charge).all("row")[0].text;
    assert.ok(plain(shown).includes(`+14%${closed}`), `${name}: ${shown}`);
    const found = opened(c, charges, charge);
    assert.deepEqual(FROM_CHARGE.map((n) => found[n]), lines, name);
  }
});

test("without energy every area names the state and keeps the rest", async () => {
  // LOG-12.7, LOG-12.8 and LOG-13.6
  const c = await context();
  for (const [energy, name, where] of [
    ["capacity_missing", "Battery capacity missing", "See vehicle settings"],
    ["unavailable", "No energy values right now", ""],
  ]) {
    const page = await new Backend({ energy }).call({ type: "x/overview", granularity: "month" });
    const at = { ...c, pages: [page], period: page.period };
    const found = root(overview(at));
    assert.equal(found.all("tile").length, 4); // those of the distances
    const said = texts(found.all("state")).filter((t) => t.includes(name));
    assert.deepEqual(said.map((t) => t.endsWith(where)), [true], energy);
    for (const [view, item] of [[trips, TRIP], [charges, CHARGE]]) {
      const listed = area(c, view, { ...item, energy: null }, energy);
      assert.equal(listed.all("row").length, 1);
      assert.ok(listed.all("state")[0].text.includes(name));
      assert.ok(!listed.all("row")[0].text.includes("kWh"));
      assert.ok(!listed.all("row")[0].text.includes("Energy"));
      const none = { days: [], cursor: null, published_at: 0, energy_state: energy };
      const left = root(view({ ...c, pages: [none], period: { unit: "km", other_unit: 0 } }));
      assert.ok(left.all("state")[0].text.includes(name)); // without any row
    }
  }
  const page = await new Backend().call({ type: "x/overview", granularity: "month" });
  const found = root(overview({ ...c, pages: [page], period: page.period }));
  assert.equal(found.all("tile").length, 8);
  const line = plain(energyLine(c, page.last_trip.energy));
  assert.ok(line.includes("kWh") && plain(found.text).includes(`${line} · Battery`));
  page.last_trip.energy = ENERGY.trips.implausible;
  const odd = root(overview({ ...c, pages: [page], period: page.period }));
  assert.ok(plain(odd.text).includes("kWh/100 km · Consumption implausible · Battery"));
  const ready = area(c, trips, { ...TRIP, energy: ENERGY.trips.window });
  assert.equal(ready.all("state").length, 0);
  // the note about another unit belongs to the distances above the energy
  page.period.other_unit = 2;
  const noted = plain(root(overview({ ...c, pages: [page], period: page.period })).text);
  assert.ok(noted.indexOf("another unit") < noted.indexOf("Driving energy"));
});

test("a value of the period before names this period", async () => {
  // LOG-12.2
  for (const [language, names, none] of [
    ["en", ["Previous week", "Previous month", "Previous year"], "no data"],
    ["de", ["Vorwoche", "Vormonat", "Vorjahr"], "keine Daten"],
  ]) {
    const c = await context(language);
    for (const [n, granularity] of ["week", "month", "year"].entries()) {
      const page = await new Backend().call({ type: "x/overview", granularity });
      const lines = (known, energy) => {
        page.previous = { ...page.previous, known_distance: known, energy };
        const at = { ...c, pages: [page], period: page.period };
        return texts(root(overview(at)).all("d")).filter((t) => t.includes(": "));
      };
      const some = lines(120, { consumption: { value: 17.1 } });
      assert.equal(some[0], `${names[n]}: 120 km`);
      assert.ok(some.some((t) => t.startsWith(`${names[n]}: 17`)));
      const empty = lines(null, null).filter((t) => t === `${names[n]}: ${none}`);
      assert.equal(empty.length, 2);
    }
  }
});

test("the card of the data quality", async () => {
  // LOG-15.1 to LOG-15.4
  const c = await context();
  const NAMES = [
    "Distance assumed without charging",
    "Contradicting battery levels",
    "Contradictions battery/wallbox",
    "Wallbox energy without vehicle",
    "Wallbox energy between charges",
  ];
  const full = {
    assumed_share: 0.2, conflicts: 0, source_conflicts: 2, capacity_missing: false,
    unassigned: { lo: 9, hi: 9.4 }, outside: 1.6, energy_state: "ready",
  };
  const lines = (energy, missing) => {
    const card = root(energyCard(c, energy, missing));
    assert.ok(card.text.includes("All data"));
    const cells = texts(card.all("td"));
    return [Object.fromEntries(cells.flatMap((x, i) => (i % 2 ? [] : [[x, cells[i + 1]]]))), card];
  };
  const [shown] = lines(full);
  assert.deepEqual(Object.keys(shown), NAMES);
  assert.deepEqual(Object.values(shown), ["20%", "0", "2", "9.0 to 9.4 kWh", "at least 1.6 kWh"]);
  // unknown energy is not the same as no wallbox
  const unknown = { ...full, unassigned: { lo: null, hi: null }, outside: null };
  assert.equal(lines(unknown)[0][NAMES[3]], "Unknown");
  assert.deepEqual(Object.keys(lines({ ...unknown, unassigned: null })[0]), NAMES.slice(0, 3));
  // 0 is a value
  const zeros = { ...full, assumed_share: 0, unassigned: { lo: 0, hi: 0 }, outside: 0 };
  assert.deepEqual(Object.values(lines(zeros)[0]), ["0%", "0", "2", "0.0 kWh", "at least 0.0 kWh"]);
  // without a capacity the lines of the wallbox stay
  const none = { ...full, assumed_share: null, conflicts: null, source_conflicts: null };
  const [left, card] = lines({ ...none, energy_state: "capacity_missing" });
  assert.deepEqual(Object.keys(left), NAMES.slice(3));
  assert.ok(card.text.includes("Battery capacity missing"));

  // a pause is named once; the missing capacity is known without the database
  for (const [energy, missing] of [["ready", false], ["capacity_missing", true]]) {
    const backend = new Backend({ energy, live: { paused: true } });
    const page = await backend.call({ type: "x/quality" });
    page.energy.energy_state = missing ? energy : "unavailable";
    const cards = root(quality({ ...c, pages: [page] })).all("card");
    const own = cards.find((x) => x.text.startsWith("Energy")).text;
    assert.equal(own.split("Backup running").length, 2, own);
    assert.equal(own.includes("Battery capacity missing"), missing);
    assert.ok(!own.includes("at the moment"));
  }
});
