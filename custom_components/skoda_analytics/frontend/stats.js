// The area "Statistics" (LOG-38 to LOG-42, LOG-44): figures of a period beside those of
// earlier years. Nothing is computed here: what can be compared, what is certain
// and what a mean contains is delivered. `c.stats` is what was chosen.

import { chartCard, plot, table, target } from "./chart.js";
import { h, note, tag, tile } from "./dom.js";
import { BASE_SPEED, between, energyState, named } from "./energy.js";
import { axis, MILE } from "./format.js";
import { editing, formOf, moment, row } from "./parts.js";

const KINDS = ["week", "month", "quarter", "season", "year", "all", "range"];
/** Into what a period is divided for the chart (LOG-38.4); a range is not. */
export const PARTS = {
  week: "day", month: "day", quarter: "month", season: "month", year: "month", all: "year",
};
const LENGTHS = ["short", "middle", "long"];
const LIMITS = [10, 50]; // km
const LONG = 50; // km (PAR-120)

// The two cards and groups of the list: nothing stands in both (LOG-41.1).
const READINGS = ["distance", "trips", "combined", "used", "total_consumption", "charged", "wallbox"];
const CONVERTED = "converted_consumption"; // to one speed (STA-13)
const MODEL = ["driving", "driving_consumption", CONVERTED, "standby"];
const FILTERED = ["distance", "trips", "driving", "driving_consumption", CONVERTED]; // STA-11.2
const COUNTS = ["trips", "combined"];
const LENGTHY = ["distance", "unexplained_distance"];
const RATIOS = ["total_consumption", "driving_consumption", CONVERTED];
const CHARGING = ["charged", "wallbox"];
const TILES = ["distance", "total_consumption", "used", "charged"];
const FILTERED_TILES = ["distance", "trips", "driving_consumption", "driving"];

const isEnergy = (name) => ![...COUNTS, ...LENGTHY].includes(name);
/** Whether a figure exists with this filter and state of the energy. */
const exists = (name, filter, energy) =>
  (!filter || FILTERED.includes(name)) && (energy === "ready" || !isEnergy(name));
/** The figure of the chart: the chosen one or the distance (LOG-40.1). */
export const figureOf = ({ figure, filter }, energy) =>
  exists(figure, filter, energy) ? figure : "distance";

/** The dates and the filter of both requests; one filter at most (D-98). */
export function requestOf(ask, today) {
  const { kind, date, to, filter } = ask;
  const [name, value] = filter.split(/:(.*)/);
  return {
    kind,
    date: date ?? today,
    ...(kind === "range" ? { to } : {}),
    ...(filter ? { [name]: value } : {}),
  };
}

// -------------------------------------------------------------------- names

const twoYears = (year) => `${year - 1}/${String(year % 100).padStart(2, "0")}`;
const isWinter = (period) => period.kind === "season" && period.first.slice(5, 7) === "12";

/** The year of a period so many years before (LOG-38.7). */
export function yearName(c, period, back = 0) {
  if (period.kind === "range") {
    return back ? c.tn("stats.back", back) : c.f.dates(period.first, period.last);
  }
  const year = period.year - back;
  return isWinter(period) ? twoYears(year) : String(year);
}

const SEASONS = { 12: "winter", 3: "spring", 6: "summer", 9: "autumn" };

export function periodName(c, period) {
  const { kind, first, last } = period;
  const year = yearName(c, period);
  if (kind === "week") {
    return c.t("stats.week_name", { week: c.f.week(first), dates: c.f.dates(first, last) });
  }
  if (kind === "month") return c.f.day(first, { month: "long", year: "numeric" });
  const month = Number(first.slice(5, 7));
  if (kind === "quarter") return c.t("stats.quarter_name", { quarter: (month + 2) / 3, year });
  if (kind === "season") {
    return c.t("stats.season_name", { season: c.tv("season", SEASONS[month]), year });
  }
  if (kind !== "all") return year;
  const [from, to] = [first.slice(0, 4), last.slice(0, 4)];
  return from === to ? from : `${from} – ${to}`;
}

/** The years of a mean, so many years before: "2024 and 2025", "5 years"; the
 *  number stands in a sentence or `alone`. */
