// The page without a browser: elements and context for the tests of its areas.

import { readFileSync } from "node:fs";

import { createFormat } from "../../custom_components/skoda_analytics/frontend/format.js";
import { createHass } from "./hass.js";

/** As much of the DOM as `h` uses. */
class Element {
  constructor(name) {
    Object.assign(this, { name, attributes: {}, children: [] });
  }
  addEventListener(name, listener) {
    (this.listeners ??= {})[name] = listener;
  }
  setAttribute(name, value) {
    this.attributes[name] = value;
  }
  append(...children) {
    this.children.push(...children);
  }
  cloneNode() {
    return this;
  }
  get text() {
    return this.children.map((c) => c.text ?? c).join("");
  }
  /** All elements whose class or name is this. */
  all(what) {
    return this.children
      .filter((c) => c instanceof Element)
      .flatMap((c) => [
        ...(c.name === what || c.attributes.class?.split(" ").includes(what) ? [c] : []),
        ...c.all(what),
      ]);
  }
}
globalThis.document = {
  createElement: (name) => new Element(name),
  createElementNS: (_, name) => new Element(name),
};

export const plain = (text) => text.replace(/[\u00a0\u2009\u202f]/g, " ").trim();
export const texts = (elements) => elements.map((e) => plain(e.text));
export const root = (content) => {
  const all = new Element("root");
  all.append(...[content].flat(9).filter(Boolean));
  return all;
};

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
    open: new Set(),
    tables: new Set(),
    small: false,
    live: { loaded: true, recording: "recording", paused: false, view: "current" },
    ...changes,
  };
}
