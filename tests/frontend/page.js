// The page without a browser: elements and context for the tests of its areas.

import { readFileSync } from "node:fs";

import { createFormat } from "../../custom_components/skoda_analytics/frontend/format.js";
import { formId } from "../../custom_components/skoda_analytics/frontend/forms.js";
import { createHass } from "./hass.js";

/** As much of the DOM as the page uses; a browser checks the rest (check.html). */
export class Node {
  constructor(name) {
    Object.assign(this, { name, attributes: {}, children: [], parentNode: null, listeners: {} });
    this.style = {};
    this.value = "";
  }
  get localName() {
    return this.name;
  }
  addEventListener(name, listener, capture = false) {
    if (capture) (this.captures ??= {})[name] = listener;
    else this.listeners[name] = listener;
  }
  removeEventListener(name) {
    delete this.listeners[name];
  }
  /** Let it happen as a browser would: a disabled button does nothing. */
  fire(name, more = {}) {
    const event = { type: name, target: this, currentTarget: this, preventDefault() {}, ...more };
    if (this.hasAttribute("disabled")) return undefined;
    for (let up = this.parentNode; up; up = up.parentNode) up.captures?.[name]?.(event);
    return this.listeners[name]?.(event);
  }
  setAttribute(name, value) {
    this.attributes[name] = value;
  }
  removeAttribute(name) {
    delete this.attributes[name];
  }
  toggleAttribute(name, on) {
    if (on) this.setAttribute(name, "");
    else this.removeAttribute(name);
  }
  hasAttribute(name) {
    return Object.hasOwn(this.attributes, name);
  }
  set className(value) {
    this.attributes.class = value;
  }
  get dataset() {
    return Object.fromEntries(
      Object.entries(this.attributes)
        .filter(([name]) => name.startsWith("data-"))
        .map(([name, value]) => [name.slice(5), value]),
    );
  }
  append(...children) {
    for (const child of children) {
      child.remove?.();
      if (child instanceof Node) child.parentNode = this;
      this.children.push(child);
    }
  }
  replaceChildren(...children) {
    for (const child of this.children) if (child instanceof Node) child.parentNode = null;
    this.children = [];
    this.append(...children);
  }
  remove() {
    if (this.parentNode) {
      this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
    }
    this.parentNode = null;
  }
  cloneNode() {
    const copy = new Node(this.name);
    Object.assign(copy.attributes, this.attributes);
    copy.append(...this.children.map((c) => (c instanceof Node ? c.cloneNode() : c)));
    return copy;
  }
  contains(other) {
    return Boolean(other) && (other === this || this.contains(other.parentNode));
  }
  get text() {
    return this.children.map((c) => c.text ?? c).join("");
  }
  get textContent() {
    return this.text;
  }
  set textContent(value) {
    this.replaceChildren(...(value === "" ? [] : [value]));
  }
  matches(selector) {
    const name = /^[a-z0-9]+/.exec(selector)?.[0];
    const of = /\.([a-z]+)/.exec(selector)?.[1];
    const attribute = /\[([a-z-]+)(?:="?([^"\]]*)"?)?\]/.exec(selector);
    return (
      (!name || name === this.name) &&
      (!of || Boolean(this.attributes.class?.split(" ").includes(of))) &&
      (!attribute ||
        (this.hasAttribute(attribute[1]) &&
          (attribute[2] === undefined || String(this.attributes[attribute[1]]) === attribute[2])))
    );
  }
  closest(selector) {
    return this.matches(selector) ? this : (this.parentNode?.closest(selector) ?? null);
  }
  querySelectorAll(selector) {
    const [first, ...rest] = selector.split(" ");
    const found = this.children
      .filter((c) => c instanceof Node)
      .flatMap((c) => [...(c.matches(first) ? [c] : []), ...c.querySelectorAll(first)]);
    return rest.length ? found.flatMap((c) => c.querySelectorAll(rest.join(" "))) : found;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }
  /** All elements whose class or name is this. */
  all(what) {
    return this.children
      .filter((c) => c instanceof Node)
      .flatMap((c) => [
        ...(c.name === what || c.attributes.class?.split(" ").includes(what) ? [c] : []),
        ...c.all(what),
      ]);
  }
  getBoundingClientRect() {
    return { left: 0, right: 0, x: 0, y: 0, width: 0 };
  }
  scrollIntoView() {
    Node.shown = this;
  }
  setSelectionRange(from) {
    this.selectionEnd = from;
  }
  focus() {
    Node.active = this;
  }
  attachShadow() {
    this.shadowRoot = new Node("#shadow");
    const shadow = this.shadowRoot;
    Object.defineProperty(shadow, "activeElement", {
      get: () => (shadow.contains(Node.active) ? Node.active : null),
    });
    return shadow;
  }
}
globalThis.document = {
  createElement: (name) => new Node(name),
  createElementNS: (_, name) => new Node(name),
};

