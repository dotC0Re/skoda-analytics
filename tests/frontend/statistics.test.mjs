// The area "Statistics" (T-STA-04, T-LOG-31). The answers in statistics.json are
// computed by the program from a simulated history (tests/test_examples.py).
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { test } from "node:test";

import { createFormat } from "../../custom_components/skoda_analytics/frontend/format.js";
import {
  bars, choice, figureOf, lastYear, PARTS, periodName, requestOf, statistics, yearName,
} from "../../custom_components/skoda_analytics/frontend/stats.js";
import { context, plain, root, texts } from "./page.js";
import STATISTICS from "./statistics.json" with { type: "json" };

const DRIVERS = [
  { driver: "driver-b", name: "Ben", active: false, number: 2 },
  { driver: "driver-a", name: "Anna <b>", active: true, number: 1 },
];
const ASK = { kind: "year", date: null, to: null, filter: "", figure: "distance" };
/** An example that may be changed. */
const example = (name) => structuredClone(STATISTICS[name]);

/** The area with an answer and its parts. */
async function show(data, parts = null, { lang = "en", ...changes } = {}) {
  const set = [];
  const c = await context(lang, {
    drivers: DRIVERS,
    driverName: (id) => DRIVERS.find((d) => d.driver === id)?.name ?? "",
    pages: [data, parts],
    period: data.period,
    stats: { ask: ASK, set: (change) => set.push(change) },
    ...changes,
  });
  const page = root(statistics(c));
  const lines = (tile) => texts([...tile.all("d")]);
  return {
    c, page, set,
    tiles: Object.fromEntries(
      page.all("tile").map((t) => [plain(t.all("l")[0].text), { value: plain(t.all("v")[0].text), lines: lines(t) }]),
    ),
    rows: page.all("row").map((r) => plain(r.children.slice(0, 2).flatMap((e) => e.children.map((x) => x.text)).filter(Boolean).join(" | "))),
    notes: texts(page.all("sub")),
    find: (id) => page.querySelector(`[data-id="${id}"]`),
    options: () => page.querySelectorAll("optgroup").map((g) => [g.attributes.label, texts(g.all("option"))]),
  };
}
/** The cells of the chart as a table: [part, period, year before, …]. */
async function tableOf(data, parts, changes) {
  const { page } = await show(data, parts, { tables: new Set(["stats"]), ...changes });
  const [table] = page.all("table");
  const cell = (td) =>
    td.children.map((x) => plain(x.text ?? x)).filter(Boolean).join(" · ");
  return {
    heads: texts(table.all("th")),
    rows: table.all("tbody")[0].all("tr").map((tr) => tr.all("td").map(cell)),
  };
}
/** What is drawn: bars by their colour, means, and the texts of the targets. */
async function drawnOf(data, parts, changes) {
  const { page } = await show(data, parts, changes);
  const [svg] = page.all("svg");
  const filled = (color) =>
    svg.children.filter((e) => (e.attributes.style ?? "") === `fill:var(--${color})`).length;
  return {
    own: filled("trip") + filled("charge"), charge: filled("charge"), before: filled("other"),
    means: svg.querySelectorAll("line.mean").length,
    legend: texts(page.all("legend").flatMap((l) => l.all("span"))),
    targets: svg.all("rect").filter((r) => r.attributes.tabindex === 0),
    names: texts(svg.all("text")),
  };
}
const NONE = { value: null, lo: null, hi: null, reason: null, share: null, without: null, assumed: false };
const side = (changes) => ({ ...NONE, obstacle: null, ...changes });

// ------------------------------------------------------- period and request

test("what is asked for", () => {
  // LOG-38.3, LOG-38.4, LOG-38.6, LOG-40.1: one filter, today unless chosen
  const today = "2031-05-21";
  for (const [ask, wanted] of [
    [{}, { kind: "year", date: today }],
    [{ kind: "week", date: "2030-01-07" }, { kind: "week", date: "2030-01-07" }],
    [{ kind: "range", date: "2030-02-01", to: "2030-03-01" }, { kind: "range", date: "2030-02-01", to: "2030-03-01" }],
    [{ filter: "driver:a:b" }, { kind: "year", date: today, driver: "a:b" }],
    [{ filter: "length:short" }, { kind: "year", date: today, length: "short" }],
  ]) {
    assert.deepEqual(requestOf({ ...ASK, ...ask }, today), wanted);
  }
  assert.deepEqual(PARTS, {
    week: "day", month: "day", quarter: "month", season: "month", year: "month", all: "year",
  });
  for (const [figure, filter, energy, wanted] of [
    ["used", "", "ready", "used"], ["used", "driver:a", "ready", "distance"],
    ["used", "", "unavailable", "distance"], ["trips", "", "unavailable", "trips"],
    ["driving", "length:long", "ready", "driving"], ["driving", "length:long", "unavailable", "distance"],
    ["combined", "driver:a", "ready", "distance"],
  ]) {
    assert.equal(figureOf({ figure, filter }, energy), wanted, `${figure} ${filter} ${energy}`);
  }
});

test("the last twelve months never overlap those before", () => {
  // LOG-38.5
  for (const [today, first] of [
    ["2031-05-21", "2030-05-22"], ["2032-02-28", "2031-03-01"], ["2032-02-29", "2031-03-01"],
    ["2032-03-01", "2031-03-02"], ["2033-02-28", "2032-02-29"], ["2033-03-01", "2032-03-02"],
    ["2031-12-31", "2031-01-01"], ["2031-01-01", "2030-01-02"],
  ]) {
    assert.deepEqual(lastYear(today), { first, last: today }, today);
  }
});