function yearsName(c, period, backs, alone = false) {
  if (backs.length === 1) return yearName(c, period, backs[0]);
  if (backs.length > 2 || period.kind === "range") {
    const count = c.f.number(backs.length);
    return alone ? c.t("stats.of_years", { count }) : c.t("stats.years", { count });
  }
  const [b, a] = backs.map((back) => yearName(c, period, back));
  return c.t("stats.two_years", { a, b });
}

const partName = (c, period, part) =>
  part.kind === "year"
    ? String(part.year)
    : c.f.day(
        part.first,
        part.kind === "month"
          ? { month: "long" }
          : period.kind === "week"
            ? { weekday: "long" }
            : { day: "numeric", month: "long" },
      );

const capital = (text) => text.charAt(0).toLocaleUpperCase() + text.slice(1);
const cut = (p) => p.compared_until !== null && p.compared_until < p.end;
const until = (c, p) => c.t("stats.until", { time: moment(c, p.compared_until) });

// ------------------------------------------------------------------- values

/** A value of a figure; `bare` leaves out the unit where it stands beside. */
function amount(c, name, unit, value, bare = false) {
  // a mean of numbers is not a whole one
  if (COUNTS.includes(name)) return c.f.number(value, Number.isInteger(value) ? 0 : 1);
  const length = LENGTHY.includes(name);
  const far = length && value >= 100 ? Math.round(value) : value; // also of a mean
  if (bare) return length ? c.f.number(far, 1) : c.f.tenth(value);
  if (length) return firm(c.f.distance(far, unit));
  return firm(RATIOS.includes(name) ? c.f.consumption(value) : c.f.energy(value));
}
/** A number stays on one line with its unit. */
const firm = (text) => text.replace(" ", "\u00a0");

/** For a driver every row of the logbook counts, not only single trips (STA-11.2). */
const figureName = (c, name, filter) =>
  name === "trips" && filter?.driver
    ? c.tv("area", "trips")
    : c.tv("stats_figure", name, { speed: baseSpeed(c) });
const baseSpeed = (c) => c.f.speed(BASE_SPEED, c.pages[0].unit);
const longWay = (c) => c.f.length(LONG, c.pages[0].unit);

const unitOf = (name, unit) => {
  if (COUNTS.includes(name)) return "";
  if (LENGTHY.includes(name)) return unit || "km";
  return RATIOS.includes(name) ? "kWh/100 km" : "kWh";
};

const OWN_REASONS = [
  "before_records", "after_records", "other_unit", "boundary", "unassigned", "no_value",
  "coverage", "no_counterpart", "other_source", "no_evidence", "too_short", "no_charge",
  "no_energy", "no_long_trip", "not_convertible",
];
const reasonText = (c, reason) =>
  OWN_REASONS.includes(reason)
    ? named(c, "stats_reason", reason, { distance: longWay(c) })
    : named(c, "energy_reason", reason);

/** Why a side is not compared, or why it has no value; "" if neither. */
function why(c, side) {
  const { obstacle = null, reason, value } = side;
  if (obstacle !== null && obstacle !== "no_value") return reasonText(c, obstacle);
  if (value === null) return reasonText(c, reason ?? "no_value");
  // the car only stood: it is the odometer that says nothing (STA-09.1)
  return obstacle ? reasonText(c, reason ?? "no_evidence") : "";
}

/** For which part there is energy, unless it is written as 100% (LOG-39.8). */
function shareText(c, name, q) {
  if (q.value === null) return "";
  if (q.without) return c.tn("energy.charges_without", q.without);
  if (q.share === null || c.f.percent(q.share) === c.f.percent(1)) return "";
  const share = c.f.percent(q.share);
  if (name === CONVERTED) return c.t("stats.of_long_trips", { share });
  return name === "standby" ? c.t("energy.of_parking", { share }) : c.t("energy.of_distance", { share });
}

const rangeText = (c, name, unit, q, bare = false) =>
  COUNTS.includes(name)
    ? ""
    : between(
        c,
        q,
        (v) => amount(c, name, unit, v, bare),
        (v) => amount(c, name, unit, v, true),
      );

/** Value, range, share and reason of one side, as far as there are any. */
function side(c, name, unit, q, bare = false) {
  const value = q.value === null ? "–" : amount(c, name, unit, q.value, bare);
  return [value, rangeText(c, name, unit, q, bare), shareText(c, name, q), why(c, q)].filter(Boolean);
}

