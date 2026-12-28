// The lower bar: what became of an entry, and what can be done now (LOG-31.5
// to LOG-31.8). `lowerBar` says what it holds, `Bar` shows it.

import { h, nodes } from "./dom.js";
import { described } from "./entries.js";
import { selectionBar } from "./logbook.js";
import { errorText, WAITING } from "./reading.js";

export const OF_DRIVERS = ["create_driver", "rename_driver", "set_driver_active"];
// Codes with a text of their own; all others are "Not saved" (section Texts).
const REFUSALS = ["name_taken", "driver_inactive", "not_allowed", "outside", "overlap"];

/** The present value of a conflict, if the answer has one. */
function present(c, { kind }, { rows, driver }) {
  if (driver) return driver.name;
  const [row] = rows ?? [];
  if (!row) return "";
  if (kind === "assign") {
    if (row.driver_state === "mixed") return c.t("entry.several");
    return row.driver ? c.driverName(row.driver) : c.t("entry.no_driver");
  }
  if (kind === "note") return row.notes.join(" · ");
  return ["hide", "restore"].includes(kind) && row.hidden ? c.t("entry.hidden") : "";
}

/** Why nothing was stored, or what was. */
export function resultText(c, { state, code, message, about, answer }) {
  const { t } = c;
  if (state === "outdated") return t("entry.check");
  if (state === "refused") {
    if (code === "not_ended") return c.tv("state", "open");
    return REFUSALS.includes(code) ? c.tv("entry_error", code) : t("entry.not_saved");
  }
  if (state === "conflict") {
    return [t("entry.changed"), present(c, message, answer)].filter(Boolean).join(" · ");
  }
  if (message.kind === "undo") return t(about.redone ? "entry.redone" : "entry.undone");
  const { kind, driver = null } = message;
  const fields = { ...message, unit: about.form?.item?.unit };
  const many = about.selection || message.targets?.length > 1;
  return [
    t("entry.saved"),
    OF_DRIVERS.includes(kind) ? "" : described(c, { kind, driver, fields, concerned: null }),
    many ? c.tn("entry.trips", message.targets.length) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/**
 * Text and buttons of the bar, or null. `e` is the entering, `note` a text
 * instead of its result; `on` holds what the buttons do.
 */
export function lowerBar(c, e, note, on) {
  const button = (id, key, onclick, stores = false) =>
    h(
      "button",
      {
        class: "act",
        "data-id": id,
        "aria-disabled": e.running?.waiting ? "true" : null,
        "data-stores": stores,
        onclick: () => {
          if (!e.running?.waiting) onclick();
        },
      },
      c.t(key),
    );
  if (e.unclear) {
    const { code } = e.running;
    // Only a lost connection has no code of its own.
    const said = [...WAITING, "unauthorized"].includes(code) || typeof code !== "string";
    const reason = said ? errorText(c, code) : "";
    return {
      text: [c.t("entry.unclear"), reason].filter(Boolean).join(" · "),
      buttons: [
        button("again", "entry.try_again", on.again),
        button("discard", "entry.discard", on.discard),
      ],
    };
  }
  if (c.selection) return selectionBar(c);
  const close = button("close", "entry.close", on.close);
  if (note) return { text: note, buttons: [close] };
  const { result } = e;
  if (!result) return null;
  const { message, answer, about } = result;
  const undone = message.kind === "undo" && !about.redone;
  const undo = () =>
    on.undo({ ...message, redone: about.redone, command: answer.command });
  return {
    text: resultText(c, result),
    buttons: [
      result.undo && c.canEnter
        ? button("undo", undone ? "entry.redo" : "entry.undo", undo, true)
        : null,
      e.renewable && c.canEnter ? button("anyway", "entry.anyway", on.anyway, true) : null,
      close,
    ],
  };
}

/** It changes in place, so that its text is announced (LOG-31.15). */
export class Bar {
  #status = h("p");
  #buttons = h("div", { class: "acts" });
  #foot = h("div", { class: "foot", hidden: true }, this.#status, this.#buttons);
  #voice = h("p", { class: "voice", role: "status" }); // reads it out
  #said = null; // the answer and the text read out last

  /** What stands before and after the page. */
  get elements() {
    return [this.#voice, this.#foot];
  }

  /**
   * Show text and buttons, or nothing for null. `answer` tells one result from
   * another. False if a button had the focus and is gone.
   */
  show(bar, answer, focus) {
    const id = focus.within(this.#buttons);
    const text = bar?.text ?? "";
    if (this.#status.textContent !== text) this.#status.textContent = text;
    this.#say(text, answer);
    this.#buttons.replaceChildren(...nodes(bar?.buttons ?? []));
    this.#foot.hidden = !bar;
    return !id || focus.set(id, this.#buttons);
  }

  /** Read out what the bar says, the same text again for another result. */
  #say(text, answer) {
    if (this.#said?.text === text && this.#said.answer === answer) return;
    this.#said = { text, answer };
    this.#voice.textContent = "";
    setTimeout(() => {
      if (this.#said.text === text) this.#voice.textContent = text;
    }, 100);
  }
}
