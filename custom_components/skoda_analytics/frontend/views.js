// The four areas as elements (LOG-08). `c` is the context of one rendering:
// texts (`t`, `tv` for a value of a fixed list, `tn` for a number), formats
// (`f`), the loaded content and the actions of the page.

import { axis, boundTime, hourTicks, rowTime, spans } from "./format.js";
import { h, note, state, tag } from "./dom.js";
import {
  chargeEnergy,
  energyCard,
  energyLine,
  energyMarks,
  energyState,
  energyTiles,
  tripEnergy,
} from "./energy.js";

/** Today, yesterday or the date. */
function dayName(c, date, options) {
  const now = c.now();
  if (date === c.f.iso(now)) return c.t("day.today");
  if (date === c.f.iso(now - 86_400_000_000)) return c.t("day.yesterday");
  return c.f.day(date, options);
}

/** A time, with its date unless it lies on the given day. */
function clock(c, at, date) {
  const own = c.f.iso(at);
  const time = c.f.time(at);
  return own === date
    ? time
    : `${c.f.day(own, { day: "numeric", month: "short" })}, ${time}`;
}

function timeText(c, value, date) {
  const start = value.start === undefined ? "" : clock(c, value.start, date);
  const end =
    value.end === undefined
      ? ""
      : clock(c, value.end, value.start === undefined ? date : c.f.iso(value.start));
  if (value.form === "unknown") return c.t("time.unknown");
  const both = value.form === "range" && start !== end;
  const plain = both ? `${start} – ${end}` : start || end;
  const time = value.approx ? c.t("time.approx", { time: plain }) : plain;
  return ["range", "at"].includes(value.form)
    ? time
    : c.tv("time", value.form, { time });
}

/** An expandable row; it stays open by its key across a refresh. */
function row(c, key, cells, details) {
  const open = c.open.has(key);
  return [
    h(
      "button",
      {
        class: "row",
        "data-id": key,
        "aria-expanded": String(open),
        onclick: () => c.toggle(key),
      },
      cells,
      h("span", { class: "chev", "aria-hidden": "true" }, "›"),
    ),
    open
      ? h(
          "dl",
          {},
          details
            .filter(([, value]) => value)
            .map(([name, value]) => [h("dt", {}, name), h("dd", {}, value)]),
        )
      : null,
  ];
}

function socText(c, item) {
  if (item.soc_start === null && item.soc_end === null) return "";
  const p = (v) => (v === null ? "?" : c.f.percent(v / 100));
  return c.t("battery", { from: p(item.soc_start), to: p(item.soc_end) });
}

const bound = (c, item, side, date) =>
  `${timeText(c, boundTime(item[side]), date)}${
    item[side].basis ? ` · ${c.tv("basis", item[side].basis)}` : ""
  }`;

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

const otherUnit = (c) =>
  c.period?.other_unit
    ? note(c.tn("other_unit", c.period.other_unit))
    : null;

// ----------------------------------------------------------------- overview

