// Entering without a view (T-LOG-27): commands, texts, numbers, times, selection.
// Run: node --test tests/frontend/

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  clean,
  cleanName,
  commandId,
  fitted,
  Entering,
  number,
  whole,
} from "../../custom_components/skoda_analytics/frontend/entering.js";
import {
  sameRow,
  Selection,
} from "../../custom_components/skoda_analytics/frontend/selection.js";
import {
  instants,
  MINUTE,
  resolve,
  toText,
} from "../../custom_components/skoda_analytics/frontend/times.js";

process.env.TZ = "America/New_York"; // the browser is somewhere else

const UNCLEAR = [
  "timeout", "paused", "no_writer", "failed", "not_loaded", "unauthorized",
  "something_new", 3, undefined,
]; // 3 is the lost connection of Home Assistant's own library
const REFUSED = [
  "invalid_format", "not_found", "command_reused", "name_taken", "driver_inactive",
  "not_ended", "not_allowed", "outside", "overlap",
];

/** A backend with prepared answers: a code to throw or an answer. */
function backend(...answers) {
  const sent = [];
  const call = async (message) => {
    sent.push(message);
    const answer = answers.shift();
    if (answer && typeof answer === "object") return answer;
    throw answer === undefined ? undefined : { code: answer, message: "x" };
  };
  let changes = 0;
  const entering = new Entering(call, () => (changes += 1));
  return { entering, sent, changes: () => changes };
}
const NOTE = { kind: "note", targets: [{ target: "t", expected: 3 }], note: "n" };
const OK = { stored: true, command: 7 };

test("an ID of a command without randomUUID", () => {
  // LOG-31.1, D-87
  const only = { getRandomValues: (a) => globalThis.crypto.getRandomValues(a) };
  const ids = Array.from({ length: 200 }, () => commandId(only));
  assert.equal(new Set(ids).size, 200);
  for (const id of ids) {
    assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  }
  const same = (value) => ({ getRandomValues: (a) => a.fill(value) });
  assert.equal(commandId(same(0)), "00000000-0000-4000-8000-000000000000");
  assert.equal(commandId(same(255)), "ffffffff-ffff-4fff-bfff-ffffffffffff");
});

test("one command at a time, stored once", async () => {
  // LOG-31.1, LOG-31.2, LOG-31.4
  const { entering, sent } = backend(OK, { stored: true, command: 8 }, OK);
  const first = entering.send(NOTE, { from: "a" });
  assert.ok(entering.busy && !entering.unclear);
  assert.equal(await entering.send(NOTE), null); // the second tap
  const result = await first;
  assert.equal(sent.length, 1);
  assert.deepEqual([result.state, result.undo, result.about], ["stored", true, { from: "a" }]);
  assert.ok(!entering.busy);
  await entering.send(NOTE);
  assert.notEqual(sent[0].command_id, sent[1].command_id);
  assert.ok(!(await entering.send({ kind: "create_driver", name: "A" })).undo);
  entering.close();
  assert.equal(entering.result, null);
});

test("after an unclear answer only the same command", async () => {
  // LOG-31.5
  for (const code of UNCLEAR) {
    for (const next of [...UNCLEAR, ...REFUSED, OK]) {
      const { entering, sent } = backend(code, next, OK);
      assert.equal(await entering.send(NOTE, { from: "a" }), null, String(code));
      assert.ok(entering.unclear && entering.busy);
      assert.equal(entering.running.code, code ?? null);
      assert.equal(await entering.send({ ...NOTE, note: "other" }), null);
      assert.equal(await entering.anyway(), null);
      assert.equal(sent.length, 1);
      const waiting = entering.again();
      const second = entering.again(); // tapped twice
      assert.ok(!entering.discard()); // the answer is on its way
      assert.equal(await second, null);
      const result = await waiting;
      assert.deepEqual(sent[1], sent[0]);
      if (next === OK) assert.equal(result.state, "stored");
      else if (REFUSED.includes(next)) assert.equal(result.state, "refused");
      else {
        assert.ok(entering.unclear, `${code} ${next}`);
        assert.ok(entering.discard() && !entering.busy && !entering.result);
      }
      if (next !== OK) {
        await entering.send(NOTE);
        assert.notEqual(sent[2].command_id, sent[0].command_id);
      }
    }
  }
});

test("a refused command", async () => {
  // LOG-31.6
  for (const code of REFUSED) {
    const { entering } = backend(code);
    const result = await entering.send(NOTE);
    assert.deepEqual([result.state, result.code, result.undo], ["refused", code, false]);
    assert.equal(await entering.anyway(), null);
    assert.ok(!entering.discard());
  }
});

