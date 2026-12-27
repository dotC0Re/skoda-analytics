// The area "Entries" (LOG-36), the card "Events" of the area "Vehicle" (LOG-37)
// and the words for an entry.

import { h, note, tag } from "./dom.js";
import { boundTime } from "./format.js";
import { editing, formOf, moment, more, storing, timeText } from "./parts.js";

const date = (c, at) =>
  c.f.day(c.f.iso(at), { day: "numeric", month: "short", year: "numeric" });

/** What was entered, in words: from a stored command or from one just sent. */
export function described(c, { kind, driver, fields, concerned, redone }) {
  const named = redone ? c.t("entry.redone") : c.tv("entry_kind", kind);
  const { note: text, kwh, to, marker, at, lo, hi } = fields;
  const detail = {
    assign: () => (driver === null ? c.t("entry.none") : c.driverName(driver)),
    note: () => text || c.t("entry.removed"),
    receipt: () => (kwh === null ? c.t("entry.removed") : `${c.f.number(kwh, 3)} kWh`),
    link: () =>
      ({
        charge: c.t("entry.by_hand_linked"),
        other: c.t("entry.other_vehicle"),
        automatic: c.t("entry.automatic"),
      })[to],
    marker: () => c.tv("marker", marker),
    change_marker: () => c.tv("marker", marker),
    undo: () => (concerned ? c.tv("entry_kind", concerned) : ""),
  }[kind]?.();
  const more = {
    manual_trip: () => c.f.distance(hi - lo, fields.unit),
    marker: () => [date(c, at), text].filter(Boolean).join(" · "),
    change_marker: () => [date(c, at), text].filter(Boolean).join(" · "),
  }[kind]?.();
  return [detail ? `${named}: ${detail}` : named, more].filter(Boolean).join(" · ");
}

/** For which trip or charge, or for how many. */
function concerning(c, entry) {
  const { count, distance, unit, start, end, of } = entry;
  if (!count) return "";
  const days = [start, end].filter((at) => at !== null).map((at) => date(c, at));
  return [
    of > count
      ? c.t("entry.of_trips", { count: c.f.number(count), of: c.f.number(of) })
      : count > 1
        ? c.tn("entry.trips", count)
        : "",
    [...new Set(days)].join(" – "),
    distance === null ? "" : c.f.distance(distance, unit),
  ]
    .filter(Boolean)
    .join(" · ");
}

const undoing = (c, entry, id) =>
  entry.undo && c.canEnter
    ? storing(c, `${id}-${entry.command}`, c.t("entry.undo"), () => c.undo(entry))
    : null;

const item = (key, lines, buttons) =>
  h(
    "div",
    { class: "item", "data-row": key, tabindex: -1 },
    h("div", {}, lines),
    h("div", { class: "acts" }, buttons),
  );

const sub = (text) => (text ? note(text) : null);

// ------------------------------------------------------------- needs a look

function attention(c, found) {
  const reasons = {
    orphaned: ({ kind }) =>
      c.t(["receipt", "link"].includes(kind) ? "entry.no_charge" : "entry.no_trip"),
    superseded: () => c.t("entry.recorded"),
    unused: (entry) => c.tv("receipt", entry.reason),
  };
  const items = Object.entries(reasons).flatMap(([name, reason]) =>
    found[name].map((entry) =>
      item(
        `look-${entry.command}`,
        [
          h("b", {}, described(c, unitOf(entry))),
          sub(concerning(c, entry)),
          h("p", { class: "reason" }, reason(entry)),
        ],
        undoing(c, entry, "look"),
      ),
    ),
  );
  for (const trip of found.mixed) {
    const at = trip.start.hi ?? trip.start.lo ?? trip.end.hi;
    const day = c.f.iso(at);
    items.push(
      item(`look-${trip.key}`, [
        h("b", {}, `${date(c, at)}, ${timeText(c, boundTime(trip.start), day)}`),
        sub(c.f.distance(trip.distance, trip.unit)),
        h("p", { class: "reason" }, c.t("entry.several")),
      ]),
    );
  }
  return items.length
    ? h("section", { class: "card" }, h("h2", {}, c.t("entry.look")), items)
    : null;
}

const unitOf = (entry) => ({ ...entry, fields: { ...entry.fields, unit: entry.unit } });

// ------------------------------------------------------------------- drivers

function drivers(c) {
  const sorted = [...c.drivers].sort((a, b) => Number(b.active) - Number(a.active));
  return h(
    "section",
    { class: "card" },
    h("h2", {}, c.t("entry.drivers")),
    sorted.map((d) =>
      item(
        `driver-row-${d.driver}`,
        [
          h("b", {}, d.name),
          d.active ? null : h("span", { class: "tags" }, tag(c.t("entry.inactive"))),
          formOf(c, d, ["driver"]),
        ],
        c.canEnter
          ? [
              editing(c, "driver", d, c.t("entry.rename")),
              storing(
                c,
                `active-${d.driver}`,
                c.t(d.active ? "entry.deactivate" : "entry.activate"),
                () =>
                  c.store({
                    kind: "set_driver_active",
                    driver: d.driver,
                    expected: d.number,
                    active: !d.active,
                  }),
              ),
            ]
          : null,
      ),
    ),
    formOf(c, null, ["driver"]),
    c.canEnter
      ? h("div", { class: "acts" }, editing(c, "driver", null, c.t("entry.add_driver")))
      : null,
  );
}

// --------------------------------------------------------------- all entries

function command(c, entry) {
  const refused = c.refusedUndo(entry.command);
  return item(
    `entry-${entry.command}`,
    [
      h("b", {}, described(c, unitOf(entry))),
      sub(concerning(c, entry)),
      sub([moment(c, entry.at), entry.user].filter(Boolean).join(" · ")),
      entry.undone ? h("span", { class: "tags" }, tag(c.t("entry.undone"))) : null,
      refused ? h("p", { class: "problem" }, refused) : null,
    ],
    undoing(c, entry, "undo"),
  );
}

export function entries(c) {
  const all = c.pages.flatMap((p) => p.commands);
  return [
    attention(c, c.pages[0].attention),
    drivers(c),
    h(
      "section",
      { class: "card" },
      h("h2", {}, c.t("entry.all")),
      all.length ? all.map((entry) => command(c, entry)) : note(c.t("entry.nothing")),
      more(c),
    ),
  ];
}

// ------------------------------------------------------------------- events

export function eventsCard(c) {
  const markers = [...c.markers].sort((a, b) => b.at - a.at || b.command - a.command);
  return h(
    "section",
    { class: "card" },
    h("h2", {}, c.t("entry.events")),
    markers.map((m) =>
      item(
        `marker-row-${m.command}`,
        [
          h("b", {}, c.tv("marker", m.marker)),
          sub(moment(c, m.at)),
          m.note ? h("p", { class: "text" }, m.note) : null,
          formOf(c, m, ["marker"]),
        ],
        c.canEnter
          ? [
              editing(c, "marker", m, c.t("entry.change")),
              storing(c, `unmark-${m.command}`, c.t("entry.remove"), () =>
                c.store({ kind: "remove_marker", concerns: m.command, expected: m.number }),
              ),
            ]
          : null,
      ),
    ),
    formOf(c, null, ["marker"]),
    c.canEnter
      ? h("div", { class: "acts" }, editing(c, "marker", null, c.t("entry.add_event")))
      : null,
  );
}