test("periods and years by their names", async () => {
  // LOG-38.7
  const en = await context("en");
  const de = await context("de");
  const of = (kind, first, last, year) => ({ kind, first, last, year });
  for (const [period, name, german, years] of [
    [of("week", "2026-12-28", "2027-01-03", 2026), "Week 53: Dec 28, 2026 – Jan 3, 2027", "KW 53: 28. Dez. 2026 – 3. Jan. 2027", ["2026", "2025", "2024"]],
    [of("week", "2024-12-30", "2025-01-05", 2025), "Week 1: Dec 30, 2024 – Jan 5, 2025", "KW 1: 30. Dez. 2024 – 5. Jan. 2025", ["2025", "2024", "2023"]],
    [of("week", "2031-05-19", "2031-05-25", 2031), "Week 21: May 19 – 25, 2031", "KW 21: 19.–25. Mai 2031", ["2031", "2030", "2029"]],
    [of("month", "2031-05-01", "2031-05-31", 2031), "May 2031", "Mai 2031", ["2031", "2030", "2029"]],
    [of("quarter", "2031-10-01", "2031-12-31", 2031), "Q4 2031", "4. Quartal 2031", ["2031", "2030", "2029"]],
    [of("season", "2030-12-01", "2031-02-28", 2031), "Winter 2030/31", "Winter 2030/31", ["2030/31", "2029/30", "2028/29"]],
    [of("season", "1999-12-01", "2000-02-29", 2000), "Winter 1999/00", "Winter 1999/00", ["1999/00", "1998/99", "1997/98"]],
    [of("season", "2031-09-01", "2031-11-30", 2031), "Autumn 2031", "Herbst 2031", ["2031", "2030", "2029"]],
    [of("year", "2031-01-01", "2031-12-31", 2031), "2031", "2031", ["2031", "2030", "2029"]],
    [of("all", "2027-01-01", "2031-12-31", 2027), "2027 – 2031", "2027 – 2031", null],
    [of("all", "2031-01-01", "2031-12-31", 2031), "2031", "2031", null],
    [of("range", "2030-05-22", "2031-05-21", 2030), "May 22, 2030 – May 21, 2031", "22. Mai 2030 – 21. Mai 2031", ["May 22, 2030 – May 21, 2031", "one year earlier", "2 years earlier"]],
  ]) {
    assert.equal(plain(periodName(en, period)), name);
    assert.equal(plain(periodName(de, period)), german);
    if (years) assert.deepEqual([0, 1, 2].map((back) => plain(yearName(en, period, back))), years);
  }
  const f = createFormat({ language: "en" }, "UTC");
  for (const [day, week] of [
    ["2026-01-01", 1], ["2027-01-03", 53], ["2027-01-04", 1], ["2025-12-28", 52], ["2025-12-29", 1],
    ["2032-02-29", 9],
  ]) {
    assert.equal(f.week(day), week, day);
  }
});

test("the filter bar", async () => {
  // LOG-38.3, LOG-38.6, LOG-42.3
  const bar = async (changes = {}, ask = {}) => {
    const data = example("year 2030");
    const c = await context("en", {
      drivers: DRIVERS, pages: [data, null], period: data.period,
      stats: { ask: { ...ASK, ...ask }, set() {} }, ...changes,
    });
    const of = root(choice(c));
    const [kind, filter] = of.all("select");
    return {
      kinds: texts(kind.all("option")), filters: texts(filter.all("option")),
      chosen: of.all("option").filter((o) => o.hasAttribute("selected")).map((o) => o.attributes.value),
      steps: of.all("step").map((b) => [b.dataset.id, !b.hasAttribute("disabled")]),
      name: plain(of.all("period")[0].text), change: of.all("act").length,
    };
  };
  const plainBar = await bar();
  assert.deepEqual(plainBar.kinds, ["Week", "Month", "Quarter", "Season", "Year", "All years", "From – to"]);
  assert.deepEqual(plainBar.filters, [
    "All trips", "Anna <b>", "Ben (inactive)", "Without driver", "Below 10 km", "10 to 50 km", "From 50 km",
  ]);
  assert.deepEqual(plainBar.chosen, ["year", ""]);
  assert.deepEqual(plainBar.steps, [["earlier", true], ["later", true]]);
  assert.equal(plainBar.name, "2030");
  const running = await bar({ period: example("year").period });
  assert.deepEqual(running.steps, [["earlier", true], ["later", false]]);
  // the dates of the kind before are not those of the one being loaded
  const loading = await bar({}, { kind: "month" });
  assert.deepEqual(loading.steps, [["earlier", false], ["later", false]]);
  for (const kind of ["all", "range"]) {
    const found = await bar({ period: example(kind).period }, { kind, filter: "length:long" });
    assert.deepEqual(found.steps, []);
    assert.deepEqual(found.chosen, [kind, "length:long"]);
    assert.equal(found.change, kind === "range" ? 1 : 0);
  }
  // the choice stays visible when the last driver is gone
  const left = await bar({ drivers: [] }, { filter: "driver:open" });
  assert.deepEqual([left.filters[1], left.chosen[1]], ["Without driver", "driver:open"]);
  const none = await bar({ drivers: [], pages: [{ unit: "mi" }, null] });
  assert.deepEqual(none.filters, ["All trips", "Below 6.2 mi", "6.2 to 31.1 mi", "From 31.1 mi"]);
});

// ------------------------------------------------------------------ tiles

test("the tiles of a year", async () => {
  // LOG-39.1, LOG-39.2, LOG-39.5; LOG-38.8
  const { tiles, notes } = await show(example("year"));
  assert.deepEqual(tiles, {
    Distance: { value: "4,224 km", lines: ["+2% to 2030 (4,159 km)", "+2% to the mean of 3 years (4,160 km)"] },
    "Consumption with parking": {
      value: "20.1 kWh/100 km",
      lines: ["19.6 to 20.6", "0% to 2030 (20.1) uncertain", "0% to the mean of 2029 and 2030 (20.2) uncertain"],
    },
    "Energy used": {
      value: "848.4 kWh",
      lines: ["828.5 to 870.3", "+1% to 2030 (837.0 kWh) uncertain", "-4% to the mean of 2029 and 2030 (880.5 kWh) uncertain"],
    },
    "Into battery": {
      value: "842.4 kWh",
      lines: ["823.1 to 861.6", "+4% to 2030 (810.8 kWh) uncertain", "-1% to the mean of 2029 and 2030 (849.7 kWh) uncertain"],
    },
  });
  assert.equal(notes[0], "Compared until May 21, 2031, 4:45 PM");
  const over = await show(example("year 2030"));
  assert.ok(!over.notes.some((n) => n.startsWith("Compared until")));
  // silent since then, although the period is over
  const silent = example("year 2030");
  silent.period.compared_until = silent.period.end - 1;
  assert.match((await show(silent)).notes[0], /^Compared until Dec 31, 2030/);
  // all years are not compared
  const all = await show(example("all"));
  assert.ok(!all.notes.some((n) => n.startsWith("Compared until")));
  assert.deepEqual(all.tiles.Distance.lines, []); // LOG-39.6
  const ended = example("all");
  ended.period.compared_until = ended.period.end - 1; // silent before its last year ended
  assert.ok(!(await show(ended)).notes.some((n) => n.startsWith("Compared until")));
  assert.ok(Object.values(all.tiles).every((t) => !t.lines.some((l) => / to 20|mean/.test(l))));
});