test("a conflict can be stored with the present numbers", async () => {
  // LOG-31.7
  const conflict = { stored: false, code: "conflict" };
  const target = (name, expected) => ({ target: name, expected });
  const row = (name, numbers) => ({ target: name, numbers });
  const cases = [
    [NOTE, { rows: [row("t", { note: 9, driver: 5 })] }, { targets: [target("t", 9)] }],
    [
      { kind: "assign", driver: "d", targets: [target("a", 1), target("b", 2)] },
      { rows: [row("b", { note: 9, driver: 5 })] },
      { targets: [target("a", 1), target("b", 5)] },
    ],
    [
      { kind: "restore", targets: [target("a", 1)] },
      { rows: [row("a", { hidden: 4 })] },
      { targets: [target("a", 4)] },
    ],
    [
      { kind: "receipt", kwh: 5, targets: [target("c", 0)] },
      { targets: ["c"], number: 6 },
      { targets: [target("c", 6)] },
    ],
    [
      { kind: "link", to: "charge", targets: [target("s", 0)], charge: target("c", 1) },
      { targets: ["c"], number: 6 },
      { targets: [target("s", 0)], charge: target("c", 6) },
    ],
    [
      { kind: "link", to: "charge", targets: [target("s", 0)], charge: target("c", 1) },
      { targets: ["s"], number: 6 },
      { targets: [target("s", 6)], charge: target("c", 1) },
    ],
    [{ kind: "change_marker", concerns: 2, expected: 2 }, { targets: [], number: 8 }, { expected: 8 }],
    [
      { kind: "rename_driver", driver: "d", expected: 2, name: "N" },
      { targets: ["d"], driver: { driver: "d", number: 11 } },
      { expected: 11 },
    ],
  ];
  for (const [fields, answer, wanted] of cases) {
    const { entering, sent } = backend({ ...conflict, ...answer }, OK);
    assert.equal((await entering.send(fields, { from: "x" })).state, "conflict");
    assert.equal((await entering.anyway()).about.from, "x");
    const { command_id: id, ...message } = sent[1];
    assert.notEqual(id, sent[0].command_id);
    assert.deepEqual(message, { ...fields, ...wanted });
  }
  const { entering, sent } = backend({ ...conflict, targets: [], rows: [] });
  await entering.send({ kind: "undo", concerns: 4 });
  assert.equal(await entering.anyway(), null);
  assert.equal(sent.length, 1);
});

test("texts as the server accepts them", () => {
  // LOG-31.11
  for (const [text, wanted] of [
    ["a\tb\nc", "a b\nc"], ["a\r\nb\rc", "a\nbc"], ["\u0000a\u007f\u0085\u001b[0m", "a[0m"],
    ["🚗 ä\u00a0<b>", "🚗 ä\u00a0<b>"], ["a\ud800b", "ab"],
  ]) {
    assert.equal(clean(text), wanted, JSON.stringify(text));
  }
  assert.equal(cleanName(" \tA\nnna \u00a0"), "Anna");
  // `|` is the cursor; what does not fit is refused, the text before stays
  for (const [before, after, wanted] of [
    ["ab", "abc|", "abc|"], ["abc", "abcd|", "abc|"], ["abc", "X|abc", "|abc"],
    ["abc", "aX|bc", "a|bc"], ["aaa", "aa|aa", "a|aa"], ["ab", "aXY|b", "aX|b"],
    ["abc", "aXYZ|c", "aX|c"], ["", "abcd|", "abc|"], ["abc", "WXYZ|", "WXY|"],
    ["🚗🚗", "🚗🚗🚗|", "🚗🚗🚗|"], ["🚗🚗🚗", "🚗X|🚗🚗", "🚗|🚗🚗"],
  ]) {
    const cursor = after.indexOf("|");
    const kept = fitted(before, after.replace("|", ""), cursor, 3);
    const shown = `${kept.text.slice(0, kept.cursor)}|${kept.text.slice(kept.cursor)}`;
    assert.equal(shown, wanted, `${before} ${after}`);
  }
});

test("numbers with a comma or a point", () => {
  // LOG-31.12
  for (const [text, value] of [
    ["12,5", 12.5], ["12.5", 12.5], [" 7 ", 7], ["0", 0], ["-3", -3], ["1.234", 1.234],
  ]) {
    assert.deepEqual(number(text), { value }, text);
  }
  for (const text of ["1.234,5", "", " ", "abc", "1e3", "0x10", "5,", ",5", "1 000", "NaN"]) {
    assert.deepEqual(number(text), { problem: "number" }, text);
    assert.deepEqual(whole(text), { problem: "whole" }, text);
  }
  for (const text of ["12,5", "0.1"]) assert.deepEqual(whole(text), { problem: "whole" });
  for (const text of ["12", "12,0"]) assert.deepEqual(whole(text), { value: 12 });
});

