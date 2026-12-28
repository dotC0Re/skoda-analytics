// The area "Charging" with receipts and wallbox sessions (LOG-35).

import { h, note, tag } from "./dom.js";
import { chargeEnergy, energyLine, energyState } from "./energy.js";
import { rowTime } from "./format.js";
import {
  bound,
  editing,
  formOf,
  marks,
  more,
  row,
  socText,
  storing,
  timeText,
  toggleSwitch,
} from "./parts.js";

const SHORT = { weekday: "short", day: "numeric", month: "short" };

/** When something was, with its date. */
const when = (c, item, date) => `${c.f.day(date, SHORT)}, ${timeText(c, rowTime(item), date)}`;

/** A session with the source of its times. */
const timed = ({ start, end, state }) => ({
  state,
  start: { ...start, basis: "wallbox" },
  end: { ...end, basis: "wallbox" },
});

/** What can be done with the session of a row. */
function links(c, session, row) {
  if (!session || session.state === "open") return [];
  const store = (id, text, fields) =>
    storing(c, `${id}-${session.target}`, text, () =>
      c.store(
        {
          kind: "link",
          targets: [{ target: session.target, expected: session.numbers.link }],
          ...fields,
        },
        row,
      ),
    );
  return [
    session.candidates
      .filter((charge) => charge.target !== row.target)
      .map((charge) => {
        const begin = charge.start.hi ?? charge.start.lo;
        const gain = charge.soc_gain === null ? "" : ` · +${c.f.percent(charge.soc_gain / 100)}`;
        return store(
          `link-${charge.target}`,
          c.t("entry.link_to", {
            charge: `${c.f.day(c.f.iso(begin), SHORT)}, ${c.f.time(begin)}${gain}`,
          }),
          { to: "charge", charge: { target: charge.target, expected: charge.number } },
        );
      }),
    session.link?.to === "other" ? null : store("other", c.t("entry.other_vehicle"), { to: "other" }),
    session.link ? store("automatic", c.t("entry.automatic"), { to: "automatic" }) : null,
  ];
}

/** The stored receipt and, if it is not used, why (LOG-35.2). */
function receiptText(c, charge) {
  if (!charge.receipt) return "";
  const { kwh } = charge.receipt;
  const value = kwh === null ? "" : `${c.f.number(kwh, 3)} kWh`;
  const state = charge.energy?.receipt ?? "used";
  return state === "used" ? value : `${value} · ${c.tv("receipt", state)}`;
}

function entries(c, charge) {
  if (!c.canEnter || charge.state === "open") return null;
  const linked = links(c, charge.session, charge).flat().filter(Boolean);
  return [
    formOf(c, charge, ["receipt"]),
    h(
      "div",
      { class: "acts" },
      editing(c, "receipt", charge, c.t("entry.receipt")),
      charge.receipt
        ? storing(c, `unreceipt-${charge.key}`, c.t("entry.remove_receipt"), () =>
            c.store(
              {
                kind: "receipt",
                targets: [{ target: charge.target, expected: charge.numbers.receipt }],
                kwh: null,
              },
              charge,
            ),
          )
        : null,
    ),
    linked.length
      ? h(
          "div",
          { class: "choice", role: "group", "aria-label": c.t("entry.wallbox_session") },
          h("span", { class: "l" }, c.t("entry.wallbox_session")),
          linked,
        )
      : unlinked(c, charge),
  ];
}

/** To the sessions of which one may belong to this charge (TRP-12). */
function unlinked(c, charge) {
  const maybe = !charge.session && charge.energy?.flags?.includes("wallbox_candidate");
  if (!maybe || c.filter.sessions) return null;
  return h(
    "div",
    { class: "acts" },
    h(
      "button",
      {
        class: "act",
        type: "button",
        "data-id": `sessions-${charge.key}`,
        onclick: () => c.setFilter({ sessions: true }),
      },
      c.t("entry.show_sessions"),
    ),
  );
}

function sessionText(c, session, date) {
  if (!session) return "";
  const time = timeText(c, rowTime(timed(session)), date);
  return session.link?.to === "charge" ? `${time} · ${c.t("entry.by_hand_linked")}` : time;
}

function chargeRow(c, charge, date) {
  const type = charge.charge_type ? c.tv("charge_type", charge.charge_type) : null;
  const tags = [
    charge.kind === "reported" ? null : c.tv("kind", charge.kind),
    charge.stop_count > 1 ? c.tn("stops", charge.stop_count) : null,
    charge.state === "open" ? c.tv("state", charge.state) : null,
    ...["mixed_type", "charging_conflict", "coverage_gap"]
      .filter((m) => charge.marks.includes(m))
      .map((m) => c.tv("mark", m)),
    charge.receipt ? c.t("entry.receipt") : null,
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
        h("b", {}, when(c, charge, date)),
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
      [c.t("entry.receipt"), receiptText(c, charge)],
      [c.t("entry.wallbox_session"), sessionText(c, charge.session, date)],
      [c.t("status_title"), c.tv("state", charge.state)],
      [c.t("notes_title"), marks(c, charge)],
    ],
    entries(c, charge),
  );
}

/** A session that belongs to no charge of this vehicle (LOG-35.4). */
function sessionRow(c, session, date) {
  const own = c.canEnter ? links(c, session, session).flat().filter(Boolean) : [];
  const other = session.link?.to === "other";
  return row(
    c,
    session.target,
    [
      h(
        "span",
        {},
        h("b", {}, when(c, timed(session), date)),
        h("span", { class: "s", style: "display:block" }, c.t("entry.sessions")),
        other || session.state === "open"
          ? h(
              "span",
              { class: "tags" },
              other ? tag(c.t("entry.other_vehicle")) : null,
              session.state === "open" ? tag(c.tv("state", "open")) : null,
            )
          : null,
      ),
      h("span", {}),
      h("span", { class: "opt" }),
    ],
    [
      [c.t("charging.start"), bound(c, timed(session), "start", date)],
      [c.t("charging.end"), bound(c, timed(session), "end", date)],
      [c.t("status_title"), session.state === "open" ? c.tv("state", "open") : ""],
    ],
    own.length
      ? h(
          "div",
          { class: "choice", role: "group", "aria-label": c.t("entry.wallbox_session") },
          h("span", { class: "l" }, c.t("entry.wallbox_session")),
          own,
        )
      : null,
  );
}

export function charges(c) {
  const days = c.pages.flatMap((p) => p.days);
  const { sessions } = c.filter;
  return h(
    "section",
    { class: "card" },
    h("div", { class: "head" }, h("h2", {}, c.t("charging.title"))),
    h(
      "div",
      { class: "tools" },
      toggleSwitch("filter-sessions", c.t("entry.sessions"), sessions, () =>
        c.setFilter({ sessions: !sessions }),
      ),
    ),
    energyState(c, c.pages[0].energy_state),
    days.length
      ? days.flatMap((day) =>
          day.rows.map((item) =>
            h(
              "div",
              { class: "day" },
              (item.type === "session" ? sessionRow : chargeRow)(c, item, day.date),
            ),
          ),
        )
      : note(c.t("charging.none")),
    more(c),
  );
}