test("the tiles with a filter", async () => {
  // LOG-39.1, LOG-42.5
  const { tiles, page, rows, notes } = await show(example("year driver-a"), example("year driver-a distance"));
  assert.deepEqual(Object.keys(tiles), ["Distance", "Trips", "Consumption while driving", "Driving energy"]);
  const modelled = Object.keys(tiles).filter((n) => tiles[n].lines[0] === "Distributed by the model");
  assert.deepEqual(modelled, ["Consumption while driving", "Driving energy"]);
  assert.deepEqual(rows.map((r) => r.split(" | ")[0]), [
    "Distance", "Trips", "Driving energy", "Consumption while driving", "Consumption at 110 km/h",
  ]);
  assert.ok(notes.includes("66 km not assignable"));
  assert.equal(page.all("groups").length, 0);
  // what applies to the whole period says nothing about the filter (LOG-41.6)
  const whole = example("year driver-a");
  Object.assign(whole.period, {
    myskoda: 0.4, assumed_uncharged: 0.2, charge_possible: true, charge_assumed_absent: true,
  });
  assert.deepEqual((await show(whole)).notes, (await show(example("year driver-a"))).notes);
  // only a driver has rows that may be several trips; a length has none
  assert.ok((await show(example("year middle"))).tiles["Single trips"]);
  for (const [value, says] of [[0, false], [0.04, false], [0.06, true], [null, false]]) {
    const data = example("year driver-a");
    data.unassigned = value;
    assert.equal((await show(data)).notes.some((n) => n.endsWith("not assignable")), says, String(value));
  }
});

/** The year with other comparisons of its distance or another figure. */
async function linesOf(name, changes, period = {}, lang = "en") {
  const data = example("year");
  Object.assign(data.period, period);
  Object.assign(data.comparisons[name], changes);
  if (changes.figure) data.figures[name] = { ...data.figures[name], ...changes.figure };
  const { tiles, c } = await show(data, null, { lang });
  return tiles[c.t(`stats_figure.${name}`)].lines;
}
const off = (value, relative, lo = value, hi = value, certain = true) => ({ value, relative, lo, hi, certain });
const mean = (years, value = 100) => ({ years, ...NONE, value, lo: value, hi: value });

test("differences, certain or not", async () => {
  // LOG-39.2, LOG-39.3
  for (const [difference, wanted] of [
    [off(65, 0.0156), "+2% to 2030 (4,159 km)"],
    [off(-65, -0.0156), "-2% to 2030 (4,159 km)"],
    [off(1, 0.0002), "0% to 2030 (4,159 km)"],
    [off(-65, -0.0156, -300, 20, false), "-2% to 2030 (4,159 km) uncertain"],
    [off(12, null, 5, 20), "+12 km to 2030 (4,159 km)"],
    [off(-12, null, -12, -12), "-12 km to 2030 (4,159 km)"],
    [off(0.01, null, 0, 0.02), "0 km to 2030 (4,159 km)"],
    [off(0, null, 0, 0, false), "0 km to 2030 (4,159 km)"], // both are 0 for sure
    [off(0, null, 0, 0.5, false), "0 km to 2030 (4,159 km) uncertain"],
    [off(0, null, null, null, false), "0 km to 2030 (4,159 km) uncertain"], // no bounds known
  ]) {
    const [found] = await linesOf("distance", { to_previous: difference });
    assert.equal(found, wanted);
  }
  // numbers of trips have no range and no mark
  const { tiles } = await show(example("year driver-a"));
  assert.equal(tiles.Trips.lines[0], "+4% to 2030 (82)");
  // the mean of numbers is not 0 where there were some (LOG-39.7)
  const several = example("year");
  Object.assign(several.comparisons.combined, { mean: mean([2030, 2029, 2028], 1 / 3), to_mean: off(5 / 3, 5) });
  const opened = await show(several, null, { open: new Set(["stats-row-combined"]) });
  assert.match(plain(opened.page.all("dd").map((d) => d.text).join(" ")), /\+500% to the mean of 3 years \(0\.3\)/);
  // the compared value first, but only if it is written differently
  for (const [value, starts] of [[4224.04, ""], [4100, "4,100 km · "]]) {
    const data = example("year");
    data.comparisons.distance.current.value = value;
    const [found] = (await show(data)).tiles.Distance.lines;
    assert.equal(found, `${starts}+2% to 2030 (4,159 km)`);
  }
  // no colour and no arrow that rates it
  const { page } = await show(example("year"));
  const [line] = page.all("tile")[1].all("d").slice(1);
  assert.deepEqual(Object.keys(line.attributes), ["class"]);
});

test("the mean names its years", async () => {
  // LOG-39.5, LOG-39.4
  const of = (years) => linesOf("distance", { mean: mean(years), to_mean: off(10, 0.1) });
  for (const [years, wanted] of [
    [[2030, 2029, 2028, 2027, 2026], "+10% to the mean of 5 years (100 km)"],
    [[2030, 2028], "+10% to the mean of 2028 and 2030 (100 km)"],
    [[2028], "+10% to 2028 (100 km)"],
    [[2030], undefined], // the line above says it
  ]) {
    assert.equal((await of(years))[1], wanted);
  }
  assert.equal((await linesOf("distance", { mean: null, to_mean: null }))[1], "No year to compare");
  // a range has no years, only numbers of them
  const range = { kind: "range", first: "2030-05-22", last: "2031-05-21", year: 2030 };
  for (const [years, lines] of [
    [[2029, 2028], ["+2% to one year earlier (4,159 km)", "+10% to the mean of 2 years (100 km)"]],
    [[2027], ["+2% to one year earlier (4,159 km)", "+10% to 3 years earlier (100 km)"]],
    [[2029], ["+2% to one year earlier (4,159 km)"]],
  ]) {
    assert.deepEqual(await linesOf("distance", { mean: mean(years), to_mean: off(10, 0.1) }, range), lines);
  }
  assert.deepEqual(
    await linesOf("distance", { mean: mean([2029, 2028]), to_mean: off(10, 0.1) }, range, "de"),
    ["+2 % zum Vorjahr (4.159 km)", "+10 % zum Mittel aus 2 Jahren (100 km)"],
  );
  const winter = { kind: "season", first: "2030-12-01", last: "2031-02-28", year: 2031 };
  assert.deepEqual(await linesOf("distance", { mean: mean([2030, 2029]), to_mean: off(10, 0.1) }, winter), [
    "+2% to 2029/30 (4,159 km)", "+10% to the mean of 2028/29 and 2029/30 (100 km)",
  ]);
});

const REASONS = {
  after_records: "Records end earlier",
  other_unit: "Other unit", boundary: "Trip across the boundary", unassigned: "Too much not assignable",
  coverage: "Too few values", no_counterpart: "Not in this year", other_source: "App counts trips differently",
};
const WITHOUT = {
  no_evidence: "No records", too_short: "Too little distance", no_charge: "No charge at the wallbox",
  no_energy: "Energy unknown", conflict: "Battery level contradictory", end_open: "End of charge uncertain",
};