const ZONE = "Europe/Berlin";
const utc = (...at) => Date.UTC(...at) * 1000;

test("times in the zone of Home Assistant", () => {
  // LOG-31.13
  assert.notEqual(Intl.DateTimeFormat().resolvedOptions().timeZone, ZONE);
  for (const [text, ...wanted] of [
    ["2031-05-21T08:15", utc(2031, 4, 21, 6, 15)],
    ["2031-01-01T00:00", utc(2030, 11, 31, 23)],
    ["2031-03-30T01:59", utc(2031, 2, 30, 0, 59)],
    ["2031-03-30T02:00"], ["2031-03-30T02:59"], // left out
    ["2031-03-30T03:00", utc(2031, 2, 30, 1)],
    ["2031-10-26T01:59", utc(2031, 9, 25, 23, 59)],
    ["2031-10-26T02:00", utc(2031, 9, 26, 0), utc(2031, 9, 26, 1)], // twice
    ["2031-10-26T02:59", utc(2031, 9, 26, 0, 59), utc(2031, 9, 26, 1, 59)],
    ["2031-10-26T03:00", utc(2031, 9, 26, 2)],
    [""], ["2031-02-31T10:00"], ["x"],
  ]) {
    assert.deepEqual(instants(text, ZONE), wanted, text);
    for (const at of wanted) assert.equal(toText(at + 59_999_999, ZONE), text);
  }
  // zones with other offsets, one without a change
  assert.deepEqual(instants("2031-05-21T08:15", "Asia/Kolkata"), [utc(2031, 4, 21, 2, 45)]);
  assert.deepEqual(instants("2031-05-21T08:15", "Pacific/Kiritimati"), [utc(2031, 4, 20, 18, 15)]);
});

test("a minute with a limit stands for the limit", () => {
  // LOG-31.13
  const at = utc(2031, 4, 21, 6, 15);
  const text = (minutes) => toText(at + minutes * MINUTE, ZONE);
  const lo = at + 40_000_000;
  const hi = at + 30 * MINUTE + 20_000_000;
  const start = (minutes, more = {}) => resolve(text(minutes), ZONE, { lo, hi, ...more });
  assert.deepEqual(start(0), { value: lo }); // the first minute
  assert.deepEqual(start(-1), { problem: "outside" });
  assert.deepEqual(start(1), { value: at + MINUTE });
  assert.deepEqual(start(30), { value: hi }); // the last one
  assert.deepEqual(start(31), { problem: "outside" });
  assert.deepEqual(start(-900, { lo: null }), { value: at - 900 * MINUTE });
  assert.deepEqual(start(900, { hi: null }), { value: at + 900 * MINUTE });
  // an end comes after its start
  const five = at + 5 * MINUTE;
  assert.deepEqual(start(5, { after: five }), { problem: "outside" });
  assert.deepEqual(start(6, { after: five }), { value: five + MINUTE });
  // both limits in one minute: a start and an end can be told apart
  const short = { lo, hi: lo + 10_000_000 };
  assert.deepEqual(start(0, short), { value: lo });
  assert.deepEqual(start(0, { ...short, after: lo }), { value: short.hi });
  assert.deepEqual(resolve("", ZONE), { problem: "empty" });
  assert.deepEqual(resolve("2031-03-30T02:30", ZONE), { problem: "gap" });
  assert.deepEqual(resolve("2031-05-21T08:15:30", ZONE), { value: at }); // with seconds
});

test("a time that exists twice is the first one that fits", () => {
  // LOG-31.13: a trip over the hour that the clocks show twice
  const [first, second] = [utc(2031, 9, 26, 0, 30), utc(2031, 9, 26, 1, 30)];
  const text = "2031-10-26T02:30";
  const lo = first - 60 * MINUTE;
  const hi = second + 60 * MINUTE;
  assert.deepEqual(resolve(text, ZONE, { lo, hi }), { value: first });
  assert.deepEqual(resolve(text, ZONE, { lo: first + MINUTE, hi }), { value: second });
  assert.deepEqual(resolve(text, ZONE, { lo, hi, after: first }), { value: second });
  assert.deepEqual(resolve(text, ZONE, { lo, hi, after: first - 1 }), { value: first });
  assert.deepEqual(resolve(text, ZONE, { lo, hi: first - MINUTE }), { problem: "outside" });
});

