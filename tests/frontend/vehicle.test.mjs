// The area "Vehicle", the change in the overview and what is usual for a trip
// (T-LOG-19 N). The examples of model.json are answers of the read API,
// written by tests/test_examples.py.
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { test } from "node:test";

import { createFormat } from "../../custom_components/skoda_analytics/frontend/format.js";
import { vehicle } from "../../custom_components/skoda_analytics/frontend/vehicle.js";
import { overview, trips } from "../../custom_components/skoda_analytics/frontend/views.js";
import ENERGY from "./energy.json" with { type: "json" };
import { Backend } from "./hass.js";
import { context, plain, root, texts } from "./page.js";
import MODELS from "./model.json" with { type: "json" };

const { learned: LEARNED } = MODELS;
const BASE = "Base consumption";
const START = "Energy per start";
const EFFICIENCY = "Charging efficiency";
const CAPACITY = "Usable battery capacity";

const area = (c, m) => root(vehicle({ ...c, pages: [{ energy_state: "ready", ...m }] }));

/** Value and lines of the tiles by their names. */
const tiles = (c, m) =>
  Object.fromEntries(
    area(c, m)
      .all("tile")
      .map((t) => [t.all("l")[0].text, texts([...t.all("v"), ...t.all("d"), ...t.all("state")])]),
  );

const card = (c, m, title) =>
  area(c, m)
    .all("card")
    .find((x) => x.all("h2")[0]?.text === title);

const value = (v, lo, hi, state = "learned") => ({ value: v, lo, hi, state });
const current = (changes) => ({ ...LEARNED, current: { ...LEARNED.current, ...changes } });

test("numbers of the learned values", () => {
  // LOG-18.4, LOG-18.6
  const [de, en] = ["de", "en"].map((language) => createFormat({ language }, "Europe/Berlin"));
  for (const [v, wanted] of [
    [0.08, "+8%"], [-0.08, "-8%"], [0, "0%"], [-0.004, "0%"], [0.004, "0%"],
    [0.005, "+1%"], [-0.006, "-1%"],
  ]) {
    assert.equal(en.signed(v), wanted, String(v));
  }
  assert.equal(plain(de.signed(0.08)), "+8 %");
  assert.deepEqual([0, -0.004, 0.005, 0.1, 1.234].map(en.hundredth), ["0.00", "0.00", "0.01", "0.10", "1.23"]);
  assert.equal(de.temperature(-10), "-10 °C");
});

test("order of the area, and one card without energy", async () => {
  // LOG-18.2
  const c = await context();
  assert.deepEqual(Object.keys(tiles(c, LEARNED)), [BASE, START, EFFICIENCY, CAPACITY]);
  assert.deepEqual(texts(area(c, LEARNED).all("h2")), [
    "Changed consumption", "Usual consumption", "Base consumption over time",
  ]);
  for (const [energy_state, name] of [
    ["capacity_missing", "Battery capacity missing"],
    ["unavailable", "No energy values at the moment"],
  ]) {
    const nothing = Object.fromEntries(Object.keys(LEARNED).map((k) => [k, null]));
    const found = area(c, { ...nothing, energy_state });
    assert.equal(found.all("card").length, 1);
    assert.ok(found.text.startsWith("Vehicle") && found.text.includes(name));
    assert.equal(found.text.includes("Vehicle settings"), energy_state === "capacity_missing");
  }
});

test("the page of an update before the restart of Home Assistant", async () => {
  // LOG-18.2: the fields of 0.3.2, with which a chart would have no numbers
  const c = await context();
  const { current: now, history, changes, examined, charging } = LEARNED;
  const old = ({ base, ...rest }) => ({ ...rest, base: { value: base.value, state: base.state } });
  const found = area(c, {
    current: old(now), history: history.map(old), changes, examined, charging,
  });
  assert.equal(found.text, "VehicleRestart Home Assistant");
});

