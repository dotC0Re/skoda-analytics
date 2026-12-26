// Pure functions of the page (LOG-07, LOG-08; T-LOG-06 N, T-LOG-09 N).
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  HOUR,
  axis,
  boundTime,
  createFormat,
  hourTicks,
  rowTime,
  spans,
} from "../../custom_components/skoda_analytics/frontend/format.js";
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
  // no texts in this language: English dates, the profile's numbers
  const it = createFormat({ language: "it" }, BERLIN);
  assert.equal(it.day("2031-07-01", { month: "long" }), "July");
  assert.equal(it.number(1234567), "1.234.567");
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

test("the test page answers in the shape of the read API", async () => {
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
  const backend = new Backend();
  for (const name of Object.keys(wanted)) {
    const answer =
      name === "subscribe"
        ? { type: "live", live: backend.live }
        : await backend.call({ type: `x/${name}`, granularity: "month" });
    assert.deepEqual([...new Set(shape(answer))].sort(), wanted[name], name);
  }
});
