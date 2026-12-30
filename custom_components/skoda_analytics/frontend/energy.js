// Energy on the page: tiles, lines of the rows and the card of the data quality
// (LOG-11 to LOG-15). Nothing is computed here; ranges, reasons and flags are
// shown as the read API delivers them.

import { h, note, state, tag, tile } from "./dom.js";

const tenth = (c) => (value) => c.f.tenth(value);
const kwh = (c) => (value) => c.f.energy(value);

/** The bounds in words; compared as written, after rounding (LOG-11.4). */
export function between(c, q, full, bare = full) {
  if (!q || (q.lo === null && q.hi === null)) return "";
  if (q.hi === null) return c.t("range.at_least", { value: full(q.lo) });
  if (q.lo === null) return c.t("range.at_most", { value: full(q.hi) });
  const [lo, hi] = [full(q.lo), full(q.hi)];
  if (lo !== hi) return c.t("range.between", { lo: bare(q.lo), hi });
  return (q.value ?? null) !== null && full(q.value) === lo ? "" : lo;
}

const range = (c, q) => between(c, q, kwh(c), tenth(c));

/** A text of a fixed list; a value that this page does not know as its key. */
export const named = (c, group, value, words) =>
  c.tv(group, value.replaceAll("+", "_"), words) || value; // keys of texts have no "+"

const notes = (c, flags) => flags.map((f) => named(c, "energy_flag", f)).join(", ");

/** Why there is no energy; null if there is (LOG-11.1). */
export function energyState(c, value) {
  if (value === "ready") return null;
  const missing = value === "capacity_missing";
  return state(
    missing ? "warn" : "info",
    named(c, "energy_state", value),
    missing ? c.t("energy.where") : "",
  );
}

// ----------------------------------------------------------------- overview

function amountTile(c, name, q, unit, lines) {
  const none = q.value === null;
  const known = [q.value, q.lo, q.hi].some((v) => v !== null);
  return tile(
    c.t(name),
    none ? "–" : c.f.tenth(q.value),
    none ? "" : unit,
    known || lines.some(Boolean) ? lines : [c.t("no_data")],
  );
}

/** The four tiles of a period, or the state in their place (LOG-12). */
export function energyTiles(c, data) {
  const e = data.current.energy;
  const title = c.t("energy.title");
  if (!e) {
    return h(
      "section",
      { class: "card" },
      h("h2", {}, title),
      energyState(c, data.energy_state),
    );
  }
  const { driving, consumption, charging, standby } = e;
  const before = data.previous.energy?.consumption.value ?? null;
  const share = (key, q, value) =>
    q.value === null || value === null
      ? ""
      : c.t(key, { share: c.f.percent(value) });
  // A sum that would be written as 0.0 says nothing.
  const some = (key, value) =>
    value === null || c.f.tenth(value) === c.f.tenth(0)
      ? ""
      : c.t(key, { value: c.f.energy(value) });
  const none = driving.value === null;
  const box = range(c, e.wallbox);
  return [
    h("h2", { class: "over" }, title),
    h(
      "div",
      { class: "tiles" },
      amountTile(c, "energy.consumption", consumption, "kWh/100 km", [
        between(c, consumption, tenth(c)),
        share("energy.of_distance", consumption, e.coverage),
        consumption.value === null && !none && e.coverage !== null
          ? c.t("energy.too_short")
          : "",
        before === null
          ? c.t("tile.before_none", { period: c.tv("previous", c.period.granularity) })
          : c.t("tile.before", {
              period: c.tv("previous", c.period.granularity),
              value: c.f.tenth(before),
            }),
      ]),
      amountTile(c, "energy.driving", driving, "kWh", [
        range(c, driving),
        e.reason ? named(c, "energy_reason", e.reason) : "",
        share("energy.of_distance", driving, e.coverage),
        some(none ? "energy.estimated" : "energy.plus_estimated", e.estimated),
        some("energy.plus_unexplained", e.unexplained),
      ]),
      amountTile(c, "energy.charging", charging, "kWh", [
        range(c, charging),
        e.charges_without_energy
          ? c.tn("energy.charges_without", e.charges_without_energy)
          : "",
        box ? c.t("energy.at_wallbox", { value: box }) : "",
      ]),
      amountTile(c, "energy.standby", standby, "kWh", [
        range(c, standby),
        share("energy.of_parking", standby, e.standby_coverage),
      ]),
    ),
    e.flags.length
      ? h(
          "div",
          { class: "tags" },
          e.flags.map((f) => tag(named(c, "energy_flag", f))),
        )
      : null,
  ];
}

// --------------------------------------------------------------------- rows

/** An allocated value, never written like a measurement (ENE-27.4). */
const about = (c, value) => c.t("time.approx", { time: c.f.energy(value) });
const guess = (c, value) => c.t("energy.estimated", { value: c.f.energy(value) });

/** One line for a row: value, estimate or "unknown"; "" without energy. */
export function energyLine(c, e) {
  if (!e) return "";
  if (e.value === null) {
    return (e.estimate ?? null) === null
      ? c.t("energy.unknown")
      : guess(c, e.estimate);
  }
  const use = e.consumption ?? null;
  return use === null
    ? about(c, e.value)
    : `${about(c, e.value)} · ${c.f.consumption(use)}`;
}