/** "+12%", or "+40 km" if nothing can be divided by. */
function differenceText(c, name, unit, { value, relative }) {
  if (relative !== null) return c.f.signed(relative);
  const text = amount(c, name, unit, Math.abs(value));
  if (text === amount(c, name, unit, 0)) return text;
  return (value > 0 ? "+" : "-") + text;
}

/** LOG-39.3: numbers of trips have no range; 0 against 0 is no doubt. */
const isUnsure = (name, d) =>
  !d.certain && !COUNTS.includes(name) && !(d.lo === 0 && d.hi === 0);

const line = (c, text, unsure) =>
  unsure ? h("div", { class: "d" }, text, " ", tag(c.t("stats.uncertain"))) : text;

const tooEarly = (q) => q?.obstacle === "before_records";

/** Nothing to compare with: true for every figure, so it stands once (LOG-39.4). */
function recordsNote(c, { period, comparisons }) {
  const all = Object.values(comparisons ?? {});
  if (!all.some((x) => tooEarly(x.current) || tooEarly(x.previous))) return null;
  const some = all.some((x) => tooEarly(x.previous) && x.previous.value !== null);
  const year = capital(yearName(c, period, 1));
  return note(c.t(some ? "stats.records_partly" : "stats.records_none", { year }));
}

/**
 * The differences of a figure to the year before and to the mean, or why there
 * is none (LOG-39.2 to 39.5). `own` is the value that stands above them.
 */
function differences(c, name, { unit, period, comparisons }, own, whole = true) {
  const of = comparisons?.[name];
  if (!of) return [];
  const short = (value) => amount(c, name, unit, value, RATIOS.includes(name));
  const { current, previous, mean } = of;
  if (tooEarly(current) || tooEarly(previous)) return []; // said once above
  if (current.obstacle !== null) {
    if (own === null && current.obstacle === "no_value") return []; // said there
    return [c.t("stats.no_comparison", { reason: why(c, current) })];
  }
  const differs =
    own !== null && amount(c, name, unit, own) !== amount(c, name, unit, current.value);
  const to = (d, q, backs) => {
    const words = {
      difference: differenceText(c, name, unit, d),
      value: short(q.value),
      count: c.f.number(backs[0]),
      year: yearsName(c, period, backs),
      years: yearsName(c, period, backs),
    };
    let text;
    if (backs.length > 1) text = c.t("stats.to_mean", words);
    else if (period.kind !== "range") text = c.t("stats.to", words);
    else if (backs[0] === 1) text = c.t("stats.to_before", words);
    else text = c.t("stats.to_back", words);
    const start = differs ? `${amount(c, name, unit, current.value)} · ` : "";
    return line(c, start + text, isUnsure(name, d));
  };
  const first = of.to_previous
    ? to(of.to_previous, previous, [1])
    : `${capital(yearName(c, period, 1))}: ${why(c, previous)}`;
  if (!whole) return [first];
  const backs = mean?.years.map((year) => period.year - year) ?? [];
  if (!backs.length) return [first, c.t("stats.no_year")];
  if (backs.length === 1 && backs[0] === 1) return [first];
  return [first, to(of.to_mean, mean, backs)];
}

/** The earlier years of a period without figures yet (LOG-38.11). */
function earlier(c, name, { unit, period, comparisons }) {
  const { previous, mean } = comparisons?.[name] ?? {};
  const backs = mean?.years.map((year) => period.year - year) ?? [];
  const value = (q) => amount(c, name, unit, q.value);
  const one = (back, q) => `${capital(yearName(c, period, back))}: ${value(q)}`;
  let further = "";
  if (backs.length > 1) {
    further = `${c.t("stats.mean_of", { years: yearsName(c, period, backs) })}: ${value(mean)}`;
  } else if (backs[0] > 1) further = one(backs[0], mean);
  return [previous && previous.obstacle === null ? one(1, previous) : "", further];
}

// ------------------------------------------------------------------- filter

const option = (value, text, chosen) => h("option", { value, selected: value === chosen }, text);

/** The drivers as in the area "Entries": active ones first (LOG-42.3). */
const inOrder = (drivers) => [...drivers].sort((a, b) => Number(b.active) - Number(a.active));