export function overview(c) {
  const [data] = c.pages;
  const { current, previous, last_trip: last } = data;
  const unit = c.period.unit;
  const km = (v) => (v === null ? "–" : c.f.distance(v, unit));
  const tile = (label, value, detail) =>
    h(
      "div",
      { class: "card tile" },
      h("div", { class: "l" }, label),
      h("div", { class: "v" }, value),
      h("div", { class: "d" }, detail),
    );
  const found = current.detected_sections;
  const driven = current.known_distance - current.unexplained_distance;
  const date = last ? c.f.iso(last.start.hi) : null;
  return [
    h(
      "div",
      { class: "tiles" },
      tile(
        c.t("tile.known"),
        km(current.known_distance),
        previous.known_distance === null
          ? c.t("tile.before_none")
          : c.t("tile.before", { distance: km(previous.known_distance) }),
      ),
      tile(
        c.t("tile.unexplained"),
        km(current.unexplained_distance),
        current.unexplained_distance === null
          ? c.t("no_data")
          : current.unexplained_distance
            ? c.t("tile.unassigned")
            : c.t("tile.all_assigned"),
      ),
      tile(
        c.t("tile.trips"),
        found === null ? "–" : c.f.number(found),
        found
          ? c.t("tile.average", { distance: c.f.distance(Math.round(driven / found), unit) })
          : c.t(found === null ? "no_data" : "trips.none"),
      ),
      tile(
        c.t("tile.charges"),
        c.f.number(data.charges),
        c.t("tile.at_wallbox", { count: c.f.number(data.charges_wallbox) }),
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
          { class: "link", "data-id": "details", onclick: () => c.go("quality") },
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
  const card = h(
    "section",
    { class: "card" },
    h(
      "div",
      { class: "head" },
      h(
        "div",
        {},
        h("h2", {}, c.t(yearly ? "chart.per_month" : "chart.per_day")),
        h("p", { class: "sub" }, unit || "km"),
      ),
      h(
        "button",
        { class: "link", "data-id": "table", onclick: () => c.toggleTable() },
        c.t(c.table ? "chart.as_chart" : "chart.as_table"),
      ),
    ),
  );
  const past = bars.filter((b) => b.date <= today);
  if (c.table) {
    card.append(
      h(
        "div",
        { class: "scroll" },
        h(
          "table",
          {},
          h(
            "thead",
            {},
            h(
              "tr",
              {},
              h("th", { scope: "col" }, c.t(yearly ? "chart.month" : "chart.day")),
              h("th", { scope: "col", class: "n" }, c.t("chart.distance")),
            ),
          ),
          h(
            "tbody",
            {},
            past.map((b) =>
              h("tr", {}, h("td", {}, name(b)), h("td", { class: "n" }, value(b))),
            ),
          ),
        ),
      ),
    );
    return card;
  }
  const W = c.small ? 380 : 960;
  const H = 210;
  const left = 44;
  const base = H - 24;
  const { step, max } = axis(bars.map((b) => b.distance));
  const y = (v) => base - (v / max) * (H - 40);
  const slot = (W - left) / bars.length;
  const width = Math.min(24, slot * 0.68);
  const svg = h("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "group",
    "aria-label": c.t("chart.label"),
  });
  for (let v = 0; v <= max; v += step) {
    svg.append(
      h("line", {
        x1: left,
        x2: W,
        y1: y(v),
        y2: y(v),
        style: `stroke:var(${v ? "--grid" : "--ink2"})`,
      }),
      h("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, c.f.number(v)),
    );
  }
  const best = bars.reduce((m, b, i) => (b.distance > (bars[m].distance ?? 0) ? i : m), 0);
  const every = bars.length > 12 ? (c.small ? 5 : 2) : 1;
  const label = yearly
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
      const show = (event) => c.tip(event.currentTarget, value(b), name(b));
      svg.append(
        h("rect", {
          x: left + slot * i,
          y: 0,
          width: slot,
          height: base,
          fill: "transparent",
          tabindex: 0,
          role: "img",
          "data-id": `bar-${b.date}`,
          "aria-label": `${name(b)}: ${value(b)}`,
          onpointerenter: show,
          onpointerleave: () => c.tip(null),
          onfocus: show,
          onblur: () => c.tip(null),
        }),
      );
    }
  });
  card.append(svg);
  return card;
}

// -------------------------------------------------------------------- trips

const TRIP_TAGS = ["coverage_gap", "charging_conflict"];
const color = (item) =>
  item.type === "charge" ? "charge" : item.class === "unallocated" ? "other" : "trip";

function strip(c, day, published) {
  const length = day.end - day.start;
  const left = (at) => ((at - day.start) / length) * 100;
  return [
    h(
      "div",
      { class: "track", "aria-hidden": "true" },
      day.strip.map((item) =>
        spans(item, published, day.start, day.end).map((s) =>
          h("i", {
            class: `${color(item)}${s.sure ? "" : " maybe"}`,
            style: `left:${left(s.from)}%;width:${((s.to - s.from) / length) * 100}%`,
          }),
        ),
      ),
    ),
    h(
      "div",
      { class: "hours", "aria-hidden": "true" },
      hourTicks(day.start, day.end, c.f.hour).map((tick) =>
        h(
          "span",
          { style: `left:${tick.at * 100}%` },
          tick.hour === 24 ? c.t("hours_end") : String(tick.hour),
        ),
      ),
    ),
  ];
}

const notes = (c, item) =>
  item.marks.map((mark) => c.tv("mark", mark)).join(", ");

function tripRow(c, trip, date, unit) {
  const tags = [
    trip.class === "candidate_trip" ? null : c.tv("class", trip.class),
    ["open", "provisional"].includes(trip.state) ? c.tv("state", trip.state) : null,
    ...trip.marks.filter((m) => TRIP_TAGS.includes(m)).map((m) => c.tv("mark", m)),
    ...energyMarks(c, trip.energy),
  ].filter(Boolean);
  return row(
    c,
    trip.key,
    [
      h(
        "span",
        {},
        h("b", {}, timeText(c, rowTime(trip), date)),
        tags.length ? h("span", { class: "tags" }, tags.map(tag)) : null,
      ),
      h("b", {}, c.f.distance(trip.distance, unit)),
      h(
        "span",
        { class: "s opt" },
        trip.energy ? h("span", { class: "e" }, energyLine(c, trip.energy)) : null,
        socText(c, trip),
      ),
    ],
    [
      [c.t("trips.departure"), bound(c, trip, "start", date)],
      [c.t("trips.arrival"), bound(c, trip, "end", date)],
      [
        c.t("trips.distance"),
        c.t("trips.accuracy", {
          distance: c.f.distance(trip.distance, unit),
          accuracy: c.f.distance(1, unit),
        }),
      ],
      ...tripEnergy(c, trip),
      [c.t("source_title"), c.tv("source", trip.source)],
      [c.t("status_title"), c.tv("state", trip.state)],
      [c.t("notes_title"), notes(c, trip)],
    ],
  );
}