test("why there is no comparison", async () => {
  // LOG-39.4
  const none = { to_previous: null, to_mean: null, mean: null };
  const range = { kind: "range", first: "2030-05-22", last: "2031-05-21", year: 2030 };
  for (const [obstacle, says] of Object.entries(REASONS)) {
    const here = { ...none, current: side({ value: 5, obstacle }), previous: side({ year: 2030, obstacle: "coverage" }) };
    assert.deepEqual(await linesOf("distance", here), [`No comparison: ${says}`]); // once, not for each
    const there = { ...none, previous: side({ year: 2030, value: 7, obstacle }) };
    assert.deepEqual(await linesOf("distance", there), [`2030: ${says}`, "No year to compare"]);
    assert.equal((await linesOf("distance", there, range))[0], `One year earlier: ${says}`);
  }
  for (const [reason, says] of Object.entries({ ...WITHOUT, "": "No data" })) {
    const q = side({ reason: reason || null, obstacle: "no_value" });
    const [first] = await linesOf("distance", { ...none, previous: { ...q, year: 2030 } });
    assert.equal(first, `2030: ${says}`);
    // LOG-39.7: the figure itself has no value: its reason once
    const figure = { ...NONE, reason: reason || null };
    assert.deepEqual(await linesOf("distance", { ...none, current: q, figure }), [says]);
  }
  // no records of the year before: said once, not at every figure
  for (const [current, value, says] of [
    ["before_records", null, "2030: no data to compare"], [null, null, "2030: no data to compare"],
    [null, 7, "2030: data incomplete, no comparison"],
  ]) {
    const data = example("year");
    for (const of of Object.values(data.comparisons)) {
      Object.assign(of, none, {
        current: { ...of.current, obstacle: current },
        previous: side({ year: 2030, value, obstacle: "before_records" }),
      });
    }
    const { tiles, page, notes } = await show(data);
    assert.equal(notes.filter((n) => n === says).length, 1, says);
    assert.equal(page.text.split(/compar/i).length, 2); // no "Compared until" either
    assert.deepEqual(tiles.Distance.lines, []);
  }
  // another reason than the one of the missing value is said beside it
  const missing = { ...none, current: side({ obstacle: "boundary" }), figure: { ...NONE, reason: "no_energy" } };
  assert.deepEqual(await linesOf("distance", missing), [
    "Energy unknown", "No comparison: Trip across the boundary",
  ]);
  // a car that only stood: a value, but no odometer to compare by
  const stood = { ...none, current: side({ value: 0.1, obstacle: "no_value" }) };
  assert.deepEqual(await linesOf("distance", stood), ["No comparison: No records"]);
});

test("no value, 0 and shares", async () => {
  // LOG-39.7, LOG-39.8
  const of = async (name, figure) => {
    const data = example("year");
    data.comparisons = null;
    Object.assign(data.figures[name], figure);
    const { tiles, c } = await show(data);
    return tiles[c.t(`stats_figure.${name}`)];
  };
  assert.deepEqual(await of("distance", { ...NONE, reason: "no_evidence" }), { value: "–", lines: ["No records"] });
  assert.deepEqual(await of("distance", { ...NONE, value: 0, lo: 0, hi: 0 }), { value: "0 km", lines: [] });
  const value = { value: 10, lo: 10, hi: 10, reason: null };
  for (const [name, more, lines] of [
    ["used", { share: 0.994 }, ["for 99% of the distance"]],
    ["used", { share: 0.996 }, []], ["used", { share: 1 }, []], ["used", { share: null }, []],
    ["total_consumption", { share: 0.92 }, ["for 92% of the distance"]],
    ["charged", { share: null, without: 2 }, ["2 charges without value"]],
    ["charged", { share: null, without: 1 }, ["1 charge without value"]],
    ["charged", { share: null, without: 0 }, []],
    ["charged", { lo: 9.5, hi: null }, ["at least 9.5"]],
  ]) {
    assert.deepEqual((await of(name, { ...value, ...more })).lines, lines, name);
  }
  const data = example("year");
  data.figures.standby.share = 0.5;
  const { page } = await show(data, null, { open: new Set(["stats-row-standby"]) });
  assert.ok(texts(page.all("dd")).includes("for 50% of the parked time"));
});

test("a period without figures yet", async () => {
  // LOG-38.11
  const { tiles, rows, page } = await show(example("future"), example("future distance"));
  const data = example("future");
  assert.equal(data.figures, null);
  assert.equal(tiles.Distance.value, "–");
  assert.equal(tiles.Distance.lines[0], "No data yet");
  assert.match(tiles.Distance.lines[1], /^2030: [\d,]+ km$/);
  assert.match(tiles.Distance.lines[2], /^Mean of \d years: [\d,.]+ km$/);
  assert.match(rows[0], /^Distance \| – \| 2030: [\d,]+ km$/);
  assert.ok(!rows.some((r) => /^(Unexplained|Charges|Also)/.test(r)));
  assert.equal(page.all("groups").length, 0);
  // LOG-39.4, LOG-39.5: a refused year is not shown, a single one has its name
  const range = { kind: "range", first: "2032-01-01", last: "2032-02-01", year: 2032 };
  const refused = side({ value: 7, obstacle: "coverage" });
  for (const [years, period, previous, lines] of [
    [[2030, 2029], {}, refused, ["Mean of 2029 and 2030: 100 km"]],
    [[2029], {}, refused, ["2029: 100 km"]],
    [[2029], range, refused, ["3 years earlier: 100 km"]],
    [[2030], {}, side({ value: 7 }), ["2030: 7 km"]], // the mean is that year
    [[2031], range, side({ value: 7 }), ["One year earlier: 7 km"]],
  ]) {
    const one = example("future");
    Object.assign(one.period, period);
    Object.assign(one.comparisons.distance, { previous, mean: mean(years) });
    assert.deepEqual((await show(one)).tiles.Distance.lines, ["No data yet", ...lines]);
  }
  const { own, before } = await drawnOf(example("future"), example("future distance"));
  assert.equal(own, 0);
  assert.ok(before > 5);
});

test("no energy: one text in place of all of them", async () => {
  // LOG-38.10
  for (const [state, says] of [
    ["capacity_missing", "Battery capacity missing"], ["unavailable", "No energy values right now"],
  ]) {
    const data = example("year");
    data.energy_state = state;
    const { tiles, rows, page, notes, options } = await show(data, example("year distance"));
    assert.deepEqual(Object.keys(tiles), ["Distance"]);
    assert.deepEqual(rows.map((r) => r.split(" | ")[0]), [
      "Distance", "Unexplained", "Single trips", "Maybe several trips", "Charges",
    ]);
    assert.equal(texts(page.all("state")).filter((t) => t.includes(says)).length, 1);
    assert.deepEqual(options(), [["From readings", ["Distance", "Single trips", "Maybe several trips"]]]);
    for (const table of page.all("table")) assert.deepEqual(texts(table.all("th")), ["", "Distance", "Trips"]);
    assert.ok(!notes.some((n) => /capacity|model|Battery level/.test(n)));
  }
});

