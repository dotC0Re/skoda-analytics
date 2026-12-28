// The areas "Overview" and "Data quality" and the filter of the period (LOG-08).
// `c` is the context of one rendering: texts (`t`, `tv` for a value of a fixed
// list, `tn` for a number), formats (`f`), the loaded content and the actions.

import { axis, rowTime } from "./format.js";
import { chartCard, plot, table, target } from "./chart.js";
import { h, note, state, tile } from "./dom.js";
import { energyCard, energyLine, energyMarks, energyTiles } from "./energy.js";
import { clock, dayName, otherUnit, socText, timeText } from "./parts.js";
import { changeCard } from "./vehicle.js";

// ------------------------------------------------------------------- filter

export function filters(c) {
  const p = c.period;
  return h(
    "div",
    { class: "filters" },
    h(
      "div",
      { class: "seg", role: "group", "aria-label": c.t("filter.label") },
      ["week", "month", "year"].map((g) =>
        h(
          "button",
          {
            "data-id": `g-${g}`,
            "aria-pressed": String(c.granularity === g),
            onclick: () => c.setGranularity(g),
          },
          c.tv("granularity", g),
        ),
      ),
    ),
    h(
      "div",
      { class: "nav" },
      h(
        "button",
        {
          class: "step",
          "data-id": "earlier",
          "aria-label": c.t("filter.earlier"),
          disabled: !p?.earlier,
          onclick: () => c.setDate(p.earlier),
        },
        "‹",
      ),
      h(
        "span",
        { class: "period", "aria-live": "polite" },
        p ? c.f.period(p.granularity, p.start, p.end) : "",
      ),
      h(
        "button",
        {
          class: "step",
          "data-id": "later",
          "aria-label": c.t("filter.later"),
          disabled: !p?.later,
          onclick: () => c.setDate(p.later),
        },
        "›",
      ),
    ),
  );
}

// ----------------------------------------------------------------- overview

export function overview(c) {
  const [data] = c.pages;
  const { current, previous, last_trip: last } = data;
  const unit = c.period.unit;
  const km = (v) => (v === null ? "–" : c.f.distance(v, unit));
  const found = current.detected_sections;
  const driven = current.known_distance - current.unexplained_distance;
  const date = last ? c.f.iso(last.start.hi) : null;
  const before = c.tv("previous", c.period.granularity);
  return [
    changeCard(c, data.change),
    h(
      "div",
      { class: "tiles" },
      tile(
        c.t("tile.known"),
        km(current.known_distance),
        "",
        [
          previous.known_distance === null
            ? c.t("tile.before_none", { period: before })
            : c.t("tile.before", { period: before, value: km(previous.known_distance) }),
        ],
      ),
      tile(
        c.t("tile.unexplained"),
        km(current.unexplained_distance),
        "",
        [
          current.unexplained_distance === null
            ? c.t("no_data")
            : current.unexplained_distance
              ? c.t("tile.unassigned")
              : c.t("tile.all_assigned"),
        ],
      ),
      tile(
        c.t("tile.trips"),
        found === null ? "–" : c.f.number(found),
        "",
        [
          found
            ? c.t("tile.average", { distance: c.f.distance(Math.round(driven / found), unit) })
            : c.t(found === null ? "no_data" : "trips.none"),
        ],
      ),
      tile(
        c.t("tile.charges"),
        c.f.number(data.charges),
        "",
        [c.t("tile.at_wallbox", { count: c.f.number(data.charges_wallbox) })],
      ),
    ),
    otherUnit(c),
    energyTiles(c, data),
    chart(c, data.bars, unit),
    h(
      "div",
      { class: "two" },
      h(
        "section",
        { class: "card" },
        h("h2", {}, c.t("last_trip")),
        last
          ? [
              h(
                "p",
                {},
                h("b", {}, c.f.distance(last.distance, unit)),
                `, ${dayName(c, date, { day: "numeric", month: "long" })}, `,
                timeText(c, rowTime(last), date),
              ),
              note(
                [
                  energyLine(c, last.energy),
                  ...energyMarks(c, last.energy),
                  socText(c, last),
                  last.state === "provisional" ? c.tv("state", last.state) : "",
                ]
                  .filter(Boolean)
                  .join(" · "),
              ),
            ]
          : note(c.t("trips.none")),
      ),
      h(
        "section",
        { class: "card" },
        h("h2", {}, c.t("recording_title")),
        recording(c),
        h(
          "button",
          {
            class: "link",
            "data-id": "details",
            "aria-label": `${c.t("details")}: ${c.t("recording_title")}`,
            onclick: () => c.go("quality"),
          },
          c.t("details"),
        ),
      ),
    ),
  ];
}

const RECORDING = {
  recording: "good",
  backup_paused: "info",
  degraded: "warn",
  error: "bad",
};

function recording(c) {
  const live = c.live;
  if (!live?.loaded) return state("bad", c.tv("error", "not_loaded"));
  const value =
    live.paused && live.recording !== "error" ? "backup_paused" : live.recording;
  return state(RECORDING[value] || "info", c.tv("recording", value));
}

function chart(c, bars, unit) {
  const yearly = c.period.granularity === "year";
  const today = c.f.iso(c.now());
  const name = (b) =>
    c.f.day(
      b.date,
      yearly
        ? { month: "long", year: "numeric" }
        : { weekday: "long", day: "numeric", month: "long" },
    );
  const value = (b) =>
    b.distance === null ? c.t("no_data") : c.f.distance(b.distance, unit);
  return chartCard(c, {
    id: "bars",
    title: c.t(yearly ? "chart.per_month" : "chart.per_day"),
    sub: unit || "km",
    table: () =>
      table(
        [c.t(yearly ? "chart.month" : "chart.day"), c.t("chart.distance")],
        bars.filter((b) => b.date <= today).map((b) => [name(b), value(b)]),
      ),
    svg: () => barChart(c, bars, today, name, value),
  });
}

