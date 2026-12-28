// Every input of the page (LOG-31 to LOG-37): what it asks for, from which row
// it comes and which command it becomes. Limits come from the API (D-84).

import { h } from "./dom.js";
import { clean, cleanName, fitted, number, whole } from "./entering.js";
import { moment } from "./parts.js";
import { selectable } from "./selection.js";
import { lastYear } from "./stats.js";
import { resolve, toText } from "./times.js";

export const TYRES = ["tyres_summer", "tyres_winter"];
export const MARKERS = [...TYRES, "software", "workshop"];

const YEARS = { first: 1990, last: 2199 }; // those the API accepts

const targets = (row, field) => [{ target: row.target, expected: row.numbers[field] }];

/** What an input refuses: the name of the field and the reason. */
class Problem {
  constructor(name, text) {
    Object.assign(this, { name, text });
  }
}

const possible = (c, lo, hi) => c.t("entry.possible", { lo, hi });

/** The times that a row allows, in words. */
const timesText = (c, { lo, hi }) =>
  lo === null
    ? c.t("time.before", { time: moment(c, hi) })
    : possible(c, moment(c, lo), moment(c, hi));

/** A whole number within its limits, or why not (LOG-31.12). */
function wholeWithin(c, name, text, lo, hi) {
  const found = whole(text);
  if (found.problem) throw new Problem(name, c.t("entry.whole"));
  if (found.value < lo || found.value > hi) {
    throw new Problem(name, possible(c, c.f.number(lo), c.f.number(hi)));
  }
  return found.value;
}

/** A time within its limits, or why not (LOG-31.13). */
function timeWithin(c, name, text, limits, words) {
  const found = resolve(text, c.zone, limits);
  if (found.problem === "gap") throw new Problem(name, c.t("entry.gap"));
  if (found.problem === "empty") throw new Problem(name, c.t("entry.time"));
  if (found.problem) throw new Problem(name, words);
  return found.value;
}

// ------------------------------------------------------------------ the kinds

function noteOf(c, row) {
  if (!selectable(row)) return null;
  const joined = row.notes.join("\n");
  const fits = [...joined].length <= c.limits.note;
  return {
    above: fits ? [] : row.notes.slice(1).map((text) => h("p", { class: "text" }, text)),
    fields: [
      {
        name: "note", type: "area", label: c.t("entry.note"), most: c.limits.note,
        value: fits ? joined : row.notes[0],
      },
    ],
    read: (v) => ({ kind: "note", targets: targets(row, "note"), note: clean(v.note) }),
  };
}

function splitOf(c, row) {
  if (!selectable(row) || !row.places) return null;
  const { start, end } = row.odometer;
  const from = Math.round(start);
  const [lo, hi] = [row.places.lo - from, row.places.hi - from];
  const parts = (at) => [at - start, end - at].map((d) => c.f.distance(d, row.unit));
  return {
    fields: [
      { name: "distance", type: "whole", unit: row.unit, label: c.t("entry.first"), value: "" },
      { name: "time", type: "time", label: c.t("entry.stop"), value: "", hint: timesText(c, row.times) },
    ],
    preview(v) {
      const { value } = whole(v.distance);
      if (value === undefined || value < lo || value > hi) return "";
      const [first, second] = parts(from + value);
      return `${c.t("entry.first")} ${first} · ${c.t("entry.second")} ${second}`;
    },
    read: (v) => ({
      kind: "split",
      targets: targets(row, "split"),
      at: from + wholeWithin(c, "distance", v.distance, lo, hi),
      time: v.time
        ? timeWithin(c, "time", v.time, row.times, timesText(c, row.times))
        : null,
    }),
  };
}

function manualOf(c, row) {
  if (row.class !== "unallocated" || !row.places) return null;
  const { lo, hi } = row.places;
  const words = timesText(c, row.times);
  return {
    fields: [
      { name: "distance", type: "whole", unit: row.unit, label: c.t("trips.distance"), value: String(hi - lo) },
      { name: "before", type: "whole", unit: row.unit, label: c.t("entry.before"), value: "0" },
      { name: "start", type: "time", label: c.t("trips.departure"), value: "" },
      { name: "end", type: "time", label: c.t("trips.arrival"), value: "", hint: words },
    ],
    read(v) {
      const before = wholeWithin(c, "before", v.before, 0, hi - lo - 1);
      const distance = wholeWithin(c, "distance", v.distance, 1, hi - lo - before);
      const start = timeWithin(c, "start", v.start, row.times, words);
      const rest = possible(c, moment(c, start), moment(c, row.times.hi));
      const end = timeWithin(c, "end", v.end, { ...row.times, after: start }, rest);
      const from = lo + before;
      return {
        kind: "manual_trip", targets: targets(row, "manual"),
        lo: from, hi: from + distance, start, end,
      };
    },
  };
}

