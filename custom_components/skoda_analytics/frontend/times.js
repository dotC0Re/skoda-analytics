// Date and time to the minute in the time zone of Home Assistant (LOG-31.13),
// whatever zone the browser has. Times are µs UTC, texts "2031-05-21T08:15".

export const MINUTE = 60_000_000;
const DAY = 1440 * MINUTE;

function parts(at, zone) {
  const format = new Intl.DateTimeFormat("en", {
    timeZone: zone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
  const found = format.formatToParts(new Date(at / 1000));
  return Object.fromEntries(found.map((p) => [p.type, p.value]));
}

/** The text of an input for a time. */
export function toText(at, zone) {
  const p = parts(at, zone);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

/** The times at which the clocks show a text: none, one or two, in their order. */
export function instants(text, zone) {
  const shown = Date.parse(`${text}:00Z`) * 1000;
  if (Number.isNaN(shown)) return [];
  const offset = (at) => Date.parse(`${toText(at, zone)}:00Z`) * 1000 - at;
  const found = [-DAY, DAY].map((d) => shown - offset(shown + d));
  return [...new Set(found)]
    .sort((a, b) => a - b)
    .filter((at) => toText(at, zone) === text);
}

/**
 * The time of a text within [lo, hi], null for no limit. A minute with a limit
 * in it stands for this limit; an end (`after` is its start) prefers the upper.
 */
export function resolve(text, zone, { lo = null, hi = null, after = null } = {}) {
  const found = instants(text.slice(0, 16), zone);
  if (!found.length) return { problem: text ? "gap" : "empty" };
  const holds = (at, limit) => limit !== null && at <= limit && limit < at + MINUTE;
  for (const at of found) {
    const limits = after === null ? [lo, hi] : [hi, lo];
    const value = limits.find((limit) => holds(at, limit)) ?? at;
    if (lo !== null && value < lo) continue;
    if (hi !== null && value > hi) continue;
    if (after !== null && value <= after) continue;
    return { value };
  }
  return { problem: "outside" };
}