// ------------------------------------------------------------------ chart

test("what is drawn of a part", () => {
  // LOG-40.3, LOG-40.4, LOG-40.5, LOG-40.6, LOG-40.7
  const own = { ...NONE, value: 10 };
  const part = {
    kind: "month", state: "complete", end: 100, compared_until: 100, figure: own,
    current: side({ value: 10 }), previous: side({ value: 7 }), mean: mean([2030], 8),
  };
  const is = (changes, wanted, why) => {
    const { now, before, mean: line } = bars({ ...part, ...changes });
    assert.deepEqual([now?.value ?? null, before, line], wanted, why);
  };
  is({}, [10, 7, 8], "comparable");
  is({ compared_until: 99, current: side({ value: 6 }) }, [6, 7, 8], "cut");
  is({ compared_until: null, current: side({ obstacle: "no_value" }) }, [10, null, null], "silent before it");
  is({ current: side({ value: 10, obstacle: "coverage" }) }, [10, null, null], "own side");
  is({ previous: side({ value: 7, obstacle: "coverage" }) }, [10, null, 8], "year before");
  is({ mean: null }, [10, 7, null], "no mean");
  is({ kind: "day" }, [10, 7, null], "days have no mean");
  is({ kind: "year", previous: null, mean: null, compared_until: 50, current: side({ value: 3 }) }, [10, null, null], "years");
  const future = { state: "future", compared_until: null, figure: null, current: side({ obstacle: "no_value" }) };
  is(future, [null, 7, 8], "future");
  is({ ...future, state: "running" }, [null, 7, 8], "just begun");
  is({ ...future, previous: side({ value: 7, obstacle: "boundary" }) }, [null, null, 8], "future, not comparable");
  is({ figure: { ...NONE, reason: "no_evidence" }, current: side({ obstacle: "no_value" }) }, [null, null, null], "gap");
  is({ figure: { ...NONE, value: 0 }, previous: side({ value: 0 }) }, [0, 0, 8], "0 is a value");
});

test("the chart of a year", async () => {
  // LOG-40.2, LOG-40.8, LOG-38.8; D-100
  const [data, parts] = [example("year"), example("year distance")];
  const { own, before, means, legend, names, targets } = await drawnOf(data, parts);
  assert.deepEqual([own, before, means], [5, 12, 12]);
  assert.deepEqual(legend, ["2030", "2031", "Mean of earlier years"]);
  assert.ok(names.includes("0") && names.includes("Jan") && names.includes("Dec"));
  assert.equal(targets.length, 12);
  // the axis covers the year before and means above all bars
  for (const side_ of ["previous", "mean"]) {
    const high = example("year distance");
    high.parts[0][side_].value = 4000;
    assert.ok((await drawnOf(data, high)).names.includes("4,000"), side_);
  }
  // energy into the battery has the colour of charging
  const charged = await drawnOf(data, example("year charged"));
  assert.ok(charged.charge > 0 && charged.charge === charged.own);
  // only what is drawn is named
  for (const p of parts.parts) Object.assign(p, { mean: null, previous: side({ obstacle: "coverage" }) });
  assert.deepEqual((await drawnOf(data, parts)).legend, ["2031"]);
  // 0 has a line on the axis, a missing value nothing
  const zero = example("week distance");
  const drawn = zero.parts.filter((p) => p.figure);
  drawn.forEach((p) => Object.assign(p.current, { value: 0 }) && Object.assign(p.figure, { value: 0 }));
  assert.equal((await drawnOf(example("week"), zero)).own, drawn.length);
  drawn.forEach((p) => Object.assign(p.current, { value: null }) && Object.assign(p.figure, { value: null }));
  assert.equal((await drawnOf(example("week"), zero)).own, 0);
});

test("bars and means stand where their values are", async () => {
  // LOG-40.2, LOG-40.3, LOG-40.5
  const parts = example("year distance");
  parts.parts = parts.parts.slice(0, 2);
  const values = [[400, 800, 600], [1000, 500, 250]]; // year before, period, mean
  parts.parts.forEach((p, i) => {
    const [before, now, line] = values[i];
    Object.assign(p, {
      figure: { ...NONE, value: now }, current: side({ value: now }), compared_until: p.end,
      previous: side({ value: before }), mean: mean([2030], line),
    });
  });
  const { page } = await show(example("year"), parts);
  const [svg] = page.all("svg");
  const marks = (color) =>
    svg.all("path").filter((p) => p.attributes.style === `fill:var(--${color})`).map((p) => {
      const [, x, base, start, r] = p.attributes.d.match(/^M([\d.]+) ([\d.]+)V([\d.]+)q0 -([\d.]+)/).map(Number);
      return { x, base, height: base - (start - r) };
    });
  const [before, now] = [marks("other"), marks("trip")];
  const means = svg.querySelectorAll("line.mean").map(({ attributes: a }) => a);
  const scale = before[1].height / 1000;
  const near = (a, b) => assert.ok(Math.abs(a - b) < 0.01, `${a} ${b}`);
  values.forEach(([a, b, line], i) => {
    near(before[i].height, a * scale);
    near(now[i].height, b * scale);
    near(now[i].base - Number(means[i].y1), line * scale);
    near(Number(means[i].y1), Number(means[i].y2));
    assert.ok(before[i].x < now[i].x); // the earlier one first
    assert.ok(Number(means[i].x1) < before[i].x && Number(means[i].x2) > now[i].x);
  });
  assert.ok(now[0].x < before[1].x);
});

