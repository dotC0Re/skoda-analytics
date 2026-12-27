// The logbook of the stand-in for Home Assistant: it stores entries and answers
// like the interface, as far as the page can tell. A simplification: only its
// first vehicle has entries, and a trip is a range of whole kilometres.

const FIELD = {
  assign: "driver", hide: "hidden", restore: "hidden", note: "note", split: "split",
  remove_split: "split", manual_trip: "manual", remove_manual_trip: "manual",
  receipt: "receipt", link: "link", marker: "marker", change_marker: "marker",
  remove_marker: "marker",
};
const DRIVERS = ["create_driver", "rename_driver", "set_driver_active"];
const refuse = (code) => {
  throw { code, message: "synthetic" };
};
const overlaps = (a, b) => a.lo < b.hi && b.lo < a.hi;

export class Store {
  commands = []; // of the vehicle
  drivers = [];
  #number = 0;
  #answers = new Map(); // by command_id

  constructor(trips, charges, now) {
    let at = 1000;
    for (const trip of trips) {
      Object.assign(trip, { lo: at, hi: at + trip.distance, unit: "km" });
      at = trip.hi;
    }
    this.trips = trips;
    this.charges = charges;
    this.now = now;
    this.sessions = charges
      .filter((c) => c.kind === "reported" && c.site === "wallbox")
      .map((c, i) => this.#session(`session-${i}`, c, c.key));
    if (!charges.length) return;
    const free = charges.find((c) => c.site === "elsewhere");
    this.sessions.push(this.#session("session-free", free, null));
  }

  #session(target, { start, end }, own) {
    const bounds = ({ lo, hi }) => ({ lo, hi });
    return { target, own, state: "final", start: bounds(start), end: bounds(end) };
  }

  // -- what is in force -------------------------------------------------------

  #command = (no) => this.commands.find((c) => c.command === no);

  #root(c) {
    let first = c;
    while (first.concerns !== null) first = this.#command(first.concerns);
    return first;
  }