/** Marks of a closed row (LOG-13.3). */
export const energyMarks = (c, e) =>
  e?.flags.includes("implausible") ? [named(c, "energy_flag", "implausible")] : [];

/** The value, or what stands for it and why. */
function amount(c, e, reason) {
  if (e.value !== null) return about(c, e.value);
  const text =
    (e.estimate ?? null) === null ? c.t("time.unknown") : guess(c, e.estimate);
  return reason ? `${text} · ${reason}` : text;
}

export const BASE_SPEED = 110; // km/h (PAR-117)

/** The consumption at the base speed, only if there is one (LOG-43.2, 43.3). */
function atBaseSpeed(c, q, unit) {
  if (!q) return "";
  const lines = [
    c.t("time.approx", { time: c.f.consumption(q.value) }),
    between(c, q, c.f.consumption, tenth(c)),
    c.t("energy.drag_speed", { speed: c.f.speed(q.speed, unit) }),
  ];
  return lines.filter(Boolean).map((text) => h("div", {}, text));
}

const why = (c, reason) => (reason ? named(c, "energy_reason", reason) : "");

/** The lines of an opened trip (LOG-13.2, LOG-43). */
export function tripEnergy(c, trip) {
  const e = trip.energy;
  if (!e) return [];
  const reason = trip.state === "open" ? c.tv("state", "open") : why(c, e.reason);
  // "at least 0.0" would say nothing.
  const open = e.hi === null && c.f.tenth(e.lo ?? 0) === c.f.tenth(0);
  return [
    [c.t("energy.title"), amount(c, e, reason)],
    [c.t("energy.possible"), open ? "" : range(c, e)],
    // Only with a value and from the distance of ENE-27.5 on (LOG-19.1).
    [
      c.t("energy.usual"),
      e.value === null || e.consumption === null || (e.expected ?? null) === null
        ? ""
        : about(c, e.expected),
    ],
    [
      c.t("energy.consumption"),
      e.consumption === null ? "" : c.f.consumption(e.consumption),
    ],
    [
      c.t("energy.at_speed", { speed: c.f.speed(BASE_SPEED, trip.unit) }),
      atBaseSpeed(c, e.converted, trip.unit),
    ],
    [c.t("energy.origin"), e.method ? named(c, "energy_method", e.method) : ""],
    [c.t("energy.notes"), notes(c, e.flags)],
  ];
}

/** Reasons of a charge that the general texts would name wrongly (LOG-14.3). */
function chargeReason(c, charge) {
  if (charge.state === "open") return c.tv("state", "open");
  if (charge.kind === "hidden") return why(c, "hidden");
  const { lo, hi, reason } = charge.energy;
  const gained = charge.kind === "imported_public" && (lo !== null || hi !== null);
  return why(c, gained ? "imported" : reason);
}

/** The lines of an opened charge (LOG-14.2). */
export function chargeEnergy(c, charge) {
  const e = charge.energy;
  if (!e) return [];
  return [
    [c.t("energy.charging"), amount(c, e, chargeReason(c, charge))],
    [c.t("energy.possible"), range(c, e)],
    [c.t("energy.origin"), e.source ? named(c, "energy_source", e.source) : ""],
    [c.t("energy.wallbox"), range(c, e.wallbox)],
    [c.t("energy.efficiency"), between(c, e.efficiency, c.f.percent)],
    [c.t("energy.on_cable"), range(c, e.on_cable)],
    // On a charge this flag says no more than the reason (LOG-14.2).
    [c.t("energy.notes"), notes(c, e.flags.filter((f) => f !== "charge_bridged"))],
  ];
}

// ------------------------------------------------------------- data quality

/** The card of the data quality; `missing` names a pause (LOG-15). */
export function energyCard(c, e, missing) {
  const line = (key, value) =>
    value === null
      ? null
      : h(
          "tr",
          {},
          h("td", {}, c.t(key)),
          h("td", { class: "n" }, h("b", {}, value)),
        );
  const as = (value, format) => (value === null ? null : format(value));
  const lines = [
    line("quality.assumed", as(e.assumed_share, c.f.percent)),
    line("quality.conflicts", as(e.conflicts, c.f.number)),
    line("quality.source_conflicts", as(e.source_conflicts, c.f.number)),
    line(
      "quality.unassigned",
      as(e.unassigned, (q) => range(c, q) || c.t("time.unknown")),
    ),
    line(
      "quality.outside",
      as(e.outside, (v) => range(c, { lo: v, hi: null })),
    ),
  ].filter(Boolean);
  return h(
    "section",
    { class: "card" },
    h("h2", {}, c.t("energy.title")),
    note(c.t("quality.all_data")),
    // During a pause "no energy" would only repeat the pause.
    missing && e.energy_state !== "capacity_missing"
      ? null
      : energyState(c, e.energy_state),
    missing,
    lines.length ? h("table", {}, h("tbody", {}, lines)) : null,
  );
}