function barChart(c, bars, today, name, value) {
  const left = 44;
  const { svg, y, width: W, height: H, base } = plot(c, {
    label: c.t("chart.label"),
    left,
    axis: axis(bars.map((b) => b.distance)),
  });
  const slot = (W - left) / bars.length;
  const width = Math.min(24, slot * 0.68);
  const best = bars.reduce((m, b, i) => (b.distance > (bars[m].distance ?? 0) ? i : m), 0);
  const every = bars.length > 12 ? (c.small ? 5 : 2) : 1;
  const label =
    c.period.granularity === "year"
      ? { month: c.small ? "narrow" : "short" }
      : c.period.granularity === "week"
        ? { weekday: "short" }
        : { day: "numeric" };
  bars.forEach((b, i) => {
    const x = left + slot * i + (slot - width) / 2;
    if (b.distance) {
      const top = y(b.distance);
      const r = Math.min(4, base - top);
      svg.append(
        h("path", {
          d: `M${x} ${base}V${top + r}Q${x} ${top} ${x + r} ${top}H${x + width - r}Q${x + width} ${top} ${x + width} ${top + r}V${base}Z`,
          style: "fill:var(--trip)",
        }),
      );
      if (i === best) {
        svg.append(
          h(
            "text",
            { class: "best", x: x + width / 2, y: top - 6, "text-anchor": "middle" },
            c.f.number(b.distance),
          ),
        );
      }
    }
    if (i % every === 0) {
      svg.append(
        h(
          "text",
          { x: x + width / 2, y: H - 6, "text-anchor": "middle" },
          c.f.day(b.date, label),
        ),
      );
    }
    if (b.date <= today) {
      const place = { x: left + slot * i, width: slot, height: base };
      svg.append(target(c, `bar-${b.date}`, place, value(b), name(b)));
    }
  });
  return svg;
}

// ------------------------------------------------------------- data quality

const SOURCE = { ok: "good", stale: "warn", unavailable: "bad", unbound: "bad" };
const WALLBOX = { online: "good", offline: "warn", unknown: "info" };
const VIEW = { current: "good", outdated: "warn", rebuilding: "info", failed: "bad" };
const FINDING = { quarantined: "info", resolved: "good", conflict: "warn" };
const RATES = ["recall", "precision", "start_inside", "end_inside"];

export function quality(c) {
  const [data] = c.pages;
  const db = data.database.data;
  const today = c.f.iso(c.now());
  const when = (at) => clock(c, at, today);
  const missing = data.database.reason
    ? note(c.tv("error", data.database.reason))
    : null;
  const view = c.live?.view ?? data.live.view;
  const found = [
    ...data.issues.map((key) => state("warn", c.issue(key))),
    ...(db?.findings ?? []).map((f) =>
      state(
        FINDING[f.state],
        `${c.f.number(f.count)} × ${c.tv("finding", f.kind)}`,
        [
          c.tv("finding_state", f.state),
          f.installation ? c.t("quality.wallbox") : "",
          f.newest === null ? "" : when(f.newest),
        ]
          .filter(Boolean)
          .join(" · "),
      ),
    ),
    db?.unassigned_sessions
      ? state("info", c.tn("unassigned_sessions", db.unassigned_sessions))
      : null,
  ].filter(Boolean);
  return [
    h(
      "div",
      { class: "two" },
      h(
        "section",
        { class: "card" },
        h("h2", {}, c.t("quality.sources")),
        recording(c),
        state(
          SOURCE[data.source],
          c.tv("vehicle", data.source),
          data.report_age === null
            ? ""
            : c.t("quality.last_report", {
                time: when(c.loadedAt - data.report_age * 1_000_000),
              }),
        ),
        data.wallbox
          ? state(WALLBOX[data.wallbox], c.tv("wallbox", data.wallbox))
          : null,
        view
          ? state(
              VIEW[view],
              c.tv("view", view),
              db?.published_at
                ? c.t("quality.published", { time: when(db.published_at) })
                : "",
            )
          : null,
      ),
      h(
        "section",
        { class: "card" },
        h("h2", {}, c.t("quality.findings")),
        found.length ? found : missing ? null : state("good", c.t("quality.none")),
        missing,
      ),
    ),
    energyCard(c, data.energy, missing?.cloneNode(true)),
    h(
      "section",
      { class: "card" },
      h("h2", {}, c.t("quality.comparison")),
      db
        ? note(
            db.last_import === null
              ? c.t("quality.no_import")
              : c.t("quality.last_import", {
                  date: c.f.day(c.f.iso(db.last_import), {
                    day: "numeric",
                    month: "long",
                    year: "numeric",
                  }),
                }),
          )
        : missing?.cloneNode(true),
      db?.rates
        ? h(
            "table",
            {},
            h(
              "tbody",
              {},
              RATES.map((name) =>
                h(
                  "tr",
                  {},
                  h("td", {}, c.tv("rate", name)),
                  h(
                    "td",
                    { class: "n" },
                    h(
                      "b",
                      {},
                      db.rates[name] === null ? "–" : c.f.percent(db.rates[name]),
                    ),
                  ),
                ),
              ),
            ),
          )
        : db && db.last_import !== null
          ? note(c.t("quality.no_rates"))
          : null,
    ),
  ];
}