export const plain = (text) => text.replace(/[\u00a0\u2009\u202f]/g, " ").trim();
export const texts = (elements) => elements.map((e) => plain(e.text));
export const root = (content) => {
  const all = new Node("root");
  all.append(...[content].flat(9).filter(Boolean));
  return all;
};

const BOUNDS = { lo: 0, hi: 0, basis: "myskoda" };
/** A trip and a charge as `logbook` and `charge_entries` deliver them. */
export const TRIP = {
  key: "a", target: "T", class: "candidate_trip", state: "consolidated", source: "own",
  origin: "recorded", unit: "km", odometer: { start: 100, end: 120 }, distance: 20,
  soc_start: 80, soc_end: 76, marks: [], start: BOUNDS, end: BOUNDS, energy: null,
  group: null, driver: null, driver_state: "open", wider_entry: false, notes: [],
  hidden: false, manual: null, splits: { start: null, end: null },
  places: { lo: 101, hi: 119 }, times: { lo: 0, hi: 0 },
  numbers: { driver: 1, hidden: 2, note: 3, split: 4 },
};
export const CHARGE = {
  key: "a", type: "charge", target: "C", kind: "reported", state: "consolidated",
  site: "wallbox", charge_type: "ac", soc_start: 76, soc_end: 90, soc_gain: 14,
  stop_count: null, peak_power_kw: 11, marks: [], start: BOUNDS, end: BOUNDS, energy: null,
  receipt: null, session: null, numbers: { receipt: 5, link: 6 },
};

/** An area with one day of these rows. */
export function listed(c, view, rows, changes = {}) {
  const day = {
    date: "1970-01-01", start: 0, end: 1, distance: 20, listed: 20,
    hidden: { rows: 0, distance: 0 }, rows, strip: [], ...changes.day,
  };
  const page = {
    days: [day], cursor: null, published_at: 0, energy_state: "ready", hidden: 0,
    ...changes.page,
  };
  const period = { unit: "km", other_unit: 0 };
  return root(view({ ...c, pages: [page], period }));
}

/** The lines of an opened row by their names. */
export function opened(c, view, item) {
  const found = listed({ ...c, open: new Set([item.key]) }, view, [item]);
  const names = texts(found.all("dt"));
  return Object.fromEntries(texts(found.all("dd")).map((text, i) => [names[i], text]));
}

export async function context(language = "en", changes = {}) {
  const url = `../../custom_components/skoda_analytics/translations/${language}.json`;
  const own = JSON.parse(readFileSync(new URL(url, import.meta.url), "utf8"));
  const localize = await createHass(null, own, { language }).loadBackendTranslation();
  const t = (key, values) =>
    localize(`component.skoda_analytics.config_panel.${key}`, values);
  const f = createFormat({ language }, "Europe/Berlin");
  return {
    t,
    f,
    tv: (group, value, values) => t(`${group}.${value}`, values),
    tn: (key, n) => t(`${key}.${f.plural(n)}`, { count: f.number(n) }),
    issue: (key) => key,
    now: () => 0,
    loadedAt: 0,
    zone: "Europe/Berlin",
    canEnter: true,
    limits: { items: 500, name: 50, note: 500, receipt: 300 },
    drivers: [],
    driverName: () => "",
    markers: [],
    filter: { driver: null, hidden: false, sessions: false },
    form: null,
    formId,
    selection: null,
    busy: () => false,
    from: () => {},
    refusedUndo: () => "",
    open: new Set(),
    tables: new Set(),
    small: false,
    live: { loaded: true, recording: "recording", paused: false, view: "current" },
    ...changes,
  };
}
