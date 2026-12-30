// A stand-in for Home Assistant with synthetic data, for the test page. All
// data is invented; the clock stands still at NOW. The energy comes from
// examples that the balance, the learned model and the statistics computed
// (tests/test_examples.py).

import COMMANDS from "./commands.json" with { type: "json" };
import ENERGY from "./energy.json" with { type: "json" };
import MODELS from "./model.json" with { type: "json" };
import STATISTICS from "./statistics.json" with { type: "json" };
import { VERSION } from "../../custom_components/skoda_analytics/frontend/version.js";
import { Store } from "./store.js";

const MIN = 60_000_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
export const NOW = Date.UTC(2031, 4, 21, 15, 30) * 1000;
const OFFSET = 2 * HOUR; // Europe/Berlin in May 2031
const date = (at) => new Date((at + OFFSET) / 1000).toISOString().slice(0, 10);
const midnight = (y, m, d) => Date.UTC(y, m, d) * 1000 - OFFSET;

function bounds(granularity, day) {
  const [y, m, d] = day.split("-").map(Number);
  if (granularity === "year") return [midnight(y, 0, 1), midnight(y + 1, 0, 1)];
  if (granularity === "month") return [midnight(y, m - 1, 1), midnight(y, m, 1)];
  const weekday = (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7;
  return [midnight(y, m - 1, d - weekday), midnight(y, m - 1, d - weekday + 7)];
}

const range = (lo, hi) => ({ lo, hi });

/** Every situation of a trip or charge in turn, as the balance delivers it. */
const TRIPS = ["window", "allocated", "long", "estimate", "assumed", "implausible", "conflict"];
function tripEnergy(trip) {
  if (trip.class === "unallocated") return ENERGY.trips.unexplained;
  if (trip.state === "open") return ENERGY.trips.nothing;
  return ENERGY.trips[TRIPS[Number(trip.key.split("-")[1]) % TRIPS.length]];
}
const CHARGES = {
  hidden: "hidden",
  imported_public: "public",
  wallbox: "wallbox",
  elsewhere: "elsewhere",
  unknown: "contradiction",
};
const RECEIPTS = { wallbox: "all_sources", elsewhere: "soc_receipt", unknown: "refuted" };
const chargeEnergy = (charge) =>
  ENERGY.charges[
    CHARGES[charge.kind] ?? (charge.receipt ? RECEIPTS : CHARGES)[charge.site]
  ];

function synthetic() {
  let seed = 7;
  const next = (a, b) => {
    seed = (seed * 16807) % 2147483647;
    return a + (seed % (b - a + 1));
  };
  const trips = [];
  const charges = [];
  let soc = 78;
  const today = midnight(2031, 4, 21);
  for (let back = 60; back >= 0; back -= 1) {
    const day = today - back * DAY;
    if (back === 9) continue;
    let at = day + next(420, 560) * MIN;
    for (let i = next(1, 3); i > 0; i -= 1) {
      const distance = next(4, 60);
      const end = at + (distance + next(3, 9)) * MIN;
      const exact = back > 20 && next(0, 1);
      const use = Math.max(1, Math.round(distance / 5));
      trips.push({
        class: "candidate_trip",
        state: back < 2 ? "provisional" : "consolidated",
        source: exact ? "myskoda" : "own",
        soc_start: soc,
        soc_end: soc - use,
        distance,
        marks: [],
        start: exact
          ? { lo: at, hi: at, basis: "myskoda" }
          : { lo: at - 6 * MIN, hi: at, basis: "departure_report" },
        end: exact
          ? { lo: end, hi: end, basis: "myskoda" }
          : { lo: end - 6 * MIN, hi: end, basis: "first_poll" },
      });
      soc -= use;
      at = end + next(60, 200) * MIN;
    }
    if (soc < 45 && back > 0) {
      const lo = day + 19 * HOUR;
      const hi = lo + (80 - soc) * 5 * MIN;
      charges.push({
        kind: "reported",
        state: "consolidated",
        site: ["wallbox", "elsewhere", "unknown"][charges.length % 3],
        charge_type: charges.length % 3 === 1 ? "dc" : "ac",
        soc_start: soc,
        soc_end: 80,
        soc_gain: 80 - soc,
        stop_count: null,
        peak_power_kw: charges.length % 3 === 1 ? 121 : 10.8,
        marks: charges.length % 4 === 3 ? ["interrupted", "mixed_type"] : [],
        start: { lo: lo - 5 * MIN, hi: lo, basis: "poll" },
        end: { lo: hi, hi: hi + 5 * MIN, basis: "poll" },
      });
      soc = 80;
    }
  }
  // the special cases
  Object.assign(trips.at(-4), {
    class: "combined_segment",
    marks: ["coverage_gap", "contains_stops"],
    end: { lo: null, hi: trips.at(-4).end.hi, basis: "open" },
  });
  Object.assign(trips.at(-6), {
    class: "unallocated",
    marks: ["coverage_gap", "reconstructed"],
    source: "ha_history",
    soc_start: null,
    soc_end: null,
    start: { lo: null, hi: trips.at(-6).start.hi, basis: "open" },
    end: { lo: null, hi: trips.at(-6).end.hi, basis: "open" },
  });
  Object.assign(trips.at(-1), {
    state: "open",
    marks: ["charging_conflict"],
    end: { lo: trips.at(-1).end.lo, hi: null, basis: "open" },
  });
  charges.push(
    {
      ...charges.at(-1),
      kind: "hidden",
      site: "unknown",
      charge_type: null,
      peak_power_kw: null,
      marks: ["coverage_gap"],
      start: { lo: today - 26 * HOUR, hi: null, basis: "open" },
      end: { lo: null, hi: today - 20 * HOUR, basis: "open" },
    },
    {
      ...charges.at(-1),
      kind: "imported_public",
      site: "elsewhere",
      soc_start: null,
      soc_end: null,
      soc_gain: 41,
      stop_count: 2,
      peak_power_kw: null,
      marks: [],
      start: { lo: today - 40 * HOUR, hi: today - 40 * HOUR, basis: "myskoda" },
      end: { lo: today - 36 * HOUR, hi: today - 36 * HOUR, basis: "myskoda" },
    },
  );
  trips.forEach((t, i) => (t.key = `trip-${i}`));
  charges.forEach((c, i) => (c.key = `charge-${i}`));
  return { trips, charges };
}

// Figures without examples of their own, and one of the same unit.
const LIKE = {
  used: "driving", combined: "trips", wallbox: "charged", driving_consumption: "total_consumption",
  converted_consumption: "total_consumption",
  standby: "driving",
};

/** Statistics of the first year: nothing to compare with, energy for a part. */
export function firstYear(name, answer) {
  if (name !== "statistics" || !answer.figures) return answer;
  for (const of of Object.values(answer.comparisons ?? {})) {
    of.current.obstacle = of.previous.obstacle = "before_records";
    Object.assign(of, { to_previous: null, to_mean: null, mean: null });
    Object.assign(of.previous, { value: null, lo: null, hi: null });
  }
  const { figures, period } = answer;
  for (const key of ["used", "total_consumption", "driving", "driving_consumption"]) figures[key].share = 0.47;
  figures.estimated.value ??= 0;
  figures.estimated.value += 1075.4;
  Object.assign(period, { myskoda: 0.97, assumed_uncharged: 0.98, charge_possible: true, charge_assumed_absent: true });
  return answer;
}

/** An answer of the statistics while there is no energy. */
function withoutEnergy({ figures, comparisons, groups, energy_state: reason }) {
  const none = { value: null, lo: null, hi: null, reason, share: null, without: null };
  const distances = ["distance", "unexplained_distance", "trips", "combined"];
  for (const [name, figure] of Object.entries(figures ?? {})) {
    if (distances.includes(name)) continue;
    Object.assign(figure, none);
    if (!comparisons?.[name]) continue;
    comparisons[name] = {
      current: { ...figure, obstacle: "no_value" }, previous: { year: 2030, ...figure, obstacle: "no_value" },
      mean: null, to_previous: null, to_mean: null, years: [],
    };
  }
  for (const group of Object.values(groups ?? {}).flatMap((g) => g.groups)) {
    Object.assign(group.driving, none);
    Object.assign(group.driving_consumption, none);
    Object.assign(group.converted_consumption, none);
  }
}

/** Answers like the read API; `options` changes the situation. */
export class Backend {
  constructor(options = {}) {
    this.options = {
      pageDays: 31,
      vehicles: [{ id: "car-a", label: "Enyaq <b>test</b> & Co" }],
      ...options,
    };
    Object.assign(this, options.empty ? { trips: [], charges: [] } : synthetic());
    this.store = new Store(this.trips, this.charges, NOW);
    if (options.entries) this.#enter();
    this.revision = 1;
    this.answers = []; // to `command`: a code to throw, or { code, lost: true }
    const state = this.options.energy ?? "ready"; // or why there is none
    this.energyState = state;
    this.energy = (value) => (state === "ready" ? value : null);
    this.calls = [];
    this.followers = new Set();
    this.live = {
      loaded: true,
      recording: "recording",
      paused: false,
      view: "current",
      time_zone: "Europe/Berlin",
      ...options.live,
    };
  }

  send(event) {
    for (const callback of this.followers) callback(event);
  }

  setLive(changes) {
    this.live = { ...this.live, ...changes };
    this.send({ type: "live", live: this.live });
  }

  publish() {
    this.revision += 1;
    this.send({ type: "published" });
  }

  /** Answer a message; what it contains belongs to the page alone. */
  async call(message) {
    this.pending = (this.pending ?? 0) + 1;
    try {
      return structuredClone(await this.#answer(structuredClone(message)));
    } finally {
      this.pending -= 1;
    }
  }

  async #answer(message) {
    this.calls.push(message);
    await new Promise((done) => setTimeout(done, this.options.delay ?? 1));
    if (this.failure) throw { code: this.failure, message: "synthetic" };
    const name = message.type.split("/")[1];
    const head = { revision: String(this.revision), published_at: NOW - 6 * MIN };
    if (name === "info") {
      return {
        version: this.options.version ?? VERSION,
        vehicles: this.options.vehicles,
        live: this.live,
        limits: { items: this.options.items ?? 500, name: 50, note: 500, receipt: 300 },
        database: { data: head, reason: null },
      };
    }
    if (name === "command") return this.#command(message);
    const allowed = ["type", ...COMMANDS[name]];
    if (Object.keys(message).some((field) => !allowed.includes(field))) {
      throw { code: "invalid_format", message: "synthetic" };
    }
    const reason = this.live.paused ? "paused" : null;
    if (name === "quality") return this.#quality(head, reason);
    if (reason) throw { code: reason, message: "synthetic" };
    if (name === "model") return this.#model(head);
    if (name === "drivers") return { drivers: this.store.drivers };
    if (name === "markers") return { markers: this.store.markers() };
    if (message.revision && message.revision !== head.revision) {
      throw { code: "revision_changed", message: "synthetic" };
    }
    if (name.startsWith("statistics")) return this.#statistics(name, head, message);
    if (name === "corrections") return this.#corrections(head, message.cursor);
    const { granularity } = message;
    const [start, end] = bounds(granularity, message.date ?? date(NOW));
    const inside = (list) =>
      list.filter((i) => {
        const at = i.start.hi ?? i.start.lo;
        return at >= start && at < end;
      });
    const period = {
      granularity,
      start,
      end,
      earlier: this.trips.some((t) => t.start.hi < start) ? date(start - DAY) : null,
      later: end <= NOW ? date(end + HOUR) : null,
      unit: this.options.empty ? null : "km",
      other_unit: this.options.otherUnit ?? 0,
    };
    if (name === "overview") return this.#overview(head, period, inside);
    const days =
      name === "logbook" ? this.#logbook(period, message) : this.#charges(period, message);
    const all = days.filter((day) => !message.cursor || day.date < message.cursor);
    const shown = all.slice(0, this.options.pageDays);
    return {
      ...head,
      period,
      energy_state: this.energyState,
      ...(name === "logbook"
        ? {
            hidden: days.reduce((n, day) => n + day.hidden.rows, 0),
            drivers: this.store.drivers,
          }
        : {}),
      days: shown,
      cursor: all.length > shown.length ? shown.at(-1).date : null,
    };
  }

  /** One entry of each kind that a page can meet. */
  #enter() {
    let id = 0;
    const enter = (kind, fields) =>
      this.store.command({ command_id: String((id += 1)), kind, ...fields });
    const rows = () => this.store.rows().filter((r) => r.state !== "open");
    const at = (row, name) => [{ target: row.target, expected: row.numbers[name] }];
    const trip = (i) => rows().filter((r) => r.class === "candidate_trip").at(i);
    const anna = enter("create_driver", { name: "Anna <b>B.</b> & Co" }).driver;
    const old = enter("create_driver", { name: "Former driver" });
    enter("assign", { targets: at(trip(-1), "driver"), driver: anna });
    enter("assign", { targets: at(trip(-9), "driver"), driver: old.driver });
    enter("set_driver_active", { driver: old.driver, expected: old.command, active: false });
    enter("note", { targets: at(trip(-1), "note"), note: "First line <img src=x>\nSecond line" });
    enter("hide", { targets: at(trip(-3), "hidden") });
    const long = rows().findLast((r) => r.distance > 9 && r.class === "candidate_trip");
    const middle = long.odometer.start + 4;
    enter("split", { targets: at(long, "split"), at: middle, time: long.end.lo });
    const part = rows().find((r) => r.odometer.start === middle);
    enter("assign", { targets: at(part, "driver"), driver: anna });
    const mixed = trip(-8);
    const cut = enter("split", { targets: at(mixed, "split"), at: mixed.odometer.start + 2, time: null });
    const half = rows().find((r) => r.odometer.start === mixed.odometer.start);
    enter("assign", { targets: at(half, "driver"), driver: anna });
    enter("remove_split", { concerns: cut.command });
    const lost = rows().find((r) => r.class === "unallocated");
    const { lo } = lost.places;
    const end = lost.times.hi - HOUR;
    enter("manual_trip", { targets: at(lost, "manual"), lo, hi: lo + 1, start: end - 9 * MIN, end });
    const { charges } = this.store.chargeEntries();
    const stop = charges.findLast((c) => c.kind === "reported" && c.site === "elsewhere");
    const box = charges.findLast((c) => c.session);
    enter("receipt", { targets: at(stop, "receipt"), kwh: 41.5 });
    enter("link", { targets: at(box.session, "link"), to: "other" });
    enter("marker", { marker: "tyres_winter", at: NOW - 170 * DAY, note: "" });
    for (let i = 1; i <= (this.options.drivers ?? 0); i += 1) {
      enter("create_driver", { name: `Driver ${i} with a <i>very</i> long name & more`.slice(0, 50) });
    }
    enter("marker", { marker: "workshop", at: NOW - 20 * DAY, note: "Brakes <b>new</b>" });
  }

  /** Store a command, or answer with the next prepared code. */
  #command(message) {
    const next = this.answers.shift();
    if (next && !next.lost) throw { code: next, message: "synthetic" };
    const own = [undefined, this.options.vehicles[0].id].includes(message.vehicle);
    if (!own && message.concerns) throw { code: "not_found", message: "synthetic" };
    const answer = this.store.command(message);
    if (answer.stored) this.publish();
    if (next?.lost) throw { code: next.code, message: "synthetic" };
    return answer.rows ? { ...answer, rows: answer.rows.map(this.#shown) } : answer;
  }

  /** A row as the interface delivers it. */
  #shown = ({ base, part, ...row }) => {
    const energy = this.energy(tripEnergy(base));
    const { manual, ...group } = row.group ?? {};
    return {
      ...row,
      energy: part ? null : energy,
      group: row.group && { ...group, energy: manual ? null : energy },
    };
  };

  #corrections(head, cursor) {
    const log = this.store.log();
    const all = log.filter((c) => !cursor || c.command < cursor);
    const shown = all.slice(0, this.options.pageCommands ?? 50);
    const answer = {
      ...head,
      commands: shown,
      cursor: all.length > shown.length ? shown.at(-1).command : null,
    };
    if (cursor) return answer;
    const of = (kind) => (this.options.entries ? log.filter((c) => c.kind === kind) : []);
    const undo = false;
    answer.attention = {
      orphaned: of("note").map((c) => ({ ...c, of: 3, undo })),
      superseded: of("manual_trip"),
      unused: of("receipt").map((c) => ({ ...c, reason: "conflict" })),
      mixed: this.store.rows().filter((r) => r.driver_state === "mixed").map(this.#shown),
    };
    return answer;
  }

  #charges(period, { sessions = false }) {
    const found = this.store.chargeEntries();
    const items = [...found.charges, ...(sessions ? found.sessions : [])];
    const begin = (item) => item.start.hi ?? item.start.lo;
    const inside = items
      .filter((item) => begin(item) >= period.start && begin(item) < period.end)
      .sort((a, b) => begin(b) - begin(a));
    const days = Map.groupBy(inside, (item) => date(begin(item)));
    return [...days].map(([day, rows]) => ({
      date: day,
      rows: rows.map((row) =>
        row.type === "charge" ? { ...row, energy: this.energy(chargeEnergy(row)) } : row,
      ),
    }));
  }

  #logbook(period, { driver = null, hidden = false }) {
    const begin = (row) => row.base.start.hi ?? row.base.start.lo;
    const all = this.store
      .rows()
      .filter((r) => begin(r) >= period.start && begin(r) < period.end);
    const fits = (r) =>
      (hidden || !r.hidden) &&
      (driver === null ||
        (driver === "open" ? ["open", "mixed"].includes(r.driver_state) : r.driver === driver));
    const sum = (rows) => rows.reduce((s, r) => s + r.distance, 0);
    const days = Map.groupBy(all.toReversed(), (r) => date(begin(r)));
    return [...days]
      .filter(([, rows]) => driver === null || rows.some(fits))
      .map(([day, rows]) => {
        const [y, m, d] = day.split("-").map(Number);
        const start = midnight(y, m - 1, d);
        const touches = (i) =>
          (i.start.lo ?? i.start.hi) < start + DAY &&
          (i.end.hi ?? i.end.lo ?? NOW) > start;
        const own = [...new Set(rows.filter((r) => hidden || !r.hidden).map((r) => r.base))];
        const away = rows.filter((r) => r.hidden);
        const strip = [
          ...own.map((t) => ({ type: "trip", ...t })),
          ...this.charges.filter(touches).map((c) => ({ type: "charge", ...c })),
        ].map(({ type, key, state, start: from, end, class: cls }) => ({
          type,
          key,
          state,
          start: from,
          end,
          ...(type === "trip" ? { class: cls } : {}),
        }));
        return {
          date: day,
          start,
          end: start + DAY,
          distance: sum(rows),
          listed: sum(rows.filter(fits)),
          hidden: { rows: away.length, distance: sum(away) },
          rows: rows.filter(fits).map(this.#shown),
          strip,
        };
      });
  }

  #overview(head, period, inside) {
    const sum = (list) => list.reduce((s, t) => s + t.distance, 0);
    const trips = inside(this.trips);
    const lost = trips.filter((t) => t.class === "unallocated");
    const bars = [];
    if (period.granularity === "year") {
      for (let m = 1; m <= 12; m += 1) {
        const month = `2031-${String(m).padStart(2, "0")}`;
        const own = this.trips.filter((t) => date(t.start.hi).startsWith(month));
        bars.push({ date: `${month}-01`, distance: own.length ? sum(own) : null });
      }
    } else {
      for (let at = period.start; at < period.end; at += DAY) {
        const own = trips.filter((t) => t.start.hi >= at && t.start.hi < at + DAY);
        bars.push({ date: date(at), distance: own.length ? sum(own) : null });
      }
    }
    const charges = inside(this.charges);
    const none = !trips.length;
    const last = this.trips.findLast((t) => t.state !== "open");
    const { lo: _lo, hi: _hi, unit: _unit, ...recorded } = last ?? {};
    const { month = "month", previous = "estimated" } = this.options;
    const quantities = (known, unexplained, sections, energy) => ({
      energy: this.energy(ENERGY.periods[energy]),
      known_distance: known,
      unexplained_distance: unexplained,
      detected_sections: sections,
      uncertain_distance: known && 0,
      uncertain_sections: known && 0,
      imported_distance: known && 0,
    });
    return {
      ...head,
      period,
      current: none
        ? quantities(null, null, null, "nothing")
        : quantities(sum(trips), sum(lost), trips.length - lost.length, month),
      previous: period.earlier
        ? quantities(812, 0, 31, previous)
        : quantities(null, null, null, "nothing"),
      bars,
      charges: charges.length,
      charges_wallbox: charges.filter((c) => c.site === "wallbox").length,
      energy_state: this.energyState,
      change: this.energy(this.#learned().changes?.at(-1) ?? null),
      last_trip: last ? { ...recorded, energy: this.energy(tripEnergy(last)) } : null,
    };
  }

  /**
   * The nearest example of the statistics. The drivers are those of the page;
   * `alter` changes an answer on its way.
   */
  #statistics(name, head, { kind, date: day, driver, length, figure }) {
    const names = this.store.drivers.map((d) => d.driver);
    if (driver && driver !== "open" && !names.includes(driver)) {
      throw { code: "not_found", message: "synthetic" };
    }
    let key = kind;
    if (this.options.empty || day > date(NOW)) key = "future";
    else if (kind === "year" && day < "2031") key = "year 2030";
    else if (driver) key = driver === "open" ? "year open" : "year driver-a";
    else if (length) key = "year middle";
    if (figure) key = [figure, LIKE[figure], "distance"].map((f) => `${key} ${f}`).find((k) => STATISTICS[k]);
    const text = JSON.stringify({ ...STATISTICS[key], ...head, energy_state: this.energyState });
    const answer = JSON.parse(text, (field, value) =>
      field === "driver" ? ({ "driver-a": names[0], "driver-b": names[1] }[value] ?? value) : value,
    );
    if (name === "statistics") answer.drivers = this.store.drivers;
    else answer.figure = figure;
    if (this.options.empty) answer.period.earlier = null;
    if (this.energyState !== "ready" && !figure) withoutEnergy(answer);
    return this.options.alter?.(name, answer) ?? answer;
  }

  /** One of the examples, with changes of its fields. */
  #learned() {
    const { model = "learned", learned } = this.options;
    return { ...MODELS[model], ...learned };
  }

  #model(head) {
    const values = Object.entries(this.#learned());
    return {
      ...head,
      energy_state: this.energyState,
      ...Object.fromEntries(values.map(([name, value]) => [name, this.energy(value)])),
    };
  }

  #quality(head, reason) {
    const empty = this.options.empty;
    const known = !empty && !reason && this.energyState === "ready";
    const data = {
      ...head,
      findings: empty
        ? []
        : [
            { kind: "soc_spike", state: "quarantined", installation: false, count: 1, newest: NOW - 5 * DAY },
            { kind: "source_mismatch", state: "conflict", installation: true, count: 2, newest: null },
          ],
      unassigned_sessions: empty ? 0 : 1,
      rates: empty ? null : { recall: 0.982, precision: 1, start_inside: 0.94, end_inside: null },
      last_import: empty ? null : NOW - 3 * DAY,
    };
    return {
      live: this.live,
      source: empty ? "unbound" : "ok",
      report_age: empty ? null : 130,
      wallbox: empty ? null : "offline",
      issues: empty ? [] : ["silence"],
      energy: {
        conflicts: known ? 0 : null,
        source_conflicts: known ? 2 : null,
        assumed_share: known ? 0.2 : null,
        capacity_missing: this.energyState === "capacity_missing",
        energy_state: this.energyState,
        unassigned: empty || reason ? null : { lo: 9, hi: 9.4 },
        outside: empty || reason ? null : 1.6,
      },
      database: { data: reason ? null : data, reason },
    };
  }
}