test("days, seasons and all years", async () => {
  // LOG-40.5, LOG-40.7, LOG-40.8, LOG-40.11, LOG-38.7, LOG-38.8
  const week = await tableOf(example("week"), example("week distance"));
  assert.deepEqual(week.heads, ["Day", "2031", "2030", "Difference"]);
  assert.equal(week.rows[0][0], "Monday");
  const month = [example("month"), example("month distance")];
  assert.ok(month[1].parts.some((p) => p.mean)); // delivered, but not shown
  assert.equal((await drawnOf(...month)).means, 0);
  assert.equal((await tableOf(...month)).rows[0][0], "May 1");
  for (const { attributes } of (await drawnOf(...month)).targets) {
    assert.doesNotMatch(attributes["aria-label"], /· *(\.|$)|·\s*·/); // nothing empty is joined
  }
  // the unit of a consumption stands above the columns, not in each of them
  const ratio = await tableOf(example("year"), example("year total_consumption"));
  assert.match(ratio.rows[0][1], /^[\d.]+ · [\d.]+ to [\d.]+$/);
  const small = (await drawnOf(...month, { small: true })).names.filter((n) => /^\d+$/.test(n));
  assert.deepEqual(small.slice(-7), ["1", "6", "11", "16", "21", "26", "31"]);
  const season = [example("season"), example("season distance")];
  Object.assign(season[0].period, { first: "2030-12-01", last: "2031-02-28" });
  assert.deepEqual((await tableOf(...season)).heads, ["Month", "2030/31", "2029/30", "Difference", "Mean"]);
  assert.deepEqual((await drawnOf(...season)).legend.slice(0, 2), ["2029/30", "2030/31"]);
  // the December of a winter lies in the year before its January
  season[0].period.year = 2031;
  Object.assign(season[1].parts[0], { first: "2030-12-01", year: 2030, mean: mean([2029, 2028]) });
  assert.equal((await tableOf(...season)).rows[0][4], "100 km · 2028/29 and 2029/30");
  const all = await tableOf(example("all"), example("all distance"));
  assert.deepEqual(all.heads, ["Year", "Distance"]);
  assert.deepEqual(all.rows.map((r) => r[0]), ["2027", "2028", "2029", "2030", "2031 so far"]);
  assert.ok(all.rows.every((r) => r.length === 2));
  const drawn = await drawnOf(example("all"), example("all distance"));
  assert.deepEqual([drawn.own, drawn.before, drawn.means, drawn.legend], [5, 0, 0, []]);
  assert.equal((await show(example("range"))).page.all("svg").length, 0);
});

test("the table names every reason, the bar says the same", async () => {
  // LOG-40.9, LOG-40.10, LOG-38.8
  const parts = example("year distance");
  const [a, b, c, d, e] = parts.parts;
  a.previous = side({ year: 2030, value: 40, lo: 30, hi: 50, obstacle: "coverage", share: 0.4 });
  a.to_previous = null;
  a.mean = null;
  b.current.obstacle = "boundary";
  b.to_previous = null;
  c.to_previous = off(3, null, -5, 5, false);
  c.mean.years = [2028];
  d.figure = { ...NONE, reason: "no_evidence" };
  d.current = side({ obstacle: "no_value", reason: "no_value" });
  const { rows } = await tableOf(example("year"), parts);
  assert.deepEqual(rows[0].slice(2), ["40 km · 30 to 50 km · for 40% of the distance · Too few values", "–", "– · No year to compare"]);
  assert.match(rows[1][1], /^[\d,]+ km · Trip across the boundary$/);
  assert.match(rows[2][3], /^\+3 km · uncertain$/);
  assert.match(rows[2][4], /^[\d,.]+ km · 2028$/);
  assert.equal(rows[3][1], "– · No records"); // its own reason, once
  assert.match(rows[4][4], /^[\d,.]+ km · from 3 years$/);
  assert.equal(rows[4][0], "May · Compared until May 21, 2031, 4:45 PM");
  assert.ok(e.compared_until < e.end);
  assert.equal(rows[11][1], "– · No data yet");
  const { targets } = await drawnOf(example("year"), parts);
  const heads = ["2031", "2030", "Difference", "Mean"];
  rows.forEach(([title, ...cells], i) => {
    const spoken = plain(targets[i].attributes["aria-label"]);
    assert.equal(spoken, `${title}. ${cells.map((text, k) => `${heads[k]}: ${text}`).join(". ")}`);
  });
  // and shows it line by line
  let shown;
  const again = await drawnOf(example("year"), parts, { tip: (_, value, label) => (shown = [value, label]) });
  again.targets[4].fire("focus");
  assert.equal(shown[0], "May");
  assert.deepEqual(plain(shown[1]).split("\n"), [
    "Compared until May 21, 2031, 4:45 PM", ...rows[4].slice(1).map((text, k) => `${heads[k]}: ${text}`),
  ]);
});

test("the list of figures", async () => {
  // LOG-40.1, LOG-40.12
  const readings = [
    "Distance", "Single trips", "Maybe several trips", "Energy used", "Consumption with parking",
    "Into battery", "Counted by the wallbox",
  ];
  const model = [
    "Driving energy", "Consumption while driving", "Consumption at 110 km/h", "Standby consumption",
  ];
  const { options, notes, find } = await show(example("year"), example("year distance"));
  assert.deepEqual(options(), [["From readings", readings], ["Distributed by the model", model]]);
  assert.ok(notes.includes("km · From readings"));
  const select = find("stats-figure");
  assert.deepEqual(select.all("option").filter((o) => o.hasAttribute("selected")).map((o) => o.attributes.value), ["distance"]);
  const chosen = await show(example("year driver-a"), example("year driving"));
  assert.deepEqual(chosen.options(), [
    ["From readings", ["Distance", "Trips"]],
    ["Distributed by the model", ["Driving energy", "Consumption while driving", "Consumption at 110 km/h"]],
  ]);
  assert.ok(chosen.notes.includes("kWh · Distributed by the model"));
  for (const [figure, says] of [
    ...["distance", "trips", "combined", "used", "total_consumption", "charged", "wallbox"].map((f) => [f, "From readings"]),
    ...["driving", "driving_consumption", "converted_consumption", "standby"].map((f) => [f, "Distributed by the model"]),
  ]) {
    const { notes: found } = await show(example("year"), { ...example("year distance"), figure });
    const unit = { distance: "km · ", trips: "", combined: "" }[figure] ?? (/consumption/.test(figure) ? "kWh/100 km · " : "kWh · ");
    assert.ok(found.includes(unit + says), figure);
  }
  const divided = "Divided by the model between two charges";
  for (const [figure, days, months] of [
    ["used", true, false], ["total_consumption", true, false], ["distance", false, false], ["charged", false, false],
  ]) {
    for (const [name, wanted] of [["week", days], ["year", months]]) {
      const parts = { ...example(`${name} distance`), figure };
      const { notes: found } = await show(example(name), parts);
      assert.equal(found.some((n) => n.endsWith(divided)), wanted, `${figure} ${name}`);
    }
  }
});

// ------------------------------------------------------------- all figures

