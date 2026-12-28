// Pieces that several areas share: times, expandable rows, buttons that store.

import { boundTime, dayBefore } from "./format.js";
import { h, note } from "./dom.js";

/** Today, yesterday or the date. */
export function dayName(c, date, options) {
  const now = c.now();
  if (date === c.f.iso(now)) return c.t("day.today");
  if (date === dayBefore(c.f.iso(now))) return c.t("day.yesterday");
  return c.f.day(date, options);
}

/** A time, with its date unless it lies on the given day. */
export function clock(c, at, date) {
  const own = c.f.iso(at);
  const time = c.f.time(at);
  return own === date
    ? time
    : `${c.f.day(own, { day: "numeric", month: "short" })}, ${time}`;
}

/** Date with its year and time, for entries of any age. */
export const moment = (c, at) =>
  `${c.f.day(c.f.iso(at), { day: "numeric", month: "short", year: "numeric" })}, ${c.f.time(at)}`;

export function timeText(c, value, date) {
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

export const bound = (c, item, side, date) =>
  `${timeText(c, boundTime(item[side]), date)}${
    item[side].basis ? ` · ${c.tv("basis", item[side].basis)}` : ""
  }`;

export function socText(c, item) {
  if (item.soc_start === null && item.soc_end === null) return "";
  const p = (v) => (v === null ? "?" : c.f.percent(v / 100));
  return c.t("battery", { from: p(item.soc_start), to: p(item.soc_end) });
}

export const marks = (c, item) =>
  item.marks.map((mark) => c.tv("mark", mark)).join(", ");

export const otherUnit = (c) =>
  c.period?.other_unit
    ? note(c.tn("other_unit", c.period.other_unit))
    : null;

export const more = (c) =>
  c.pages.at(-1).cursor
    ? h(
        "button",
        { class: "more", "data-id": "more", onclick: () => c.loadMore() },
        c.t("load_more"),
      )
    : null;

const box = (ticked) => h("span", { class: `box${ticked ? " on" : ""}`, "aria-hidden": "true" });

/**
 * An expandable row; it stays open by its key across a refresh. `details` are
 * lines of name and value, `below` what can be entered. While trips are being
 * selected (LOG-33.1), `tick` makes it a box to tick, or null for none.
 */
export function row(c, key, cells, details, below = null, tick = undefined) {
  if (tick !== undefined) {
    return h(
      "div",
      { "data-row": key },
      h(
        tick ? "button" : "div",
        tick
          ? {
              class: "row pick",
              "data-id": key,
              role: "checkbox",
              "aria-checked": String(tick.on),
              "aria-disabled": tick.off ? "true" : null,
              onclick: tick.toggle,
            }
          : { class: "row pick" },
        tick ? box(tick.on) : h("span", {}),
        cells,
      ),
    );
  }
  const open = c.open.has(key);
  return h(
    "div",
    { "data-row": key },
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
          "div",
          { class: "open" },
          h(
            "dl",
            {},
            details
              .filter(([, value]) => value)
              .map(([name, value]) => [h("dt", {}, name), h("dd", {}, value)]),
          ),
          below,
        )
      : null,
  );
}

/** A button that stores something: only one command runs at a time (LOG-31.2). */
export function storing(c, id, text, onclick, more = {}) {
  const { off, ...attributes } = more;
  return h(
    "button",
    {
      class: "act",
      type: "button",
      "data-id": id,
      "data-stores": off ? null : true,
      "aria-disabled": off || c.busy() ? "true" : null,
      onclick: (event) => {
        if (off || c.busy()) return;
        event.currentTarget.focus({ preventScroll: true }); // Safari does not
        c.from(id);
        onclick();
      },
      ...attributes,
    },
    text,
  );
}

/** The button that opens an input, or the input itself if it is open. */
export function editing(c, kind, item, text, more = {}) {
  const id = c.formId(kind, item);
  if (c.form?.id === id) return null;
  return h(
    "button",
    { class: "act", type: "button", "data-id": id, onclick: () => c.edit(kind, item), ...more },
    text,
  );
}

/** The open input, if it is one of these. */
export const formOf = (c, item, kinds) =>
  kinds.some((kind) => c.form?.id === c.formId(kind, item)) ? c.form.element : null;

export const toggleSwitch = (id, text, on, onclick) =>
  h(
    "button",
    { class: "switch", role: "switch", "data-id": id, "aria-checked": String(on), onclick },
    h("i", { "aria-hidden": "true" }),
    text,
  );
