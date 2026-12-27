// A stand-in for Home Assistant with synthetic data, for the test page. All
// data is invented; the clock stands still at NOW. The energy comes from
// examples that the balance and the learned model computed (tests/test_examples.py).

import COMMANDS from "./commands.json" with { type: "json" };
import ENERGY from "./energy.json" with { type: "json" };
import MODELS from "./model.json" with { type: "json" };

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
const TRIPS = ["window", "allocated", "estimate", "assumed", "implausible", "conflict"];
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
const chargeEnergy = (charge) =>
  ENERGY.charges[CHARGES[charge.kind] ?? CHARGES[charge.site]];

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

/** Answers like the read API; `options` changes the situation. */
export class Backend {
  constructor(options = {}) {
    this.options = {
      pageDays: 31,
      vehicles: [{ id: "car-a", label: "Enyaq <b>test</b> & Co" }],
      ...options,
    };
    Object.assign(this, options.empty ? { trips: [], charges: [] } : synthetic());
    this.revision = 1;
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

  async call(message) {
    this.calls.push(message);
    await new Promise((done) => setTimeout(done, this.options.delay ?? 1));
    if (this.failure) throw { code: this.failure, message: "synthetic" };
    const name = message.type.split("/")[1];
    const head = { revision: String(this.revision), published_at: NOW - 6 * MIN };
    if (name === "info") {
      return {
        version: "0.0.0-test",
        vehicles: this.options.vehicles,
        live: this.live,
        limits: { items: 500, name: 50, note: 500, receipt: 300 },
        database: { data: head, reason: null },
      };
    }
    const allowed = ["type", ...COMMANDS[name]];
    if (Object.keys(message).some((field) => !allowed.includes(field))) {
      throw { code: "invalid_format", message: "synthetic" };
    }
    const reason = this.live.paused ? "paused" : null;
    if (name === "quality") return this.#quality(head, reason);
    if (reason) throw { code: reason, message: "synthetic" };
    if (name === "model") return this.#model(head);
    if (message.revision && message.revision !== head.revision) {
      throw { code: "revision_changed", message: "synthetic" };
    }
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
    const items = name === "logbook" ? this.trips : this.charges;
    return this.#list(name, head, period, inside(items), message.cursor);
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
      last_trip: last ? { ...last, energy: this.energy(tripEnergy(last)) } : null,
    };
  }

  #list(name, head, period, items, cursor) {
    const days = new Map();
    for (const item of items.toReversed()) {
      const day = date(item.start.hi ?? item.start.lo);
      if (!days.has(day)) days.set(day, []);
      days.get(day).push(item);
    }
    const all = [...days].filter(([day]) => !cursor || day < cursor);
    const shown = all.slice(0, this.options.pageDays);
    return {
      ...head,
      period,
      energy_state: this.energyState,
      days: shown.map(([day, rows]) => {
        const of = name === "logbook" ? tripEnergy : chargeEnergy;
        const listed = rows.map((row) => ({ ...row, energy: this.energy(of(row)) }));
        if (name === "charge_entries") return { date: day, rows: listed };
        const [y, m, d] = day.split("-").map(Number);
        const start = midnight(y, m - 1, d);
        const touches = (i) =>
          (i.start.lo ?? i.start.hi) < start + DAY &&
          (i.end.hi ?? i.end.lo ?? NOW) > start;
        const strip = [
          ...rows.map((t) => ({ type: "trip", ...t })),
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
          distance: rows.reduce((s, t) => s + t.distance, 0),
          rows: listed,
          strip,
        };
      }),
      cursor: all.length > shown.length ? shown.at(-1)[0] : null,
    };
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