/** The numbers of the grid and what a height in the chart stands for. */
function scale(svg) {
  const grid = svg
    .all("text")
    .filter((t) => t.attributes["text-anchor"] === "end" && !t.attributes.class)
    .map((t) => ({ v: Number(t.text), y: t.attributes.y - 4 }));
  const [first, last] = [grid[0], grid.at(-1)];
  assert.deepEqual([first.y, last.y], [186, 16]); // from the bottom to the top
  const at = (y) => first.v + ((y - first.y) / (last.y - first.y)) * (last.v - first.v);
  svg.all("line").filter((x) => x.name === "line").forEach((line, i) => {
    assert.equal(line.attributes.y1, grid[i].y); // each number at its line
    assert.ok(Math.abs(at(grid[i].y) - grid[i].v) < 1e-9);
  });
  return { numbers: grid.map((x) => x.v), at };
}
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-6, `${a} instead of ${b}`);

/** Targets by Tab, side by side over the plot and not beyond it. */
function targets(svg, left, right) {
  const all = svg.all("rect").map((x) => x.attributes);
  assert.ok(all.every((x) => x.tabindex === 0 && x.role === "img" && x.width > 0));
  near(all[0].x, left);
  all.forEach((x, i) => near(x.x + x.width, all[i + 1]?.x ?? right));
  return all;
}

test("the charts draw the values, on an axis around them", async () => {
  // LOG-18.7 to 18.10
  const c = await context();
  const use = [[27.6, 24.1, 21.3], [23.2, 21.9, 20.6]];
  const curve = use.map((values, k) => ({
    distance: 5 + 5 * k,
    points: values.map((consumption, i) => ({ temperature: 5 + 5 * i, consumption })),
  }));
  const usual = card(c, { ...LEARNED, curve }, "Usual consumption").all("svg")[0];
  let { numbers, at: read } = scale(usual);
  assert.deepEqual(numbers, [20, 22, 24, 26, 28]);
  const rects = targets(usual, 84, 944);
  usual.all("line").filter((x) => x.name === "path").forEach((line, k) => {
    line.attributes.d.slice(1).split("L").forEach((point, i) => {
      const [x, y] = point.split(" ").map(Number);
      near(read(y), use[k][i]);
      near(x, 84 + 430 * i);
      assert.ok(rects[i].x <= x && x <= rects[i].x + rects[i].width);
    });
  });

  const months = [[17.2, 16.1, 18.3], [19.4, 18.2, 20.9]].map(([v, lo, hi], i) => ({
    month: Date.UTC(2031, 3 + i, 1, -2) * 1000, base: value(v, lo, hi),
  }));
  const history = card(c, { ...LEARNED, history: months }, "Base consumption over time").all("svg")[0];
  ({ numbers, at: read } = scale(history));
  assert.deepEqual(numbers, [16, 18, 20, 22]);
  const slots = targets(history, 44, 960);
  months.forEach(({ base }, i) => {
    const { cx, cy } = history.all("circle")[i].attributes;
    near(read(cy), base.value);
    near(cx, slots[i].x + slots[i].width / 2);
    const [, x, lo, hi] = history.all("whisker")[i].attributes.d.match(/^M(\S+) (\S+)V(\S+)$/).map(Number);
    near(x, cx);
    near(read(lo), base.lo);
    near(read(hi), base.hi);
  });
});