function lengthName(c, length, unit) {
  const [lo, hi] = LIMITS.map((km) => (unit === "mi" ? km / MILE : km));
  const [from, to] = [lo, hi].map((v) => c.f.distance(v, unit));
  if (length === "short") return c.t("stats.below", { to: from });
  if (length === "long") return c.t("stats.above", { from: to });
  return c.t("stats.between", { from: c.f.number(lo, 1), to });
}

/** Period and filter; `period` is null until there is an answer. */
export function choice(c) {
  const { ask } = c.stats;
  const period = c.period;
  const entering = formOf(c, null, ["range"]);
  const kind = entering ? "range" : ask.kind;
  const step = (id, text, sign) => {
    const day = period?.kind === ask.kind ? period[id] : null; // not of the kind before
    return h(
      "button",
      {
        class: "step",
        "data-id": id,
        "aria-label": text,
        disabled: !day,
        onclick: () => c.stats.set({ date: day }),
      },
      sign,
    );
  };
  const steps = !["all", "range"].includes(ask.kind);
  const drivers = inOrder(c.drivers);
  return [
    h(
      "div",
      { class: "filters" },
      h(
        "select",
        {
          "data-id": "stats-kind",
          "aria-label": c.t("filter.label"),
          onchange: ({ target: { value } }) =>
            value === "range"
              ? c.edit("range", null)
              : c.stats.set({ kind: value, date: null, to: null }),
        },
        KINDS.map((k) => option(k, c.tv("stats_kind", k), kind)),
      ),
      h(
        "div",
        { class: "nav" },
        steps ? step("earlier", c.t("filter.earlier"), "‹") : null,
        h("span", { class: "period", "aria-live": "polite" }, period ? periodName(c, period) : ""),
        steps ? step("later", c.t("filter.later"), "›") : null,
      ),
      ask.kind === "range"
        ? editing(c, "range", { first: ask.date, last: ask.to }, c.t("entry.change"))
        : null,
      h(
        "select",
        {
          "data-id": "stats-filter",
          "aria-label": c.t("stats.filter"),
          onchange: ({ target: { value } }) => c.stats.set({ filter: value }),
        },
        option("", c.t("entry.all_trips"), ask.filter),
        drivers.map((d) =>
          option(
            `driver:${d.driver}`,
            d.active ? d.name : `${d.name} (${c.t("entry.inactive")})`,
            ask.filter,
          ),
        ),
        drivers.length || ask.filter === "driver:open" ? option("driver:open", c.t("entry.without"), ask.filter) : null,
        LENGTHS.map((l) => option(`length:${l}`, lengthName(c, l, c.pages?.[0].unit), ask.filter)),
      ),
    ),
    entering,
  ];
}

// --------------------------------------------------------------------- area

export function statistics(c) {
  const [data, parts] = c.pages;
  const { period, unit, figures, unassigned } = data;
  const ready = data.energy_state === "ready";
  const filtered = data.filter !== null;
  const shown = (names) => names.filter((n) => exists(n, filtered, data.energy_state));
  const cards = [
    card(c, "readings", shown(READINGS), data),
    card(c, "model", shown(MODEL), data),
  ];
  return [
    recordsNote(c, data) ??
      (data.comparisons && cut(period) ? note(until(c, period)) : null),
    unassigned && c.f.number(unassigned, 1) !== c.f.number(0)
      ? note(c.t("stats.unassignable", { distance: c.f.distance(unassigned, unit) }))
      : null,
    h(
      "div",
      { class: "tiles" },
      shown(filtered ? FILTERED_TILES : TILES).map((name) => figureTile(c, name, data)),
    ),
    ready
      ? null
      : h("section", { class: "card" }, h("h2", {}, c.t("energy.title")), energyState(c, data.energy_state)),
    parts ? chart(c, parts, data) : null,
    h("div", { class: "two" }, cards),
    figures && !filtered ? h("div", { class: "two" }, groups(c, data)) : null,
    ready
      ? note(
          `${c.t("stats.capacity")} · ${c.t("stats.versions", {
            evaluation: data.versions.evaluation ?? "–",
            energy: data.versions.energy ?? "–",
          })}`,
        )
      : null,
  ];
}