function receiptOf(c, charge) {
  if (charge.state === "open") return null;
  return {
    fields: [
      {
        name: "kwh", type: "decimal", unit: "kWh", label: c.t("entry.delivered"),
        value: charge.receipt ? String(charge.receipt.kwh).replace(".", c.f.decimal) : "",
        hint: charge.stop_count > 1 ? c.t("entry.all_receipts") : "",
      },
    ],
    read(v) {
      const { value, problem } = number(v.kwh);
      if (problem) throw new Problem("kwh", c.t("entry.number"));
      if (value <= 0 || value > c.limits.receipt) {
        throw new Problem("kwh", possible(c, c.f.tenth(0.1), c.f.tenth(c.limits.receipt)));
      }
      return { kind: "receipt", targets: targets(charge, "receipt"), kwh: value };
    },
  };
}

function markerOf(c, marker) {
  const at = marker?.at ?? c.now();
  const text = toText(at, c.zone);
  const first = !c.markers.some((m) => TYRES.includes(m.marker));
  return {
    fields: [
      {
        name: "marker", type: "choice", label: c.t("entry.event"),
        value: marker?.marker ?? MARKERS[0],
        options: MARKERS.map((m) => [m, c.tv("marker", m)]),
      },
      { name: "at", type: "time", label: c.t("entry.when"), value: text },
      {
        name: "note", type: "area", label: c.t("entry.note"), most: c.limits.note,
        value: marker?.note ?? "",
      },
    ],
    preview: (v) => (first && TYRES.includes(v.marker) ? c.t("entry.tyres") : ""),
    read: (v) => ({
      ...(marker
        ? { kind: "change_marker", concerns: marker.command, expected: marker.number }
        : { kind: "marker" }),
      marker: v.marker,
      // Its seconds stay if nobody touched the minute.
      at: marker && v.at === text ? at : timeWithin(c, "at", v.at, {}, ""),
      note: clean(v.note),
    }),
  };
}

function driverOf(c, driver) {
  return {
    fields: [
      {
        name: "name", type: "text", label: c.t("entry.name"), most: c.limits.name,
        value: driver?.name ?? "",
      },
    ],
    read(v) {
      const name = cleanName(v.name);
      if (!name) throw new Problem("name", c.t("entry.name_missing"));
      return driver
        ? { kind: "rename_driver", driver: driver.driver, expected: driver.number, name }
        : { kind: "create_driver", name };
    },
  };
}

/** First and last day of the statistics; nothing is stored (LOG-38.5). */
function rangeOf(c, shown) {
  const { first, last } = shown ?? lastYear(c.f.iso(c.now()));
  const checked = (v, name) => {
    const [, year] = /^(\d{4})-\d\d-\d\d$/.exec(v[name]) ?? [];
    if (!year || year < YEARS.first || year > YEARS.last) {
      throw new Problem(name, c.t("stats.date"));
    }
    return v[name];
  };
  return {
    local: true,
    submit: c.t("stats.show"),
    incomplete: c.t("stats.date"),
    from: shown ? null : "stats-kind",
    fields: [
      { name: "first", type: "date", label: c.t("stats.from"), value: first },
      { name: "last", type: "date", label: c.t("stats.last"), value: last },
    ],
    read(v) {
      const [date, to] = [checked(v, "first"), checked(v, "last")];
      if (to < date) throw new Problem("last", c.t("stats.order"));
      return { kind: "range", date, to };
    },
  };
}

const KINDS = {
  note: noteOf,
  split: splitOf,
  manual: manualOf,
  receipt: receiptOf,
  marker: markerOf,
  driver: driverOf,
  range: rangeOf,
};

export const formId = (kind, item) =>
  `${kind}-${item?.key ?? item?.command ?? item?.driver ?? "new"}`;

// --------------------------------------------------------------- the elements

/**
 * An open input. Its elements are made once and stay until it closes, so text,
 * cursor and keyboard survive (LOG-31.9); null if the row does not allow it.
 */
export function createForm(c, kind, item, actions) {
  const spec = KINDS[kind](c, item);
  return spec && new Form(c, kind, item, spec, actions);
}

class Form {
  locked = false;
  #controls = {};
  #initial = {};
  #last = {}; // the texts before the present key
  #spec;
  #incomplete;