test("base consumption", async () => {
  // LOG-18.3; the limits come from the answer, not from the page
  const c = await context();
  const base = value(18.84, 17.92, 19.7);
  const known = [
    "18.8 kWh/100 km", "probably between 17.9 and 19.7", "Without the energy per start",
  ];
  const open = ["–", "Not known yet", "Without the energy per start"];
  const month = Date.parse("2031-04-30T22:00:00Z") * 1000; // 1 May in Berlin
  const lines = (state, intervals, needed = 20) =>
    tiles(c, {
      ...current({ base: { ...base, state }, intervals, month }), intervals_needed: needed,
    })[BASE];
  const date = "As of May 1, 2031";
  assert.deepEqual(lines("learned", 24), [...known, "24 measurements", date]);
  for (const [intervals, needed, text] of [
    [0, 20, "0 of 20 measurements"], [1, 20, "1 of 20 measurements"],
    [19, 20, "19 of 20 measurements"], [20, 20, "20 measurements"], [21, 20, "21 measurements"],
    [20, 21, "20 of 21 measurements"], [1, 1, "1 measurement"],
  ]) {
    assert.deepEqual(lines("uncertain", intervals, needed), [...open, text, date]);
  }
  const sharp = current({ base: value(18.84, 18.81, 18.84) });
  assert.ok(!tiles(c, sharp)[BASE].join().includes("between")); // 18.8 and 18.8
});

test("energy per start: each part is known or unknown on its own", async () => {
  // LOG-18.4
  const c = await context();
  const both = { start: value(0.123, 0.041, 0.2), cold: value(0.026, 0.021, 0.031) };
  const start = ["0.12 kWh", "at 15 °C or warmer", "probably between 0.04 and 0.20"];
  const cold = ["+ 0.26 kWh per 10 °C colder", "probably between 0.21 and 0.31"];
  const date = "As of May 1, 2031";
  for (const missing of [false, true]) {
    const reason = missing ? "Too few trips with outdoor temperature" : "Not known yet";
    for (const [a, g, wanted] of [
      ["learned", "learned", [...start, ...cold]],
      ["learned", "uncertain", [...start, `Below 15 °C: ${reason}`]],
      ["uncertain", "learned", ["–", reason, ...cold]],
      ["uncertain", "uncertain", ["–", reason]],
    ]) {
      const m = current({ start: { ...both.start, state: a }, cold: { ...both.cold, state: g } });
      m.temperature_missing = missing;
      assert.deepEqual(tiles(c, m)[START], [...wanted, date], `${a} ${g} ${missing}`);
    }
  }
  assert.equal(tiles(c, { ...LEARNED, cold_limit: 12 })[START][1], "at 12 °C or warmer");
  const flat = current({ cold: value(0, 0, 0.0004) }); // no influence is a result
  assert.deepEqual(tiles(c, flat)[START].slice(3), ["+ 0.00 kWh per 10 °C colder", date]);
});

test("charging efficiency and capacity", async () => {
  // LOG-18.5
  const c = await context();
  const { charging } = LEARNED;
  const lines = (changes, more) =>
    tiles(c, { ...LEARNED, ...more, charging: changes && { ...charging, ...changes } })[EFFICIENCY];
  const full = [
    "89%", "between 86% and 92%", "With 77.0 kWh usable capacity", "7 charges",
    "From the wallbox for 100%: 86.5 kWh",
  ];
  assert.deepEqual(lines({}), full);
  assert.deepEqual(lines({ capacity_doubtful: true }), [...full, "!Check battery capacity"]);
  const none = { efficiency: { value: null, lo: null, hi: null }, wallbox_full: null };
  assert.deepEqual(lines({ ...none, charges: 4 }), ["–", "4 of 5 charges"]);
  assert.deepEqual(lines({ ...none, charges: 0, charges_needed: 6 }), ["–", "0 of 6 charges"]);
  assert.equal(lines({ charges: 1 })[3], "1 charge");
  assert.equal(lines(null), undefined); // without a wallbox
  assert.deepEqual(tiles(c, { ...LEARNED, capacity: 58.04 })[CAPACITY], [
    "58.0 kWh", "Vehicle settings of the integration",
  ]);
});

const at = (day) => Date.parse(`${day}T10:00:00Z`) * 1000;
const OLD = {
  direction: "less", begin: at("2030-02-03"), detected: at("2030-03-04"),
  size: null, size_lo: null, size_hi: null,
};
const NEW = {
  direction: "more", begin: at("2030-10-13"), detected: at("2030-11-21"),
  size: 0.08, size_lo: 0.03, size_hi: 0.13,
};
const NEW_LINE = "–Higher consumption since October 13, 2030: +8%probably between +3% and +13% · Detected on November 21, 2030";
const OLD_LINE = "–Lower consumption since February 3, 2030Size not known yet · Detected on March 4, 2030";