/** The `hass` object as far as the page uses it. */
export function createHass(backend, texts, options = {}) {
  const connection = new EventTarget();
  connection.subscribeMessage = async (callback, message) => {
    backend.calls.push(message);
    if (backend.failure) throw { code: backend.failure, message: "synthetic" };
    backend.followers.add(callback);
    setTimeout(() => callback({ type: "live", live: backend.live }));
    return () => backend.followers.delete(callback);
  };
  const localize = (key, values = {}) => {
    const path = key.replace("component.skoda_analytics.", "").split(".");
    const text = path.reduce((tree, part) => tree?.[part], texts);
    if (typeof text !== "string") {
      (globalThis.missingTexts ??= []).push(key);
      return "";
    }
    const filled = text.replace(/\{(\w+)\}/g, (_, name) => values[name] ?? "MISSING");
    // `marked` makes every visible word outside the translations stand out
    return options.marked ? `⟦${filled}⟧` : filled;
  };
  return {
    language: options.language ?? "en",
    locale: {
      language: options.language ?? "en",
      number_format: "language",
      time_format: "language",
    },
    config: { time_zone: "Europe/Berlin" },
    themes: { darkMode: Boolean(options.dark) },
    dockedSidebar: "docked",
    states: {},
    connection,
    callWS: (message) => backend.call(message),
    loadBackendTranslation: async () => localize,
  };
}