function figureTile(c, name, data) {
  const { unit, figures, filter } = data;
  const q = figures?.[name];
  const none = !q || q.value === null;
  const modelled = filter && MODEL.includes(name) ? c.t("stats.model") : "";
  const lines = q
    ? [
        modelled,
        COUNTS.includes(name)
          ? ""
          : between(c, q, (v) => amount(c, name, unit, v, true)),
        none ? why(c, q) : "",
        shareText(c, name, q),
        ...differences(c, name, data, q.value),
      ]
    : [modelled, c.t("stats.no_data_yet"), ...earlier(c, name, data)];
  return tile(
    figureName(c, name, filter),
    none ? "–" : amount(c, name, unit, q.value, true),
    none ? "" : unitOf(name, unit),
    lines,
  );
}

// -------------------------------------------------------------------- chart

/**
 * What the chart draws of a part (LOG-40.3 to 40.7): null for what is missing or
 * cannot be compared.
 */
export function bars(part) {
  const { figure, current, previous, mean } = part;
  const all = part.kind === "year";
  const fair = !all && (figure === null || current.obstacle === null);
  const now = figure && !all && cut(part) ? current : figure;
  return {
    now,
    before: fair && previous?.obstacle === null ? previous.value : null,
    mean: fair && part.kind !== "day" ? (mean?.value ?? null) : null,
  };
}

/** The cells of a part: lines of text, the same for table and bar (LOG-40.9). */
function cells(c, name, unit, period, part) {
  const { now } = bars(part);
  const all = part.kind === "year";
  // the unit of a consumption is too long for a column: it stands above
  const of = (q) => side(c, name, unit, q, RATIOS.includes(name));
  const title = [partName(c, period, part)];
  if (all && part.state === "running") {
    title[0] = c.t("stats.so_far", { year: title[0] });
  } else if (!all && cut(part)) title.push(until(c, part));
  const own = now ? of(now) : ["–", c.t("stats.no_data_yet")];
  if (all) return [title, own];
  // a value can be there although it is not compared
  if (now && now !== part.current && !why(c, now)) own.push(why(c, part.current));
  const d = part.to_previous;
  const difference = d
    ? [differenceText(c, name, unit, d), isUnsure(name, d) ? c.t("stats.uncertain") : ""]
    : ["–"];
  const found = [title, own, of(part.previous), difference];
  if (part.kind !== "day") {
    const backs = part.mean?.years.map((year) => part.year - year);
    found.push(
      backs ? [...of(part.mean), yearsName(c, period, backs, true)] : ["–", c.t("stats.no_year")],
    );
  }
  return found.map((lines) => lines.filter(Boolean));
}

function chart(c, { figure: name, parts }, { unit, period, filter, energy_state: energy }) {
  const all = period.kind === "all";
  const text = figureName(c, name, filter);
  const heads = [
    { day: c.t("chart.day"), month: c.t("chart.month"), year: c.tv("granularity", "year") }[
      parts[0].kind
    ],
    all ? text : yearName(c, period),
  ];
  if (!all) heads.push(yearName(c, period, 1), c.t("stats.difference"));
  if (!all && parts[0].kind !== "day") heads.push(c.t("stats.mean"));
  const rows = parts.map((part) => cells(c, name, unit, period, part));
  const readings = READINGS.includes(name);
  const days = parts[0].kind === "day";
  const group = (label, names) => {
    const offered = names.filter((n) => exists(n, filter, energy));
    return offered.length
      ? h("optgroup", { label }, offered.map((n) => option(n, figureName(c, n, filter), name)))
      : null;
  };
  const cell = ([value, ...more]) => [value, more.map((text) => h("div", { class: "sub" }, text))];
  const titles = { day: c.t("stats.day"), month: c.t("stats.month"), year: c.t("stats.year") };
  return chartCard(c, {
    id: "stats",
    title: titles[parts[0].kind],
    sub: [
      unitOf(name, unit),
      c.t(readings ? "stats.readings" : "stats.model"),
      days && ["used", "total_consumption"].includes(name) ? c.t("stats.divided") : "",
    ]
      .filter(Boolean)
      .join(" · "),
    tools: h(
      "div",
      { class: "tools" },
      h(
        "select",
        {
          "data-id": "stats-figure",
          "aria-label": c.t("stats.figure"),
          onchange: ({ target: { value } }) => c.stats.set({ figure: value }),
        },
        group(c.t("stats.readings"), READINGS),
        group(c.t("stats.model"), MODEL),
      ),
    ),
    table: () => table(heads, rows.map((r) => r.map(cell))),
    svg: () => drawing(c, name, text, parts, period, heads, rows),
  });
}