test("changes, the newest first, and whether they are looked for", async () => {
  // LOG-18.6
  const c = await context();
  const lines = (changes, examined = true, temperature_missing = false) =>
    texts(
      card(c, { ...LEARNED, changes, examined, temperature_missing }, "Changed consumption").all("state"),
    );
  assert.deepEqual(lines([]), ["✓No change found"]);
  assert.deepEqual(lines([NEW]), [NEW_LINE, "✓No further change found"]);
  assert.deepEqual(lines([OLD, NEW]), [NEW_LINE, OLD_LINE, "✓No further change found"]);
  assert.deepEqual(lines([OLD, NEW], false), [NEW_LINE, OLD_LINE, "–Currently not checked"]);
  assert.deepEqual(lines([], false), ["–Currently not checked"]);
  assert.deepEqual(lines([], false, true), ["–Currently not checkedToo few trips with outdoor temperature"]);
  assert.deepEqual(lines([], true, true), ["✓No change found"]);
  // a size or bound that rounds to 0 has no sign, a range may contain 0
  for (const [size, lo, hi, text] of [
    [-0.004, -0.05, 0.043, ": 0%probably between -5% and +4%"],
    [0.02, -0.002, 0.042, ": +2%probably between 0% and +4%"],
    [0.1, 0.099, 0.101, ": +10%Detected"], // one number instead of a range
  ]) {
    const [found] = lines([{ ...NEW, size, size_lo: lo, size_hi: hi }]);
    assert.ok(found.includes(`2030${text}`), found);
  }
});

test("a new change at the top of the overview", async () => {
  // LOG-19.3
  const c = await context();
  const page = await new Backend().call({ type: "x/overview", granularity: "month" });
  let went = null;
  const show = (change) =>
    root(
      overview({
        ...c, pages: [{ ...page, change }], period: page.period, go: (to) => (went = to),
      }),
    );
  const first = show(NEW).children[0];
  assert.equal(plain(first.text), `Changed consumption${NEW_LINE}Details`);
  // two buttons "Details", told apart by their names
  const names = show(NEW).all("link").map((x) => x.attributes["aria-label"]);
  assert.ok(["Changed consumption", "Recording"].every((x) => names.includes(`Details: ${x}`)));
  first.all("link")[0].listeners.click();
  assert.equal(went, "vehicle");
  assert.ok(show(null).children[0].attributes.class === "tiles");
  assert.ok(!show(null).text.includes("Changed consumption"));
});

