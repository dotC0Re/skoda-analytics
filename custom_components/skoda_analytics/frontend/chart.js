// What the charts of the page share: card with a table, grid and targets for
// pointer and keyboard (LOG-08, LOG-18.9, LOG-18.10).

import { h, note } from "./dom.js";

/** A card with a chart or its table; without `svg` there is only the table. */
export function chartCard(c, { id, title, sub, tools = null, table, svg }) {
  const asTable = !svg || c.tables.has(id);
  const other = c.t(asTable ? "chart.as_chart" : "chart.as_table");
  return h(
    "section",
    { class: "card" },
    h(
      "div",
      { class: "head" },
      h("div", {}, h("h2", {}, title), note(sub)),
      svg
        ? h(
            "button",
            {
              class: "link",
              "data-id": `table-${id}`,
              "aria-label": `${other}: ${title}`,
              onclick: () => c.toggleTable(id),
            },
            other,
          )
        : null,
    ),
    tools,
    asTable ? h("div", { class: "scroll" }, table()) : svg(),
  );
}

/** A table; every column but the first one holds numbers. */
export function table(head, rows) {
  const side = (i) => (i ? "n" : null);
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, head.map((text, i) => h("th", { scope: "col", class: side(i) }, text))),
    ),
    h(
      "tbody",
      {},
      rows.map((row) => h("tr", {}, row.map((cell, i) => h("td", { class: side(i) }, cell)))),
    ),
  );
}

/** Width, height of the baseline and grid of a chart; `y` places a number. */
export function plot(c, { label, left, numbers = left - 8, right = 0, axis }) {
  const width = c.small ? 380 : 960;
  const height = 210;
  const base = height - 24;
  const { step, min, max } = axis;
  const y = (v) => base - ((v - min) / (max - min)) * (height - 40);
  const svg = h("svg", {
    viewBox: `0 0 ${width} ${height}`,
    role: "group",
    "aria-label": label,
  });
  for (let v = min; v <= max; v += step) {
    svg.append(
      h("line", {
        x1: left,
        x2: width - right,
        y1: y(v),
        y2: y(v),
        style: `stroke:var(${v ? "--grid" : "--ink2"})`,
      }),
      h("text", { x: numbers, y: y(v) + 4, "text-anchor": "end" }, c.f.number(v)),
    );
  }
  return { svg, y, width, height, base };
}

/** An invisible target that names its values, also for the keyboard. */
export function target(c, id, { x, width, height }, value, label, spoken = `${label}: ${value}`) {
  const show = (event) => c.tip(event.currentTarget, value, label);
  const hide = () => c.tip(null);
  return h("rect", {
    x,
    y: 0,
    width,
    height,
    fill: "transparent",
    tabindex: 0,
    role: "img",
    "data-id": id,
    "aria-label": spoken,
    onpointerenter: show,
    onpointerleave: hide,
    onfocus: show,
    onblur: hide,
  });
}