function drawing(c, name, text, parts, period, heads, rows) {
  const drawn = parts.map(bars);
  const color = CHARGING.includes(name) ? "charge" : "trip";
  const all = period.kind === "all";
  const left = 48;
  const { svg, y, width: W, height: H, base } = plot(c, {
    label: c.t("stats.chart_label", { figure: text }),
    left,
    axis: axis(drawn.flatMap((d) => [d.now?.value, d.before, d.mean])),
  });
  const slot = (W - left) / parts.length;
  const gap = c.small ? 1.5 : 2;
  const width = Math.min(all ? 24 : 20, (slot * 0.8 - gap) / (all ? 1 : 2));
  const kind = parts[0].kind;
  const label = {
    day: period.kind === "week" ? { weekday: "short" } : { day: "numeric" },
    month: { month: c.small && parts.length > 6 ? "narrow" : "short" },
    year: { year: "numeric" },
  }[kind];
  const many = { day: parts.length > 12 ? (c.small ? 5 : 2) : 1, month: 1 };
  const every = many[kind] ?? Math.ceil(34 / slot);
  const bar = (x, value, of) => {
    if (value === null || value === undefined) return;
    const height = base - y(value);
    const r = Math.min(4, width / 2, height);
    svg.append(
      height < 1 // 0 and what would be too low to see: a line on the axis
        ? h("rect", { x, y: base - 1, width, height: 2, style: `fill:var(--${of})` })
        : h("path", {
            d: `M${x} ${base}V${y(value) + r}q0 ${-r} ${r} ${-r}h${width - 2 * r}q${r} 0 ${r} ${r}V${base}Z`,
            style: `fill:var(--${of})`,
          }),
    );
  };
  drawn.forEach((d, i) => {
    const middle = left + slot * (i + 0.5);
    bar(middle - width - gap / 2, d.before, "other");
    bar(all ? middle - width / 2 : middle + gap / 2, d.now?.value, color);
    if (d.mean !== null) {
      const reach = Math.min(width + 4, slot / 2 - 1);
      const at = { x1: middle - reach, x2: middle + reach, y1: y(d.mean), y2: y(d.mean) };
      svg.append(h("line", { ...at, class: "mean" }));
    }
    if (i % every === 0) {
      svg.append(
        h(
          "text",
          { x: middle, y: H - 6, "text-anchor": "middle" },
          c.f.day(parts[i].first, label),
        ),
      );
    }
  });
  // the targets last, above all bars
  rows.forEach(([title, ...values], i) => {
    const lines = values.map((texts, k) => `${heads[k + 1]}: ${texts.join(" · ")}`);
    const place = { x: left + slot * i, width: slot, height: base };
    const spoken = `${title.join(" · ")}. ${lines.join(". ")}`;
    const [own, ...more] = title;
    svg.append(
      target(c, `stats-${parts[i].first}`, place, own, [...more, ...lines].join("\n"), spoken),
    );
  });
  const some = (values) => values.some((v) => v !== null);
  const legend = [
    some(drawn.map((d) => d.before)) ? [h("i", { class: "other" }), yearName(c, period, 1)] : null,
    !all && some(drawn.map((d) => d.now?.value ?? null))
      ? [h("i", { class: color }), yearName(c, period)]
      : null,
    some(drawn.map((d) => d.mean)) ? [h("i", { class: "mean" }), c.t("stats.earlier_mean")] : null,
  ].filter(Boolean);
  return [
    legend.length ? h("div", { class: "legend" }, legend.map((item) => h("span", {}, item))) : null,
    svg,
  ];
}

// ------------------------------------------------------------- all figures

