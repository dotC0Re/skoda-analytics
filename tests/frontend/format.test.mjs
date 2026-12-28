// Pure functions of the page (LOG-07, LOG-08; T-LOG-06 N, T-LOG-09 N).
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  HOUR,
  apart,
  axis,
  boundTime,
  createFormat,
  dayBefore,
  hourTicks,
  rowTime,
  span,
  spans,
} from "../../custom_components/skoda_analytics/frontend/format.js";
import COMMANDS from "./commands.json" with { type: "json" };
import { Backend } from "./hass.js";

const at = (iso) => Date.parse(iso) * 1000;
const BERLIN = "Europe/Berlin";
const plain = (text) => text.replace(/[\u00a0\u2009\u202f]/g, " ");

test("numbers, dates and times follow the profile", () => {
  const noon = at("2031-07-01T10:05:00Z");
  const de = createFormat({ language: "de" }, BERLIN);
  const en = createFormat({ language: "en" }, BERLIN);
  assert.equal(plain(de.distance(1234.56, "km")), "1.234,6 km");
  assert.equal(plain(en.distance(1234.56, "mi")), "1,234.6 mi");
  assert.equal(plain(de.percent(0.946)), "95 %");
  assert.equal(de.time(noon), "12:05");
  assert.equal(plain(en.time(noon)), "12:05 PM");
  assert.equal(de.day("2031-07-01", { weekday: "long" }), "Dienstag");
  assert.equal(en.day("2031-07-01", { month: "long" }), "July");
  assert.deepEqual([0, 1, 2].map(de.plural), ["other", "one", "other"]);

  const own = (number_format, time_format) =>
    createFormat({ language: "en", number_format, time_format }, BERLIN);
  assert.equal(own("decimal_comma", "24").number(1234.5, 1), "1.234,5");
  assert.equal(own("none", "24").number(1234.5, 1), "1234.5");
  assert.equal(own("language", "24").time(at("2031-07-01T22:05:00Z")), "00:05");
  // 12 hours without a leading zero; never split at the end of a line
  const early = at("2031-07-01T05:02:00Z");
  assert.equal(own("language", "12").time(early), "7:02\u00a0AM");
  assert.equal(own("language", "24").time(early), "07:02");
  assert.equal(en.time(early), "7:02\u00a0AM");
  // no texts in this language: English dates, the profile's numbers
  const it = createFormat({ language: "it" }, BERLIN);
  assert.equal(it.day("2031-07-01", { month: "long" }), "July");
  assert.equal(it.number(1234567), "1.234.567");
});

test("the day before, also at a change of the clocks", () => {
  // half an hour after midnight on the day after the longest one
  const f = createFormat({}, BERLIN);
  const today = f.iso(at("2031-10-26T23:30:00Z"));
  assert.deepEqual([today, dayBefore(today)], ["2031-10-27", "2031-10-26"]);
  assert.equal(dayBefore("2032-03-01"), "2032-02-29");
});

test("dates belong to the time zone of Home Assistant", () => {
  const late = at("2031-05-31T22:30:00Z");
  assert.equal(createFormat({}, BERLIN).iso(late), "2031-06-01");
  assert.equal(createFormat({}, "America/New_York").iso(late), "2031-05-31");
  const f = createFormat({ language: "de" }, BERLIN);
  const [start, end] = [at("2031-04-30T22:00:00Z"), at("2031-05-31T22:00:00Z")];
  assert.equal(f.period("month", start, end), "Mai 2031");
  assert.equal(
    plain(f.period("week", at("2031-04-27T22:00:00Z"), at("2031-05-04T22:00:00Z"))),
    "28. Apr. – 4. Mai 2031",
  );
});

test("strip and row for every combination of missing bounds", () => {
  const day = [0, 24 * HOUR];
  for (let mask = 0; mask < 16; mask += 1) {
    const v = (bit, hour) => (mask & bit ? hour * HOUR : null);
    const item = {
      state: "consolidated",
      start: { lo: v(1, 8), hi: v(2, 9), basis: "open" },
      end: { lo: v(4, 10), hi: v(8, 11), basis: "open" },
    };
    const given = [v(1, 8), v(2, 9), v(4, 10), v(8, 11)].filter((x) => x !== null);
    const parts = spans(item, null, ...day);
    const time = rowTime(item);
    if (!given.length) {
      assert.deepEqual([parts, time.form], [[], "unknown"]);
      continue;
    }
    // everything known is covered without holes, nothing beyond it
    assert.equal(parts[0].from, given[0]);
    assert.equal(parts.at(-1).to, given.at(-1));
    parts.slice(1).forEach((p, i) => assert.equal(p.from, parts[i].to));
    const sure = parts.filter((p) => p.sure);
    assert.equal(sure.length, (mask & 6) === 6 ? 1 : 0);
    if (sure.length) assert.deepEqual([sure[0].from, sure[0].to], [9 * HOUR, 10 * HOUR]);
    const start = mask & 3;
    const end = mask & 12;
    assert.equal(time.form, start && end ? "range" : start ? "after" : "before");
    assert.ok(time.approx);
  }
});

