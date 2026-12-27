// The area "Trips" with drivers, notes and the other entries (LOG-32 to LOG-34).

import { h, note, tag } from "./dom.js";
import { energyLine, energyMarks, energyState, tripEnergy } from "./energy.js";
import { hourTicks, rowTime, spans } from "./format.js";
import {
  bound,
  editing,
  formOf,
  marks,
  more,
  otherUnit,
  row,
  socText,
  storing,
  timeText,
  toggleSwitch,
} from "./parts.js";
import { selectable } from "./selection.js";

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

// --------------------------------------------------------------------- a trip

const active = (c) => c.drivers.filter((d) => d.active);

/** The driver on a closed row, "" for none that needs a word (LOG-32.2). */
function driverText(c, trip) {
  if (!selectable(trip)) return "";
  if (trip.driver_state === "mixed") return c.t("entry.several");
  if (trip.driver_state === "assigned") return c.driverName(trip.driver);
  return active(c).length ? c.t("entry.no_driver") : "";
}

/** One button for each driver and "None"; the present one is marked. */
function driverChoice(c, id, present, choose) {
  const choices = [
    ...c.drivers.filter((d) => d.active || d.driver === present).map((d) => [d.driver, d.name]),
    [null, c.t("entry.none")],
  ];
  return choices.map(([driver, name]) =>
    storing(c, `${id}-${driver ?? "none"}`, name, () => choose(driver), {
      "aria-pressed": String(driver === present),
    }),
  );
}

const target = (trip, field) => [
  { target: trip.target, expected: trip.numbers[field] },
];

/** What can be entered at an opened trip (LOG-32.3, LOG-34). */
function entries(c, trip) {
  if (!c.canEnter) return notesOf(trip);
  if (trip.class === "unallocated") {
    if (!trip.places) return null;
    return [
      formOf(c, trip, ["manual"]),
      h("div", { class: "acts" }, editing(c, "manual", trip, c.t("entry.enter_trip"))),
    ];
  }
  if (!selectable(trip)) return null;
  const present = trip.driver_state === "mixed" ? undefined : trip.driver;
  const store = (id, text, fields) => storing(c, `${id}-${trip.key}`, text, () => c.store(fields, trip));
  const known = active(c).length > 0;
  return [
    h(
      "div",
      { class: "choice", role: "group", "aria-label": c.t("entry.driver") },
      h("span", { class: "l" }, c.t("entry.driver")),
      known || trip.driver_state !== "open"
        ? driverChoice(c, `driver-${trip.key}`, present, (driver) => {
            if (driver !== present) {
              c.store({ kind: "assign", targets: target(trip, "driver"), driver }, trip);
            }
          })
        : null,
      known
        ? null
        : h(
            "button",
            { class: "act", "data-id": `drivers-${trip.key}`, onclick: () => c.go("entries") },
            c.t("entry.add_driver"),
          ),
    ),
    formOf(c, trip, ["note", "split"]) ?? notesOf(trip),
    h(
      "div",
      { class: "acts" },
      editing(c, "note", trip, c.t("entry.note")),
      trip.places ? editing(c, "split", trip, c.t("entry.split")) : null,
      trip.splits.start === null
        ? null
        : store("join", c.t("entry.join"), { kind: "remove_split", concerns: trip.splits.start }),
      store("hide", c.t(trip.hidden ? "entry.show" : "entry.hide"), {
        kind: trip.hidden ? "restore" : "hide",
        targets: target(trip, "hidden"),
      }),
      trip.manual !== null && !trip.group
        ? store("remove", c.t("entry.remove"), { kind: "remove_manual_trip", concerns: trip.manual })
        : null,
    ),
  ];
}

const notesOf = (trip) => trip.notes.map((text) => h("p", { class: "text" }, text));

function tripRow(c, trip, date) {
  const byHand = trip.manual !== null;
  const tags = [
    driverText(c, trip),
    ["candidate_trip", "confirmed_manual"].includes(trip.class)
      ? ""
      : c.tv("class", trip.class),
    byHand ? c.t("entry.by_hand") : "",
    ["open", "provisional"].includes(trip.state) ? c.tv("state", trip.state) : "",
    ...trip.marks.filter((m) => TRIP_TAGS.includes(m)).map((m) => c.tv("mark", m)),
    ...energyMarks(c, trip.energy),
    trip.notes.length ? c.t("entry.note") : "",
    trip.hidden ? c.t("entry.hidden") : "",
    c.selection?.isChanged(trip) ? c.t("entry.changed") : "",
  ].filter(Boolean);
  const distance = c.f.distance(trip.distance, trip.unit);
  const selection = c.selection;
  const ticked = selection?.has(trip);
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
      h("b", {}, distance),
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
        byHand
          ? distance
          : c.t("trips.accuracy", { distance, accuracy: c.f.distance(1, trip.unit) }),
      ],
      ...tripEnergy(c, trip),
      [c.t("source_title"), trip.source ? c.tv("source", trip.source) : c.t("entry.by_hand")],
      [c.t("status_title"), c.tv("state", trip.state)],
      [c.t("notes_title"), marks(c, trip)],
      [c.t("entry.driver"), trip.wider_entry ? c.t("entry.wider") : ""],
    ],
    entries(c, trip),
    !selection
      ? undefined
      : selectable(trip)
        ? { on: ticked, off: !ticked && selection.full, toggle: () => c.tick(trip) }
        : null,
  );
}