// ---------------------------------------------------------------- selection

const HOUR = 60 * MINUTE;
const trip = (i, changes = {}) => ({
  target: `t${i}`, unit: "km", class: "candidate_trip", state: "consolidated",
  odometer: { start: i, end: i + 1 }, driver_state: "open", driver: null, hidden: false,
  start: { lo: null, hi: i * HOUR }, end: { lo: i * HOUR + 1, hi: i * HOUR + 2 },
  numbers: { driver: i, hidden: 0 }, ...changes,
});
const newest = (n, changes) =>
  Array.from({ length: n }, (_, i) => trip(n - i, changes?.(n - i)));

test("only ended trips can be selected, up to the limit", () => {
  // LOG-33.1, LOG-33.2
  const s = new Selection(2);
  s.toggle(trip(1, { class: "unallocated" }));
  s.toggle(trip(2, { state: "open" }));
  assert.equal(s.size, 0);
  s.toggle(trip(3));
  s.toggle(trip(4, { class: "confirmed_manual" }));
  assert.ok(s.full);
  s.all = 9;
  s.toggle(trip(5)); // at the limit no further one
  assert.equal(s.all, 9);
  assert.deepEqual(s.targets("driver"), [
    { target: "t3", expected: 3 }, { target: "t4", expected: 4 },
  ]);
  s.toggle(trip(3)); // but one can be taken out
  assert.ok(!s.full && !s.has(trip(3)) && s.has(trip(4)));
});

test("all trips without a driver, the newest up to the limit", () => {
  // LOG-33.2, LOG-33.3
  for (const [count, size, all] of [[499, 499, null], [500, 500, null], [501, 500, 501]]) {
    const s = new Selection(500);
    s.take(newest(count), true);
    assert.deepEqual([s.size, s.all], [size, all]);
    assert.ok(s.has(trip(count)));
    assert.equal(s.has(trip(1)), count <= 500);
  }
  const states = (i) => ({ driver_state: ["open", "assigned", "mixed"][i % 3] });
  const rows = [
    trip(99, { state: "open" }), trip(98, { class: "unallocated", driver_state: null }),
    ...newest(9, states),
  ];
  const s = new Selection(500);
  s.toggle(rows[3]); // ticked before, with a driver
  assert.equal(s.withDriver, 1);
  for (let i = 0; i < 2; i += 1) {
    s.take(rows, true);
    assert.deepEqual(s.rows.map((r) => r.driver_state), ["mixed", "open", "open", "open"]);
    assert.equal(s.withDriver, 1);
  }
  s.take(rows, false);
  assert.deepEqual([s.size, s.withDriver], [9, 6]);
  // The ticked ones count for the limit and are never replaced.
  const small = new Selection(3);
  small.toggle(trip(1, { driver_state: "mixed" }));
  small.take(rows, true);
  assert.ok(small.has(trip(1)) && small.size === 3 && small.all === 4);
  small.toggle(trip(1)); // taken out: the number of all no longer fits
  assert.equal(small.all, null);
});

test("the selection after a refresh", () => {
  // LOG-33.4, LOG-33.5
  const rows = newest(3, () => ({ hidden: true }));
  const s = new Selection(9);
  assert.ok(!s.allHidden);
  s.take(rows, false);
  assert.ok(s.allHidden);
  const moved = trip(2, { end: { lo: null, hi: 2 * HOUR + 2 } });
  assert.notEqual(sameRow(moved), sameRow(trip(2)));
  const now = trip(3, { target: "new", numbers: { driver: 40, hidden: 41 } });
  s.refresh([now, moved, trip(1)]);
  assert.deepEqual(s.targets("driver"), [
    { target: "new", expected: 40 }, { target: "t1", expected: 1 },
  ]);
  assert.ok(!s.allHidden);
  // the same kilometres and times in another unit are another trip
  s.refresh([trip(1, { unit: "mi" })]);
  assert.equal(s.size, 0);
});

test("changed trips leave the selection", () => {
  // LOG-33.6
  const s = new Selection(9);
  s.take(newest(4), true);
  assert.equal(s.drop(["t2", "t4", "unknown"]), 2);
  assert.deepEqual(s.rows.map((r) => r.target), ["t3", "t1"]);
  s.refresh([trip(4, { target: "x" }), trip(3)]);
  assert.ok(s.isChanged(trip(4)) && !s.isChanged(trip(3)));
  s.toggle(trip(4)); // ticked again on purpose
  assert.ok(!s.isChanged(trip(4)) && s.has(trip(4)));
});