test("two cards, nothing in both", async () => {
  // LOG-41.1, LOG-41.2, LOG-41.5
  const data = example("year");
  data.figures.estimated.value = 3;
  const { page, rows, notes } = await show(data);
  const cards = page.all("figures").map((card) => ({
    title: card.all("h2")[0].text, sub: card.all("sub")[0].text,
    names: card.all("row").map((r) => r.children[0].children[0].text),
  }));
  assert.deepEqual(cards, [
    {
      title: "From readings", sub: "Odometer, wallbox and battery level times capacity",
      names: ["Distance", "Unexplained", "Single trips", "Maybe several trips", "Energy used",
        "Consumption with parking", "Into battery", "Counted by the wallbox", "Charges"],
    },
    {
      title: "Distributed by the model", sub: "Battery level distributed to trips and parking",
      names: ["Driving energy", "Consumption while driving", "Consumption at 110 km/h",
        "Standby consumption", "Other trips, estimated"],
    },
  ]);
  assert.equal(rows.at(-6), "Charges | 25");
  // the estimate names what it covers: the other trips, or all without a driving energy
  assert.equal(rows.at(-1), "Other trips, estimated | not contained in driving energy | 3.0 kWh");
  Object.assign(data.figures.driving, NONE, { reason: "below_resolution" });
  const without = (await show(data)).rows;
  assert.ok(without.includes("All trips, estimated | not contained in driving energy | 3.0 kWh"));
  assert.ok(without.includes("Driving energy | Battery level hardly changed | –"));
  assert.ok(![...rows, ...notes].some((t) => /efficien/i.test(t)));
});

test("an opened figure", async () => {
  // LOG-41.3, LOG-41.4
  const lines = async (name, change = () => {}) => {
    const data = example("year");
    change(data);
    const { page } = await show(data, null, { open: new Set([`stats-row-${name}`]) });
    const names = texts(page.all("dt"));
    return Object.fromEntries(
      page.all("dd").map((dd, i) => [names[i], dd.children.map((x) => plain(x.text ?? x))]),
    );
  };
  // closed: the share below the name, the difference below the value, no other hint
  const closed = example("year");
  closed.figures.used.share = 0.9;
  const rowOf = async () => (await show(closed)).rows.find((r) => r.startsWith("Energy used"));
  assert.equal(await rowOf(), "Energy used | for 90% of the distance | 848.4 kWh | +1% to 2030 (837.0 kWh) uncertain");
  Object.assign(closed.comparisons.used, { to_previous: null, previous: side({ year: 2030, obstacle: "coverage" }) });
  assert.equal(await rowOf(), "Energy used | for 90% of the distance | 848.4 kWh");
  const used = await lines("used", (data) => {
    data.figures.used.assumed = true;
    data.figures.used.share = 0.9;
    data.comparisons.used.years.push(side({ year: 2027, obstacle: "before_records" }));
  });
  assert.deepEqual(used, {
    Possible: ["828.5 to 870.3 kWh"],
    "Based on": ["Battery level times capacity"],
    Notes: ["for 90% of the distance", "Assumed: not charged"],
    Comparison: ["+1% to 2030 (837.0 kWh) uncertain", "-4% to the mean of 2029 and 2030 (880.5 kWh) uncertain"],
    "Single years": [
      "2030: 837.0 kWh · 817.7 to 856.4 kWh In the mean",
      "2029: 923.9 kWh · 902.4 to 945.1 kWh In the mean",
      "2028: 598.4 kWh · 579.0 to 616.1 kWh · for 77% of the distance · Too few values",
    ],
  });
  // of six comparable years the oldest is not in the mean; a winter has two years
  const years = (period) => (data) => {
    Object.assign(data.period, period);
    data.comparisons.used.years = [1, 2, 3, 4, 5, 6].map((k) => side({ year: 2031 - k, value: k }));
    data.comparisons.used.mean = mean([2030, 2029, 2028, 2027, 2026]);
  };
  const marked = (names) =>
    names.map((name, i) => `${name}: ${i + 1}.0 kWh${i < 5 ? " In the mean" : ""}`);
  for (const [period, names] of [
    [{}, ["2030", "2029", "2028", "2027", "2026", "2025"]],
    [
      { kind: "season", first: "2030-12-01", last: "2031-02-28" },
      ["2029/30", "2028/29", "2027/28", "2026/27", "2025/26", "2024/25"],
    ],
    [
      { kind: "range", first: "2031-01-01", last: "2031-02-28" },
      ["One year earlier", ...[2, 3, 4, 5, 6].map((k) => `${k} years earlier`)],
    ],
  ]) {
    assert.deepEqual((await lines("used", years(period)))["Single years"], marked(names));
  }
  assert.deepEqual(Object.keys(await lines("unexplained_distance")), ["Based on"]);
  assert.deepEqual(await lines("charges"), { Wallbox: ["22"], Elsewhere: ["3"] });
});

test("what applies to the whole period", async () => {
  // LOG-41.6, LOG-41.7
  const notes = async (period, data = example("year")) => {
    Object.assign(data.period, period);
    return (await show(data)).notes;
  };
  const no = { myskoda: 0, assumed_uncharged: 0, charge_possible: false, charge_assumed_absent: false };
  const all = [
    "25% of the distance from the MyŠkoda export",
    "For 5% of the distance unknown whether charged in between", "Maybe a charge is missing",
  ];
  for (const [change, wanted] of [
    [{ myskoda: 0.25 }, [0]], [{ assumed_uncharged: 0.05 }, [1]], [{ charge_possible: true }, [2]],
    [{ charge_assumed_absent: true }, []], [{ myskoda: 0.004 }, []], [{ myskoda: null, assumed_uncharged: null }, []],
  ]) {
    const found = await notes({ ...no, ...change });
    assert.deepEqual(all.filter((n) => found.includes(n)), wanted.map((i) => all[i]));
  }
  assert.equal((await notes({})).at(-1), "All years with today's battery capacity · Evaluation 12 · Energy 7");
});

// ------------------------------------------------------------------ groups