test("usual consumption: a line per distance, or its table", async () => {
  // LOG-18.7, LOG-18.10
  const c = await context();
  const title = "Usual consumption";
  const curve = [5, 10, 30].map((distance, i) => ({
    distance,
    points: [-10, -5, 0, 5, 10, 15, 20].map((t) => ({
      temperature: t, consumption: 18 + (20 - Math.min(t, 15)) / (i + 1),
    })),
  }));
  const m = { ...LEARNED, curve };
  const chart = card(c, m, title);
  assert.equal(chart.all("table").length, 0);
  assert.equal(chart.all("svg")[0].attributes["aria-label"], "Line chart of the usual consumption");
  const lines = chart.all("line").filter((x) => x.name === "path");
  assert.equal(new Set(lines.map((x) => x.attributes["stroke-dasharray"])).size, 3);
  const names = chart.all("best");
  assert.deepEqual(texts(names), ["5 km", "10 km", "30 km"]); // also with miles
  // each name stands left of the cold end of its line, as high as it
  names.forEach((name, i) => {
    const [x, y] = lines[i].attributes.d.slice(1).split(/[ L]/).map(Number);
    assert.ok(name.attributes.x < x && Math.abs(name.attributes.y - 4 - y) < 1e-6);
  });
  const targets = chart.all("rect").map((x) => plain(x.attributes["aria-label"]));
  assert.equal(targets.length, 7);
  assert.equal(targets[0], "-10 °C, kWh/100 km: 5 km: 48.0 · 10 km: 33.0 · 30 km: 28.0");
  assert.deepEqual(texts(chart.all("text")).filter((t) => t.includes("°C")), [
    "-10 °C", "0 °C", "10 °C", "20 °C",
  ]);
  const listed = card({ ...c, tables: new Set(["usual"]) }, m, title);
  assert.equal(listed.all("svg").length, 0);
  assert.deepEqual(texts(listed.all("th")), ["Outdoor temperature", "5 km", "10 km", "30 km"]);
  assert.deepEqual(texts(listed.all("td")).slice(0, 4), ["-10 °C", "48.0", "33.0", "28.0"]);
  // the other card keeps its chart
  const both = area({ ...c, tables: new Set(["usual"]) }, m);
  assert.deepEqual([both.all("svg").length, both.all("table").length], [1, 1]);
  const labels = both.all("link").map((x) => x.attributes["aria-label"]);
  assert.deepEqual(labels, ["As chart: Usual consumption", "As table: Base consumption over time"]);
  // equal lines: the names stand below each other in their order
  const flat = curve.map((line) => ({
    ...line, points: line.points.map((p) => ({ ...p, consumption: 18 })),
  }));
  const heights = card(c, { ...m, curve: flat }, title).all("best").map((x) => x.attributes.y);
  assert.ok(heights[1] - heights[0] >= 14 && heights[2] - heights[1] >= 14);
  for (const [temperature_missing, text] of [
    [false, "Not known yet"], [true, "Too few trips with outdoor temperature"],
  ]) {
    const none = card(c, { ...m, curve: null, temperature_missing }, title);
    assert.equal(none.text, title + text);
  }
});

/** So many months until May 2031; those of `gaps` are uncertain. */
const months = (n, gaps = []) =>
  Array.from({ length: n }, (_, i) => ({
    month: Date.UTC(2031, 5 - n + i, 1, -1) * 1000,
    base: value(18, 17.2, 18.8, gaps.includes(i) ? "uncertain" : "learned"),
  }));

test("base consumption over time: a gap is no value", async () => {
  // LOG-18.8, LOG-18.10
  const c = await context();
  const title = "Base consumption over time";
  const list = { ...c, tables: new Set(["history"]) };
  const show = (n, gaps, context = c) => card(context, { ...LEARNED, history: months(n, gaps) }, title);
  const chart = show(3, [1]);
  assert.ok(chart.text.includes("kWh/100 km · As of the 1st, from up to 12 months before"));
  assert.equal(chart.all("svg")[0].attributes["aria-label"], "Chart of the base consumption per month");
  assert.deepEqual([chart.all("circle").length, chart.all("whisker").length], [2, 2]);
  assert.deepEqual(chart.all("rect").map((x) => x.attributes["aria-label"]), [
    "March 2031: 18.0 kWh/100 km, probably between 17.2 and 18.8",
    "April 2031: Not known yet",
    "May 2031: 18.0 kWh/100 km, probably between 17.2 and 18.8",
  ]);
  assert.deepEqual(texts(show(3, [1], list).all("td")), [
    "March 2031", "18.0probably between 17.2 and 18.8", "April 2031", "–",
    "May 2031", "18.0probably between 17.2 and 18.8",
  ]);
  // with one value only the table, and no way to a chart; without one a text
  const single = show(3, [0, 1]);
  assert.deepEqual(["svg", "link", "table"].map((x) => single.all(x).length), [0, 0, 1]);
  assert.equal(show(2, [0, 1]).text, `${title}Not known yet`);
  assert.equal(show(0).text, `${title}Not known yet`);
  // three years at most
  for (const [n, shown, first] of [
    [36, 36, "June 2028"], [37, 36, "June 2028"], [35, 35, "July 2028"],
  ]) {
    const rects = show(n).all("rect");
    assert.equal(rects.length, shown);
    assert.ok(rects[0].attributes["aria-label"].startsWith(first));
    assert.equal(texts(show(n, [], list).all("td"))[0], first);
  }
  // names below the axis: never so many that they overlap, January as the year
  const small = { ...c, small: true };
  for (const [n, on, names] of [
    [6, small, "Dec Jan Feb Mar Apr May"], [7, small, "Nov Jan Mar May"],
    [12, c, "Jun Jul Aug Sep Oct Nov Dec Jan Feb Mar Apr May"],
    [13, c, "Jul Oct 2031 Apr"], [24, small, "Jul Oct 2030 Apr Jul Oct 2031 Apr"],
    [25, small, "2030 2031"], [36, small, "2029 2030 2031"],
  ]) {
    const below = texts(show(n, [], on).all("text")).filter((t) => /^[A-Z]|^20..$/.test(t));
    assert.equal(below.join(" "), names, String(n));
  }
});