// --------------------------------------------------------------------- a day

/** The rows of a day; the parts of one trip stand together (LOG-34.2). */
function rows(c, day) {
  const out = [];
  let group = null;
  for (const trip of day.rows) {
    if (trip.group && trip.group.key !== group) {
      out.push(
        h(
          "div",
          { class: "group" },
          h("span", {}, c.t("entry.parts")),
          h("b", {}, c.f.distance(trip.group.distance, trip.unit)),
          h("span", { class: "s" }, energyLine(c, trip.group.energy)),
        ),
      );
    }
    group = trip.group?.key ?? null;
    const made = tripRow(c, trip, day.date);
    out.push(group ? h("div", { class: "part" }, made) : made);
  }
  return out;
}

function distanceText(c, day, unit) {
  if (day.distance === null) return c.t("no_data");
  const distance = c.f.distance(day.distance, unit);
  if (!c.filter.driver) return distance;
  return c.t("entry.listed", { listed: c.f.distance(day.listed, unit), distance });
}

const weekday = { weekday: "long", day: "numeric", month: "long" };

function dayOf(c, day, unit, published) {
  const { rows: hidden, distance } = day.hidden;
  const only = !day.rows.length && hidden > 0;
  return h(
    "div",
    { class: "day" },
    h(
      "div",
      { class: "dayhead" },
      h("span", {}, c.f.day(day.date, weekday)),
      h("span", {}, distanceText(c, day, unit)),
    ),
    only ? null : strip(c, day, published),
    rows(c, day),
    hidden
      ? note(
          c.t("entry.hidden_rows", {
            count: c.f.number(hidden),
            distance: c.f.distance(distance, unit),
          }),
        )
      : null,
  );
}

// -------------------------------------------------------------------- the area

/** Filter for the driver, hidden trips and the start of a selection. */
function tools(c, data, days) {
  const { driver, hidden } = c.filter;
  const choices = [
    [null, c.t("entry.all_trips")],
    ["open", c.t("entry.without")],
    ...c.drivers.map((d) => [d.driver, d.name]),
  ];
  const some = days.some((day) => day.rows.some(selectable));
  const parts = [
    c.drivers.length
      ? h(
          "select",
          {
            "data-id": "filter-driver",
            "aria-label": c.t("entry.driver"),
            onchange: (event) => {
              const { value } = event.target;
              event.target.value = driver ?? "";
              c.setFilter({ driver: value || null });
            },
          },
          choices.map(([value, name]) =>
            h("option", { value: value ?? "", selected: value === driver }, name),
          ),
        )
      : null,
    data.hidden || hidden
      ? toggleSwitch("filter-hidden", c.t("entry.hidden_trips"), hidden, () =>
          c.setFilter({ hidden: !hidden }),
        )
      : null,
    c.canEnter && some && !c.selection
      ? h(
          "button",
          { class: "act end", "data-id": "select", onclick: () => c.select() },
          c.t("entry.select"),
        )
      : null,
  ].filter(Boolean);
  return parts.length ? h("div", { class: "tools" }, parts) : null;
}

export function trips(c) {
  const days = c.pages.flatMap((p) => p.days);
  const [data] = c.pages;
  const unit = c.period.unit;
  const legend = (name, text) =>
    h("span", {}, h("i", { class: name }), text);
  return h(
    "section",
    { class: "card" },
    tools(c, data, days),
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
    energyState(c, data.energy_state),
    days.length
      ? days.map((day) => dayOf(c, day, unit, data.published_at))
      : note(c.t("trips.none")),
    more(c),
  );
}

/** The lower bar while trips are being selected (LOG-33). */
export function selectionBar(c) {
  const s = c.selection;
  const count = c.f.number(s.size);
  const without = active(c).length > 0 && !c.filter.driver;
  const none = { off: s.size === 0 };
  const store = (fields, field) => c.storeSelected({ ...fields, targets: s.targets(field) });
  return {
    text: [
      s.all
        ? c.t("entry.selected_of", { count, all: c.f.number(s.all) })
        : c.t("entry.selected", { count }),
      s.withDriver ? c.t("entry.with_driver", { count: c.f.number(s.withDriver) }) : "",
      s.lost ? c.t("entry.changed_count", { count: c.f.number(s.lost) }) : "",
      s.reason ?? "",
    ]
      .filter(Boolean)
      .join(" · "),
    buttons: [
      h(
        "button",
        { class: "act", "data-id": "select-all", onclick: () => c.selectAll(without) },
        c.t(without ? "entry.all_without" : "entry.select_all"),
      ),
      active(c).length
        ? [
            ...active(c).map((d) =>
              storing(
                c, `select-${d.driver}`, d.name,
                () => store({ kind: "assign", driver: d.driver }, "driver"), none,
              ),
            ),
            storing(
              c, "select-none", c.t("entry.none"),
              () => store({ kind: "assign", driver: null }, "driver"), none,
            ),
          ]
        : null,
      storing(
        c, "select-hide", c.t(s.allHidden ? "entry.show" : "entry.hide"),
        () => store({ kind: s.allHidden ? "restore" : "hide" }, "hidden"), none,
      ),
      h(
        "button",
        { class: "act", "data-id": "select-end", onclick: () => c.endSelection() },
        c.t("entry.cancel"),
      ),
    ],
  };
}
