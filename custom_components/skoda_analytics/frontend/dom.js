// Elements from data. Text is only ever added as text nodes (LOG-06, XSS).

const SVG = new Set(["svg", "rect", "line", "text", "path", "circle"]);

/** Create an element; `on…` attributes are listeners, false ones are left out. */
export function h(tag, attributes = {}, ...children) {
  const element = SVG.has(tag)
    ? document.createElementNS("http://www.w3.org/2000/svg", tag)
    : document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (value === true) element.setAttribute(name, "");
    else if (value !== null && value !== undefined && value !== false) {
      element.setAttribute(name, value);
    }
  }
  element.append(...nodes(children));
  return element;
}

/** Children as nodes; `append` turns strings into text nodes. */
export function nodes(children) {
  return children
    .flat(9)
    .filter((c) => c !== null && c !== undefined && c !== false && c !== "")
    .map((c) => (typeof c === "number" ? String(c) : c));
}

const dot = { good: "✓", warn: "!", bad: "✕", info: "–" };

/** A state with a symbol, a text and a second line. */
export function state(level, text, detail) {
  return h(
    "div",
    { class: "state" },
    h("span", { class: `dot ${level}`, "aria-hidden": "true" }, dot[level]),
    h("div", {}, text, detail ? h("div", { class: "sub" }, detail) : null),
  );
}

/** A tile: name, value with its unit and further lines, texts or elements. */
export function tile(name, value, unit, lines) {
  return h(
    "div",
    { class: "card tile" },
    h("div", { class: "l" }, name),
    h("div", { class: "v" }, value, unit ? h("small", {}, ` ${unit}`) : null),
    lines
      .filter(Boolean)
      .map((line) => (typeof line === "string" ? h("div", { class: "d" }, line) : line)),
  );
}

export const note = (text) => h("p", { class: "sub" }, text);
export const tag = (text) => h("span", { class: "tag" }, text);