test("reversed, open, exact and clipped items", () => {
  const item = (state, start, end, basis = "poll") => ({
    state,
    start: { lo: start[0], hi: start[1], basis },
    end: { lo: end[0], hi: end[1], basis },
  });
  const H = HOUR;
  const reversed = item("consolidated", [2 * H, 5 * H], [4 * H, 6 * H]);
  assert.deepEqual(spans(reversed, null, 0, 24 * H), [
    { from: 2 * H, to: 6 * H, sure: false },
  ]);
  assert.deepEqual([rowTime(reversed).start, rowTime(reversed).end], [5 * H, 6 * H]);

  const open = item("open", [null, 20 * H], [22 * H, null]);
  assert.deepEqual(
    spans(open, 30 * H, 0, 24 * H).map((p) => [p.from, p.to, p.sure]),
    [
      [20 * H, 22 * H, true],
      [22 * H, 24 * H, false],
    ],
  );
  assert.deepEqual(
    spans(open, 30 * H, 24 * H, 48 * H).map((p) => [p.from, p.to]),
    [[24 * H, 30 * H]],
  );
  assert.equal(rowTime(open).form, "since");

  const exact = item("consolidated", [H, H], [2 * H, 2 * H], "myskoda");
  assert.equal(rowTime(exact).approx, false);
  assert.equal(spans(exact, null, 0, 24 * H).length, 1);
  assert.equal(spans(exact, null, 24 * H, 48 * H).length, 0);
});

test("one boundary in words", () => {
  const form = (lo, hi) => boundTime({ lo, hi }).form;
  assert.deepEqual(
    [form(null, null), form(null, 1), form(1, null), form(1, 2), form(0, HOUR)],
    ["unknown", "before", "after", "at", "range"],
  );
});

test("hours of a day with a clock change", () => {
  const f = createFormat({ language: "de" }, BERLIN);
  const ticks = (from, to) =>
    hourTicks(at(from), at(to), f.hour).map((t) => Math.round(t.at * 1000));
  assert.deepEqual(
    ticks("2031-05-01T22:00:00Z", "2031-05-02T22:00:00Z"),
    [0, 250, 500, 750, 1000],
  );
  // 23 hours: 6 o'clock is five hours after midnight; 25 hours: seven
  assert.equal(ticks("2031-03-29T23:00:00Z", "2031-03-30T22:00:00Z")[1], 217);
  assert.equal(ticks("2031-10-25T22:00:00Z", "2031-10-26T23:00:00Z")[1], 280);
});

test("a round axis with at most four steps", () => {
  for (const top of [0, 0.4, 3, 7, 48, 99, 101, 1234, 9999]) {
    const { step, max } = axis([null, top]);
    assert.ok(max >= top && max / step <= 4 && max > 0, String(top));
  }
});

test("a round axis around its values", () => {
  // LOG-18.9
  for (const [values, step, min, max] of [
    [[18], 1, 18, 19], // all equal and on a step: never without a height
    [[18.3, 18.3], 1, 18, 19],
    [[17.999, 18], 1, 17, 18],
    [[18, 18.001], 1, 18, 19],
    [[15, 19], 1, 15, 19], // exactly four steps
    [[15, 19.001], 2, 14, 20],
    [[14.999, 19], 2, 14, 20],
    [[17.6, 34.2], 5, 15, 35],
    [[0, 0.2], 1, 0, 1],
    [[3, 1234], 500, 0, 1500],
    [[3, 9999], 4000, 0, 12000],
    [[undefined, 18, null, NaN, 19], 1, 18, 19], // would never end otherwise
    [[undefined], 1, 0, 1],
  ]) {
    assert.deepEqual(span(values), { step, min, max }, String(values));
  }
});

test("names of lines keep their order and a distance", () => {
  // LOG-18.7
  for (const [heights, places] of [
    [[20, 60, 100], [20, 60, 100]],
    [[20, 34, 48], [20, 34, 48]], // exactly the distance
    [[20, 33, 48], [20, 34, 48]],
    [[50, 50, 50], [50, 64, 78]],
    [[180, 180, 180], [152, 166, 180]], // not below the axis
    [[20, 179, 180], [20, 166, 180]],
    [[70], [70]],
  ]) {
    assert.deepEqual(apart(heights, 14, 180), places, String(heights));
  }
});

const ADD = { type: "x/command", command_id: "x", kind: "create_driver", name: "New" };

test("the test page answers in the shape of the API", async () => {
  const shape = (value, path = "") => {
    if (Array.isArray(value)) {
      const objects = value.filter((v) => v && typeof v === "object");
      return objects.length ? objects.flatMap((v) => shape(v, `${path}[]`)) : [path];
    }
    return value && typeof value === "object"
      ? Object.entries(value).flatMap(([k, v]) => shape(v, path ? `${path}.${k}` : k))
      : [path];
  };
  // written from the real answers, see test_shapes_of_the_answers
  const url = new URL("shapes.json", import.meta.url);
  const wanted = JSON.parse(readFileSync(url, "utf8"));
  const backend = new Backend({ entries: true });
  // An object that can be null is null in one answer and there in another.
  const covers = (paths, path) =>
    paths.some((p) => p === path || path.startsWith(`${p}.`) || (p.startsWith(path) && ".[".includes(p[path.length])));
  for (const name of Object.keys(wanted)) {
    const period = COMMANDS[name]?.includes("granularity") ? { granularity: "month" } : {};
    if (name === "statistics") period.kind = "year";
    if (name === "statistics_parts") Object.assign(period, { kind: "year", figure: "distance" });
    if (name === "charge_entries") period.sessions = true;
    const answer =
      name === "subscribe"
        ? { type: "live", live: backend.live }
        : name === "command"
          ? { ...(await backend.call(ADD)), driver: "" }
          : await backend.call({ type: `x/${name}`, ...period });
    const found = [...new Set(shape(answer))];
    assert.deepEqual(found.filter((p) => !covers(wanted[name], p)), [], `${name}: unknown`);
    assert.deepEqual(wanted[name].filter((p) => !covers(found, p)), [], `${name}: missing`);
  }
});