  constructor(c, kind, item, spec, actions) {
    this.kind = kind;
    this.item = item;
    this.id = formId(kind, item);
    this.local = Boolean(spec.local); // stores nothing: closes without a question
    this.#spec = spec;
    this.#incomplete = spec.incomplete ?? c.t("entry.time");
    const id = (name) => `${this.id}-${name}`;
    this.preview = h("p", { class: "sub", "aria-live": "polite" });
    this.warning = h("p", { class: "problem", role: "alert" });
    const lines = spec.fields.map((field) => {
      const control = this.#control(field, id(field.name));
      this.#controls[field.name] = control;
      this.#initial[field.name] = field.value;
      this.#last[field.name] = field.value;
      return h(
        "div",
        { class: "field" },
        h("label", { for: id(field.name) }, field.label),
        h("div", { class: "value" }, control, field.unit ? h("span", {}, field.unit) : null),
        field.hint ? h("p", { class: "sub", id: `${id(field.name)}-hint` }, field.hint) : null,
      );
    });
    this.cancel = h(
      "button",
      { class: "act", type: "button", "data-id": "cancel", onclick: () => actions.cancel() },
      c.t("entry.cancel"),
    );
    this.save = h(
      "button",
      { class: "act main", type: "submit", "data-id": "save", "data-stores": !this.local },
      spec.submit ?? c.t("entry.save"),
    );
    this.element = h(
      "form",
      {
        class: "form",
        "data-from": spec.from ?? this.id,
        novalidate: true,
        onsubmit: (event) => {
          event.preventDefault();
          actions.save();
        },
        onkeydown: (event) => {
          if (event.key === "Escape" && (this.local || !this.changed)) actions.cancel();
        },
      },
      spec.above ?? [],
      lines,
      this.preview,
      this.warning,
      h("div", { class: "acts" }, this.save, this.cancel),
    );
    this.#update();
  }

  #control(field, id) {
    const common = {
      id,
      "data-id": `field-${field.name}`,
      // while a character is being composed, its text is not final
      oninput: (event) => event.isComposing || this.#input(field),
      oncompositionend: () => this.#input(field),
    };
    if (field.hint) common["aria-describedby"] = `${id}-hint`;
    let control;
    if (field.type === "choice") {
      control = h(
        "select",
        common,
        field.options.map(([value, text]) => h("option", { value }, text)),
      );
    } else if (field.type === "area") control = h("textarea", { ...common, rows: 3 });
    else {
      control = h("input", {
        ...common,
        type: { time: "datetime-local", date: "date" }[field.type] ?? "text",
        inputmode: { whole: "numeric", decimal: "decimal" }[field.type],
        autocomplete: "off",
      });
    }
    control.value = field.value;
    return control;
  }

  #input(field) {
    const control = this.#controls[field.name];
    if (field.most) {
      const { value, selectionEnd } = control;
      const kept = fitted(this.#last[field.name], value, selectionEnd ?? value.length, field.most);
      if (kept.text !== value) {
        control.value = kept.text;
        control.setSelectionRange(kept.cursor, kept.cursor);
      }
    }
    this.#last[field.name] = control.value;
    this.warn("");
    this.#update();
  }

  #update() {
    this.preview.textContent = this.#spec.preview?.(this.values) ?? "";
  }

  get values() {
    return Object.fromEntries(
      Object.entries(this.#controls).map(([name, control]) => [name, control.value]),
    );
  }

  /** Put back the text of an input that was open on the row before (31.8). */
  set values(values) {
    for (const [name, control] of Object.entries(this.#controls)) {
      if (values[name] === undefined) continue;
      control.value = this.#last[name] = values[name];
    }
    this.#update();
  }

  /** A field with half a date or time; its value is empty then. */
  get #half() {
    return Object.keys(this.#controls).find((name) => this.#controls[name].validity?.badInput);
  }

  get changed() {
    const values = this.values;
    const differs = Object.keys(values).some((name) => values[name] !== this.#initial[name]);
    return differs || this.#half !== undefined;
  }

  /** The command, or null after saying what is wrong. */
  read() {
    try {
      if (this.#half) throw new Problem(this.#half, this.#incomplete);
      return this.#spec.read(this.values);
    } catch (problem) {
      if (!(problem instanceof Problem)) throw problem;
      this.warn(problem.text);
      this.#controls[problem.name].setAttribute("aria-invalid", "true");
      this.#controls[problem.name].focus();
      return null;
    }
  }

  warn(text) {
    this.warning.textContent = text;
    for (const control of Object.values(this.#controls)) {
      control.setAttribute("aria-invalid", "false");
    }
  }

  /** From sending until a clear answer nothing can be changed (LOG-31.2). */
  lock(locked) {
    this.locked = locked;
    for (const control of Object.values(this.#controls)) {
      control.readOnly = locked;
      if (control.localName === "select") control.disabled = locked;
    }
    if (locked) this.cancel.setAttribute("aria-disabled", "true");
    else this.cancel.removeAttribute("aria-disabled");
  }

  focus() {
    Object.values(this.#controls)[0].focus();
  }
}