test("by driver and by length", async () => {
  // LOG-42.1, LOG-42.2, LOG-42.3, LOG-42.4
  const cards = async (changes, change = () => {}) => {
    const data = example("year");
    change(data);
    const { page, set } = await show(data, null, changes);
    const found = page.all("groups").map((card) => ({
      title: card.all("h2")[0].text, sub: card.all("sub")[0].text, heads: texts(card.all("th")),
      rows: card.all("tbody")[0].all("tr").map((tr) => texts(tr.all("td"))),
      buttons: card.all("button"),
    }));
    return { found, set };
  };
  const { found: [drivers, lengths], set } = await cards();
  const heads = ["", "Distance", "Trips", "Driving energy (kWh)", "kWh/100 km"];
  assert.deepEqual([drivers.title, drivers.sub, drivers.heads], ["By driver", "Energy distributed by the model", heads]);
  assert.deepEqual(drivers.rows, [
    ["Anna <b>", "2,282 km", "85", "465.1", "20.4At 110 km/h: 19.4"],
    ["Beninactive", "1,876 km", "67", "362.0", "19.3At 110 km/h: 19.3"],
    ["Unexplained", "66 km", "", "", ""],
  ]);
  assert.deepEqual([lengths.title, lengths.sub, lengths.heads], ["By trip length", "Energy distributed by the model", heads]);
  assert.deepEqual(lengths.rows.map((r) => r[0]), [
    "Below 10 km", "10 to 50 km", "From 50 km", "Maybe several trips", "Unexplained",
  ]);
  for (const button of [...drivers.buttons, ...lengths.buttons]) button.fire("click");
  assert.deepEqual(set.map((s) => s.filter), [
    "driver:driver-a", "driver:driver-b", "length:short", "length:middle", "length:long",
  ]);
  // trips without a driver, a share, a driver of whom nothing is known
  const more = await cards({}, (data) => {
    const [anna, ben, open] = data.groups.drivers.groups;
    Object.assign(open, { distance: 40, trips: 2 });
    anna.driving_consumption.share = 0.8;
    Object.assign(ben.driving, NONE, { reason: "no_energy" });
  });
  const [first, second, third] = more.found[0].rows;
  assert.equal(first[4], "20.4for 80% of the distanceAt 110 km/h: 19.4");
  assert.equal(second[3], "–Energy unknown");
  assert.deepEqual(third.slice(0, 3), ["Without driver", "40 km", "2"]);
  assert.equal(more.found[0].buttons.at(-1).dataset.id, "by-driver:open");
  // the active ones first, else as in "Entries", not by their number or distance
  const turned = DRIVERS.map((d) => ({ ...d, active: !d.active }));
  assert.deepEqual((await cards({ drivers: turned })).found[0].rows.map((r) => r[0]), [
    "Ben", "Anna <b>inactive", "Unexplained",
  ]);
  const both = DRIVERS.map((d) => ({ ...d, active: true }));
  assert.deepEqual((await cards({ drivers: both })).found[0].rows.map((r) => r[0]), [
    "Ben", "Anna <b>", "Unexplained",
  ]);
  // nobody was entered yet
  const none = await cards({ drivers: [] });
  assert.deepEqual(none.found.map((g) => g.title), ["By trip length"]);
});

test("the consumption at the base speed", async () => {
  // LOG-44.1 to LOG-44.5, T-LOG-33
  const row = "stats-row-converted_consumption";
  const shown = async (change = () => {}, changes = {}) => {
    const data = example("year");
    change(data, data.figures.converted_consumption);
    const { page, rows } = await show(data, null, { open: new Set([row]), ...changes });
    const names = texts(page.all("dt"));
    return {
      closed: rows.find((r) => /11?0 km\/h|68 mph/.test(r)), page,
      lines: Object.fromEntries(page.all("dd").map((dd, i) => [names[i], dd.children.map((x) => plain(x.text ?? x))])),
    };
  };
  const only = "Only the air resistance is converted. Wind, cold and driving style stay in the value.";
  const { closed, lines } = await shown();
  assert.equal(closed, "Consumption at 110 km/h | Trips from 50 km on | 19.4 kWh/100 km | -13% to 2030 (22.2) uncertain");
  assert.equal(lines["Based on"][0], "Distributed by the model, then converted");
  assert.deepEqual([lines.Possible, lines.Notes], [["17.2 to 21.0 kWh/100 km"], [only]]);
  // the share is that of the long trips; without a value the reason stands there
  const part = await shown((_, q) => (q.share = 0.7));
  assert.match(part.closed, /\| Trips from 50 km on \| for 70% of these trips' distance \|/);
  assert.deepEqual(part.lines.Notes, [only, "for 70% of these trips' distance"]);
  for (const [reason, text] of [["not_convertible", "No trip can be converted"], ["no_long_trip", "No trip from 50 km on"]]) {
    const none = await shown((_, q) => Object.assign(q, NONE, { reason }));
    assert.equal(none.closed, `Consumption at 110 km/h | Trips from 50 km on | ${text} | –`);
  }
  // in no year a value: no row, neither while the figures are not there yet
  const nothing = (data) => {
    Object.assign(data.figures.converted_consumption, NONE, { reason: "not_convertible" });
    for (const y of data.comparisons.converted_consumption.years) Object.assign(y, NONE);
  };
  assert.equal((await shown(nothing)).closed, undefined);
  assert.equal((await shown((data) => { nothing(data); data.figures = null; })).closed, undefined);
  // a year before the records is not shown, so its value does not count
  assert.equal((await shown((data) => {
    nothing(data);
    Object.assign(data.comparisons.converted_consumption.years[0], { value: 20, obstacle: "before_records" });
  })).closed, undefined);
  assert.equal((await shown((data) => { nothing(data); data.comparisons = null; })).closed, undefined);
  // an odometer in miles
  const miles = await shown((data) => (data.unit = "mi"));
  assert.match(miles.closed, /^Consumption at 68 mph \| Trips from 31\.1 mi on/);
  // German
  const german = await shown(undefined, { ...(await context("de")), open: new Set([row]) });
  assert.match(german.page.text, /Verbrauch bei 110 km\/hFahrten ab 50 km/);
  // by driver and by length: a second line, only where there is a value
  const groups = async (change = () => {}) => (await shown(change)).page.all("groups")
    .map((card) => card.all("tbody")[0].all("tr").map((tr) => plain(tr.all("td").at(-1).text)));
  const [drivers, lengths] = await groups();
  assert.match(drivers[0], /At 110 km\/h: 19\.4$/);
  assert.match(drivers[1], /At 110 km\/h: 19\.3$/);
  assert.deepEqual(lengths.map((x) => x.includes("At 110")), [false, false, true, false, false]);
  // an answer of 0.5.8 does not have it
  const old = await groups((data) => {
    for (const { groups: all } of Object.values(data.groups)) for (const g of all) delete g.converted_consumption;
  });
  assert.ok(!old.flat().some((x) => x.includes("110")));
  const [[anna]] = await groups((data) => {
    data.groups.drivers.groups[0].converted_consumption.share = 0.5;
  });
  assert.match(anna, /At 110 km\/h: 19\.4Trips from 50 km on: for 50% of these trips' distance$/);
});

test("every reason has a text in both languages", async () => {
  // LOG-39.4; T-STA-04
  for (const lang of ["en", "de"]) {
    const c = await context(lang);
    globalThis.missingTexts = [];
    for (const reason of [...Object.keys(REASONS), "no_value", "no_evidence", "too_short", "no_charge", "no_energy", "no_long_trip", "not_convertible"]) {
      assert.ok(c.t(`stats_reason.${reason}`), reason);
    }
    for (const reason of ["conflict", "charging_possible", "charge_bridged", "below_resolution", "no_anchor", "end_open"]) {
      assert.ok(c.t(`energy_reason.${reason}`), reason);
    }
    assert.deepEqual(globalThis.missingTexts, []);
  }
});
