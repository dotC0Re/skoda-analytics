// Entering without a view (LOG-31): commands and their answers, texts, numbers.

/** A new `command_id`; `randomUUID` does not exist on pages over HTTP (D-87). */
export function commandId(crypto = globalThis.crypto) {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, "$1-$2-$3-$4-$5");
}

// Nothing was stored. After every other error nobody knows (LOG-31.5).
const REFUSED = [
  "invalid_format", "not_found", "command_reused", "name_taken", "driver_inactive",
  "not_ended", "not_allowed", "outside", "overlap",
];

/** The field of a row, charge or session that a kind of entry changes. */
export const FIELD = {
  assign: "driver",
  hide: "hidden",
  restore: "hidden",
  note: "note",
  split: "split",
  manual_trip: "manual",
  receipt: "receipt",
  link: "link",
};
const WITHOUT_UNDO = ["create_driver", "rename_driver", "set_driver_active"];

/** The entry again with the present numbers of an answer; null if impossible. */
export function renewed({ command_id: _, ...fields }, answer) {
  if (fields.kind === "undo") return null;
  if (answer.driver) return { ...fields, expected: answer.driver.number };
  const at = (target, number) => ({ ...target, expected: number });
  if (answer.rows?.length) {
    const present = new Map(
      answer.rows.map((r) => [r.target, r.numbers[FIELD[fields.kind]]]),
    );
    const targets = fields.targets.map((t) => at(t, present.get(t.target) ?? t.expected));
    return { ...fields, targets };
  }
  const { number, targets: [named] = [] } = answer;
  if (number === undefined) return null;
  if (fields.charge && fields.charge.target === named) {
    return { ...fields, charge: at(fields.charge, number) };
  }
  if (fields.targets) return { ...fields, targets: [at(fields.targets[0], number)] };
  return { ...fields, expected: number };
}

/**
 * One command at a time (LOG-31.2). `running` is the one without a clear
 * answer, `result` what the last one became: `stored`, `refused`, `conflict` or
 * `outdated`. `about` is what the page wants to know again with the result.
 */
export class Entering {
  running = null;
  result = null;
  #call;
  #changed;
  #makeId;

  constructor(call, changed, makeId = commandId) {
    this.#call = call;
    this.#changed = changed;
    this.#makeId = makeId;
  }

  get busy() {
    return this.running !== null;
  }

  /** Whether an answer has come that says nothing. */
  get unclear() {
    return this.running !== null && this.running.code !== undefined;
  }

  /** Send a new entry; the result, or null while it is not known. */
  send(fields, about = {}) {
    if (this.busy) return Promise.resolve(null);
    return this.#run({ command_id: this.#makeId(), ...fields }, about, undefined);
  }

  /** The same command once more: it is never stored twice (LOG-20.3). */
  again() {
    if (!this.unclear || this.running.waiting) return Promise.resolve(null);
    const { message, about, code } = this.running;
    return this.#run(message, about, code);
  }

  /** Whether the entry of a conflict can be sent with the present numbers. */
  get renewable() {
    const { state, message, answer } = this.result ?? {};
    return state === "conflict" && renewed(message, answer) !== null;
  }

  /** Do so (LOG-31.7), `now` being what stands in the input meanwhile. */
  anyway(now = null) {
    if (!this.renewable) return Promise.resolve(null);
    const { message, answer, about } = this.result;
    return this.send(renewed({ ...message, ...now }, answer), about);
  }

  /** Give up an unclear entry; it can be stored nevertheless. */
  discard() {
    if (!this.unclear || this.running.waiting) return false;
    this.running = null;
    this.#changed();
    return true;
  }

  close() {
    this.result = null;
    this.#changed();
  }

  async #run(message, about, code) {
    const running = { message, about, code, waiting: true };
    this.running = running;
    this.result = null;
    this.#changed();
    let answer;
    try {
      answer = await this.#call(message);
    } catch (error) {
      answer = { stored: false, code: error?.code ?? null };
    }
    const known = ["outdated", "conflict", ...REFUSED].includes(answer.code);
    if (!answer.stored && !known) {
      this.running = { ...running, code: answer.code, waiting: false };
      this.#changed();
      return null;
    }
    this.running = null;
    const differs = ["outdated", "conflict"].includes(answer.code);
    this.result = {
      state: answer.stored ? "stored" : differs ? answer.code : "refused",
      code: answer.code ?? null,
      message,
      about,
      answer,
      undo: Boolean(answer.stored) && !WITHOUT_UNDO.includes(message.kind),
    };
    this.#changed();
    return this.result;
  }
}

// ----------------------------------------------------------- texts and numbers

/** A text as it can be stored: spaces for tabs, no other control characters. */
export const clean = (text) =>
  text
    .replaceAll("\t", " ")
    .replaceAll("\r\n", "\n")
    .replace(/(?!\n)[\p{Cc}\p{Cs}]/gu, "");
export const cleanName = (text) => clean(text).replaceAll("\n", "").trim();

/**
 * What stays of a text just typed or pasted up to `cursor`: of the new part as
 * much as there is room for, and all of the text before (LOG-31.11). Characters
 * are counted like the server counts them.
 */
export function fitted(before, after, cursor, most) {
  if ([...after].length <= most) return { text: after, cursor };
  const tail = after.slice(cursor);
  const [old, typed] = [[...before], [...after.slice(0, cursor)]];
  let same = 0;
  while (same < typed.length && typed[same] === old[same]) same += 1;
  same = Math.min(same, Math.max(0, old.length - [...tail].length));
  const room = Math.max(0, most - same - [...tail].length);
  const head = typed.slice(0, same + room).join("");
  return { text: head + tail, cursor: head.length };
}

/** A number with a comma or point as decimal separator (LOG-31.12). */
export function number(text) {
  const found = /^[+-]?\d+(?:[.,]\d+)?$/.test(text.trim());
  return found ? { value: Number(text.trim().replace(",", ".")) } : { problem: "number" };
}

export function whole(text) {
  const found = number(text);
  if (found.problem || !Number.isInteger(found.value)) return { problem: "whole" };
  return found;
}
