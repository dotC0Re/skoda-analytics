// The area "Vehicle": what the vehicle has shown about its consumption (LOG-18)
// and the card of a change in the overview (LOG-19.3). The read API delivers
// ranges, curve and limits; nothing is computed here but the 10 °C of LOG-18.4.

import { chartCard, plot, table, target } from "./chart.js";
import { h, note, state, tile } from "./dom.js";
import { between, energyState } from "./energy.js";
import { apart, span } from "./format.js";

const MONTHS = 36; // PAR-98
const UNIT = "kWh/100 km";
const DATE = { day: "numeric", month: "long", year: "numeric" };
const DASHES = [null, "9 5", "2 5"];

const learned = (coefficient) => coefficient.state === "learned";
const date = (c, at) => c.f.day(c.f.iso(at), DATE);

/** The range of a learned value; "" if both bounds are written alike (D-67). */
function probably(c, lo, hi, format) {
  const [from, to] = [format(lo), format(hi)];
  return from === to ? "" : c.t("model.probably", { lo: from, hi: to });
}

/** Why a value that needs the outdoor temperature is unknown. */
const unknown = (c, m) =>
  c.t(m.temperature_missing ? "model.temperature_missing" : "model.not_known");

// -------------------------------------------------------------------- tiles

function baseTile(c, m) {
  const { base, intervals, month } = m.current;
  const known = learned(base);
  const few = !known && intervals < m.intervals_needed;
  return tile(
    c.t("model.base"),
    known ? c.f.tenth(base.value) : "–",
    known ? UNIT : "",
    [
      known ? probably(c, base.lo, base.hi, c.f.tenth) : c.t("model.not_known"),
      c.t("model.without_start"),
      few
        ? c.t("model.measurements_of", {
            count: c.f.number(intervals),
            needed: c.f.number(m.intervals_needed),
          })
        : c.tn("model.measurements", intervals),
      c.t("model.as_of", { date: date(c, month) }),
    ],
  );
}

function startTile(c, m) {
  const { start, cold, month } = m.current;
  const limit = c.f.temperature(m.cold_limit);
  const kwh = (value) => `${c.f.hundredth(value)} kWh`;
  const known = learned(start);
  const lines = known
    ? [
        c.t("model.at_limit", { limit }),
        probably(c, start.lo, start.hi, c.f.hundredth),
      ]
    : [unknown(c, m)];
  if (learned(cold)) {
    lines.push(
      c.t("model.colder", { value: kwh(10 * cold.value) }),
      probably(c, 10 * cold.lo, 10 * cold.hi, c.f.hundredth),
    );
  } else if (known) {
    lines.push(c.t("model.below", { limit, text: unknown(c, m) }));
  }
  return tile(
    c.t("model.start"),
    known ? c.f.hundredth(start.value) : "–",
    known ? "kWh" : "",
    [...lines, c.t("model.as_of", { date: date(c, month) })],
  );
}

function efficiencyTile(c, m) {
  const e = m.charging;
  if (!e) return null;
  const title = c.t("energy.efficiency");
  if (e.efficiency.value === null) {
    const count = c.f.number(e.charges);
    const needed = c.f.number(e.charges_needed);
    return tile(title, "–", "", [c.t("model.charges_of", { count, needed })]);
  }
  return tile(title, c.f.percent(e.efficiency.value), "", [
    between(c, e.efficiency, c.f.percent),
    c.t("model.with_capacity", { capacity: c.f.energy(m.capacity) }),
    c.tn("model.charges", e.charges),
    c.t("model.wallbox_full", { value: c.f.energy(e.wallbox_full) }),
    e.capacity_doubtful ? state("warn", c.t("model.check_capacity")) : "",
  ]);
}

// ------------------------------------------------------------------ changes

/** One change: direction, begin, size and day of detection (LOG-18.6). */
function changeState(c, change) {
  const { size, size_lo: lo, size_hi: hi } = change;
  const begin = date(c, change.begin);
  const title = c.t(change.direction === "more" ? "model.more" : "model.less", { date: begin });
  return state(
    "info",
    size === null ? title : `${title}: ${c.f.signed(size)}`,
    [
      size === null ? c.t("model.size_unknown") : probably(c, lo, hi, c.f.signed),
      c.t("model.detected", { date: date(c, change.detected) }),
    ]
      .filter(Boolean)
      .join(" · "),
  );
}

function changesCard(c, m) {
  const found = m.changes.toReversed(); // newest first
  return h(
    "section",
    { class: "card" },
    h("h2", {}, c.t("model.changed")),
    found.map((change) => changeState(c, change)),
    m.examined
      ? state("good", c.t(found.length ? "model.no_further_change" : "model.no_change"))
      : state(
          "info",
          c.t("model.not_examined"),
          m.temperature_missing ? c.t("model.temperature_missing") : "",
        ),
  );
}

/** The card at the top of the overview while a change is news (LOG-19.3). */
export const changeCard = (c, change) =>
  change
    ? h(
        "section",
        { class: "card" },
        h("h2", {}, c.t("model.changed")),
        changeState(c, change),
        h(
          "button",
          {
            class: "link",
            "data-id": "change",
            "aria-label": `${c.t("details")}: ${c.t("model.changed")}`,
            onclick: () => c.go("vehicle"),
          },
          c.t("details"),
        ),
      )
    : null;

// ------------------------------------------------------------------- charts

const nothing = (title, text) =>
  h("section", { class: "card" }, h("h2", {}, title), note(text));