/** One of the two cards of figures (LOG-41). */
function card(c, group, names, data) {
  if (!names.length) return null;
  const { period, figures, charges, comparisons } = data;
  const readings = group === "readings";
  const some = (name) =>
    name !== CONVERTED || // LOG-44.4: missing without a value in any year shown
    [figures?.[name], ...(comparisons?.[name]?.years ?? [])]
      .some((q) => !tooEarly(q) && (q?.value ?? null) !== null);
  const rows = names.filter(some).map((name) => figureRow(c, name, data));
  const further = (name) => figures?.[name] && figureRow(c, name, data);
  const share = (key, value) =>
    value && c.f.percent(value) !== c.f.percent(0)
      ? note(c.t(key, { share: c.f.percent(value) }))
      : null;
  let below = null;
  if (readings && !data.filter) {
    rows.splice(1, 0, further("unexplained_distance"));
    if (charges) rows.push(chargesRow(c, charges));
  } else if (figures?.estimated.value) rows.push(further("estimated"));
  if (readings && figures && !data.filter) { // they are about the whole period
    below = [
      share("stats.imported", period.myskoda),
      share("stats.assumed", data.energy_state === "ready" ? period.assumed_uncharged : 0),
      period.charge_possible ? note(c.t("stats.charge_missing")) : null,
    ];
  }
  const energies = names.some(isEnergy);
  return h(
    "section",
    { class: "card figures" },
    h("h2", {}, readings ? c.t("stats.readings") : c.t("stats.model")),
    energies ? note(readings ? c.t("stats.readings_sub") : c.t("stats.model_sub")) : null,
    rows,
    below,
  );
}

function figureRow(c, name, data) {
  const { unit, figures, comparisons } = data;
  const q = figures?.[name];
  const has = q && q.value !== null;
  const value = has ? amount(c, name, unit, q.value) : "–";
  const lines = q ? differences(c, name, data, q.value) : earlier(c, name, data).filter(Boolean);
  // beside the value only a difference; why there is none is said when opened
  const compared = has && comparisons?.[name]?.current.obstacle === null && comparisons[name].to_previous;
  const other = name === "estimated"; // LOG-41.1
  const converted = name === CONVERTED;
  const below = q ? [has ? shareText(c, name, q) : why(c, q), other ? c.t("stats.not_contained") : ""] : [];
  if (converted) below.unshift(c.t("stats.long_trips", { distance: longWay(c) }));
  const title = other && figures.driving.value === null ? c.t("stats.all_estimated") : figureName(c, name, data.filter);
  const notes = q
    ? [converted ? c.t("stats.only_drag") : "", has ? "" : why(c, q), shareText(c, name, q), q.assumed ? named(c, "energy_flag", "assumed_uncharged") : ""]
    : [];
  const block = (texts) => texts.map((text) => h("div", {}, text));
  return row(
    c,
    `stats-row-${name}`,
    [
      h("span", {}, h("span", {}, title), below.filter(Boolean).map((text) => h("span", { class: "s" }, text))),
      h(
        "span",
        { class: "n" },
        h("b", {}, value),
        h("span", { class: "s" }, compared ? differences(c, name, data, q.value, false) : q ? null : lines[0]),
      ),
    ],
    [
      [c.t("energy.possible"), q ? rangeText(c, name, unit, q) : ""],
      [c.t("energy.origin"), converted ? c.t("stats.converted") : q?.basis ? named(c, "stats_basis", q.basis) : ""],
      [c.t("notes_title"), notes.some(Boolean) ? block(notes.filter(Boolean)) : ""],
      [c.t("stats.comparison"), lines.length ? block(lines) : ""],
      [c.t("stats.single"), single(c, name, data, comparisons?.[name])],
    ],
  );
}

/** Every earlier year with its value or reason, the latest first (LOG-41.4). */
function single(c, name, { unit, period }, of) {
  const years = of?.years.filter((y) => y.obstacle !== "before_records") ?? [];
  if (!years.length) return "";
  return years.map((y) =>
    h(
      "div",
      {},
      `${capital(yearName(c, period, period.year - y.year))}: ${side(c, name, unit, y).join(" · ")}`,
      of.mean?.years.includes(y.year) ? [" ", tag(c.t("stats.in_mean"))] : null,
    ),
  );
}

function chargesRow(c, charges) {
  const sites = Object.entries(charges);
  const sum = sites.reduce((n, [, count]) => n + count, 0);
  return row(
    c,
    "stats-row-charges",
    [
      h("span", {}, h("span", {}, c.tv("stats_figure", "charges"))),
      h("span", { class: "n" }, h("b", {}, c.f.number(sum))),
    ],
    sites.map(([site, count]) => [c.tv("site", site), count ? c.f.number(count) : ""]),
  );
}