  #state() {
    const undone = new Set();
    const removed = new Set();
    for (const c of this.commands.toReversed()) {
      if (undone.has(c.command)) continue;
      if (c.kind === "undo") undone.add(c.concerns);
      if (c.kind.startsWith("remove_")) removed.add(c.concerns);
    }
    const on = (c) => !undone.has(c.command) && !removed.has(c.command);
    return { undone, on, active: this.commands.filter(on) };
  }

  /** The number for `expected`: the last command about a field of a place. */
  #last(name, touches) {
    const found = this.commands.filter((c) => {
      const first = this.#root(c);
      return FIELD[first.kind] === name && touches(first);
    });
    return found.at(-1)?.command ?? 0;
  }

  rows() {
    const { active } = this.#state();
    const of = (kind) => active.filter((c) => c.kind === kind);
    return this.trips.flatMap((trip) => {
      const pieces = [];
      const byHand = of("manual_trip")
        .filter((c) => trip.class === "unallocated" && overlaps(c.fields, trip))
        .sort((a, b) => a.fields.lo - b.fields.lo);
      let lo = trip.lo;
      const rest = (hi) => hi > lo && pieces.push({ ...trip, lo, hi });
      for (const { command, fields } of byHand) {
        rest(fields.lo);
        const at = (time) => ({ lo: time, hi: time, basis: null });
        pieces.push({
          ...trip, lo: fields.lo, hi: fields.hi, start: at(fields.start), end: at(fields.end),
          class: "confirmed_manual", state: "consolidated", source: null, marks: [],
          manual: command,
        });
        lo = fields.hi;
      }
      rest(trip.hi);
      return pieces.flatMap((piece) => this.#parts(piece, of("split"), byHand.length > 0));
    });
  }

  #parts(piece, splits, shared) {
    const cuts = splits
      .filter((c) => piece.class !== "unallocated" && piece.lo < c.fields.at && c.fields.at < piece.hi)
      .sort((a, b) => a.fields.at - b.fields.at);
    const ends = [null, ...cuts, null];
    const time = (c) => ({ lo: c.fields.time, hi: c.fields.time, basis: null });
    return ends.slice(1).map((after, i) => {
      const before = ends[i];
      return this.#row({
        ...piece,
        lo: before?.fields.at ?? piece.lo,
        hi: after?.fields.at ?? piece.hi,
        start: before?.fields.time ? time(before) : piece.start,
        end: after?.fields.time ? time(after) : piece.end,
        whole: cuts.length ? piece : null,
        part: cuts.length > 0 || shared,
        splits: { start: before?.command ?? null, end: after?.command ?? null },
      });
    });
  }

  #row(row) {
    const explained = row.class !== "unallocated";
    const { active } = this.#state();
    const on = (name) =>
      active.filter(
        (c) => FIELD[c.kind] === name && c.targets.some((t) => overlaps(t, row)),
      );
    const every = [...on("driver"), ...on("hidden"), ...on("note")];
    // The latest entry of each kilometre
    const values = (name, get) => {
      const found = [];
      for (let km = row.lo; km < row.hi; km += 1) {
        const cell = { lo: km, hi: km + 1 };
        const last = on(name).findLast((c) => c.targets.some((t) => overlaps(t, cell)));
        const value = last ? get(last) : null;
        if (!found.includes(value)) found.push(value);
      }
      return found;
    };
    const drivers = values("driver", (c) => c.driver);
    const ended = row.state !== "open";
    const number = (name) => this.#last(name, (c) => c.targets.some((t) => overlaps(t, row)));
    const numbers = explained ? ["driver", "hidden", "note", "split"] : ["manual"];
    const places = explained ? { lo: row.lo + 1, hi: row.hi - 1 } : { lo: row.lo, hi: row.hi };
    return {
      key: `trip-${row.lo}`,
      base: row.whole ?? row,
      target: `T-${row.lo}-${row.hi}-${row.start.hi}-${row.end.hi}`,
      class: row.class,
      state: row.state,
      origin: row.manual ? "manual" : "recorded",
      source: row.source,
      unit: row.unit,
      odometer: { start: row.lo, end: row.hi },
      distance: row.hi - row.lo,
      start: row.start,
      end: row.end,
      soc_start: row.part ? null : row.soc_start,
      soc_end: row.part ? null : row.soc_end,
      marks: row.marks,
      part: row.part,
      group: row.whole && {
        key: `trip-${row.whole.lo}`,
        distance: row.whole.hi - row.whole.lo,
        manual: Boolean(row.manual),
      },
      driver: explained && drivers.length === 1 ? drivers[0] : null,
      driver_state: !explained
        ? null
        : drivers.length > 1
          ? "mixed"
          : drivers[0] === null
            ? "open"
            : "assigned",
      wider_entry: every.some((c) =>
        c.targets.some((t) => overlaps(t, row) && t.hi - t.lo > row.hi - row.lo),
      ),
      notes: explained ? values("note", (c) => c.fields.note || null).filter(Boolean) : [],
      hidden: explained && on("hidden").at(-1)?.kind === "hide",
      manual: row.manual ?? null,
      splits: row.splits,
      places: ended && places.lo <= places.hi ? places : null,
      times: { lo: row.start.lo, hi: row.end.hi ?? this.now },
      numbers: Object.fromEntries(numbers.map((name) => [name, number(name)])),
    };
  }

  // -- charges and sessions ---------------------------------------------------

  chargeEntries() {
    const { active } = this.#state();
    const latest = (kind, target) =>
      active.findLast((c) => c.kind === kind && c.targets[0].item === target);
    const number = (name, item) =>
      this.#last(name, (c) => [c.targets[0].item, c.fields.charge].includes(item));
    const linked = (s) => {
      const c = latest("link", s.target);
      return c && c.fields.to !== "automatic" ? c : null;
    };
    const taken = new Set(this.sessions.map((s) => linked(s)?.fields.charge));
    const on = (s) => {
      const link = linked(s);
      if (link) return link.fields.charge ?? null;
      return taken.has(s.own) ? null : s.own;
    };
    const sessions = this.sessions.map((s) => {
      const link = linked(s);
      return {
        on: on(s),
        target: s.target,
        state: s.state,
        start: s.start,
        end: s.end,
        automatic: s.own ? "linked" : "none",
        link: link && { command: link.command, to: link.fields.to },
        numbers: { link: number("link", s.target) },
        candidates: this.charges
          .filter((c) => c.kind !== "imported_public")
          .filter((c) => Math.abs(c.start.hi - s.start.hi) < 5 * 86_400_000_000)
          .map((c) => ({
            target: c.key,
            start: c.start,
            soc_gain: c.soc_gain,
            number: number("link", c.key),
          })),
      };
    });
    const session = (found) => {
      if (!found) return null;
      const { on: _, ...shown } = found;
      return shown;
    };
    return {
      charges: this.charges.map((c) => {
        const receipt = latest("receipt", c.key);
        return {
          ...c,
          type: "charge",
          target: c.key,
          automatic: null,
          link: null,
          receipt: receipt?.fields.kwh
            ? { command: receipt.command, kwh: receipt.fields.kwh }
            : null,
          session: session(sessions.find((s) => s.on === c.key)),
          numbers: { receipt: number("receipt", c.key), link: number("link", c.key) },
        };
      }),
      sessions: sessions
        .filter((s) => s.on === null)
        .map((s) => ({ type: "session", ...session(s) })),
    };
  }

  // -- the log ----------------------------------------------------------------

  markers() {
    const { active } = this.#state();
    return active
      .filter((c) => c.kind === "marker")
      .map((c) => {
        const last = active.findLast((d) => d.kind === "change_marker" && d.concerns === c.command);
        return {
          command: c.command,
          ...(last ?? c).fields,
          number: this.#last("marker", (d) => d === c),
        };
      })
      .sort((a, b) => a.at - b.at);
  }

  #undoRefused(c) {
    const { undone } = this.#state();
    if (undone.has(c.command)) return "not_found";
    const first = this.#root(c);
    const name = FIELD[first.kind];
    const later = this.commands.some((d) => {
      if (d.command <= c.command || d.kind === "undo" || undone.has(d.command)) return false;
      if (FIELD[d.kind] !== name) return false;
      if (["split", "manual", "marker"].includes(name)) return this.#root(d) === first;
      return d.targets.some((a) =>
        first.targets.some((b) => (a.item ? a.item === b.item : overlaps(a, b))),
      );
    });
    return later ? "conflict" : null;
  }

  log(names = {}) {
    const { on, undone } = this.#state();
    return this.commands.toReversed().map((c) => {
      const { targets } = this.#root(c);
      let [about, undos] = [this.#command(c.concerns), c.kind === "undo"];
      while (about?.kind === "undo") [about, undos] = [this.#command(about.concerns), !undos];
      const km = targets.filter((t) => !t.item);
      const { charge: _, ...fields } = c.fields;
      return {
        command: c.command,
        kind: c.kind,
        at: c.at,
        user: names.user ?? "Test <i>user</i>",
        driver: c.driver,
        concerns: c.concerns,
        concerned: about?.kind ?? null,
        redone: c.kind === "undo" && !undos,
        fields,
        count: targets.length,
        distance: km.length ? km.reduce((s, t) => s + t.hi - t.lo, 0) : null,
        unit: km.length ? "km" : null,
        start: targets.length ? Math.min(...targets.map((t) => t.start)) : null,
        end: targets.length ? Math.max(...targets.map((t) => t.end)) : null,
        effective: on(c),
        undone: undone.has(c.command),
        undo: this.#undoRefused(c) === null,
      };
    });
  }

  // -- storing ----------------------------------------------------------------

  command({ type: _, ...message }) {
    const content = JSON.stringify(message);
    const known = this.#answers.get(message.command_id);
    if (known && known.content !== content) refuse("command_reused");
    if (known) return known.answer;
    const answer = DRIVERS.includes(message.kind) ? this.#driver(message) : this.#entry(message);
    if (answer.stored) this.#answers.set(message.command_id, { content, answer });
    return answer;
  }

  #driver({ kind, driver, expected, name, active }) {
    const present = this.drivers.find((d) => d.driver === driver);
    if (kind !== "create_driver" && !present) refuse("not_found");
    if (present && present.number !== expected) {
      return {
        stored: false, code: "conflict", targets: [driver], rows: [], driver: { ...present },
      };
    }
    const now = {
      active: true, driver: `driver-${this.#number + 1}`, ...present,
      ...(name === undefined ? {} : { name }), ...(active === undefined ? {} : { active }),
    };
    const same = (d) => d.name.toLowerCase() === now.name.toLowerCase();
    if (now.active && this.drivers.some((d) => d.driver !== now.driver && same(d))) {
      refuse("name_taken");
    }
    this.#number += 1;
    now.number = this.#number;
    this.drivers = [...this.drivers.filter((d) => d.driver !== now.driver), now].sort((a, b) =>
      a.name.localeCompare(b.name),
    );
    return {
      stored: true, command: this.#number,
      ...(kind === "create_driver" ? { driver: now.driver } : {}),
    };
  }

  #entry(message) {
    const { kind, targets = [], concerns = null, driver = null } = message;
    const fields = Object.fromEntries(
      ["note", "at", "time", "lo", "hi", "start", "end", "kwh", "to", "marker"]
        .filter((name) => message[name] !== undefined)
        .map((name) => [name, message[name]]),
    );
    let places = [];
    if (["receipt", "link"].includes(kind)) {
      const { charges, sessions } = this.chargeEntries();
      const all = [...charges, ...sessions, ...charges.map((c) => c.session).filter(Boolean)];
      for (const [wanted, role] of [
        [targets[0], kind === "link" ? "session" : "charge"], [message.charge, "charge"],
      ]) {
        if (!wanted) continue;
        const found = all.find((x) => x.target === wanted.target);
        const none = { stored: false, targets: [wanted.target], rows: [] };
        if (!found) return { ...none, code: "outdated" };
        const number = found.numbers[role === "session" ? "link" : kind];
        if (number !== wanted.expected) return { ...none, code: "conflict", number };
      }
      const item = all.find((x) => x.target === targets[0].target);
      places = [{ item: item.target, start: item.start.lo ?? item.start.hi, end: item.end.hi }];
      if (message.charge) fields.charge = message.charge.target;
    } else if (targets.length) {
      const rows = new Map(this.rows().map((r) => [r.target, r]));
      const none = (code, names, now) => ({
        stored: false, code, targets: names.map((t) => t.target), rows: now,
      });
      const gone = targets.filter((t) => !rows.has(t.target));
      if (gone.length) return none("outdated", gone, []);
      const number = (t) => rows.get(t.target).numbers[FIELD[kind]];
      if (targets.some((t) => number(t) === undefined)) refuse("not_allowed");
      if (targets.some((t) => rows.get(t.target).state === "open")) refuse("not_ended");
      const other = targets.filter((t) => number(t) !== t.expected);
      if (other.length) return none("conflict", other, other.map((t) => rows.get(t.target)));
      places = targets.map((t) => {
        const r = rows.get(t.target);
        const { start: lo, end: hi } = r.odometer;
        return { lo, hi, start: r.start.lo ?? r.start.hi, end: r.end.hi };
      });
      if (kind === "split" && !(fields.at > places[0].lo && fields.at < places[0].hi)) {
        refuse("outside");
      }
    }
    if (kind === "assign" && driver !== null) {
      const found = this.drivers.find((d) => d.driver === driver) ?? refuse("not_found");
      if (!found.active) refuse("driver_inactive");
    }
    if (concerns !== null) {
      const first = this.#command(concerns);
      if (!first) refuse("not_found");
      if (kind === "undo") {
        const code = this.#undoRefused(first);
        if (code === "conflict") return { stored: false, code, targets: [], rows: [] };
        if (code) refuse(code);
      } else if (!this.#state().on(first)) refuse("not_found");
      if (kind.endsWith("_marker")) {
        const { number } = this.markers().find((m) => m.command === concerns);
        if (number !== message.expected) {
          return { stored: false, code: "conflict", targets: [], rows: [], number };
        }
      }
    }
    if (fields.marker && fields.at > this.now) refuse("outside");
    this.#number += 1;
    this.commands.push({
      command: this.#number, kind, driver, concerns, fields, targets: places,
      at: this.now - 60_000_000 + this.#number,
    });
    return { stored: true, command: this.#number };
  }
}