/** The usual consumption over the temperature, a line per distance (LOG-18.7). */
function usualCard(c, m) {
  const title = c.t("model.usual");
  if (!m.curve) return nothing(title, unknown(c, m));
  const name = (line) => c.f.distance(line.distance, "km");
  const degrees = m.curve[0].points.map((p) => p.temperature);
  const used = (i) => m.curve.map((line) => c.f.tenth(line.points[i].consumption));
  return chartCard(c, {
    id: "usual",
    title,
    sub: c.t("model.usual_sub"),
    table: () =>
      table(
        [c.t("model.temperature"), ...m.curve.map(name)],
        degrees.map((t, i) => [c.f.temperature(t), ...used(i)]),
      ),
    svg: () => {
      const [left, right] = [84, 16];
      const values = m.curve.flatMap((line) => line.points.map((p) => p.consumption));
      const label = c.t("model.usual_chart");
      const { svg, y, width, height, base } = plot(c, {
        label, left, right, numbers: 24, axis: span(values),
      });
      const slot = (width - left - right) / (degrees.length - 1);
      const x = (i) => left + slot * i;
      const names = apart(m.curve.map((line) => y(line.points[0].consumption)), 14, base);
      m.curve.forEach((line, k) => {
        const path = line.points.map((p, i) => `${i ? "L" : "M"}${x(i)} ${y(p.consumption)}`);
        svg.append(
          h("path", {
            class: "line",
            d: path.join(""),
            "stroke-dasharray": DASHES[k % DASHES.length],
          }),
          h(
            "text",
            { class: "best", x: left - 10, y: names[k] + 4, "text-anchor": "end" },
            name(line),
          ),
        );
      });
      degrees.forEach((t, i) => {
        if (degrees.length <= 5 || t % 10 === 0) {
          svg.append(
            h("text", { x: x(i), y: height - 6, "text-anchor": "middle" }, c.f.temperature(t)),
          );
        }
        // The first and the last target end with the plot, not beside the card.
        const from = Math.max(left, x(i) - slot / 2);
        const until = Math.min(width - right, x(i) + slot / 2);
        const text = used(i).map((value, k) => `${name(m.curve[k])}: ${value}`);
        svg.append(
          target(
            c,
            `usual-${t}`,
            { x: from, width: until - from, height: base },
            text.join(" · "),
            `${c.f.temperature(t)}, ${UNIT}`,
          ),
        );
      });
      return svg;
    },
  });
}

/** The base consumption, one model per month (LOG-18.8). */
function historyCard(c, m) {
  const title = c.t("model.history");
  const months = m.history.slice(-MONTHS);
  const known = months.filter((x) => learned(x.base));
  if (!known.length) return nothing(title, c.t("model.not_known"));
  const name = (x, options = { month: "long", year: "numeric" }) =>
    c.f.day(c.f.iso(x.month), options);
  const range = ({ base }) => probably(c, base.lo, base.hi, c.f.tenth);
  const chart = () => {
    const left = 44;
    const bounds = known.flatMap(({ base }) => [base.lo, base.value, base.hi]);
    const { svg, y, width, height, base } = plot(c, {
      label: c.t("model.history_chart"), left, axis: span(bounds),
    });
    const slot = (width - left) / months.length;
    const count = months.length;
    // Up to a year every month that fits, then the quarters, January as a year.
    const every = count > 12 ? (c.small && count > 24 ? 12 : 3) : c.small && count > 6 ? 2 : 1;
    months.forEach((x, i) => {
      const at = left + slot * (i + 0.5);
      if (learned(x.base)) {
        svg.append(
          h("path", { class: "whisker", d: `M${at} ${y(x.base.lo)}V${y(x.base.hi)}` }),
          h("circle", { class: "point", cx: at, cy: y(x.base.value), r: Math.min(4, slot * 0.38) }),
        );
      }
      const number = Number(c.f.iso(x.month).slice(5, 7)) - 1;
      const year = count > 12 && number === 0;
      if ((count > 12 ? number : count - 1 - i) % every === 0) {
        svg.append(
          h(
            "text",
            { x: at, y: height - 6, "text-anchor": "middle" },
            name(x, year ? { year: "numeric" } : { month: "short" }),
          ),
        );
      }
      svg.append(
        target(
          c,
          `month-${c.f.iso(x.month)}`,
          { x: left + slot * i, width: slot, height: base },
          learned(x.base)
            ? [c.f.consumption(x.base.value), range(x)].filter(Boolean).join(", ")
            : c.t("model.not_known"),
          name(x),
        ),
      );
    });
    return svg;
  };
  return chartCard(c, {
    id: "history",
    title,
    sub: `${UNIT} · ${c.t("model.history_sub")}`,
    table: () =>
      table(
        [c.t("chart.month"), c.t("model.base")],
        months.map((x) => [
          name(x),
          learned(x.base) ? [c.f.tenth(x.base.value), note(range(x))] : "–",
        ]),
      ),
    svg: known.length > 1 ? chart : null,
  });
}

/** The whole area, or why there is no energy (LOG-18.2). */
export function vehicle(c) {
  const [m] = c.pages;
  if (m.energy_state !== "ready") {
    return h(
      "section",
      { class: "card" },
      h("h2", {}, c.tv("area", "vehicle")),
      energyState(c, m.energy_state),
    );
  }
  // An update replaces the page at once, the program only with the next start.
  if (m.curve === undefined) return nothing(c.tv("area", "vehicle"), c.t("model.restart"));
  return [
    h(
      "div",
      { class: "tiles" },
      baseTile(c, m),
      startTile(c, m),
      efficiencyTile(c, m),
      tile(c.t("model.capacity"), c.f.tenth(m.capacity), "kWh", [c.t("energy.where")]),
    ),
    changesCard(c, m),
    usualCard(c, m),
    historyCard(c, m),
  ];
}