// ------------------------------------------------------------------- groups

/** "By driver" and "By trip length" (LOG-42). */
function groups(c, data) {
  const { drivers, lengths } = data.groups;
  const place = (g) => {
    const i = inOrder(c.drivers).findIndex((d) => d.driver === g.driver);
    return i < 0 ? Infinity : i;
  };
  const known = [...drivers.groups].sort((a, b) => (place(a) < place(b) ? -1 : 1));
  const inactive = (g) => c.drivers.some((d) => d.driver === g.driver && !d.active);
  return [
    c.drivers.length
      ? groupCard(c, data, "drivers", c.t("stats.by_driver"), drivers.rest, known, (g) => [
          `driver:${g.driver}`,
          g.driver === "open" ? c.t("entry.without") : c.driverName(g.driver),
          inactive(g),
        ])
      : null,
    groupCard(c, data, "lengths", c.t("stats.by_length"), lengths.rest, lengths.groups, (g) =>
      g.length === "combined"
        ? [null, c.tv("class", "combined_segment")]
        : [`length:${g.length}`, lengthName(c, g.length, data.unit)],
    ),
  ];
}

const OPTIONAL = ["open", "combined"]; // only with trips

function groupCard(c, { unit, energy_state: state }, id, title, rest, found, name) {
  const ready = state === "ready";
  const energy = (figure, q) => [
    q.value === null ? "–" : amount(c, figure, unit, q.value, true),
    [shareText(c, figure, q), why(c, q)]
      .filter(Boolean)
      .map((text) => h("div", { class: "sub" }, text)),
  ];
  /** The consumption as driven, below it the one at the base speed (LOG-44.3). */
  const consumption = (g) => {
    const [value, lines] = energy("driving_consumption", g.driving_consumption);
    const { [CONVERTED]: q } = g;
    if ((q?.value ?? null) === null) return [value, lines];
    const text = `${c.t("energy.at_speed", { speed: baseSpeed(c) })}: ${amount(c, CONVERTED, unit, q.value, true)}`;
    const share = shareText(c, CONVERTED, q);
    const which = `${c.t("stats.long_trips", { distance: longWay(c) })}: ${share}`; // not all trips
    const more = [h("div", { class: "sub line" }, text), share ? h("div", { class: "sub" }, which) : null];
    return [value, lines, more];
  };
  const rows = found
    .filter((g) => g.trips || g.distance || !OPTIONAL.includes(g.driver ?? g.length))
    .map((g) => {
      const [filter, text, inactive] = name(g);
      return [
        [
          filter
            ? h(
                "button",
                {
                  class: "link",
                  "data-id": `by-${filter}`,
                  onclick: () => c.stats.set({ filter }),
                },
                text,
              )
            : text,
          inactive ? h("span", { class: "tags" }, tag(c.t("entry.inactive"))) : null,
        ],
        firm(c.f.distance(g.distance, unit)),
        c.f.number(g.trips),
        ...(ready
          ? [energy("driving", g.driving), consumption(g)]
          : []),
      ];
    });
  if (rest && c.f.number(rest, 1) !== c.f.number(0)) {
    rows.push([c.tv("class", "unallocated"), firm(c.f.distance(rest, unit)), "", ...(ready ? ["", ""] : [])]);
  }
  const heads = [
    "",
    c.t("chart.distance"),
    c.tv("area", "trips"),
    ...(ready ? [`${c.tv("stats_figure", "driving")} (kWh)`, "kWh/100 km"] : []),
  ];
  return h(
    "section",
    { class: "card groups", "data-from": "stats-filter" },
    h("h2", {}, title),
    ready ? note(c.t("stats.model_energy")) : null,
    h("div", { class: "scroll" }, table(heads, rows)),
  );
}

// -------------------------------------------------------------------- range

/** The last twelve months: the day after today's date one year earlier (38.5). */
export function lastYear(today) {
  const [y, m, d] = today.split("-").map(Number);
  const last = new Date(Date.UTC(y - 1, m, 0)).getUTCDate(); // 29 February
  const first = new Date(Date.UTC(y - 1, m - 1, Math.min(d, last) + 1));
  return { first: first.toISOString().slice(0, 10), last: today };
}