const more = (c) =>
  c.pages.at(-1).cursor
    ? h(
        "button",
        { class: "more", "data-id": "more", onclick: () => c.loadMore() },
        c.t("load_more"),
      )
    : null;

const weekday = { weekday: "long", day: "numeric", month: "long" };

export function trips(c) {
  const days = c.pages.flatMap((p) => p.days);
  const unit = c.period.unit;
  const published = c.pages[0].published_at;
  const legend = (name, text) =>
    h("span", {}, h("i", { class: name }), text);
  return h(
    "section",
    { class: "card" },
    h(
      "div",
      { class: "legend" },
      legend("trip", c.t("legend.trip")),
      legend("trip maybe", c.t("legend.uncertain")),
      legend("charge", c.t("legend.charge")),
      days.some((d) => d.strip.some((s) => s.class === "unallocated"))
        ? legend("other", c.t("legend.unexplained"))
        : null,
    ),
    otherUnit(c),
    energyState(c, c.pages[0].energy_state),
    days.length
      ? days.map((day) =>
          h(
            "div",
            { class: "day" },
            h(
              "div",
              { class: "dayhead" },
              h("span", {}, c.f.day(day.date, weekday)),
              h(
                "span",
                {},
                day.distance === null
                  ? c.t("no_data")
                  : c.f.distance(day.distance, unit),
              ),
            ),
            strip(c, day, published),
            day.rows.map((trip) => tripRow(c, trip, day.date, unit)),
          ),
        )
      : note(c.t("trips.none")),
    more(c),
  );
}

// ----------------------------------------------------------------- charging

function chargeRow(c, charge, date) {
  const type = charge.charge_type ? c.tv("charge_type", charge.charge_type) : null;
  const tags = [
    charge.kind === "reported" ? null : c.tv("kind", charge.kind),
    charge.stop_count > 1 ? c.tn("stops", charge.stop_count) : null,
    charge.state === "open" ? c.tv("state", charge.state) : null,
    ...["mixed_type", "charging_conflict", "coverage_gap"]
      .filter((m) => charge.marks.includes(m))
      .map((m) => c.tv("mark", m)),
  ].filter(Boolean);
  const from = charge.soc_start;
  const to = charge.soc_end;
  return row(
    c,
    charge.key,
    [
      h(
        "span",
        {},
        h(
          "b",
          {},
          `${c.f.day(date, { weekday: "short", day: "numeric", month: "short" })}, `,
          timeText(c, rowTime(charge), date),
        ),
        h(
          "span",
          { class: "s", style: "display:block" },
          [c.tv("site", charge.site), type].filter(Boolean).join(" · "),
        ),
        tags.length ? h("span", { class: "tags" }, tags.map(tag)) : null,
      ),
      h(
        "span",
        {},
        h("b", {}, charge.soc_gain === null ? "" : `+${c.f.percent(charge.soc_gain / 100)}`),
        charge.energy
          ? h("span", { class: "s", style: "display:block" }, energyLine(c, charge.energy))
          : null,
      ),
      h(
        "span",
        { class: "opt" },
        h("span", { class: "s" }, socText(c, charge)),
        from !== null && to !== null && to >= from
          ? h(
              "span",
              { class: "soc", "aria-hidden": "true" },
              h("i", { class: "charge", style: `left:${from}%;width:${to - from}%` }),
            )
          : null,
      ),
    ],
    [
      [c.t("charging.start"), bound(c, charge, "start", date)],
      [c.t("charging.end"), bound(c, charge, "end", date)],
      [c.t("charging.site"), c.tv("site", charge.site)],
      [
        c.t("charging.power"),
        charge.peak_power_kw === null ? "" : c.f.power(charge.peak_power_kw),
      ],
      ...chargeEnergy(c, charge),
      [c.t("status_title"), c.tv("state", charge.state)],
      [c.t("notes_title"), notes(c, charge)],
    ],
  );
}

export function charges(c) {
  const days = c.pages.flatMap((p) => p.days);
  return h(
    "section",
    { class: "card" },
    h("div", { class: "head" }, h("h2", {}, c.t("charging.title"))),
    energyState(c, c.pages[0].energy_state),
    days.length
      ? days.flatMap((day) =>
          day.rows.map((charge) =>
            h("div", { class: "day" }, chargeRow(c, charge, day.date)),
          ),
        )
      : note(c.t("charging.none")),
    more(c),
  );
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