test("every example has all its texts in both languages", async () => {
  delete globalThis.missingTexts;
  const shown = {};
  for (const language of ["en", "de"]) {
    for (const small of [false, true]) {
      for (const tables of [new Set(), new Set(["usual", "history"])]) {
        const c = await context(language, { small, tables });
        for (const [name, m] of Object.entries(MODELS)) {
          const { text } = area(c, m);
          assert.ok(!/MISSING|NaN|null|undefined|Infinity/.test(text), `${name}: ${text}`);
          (shown[name] ??= {})[language] = text;
        }
      }
    }
  }
  assert.equal(globalThis.missingTexts, undefined);
  const c = await context("de");
  const found = tiles(c, LEARNED)["Energie je Start"];
  assert.equal(found[1], "bei 15 °C oder wärmer");
  // what the examples of the model must lead to
  assert.ok(shown.no_temperature.en.includes("Too few trips with outdoor temperature"));
  assert.ok(!shown.no_temperature.en.includes(EFFICIENCY));
  assert.ok(shown.nothing.en.includes("0 of 20 measurements"));
  assert.ok(shown.partly.en.includes("Higher consumption since"));
});

test("what is usual stands beside a value, never beside an estimate", async () => {
  // LOG-19.1, LOG-19.2
  const c = await context();
  const { window: own, estimate } = ENERGY.trips;
  const show = (energy) => {
    const bound = { lo: 0, hi: 0, basis: "myskoda" };
    const trip = {
      key: "a", class: "candidate_trip", state: "consolidated", source: "own", distance: 20,
      soc_start: 80, soc_end: 76, marks: [], start: bound, end: bound, energy,
    };
    const day = { date: "1970-01-01", start: 0, end: 1, distance: 20, rows: [trip], strip: [] };
    const page = { days: [day], cursor: null, published_at: 0, energy_state: "ready" };
    const period = { unit: "km", other_unit: 0 };
    return root(trips({ ...c, open: new Set(["a"]), pages: [page], period }));
  };
  const opened = (energy) => texts(show(energy).all("dt")).filter((t) => t.match(/Energy$|Possible|Usual|Cons/));
  const usual = show({ ...own, expected: 2.13 });
  assert.deepEqual(opened({ ...own, expected: 2.13 }), ["Energy", "Possible", "Usual", "Consumption"]);
  assert.ok(usual.all("dl")[0].text.includes("Usualapprox. 2.1 kWh"));
  assert.ok(!usual.all("row")[0].text.includes("2.1") && !usual.all("tag").length);
  for (const [name, energy] of Object.entries({
    "no expected energy": own,
    "below 5 km": { ...own, consumption: null, expected: 0.9 },
    estimate: { ...estimate, expected: 1.2 },
    neither: { ...ENERGY.trips.conflict, expected: 1.2 },
  })) {
    assert.ok(!opened(energy).includes("Usual"), name);
  }
});
