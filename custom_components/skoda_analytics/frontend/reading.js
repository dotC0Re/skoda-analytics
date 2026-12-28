// What the page reads (LOG-33.4, LOG-38.2): commands of the areas, all answers
// of one revision. `call` sends a command; nothing is kept here.

import { figureOf, PARTS, requestOf } from "./stats.js";

// where it is not the name of the area
const COMMANDS = {
  trips: "logbook",
  charges: "charge_entries",
  vehicle: "model",
  entries: "corrections",
};
const BESIDE = { vehicle: "markers", entries: "drivers" }; // a second command
const PAGED = ["trips", "charges", "entries"];
// The content cannot be read now, but will be later: keep what is shown.
export const WAITING = ["paused", "no_writer", "not_loaded", "timeout"];
const ATTEMPTS = 3;

/** The text of an error code: every other one is "unknown". */
export const errorText = (c, code) =>
  c.tv("error", [...WAITING, "unauthorized"].includes(code) ? code : "unknown");

/** How many pages of an area are read when `shown` are to stay, and `extra` more. */
export const pagesOf = (area, shown, extra) =>
  shown && PAGED.includes(area) ? shown.length + extra : 1;

/**
 * An area with as many pages as wanted, all of one revision, and at least up to
 * the day `until`: a new day moves the others (LOG-33.4).
 */
export async function readArea(call, area, request, wanted, until) {
  const name = COMMANDS[area] ?? area;
  for (let attempt = 1; ; attempt += 1) {
    try {
      const pages = [await call(name, request)];
      const reached = () => (pages.at(-1).days?.at(-1)?.date ?? "") <= until;
      while (pages.at(-1).cursor && (pages.length < wanted || !reached())) {
        const { revision, cursor } = pages.at(-1);
        pages.push(await call(name, { ...request, revision, cursor }));
      }
      return pages;
    } catch (error) {
      if (error?.code !== "revision_changed" || attempt === ATTEMPTS) throw error;
    }
  }
}

/** The answer of the second command of an area. */
export async function readBeside(call, area, vehicle) {
  const name = BESIDE[area];
  if (!name) return {};
  return call(name, name === "markers" ? { vehicle } : {});
}

/**
 * A period and its parts, both of one state (LOG-38.2). A figure that does not
 * exist without energy gives way to the distance; `energy` is the last known
 * state of it, and `onEnergy` hears of the present one.
 */
export async function readStatistics(call, vehicle, ask, today, energy, onEnergy) {
  const request = { vehicle, ...requestOf(ask, today) };
  const parts = PARTS[ask.kind];
  for (let attempt = 1; ; attempt += 1) {
    const figure = figureOf(ask, energy);
    const [whole, divided] = await Promise.all([
      call("statistics", request),
      parts ? call("statistics_parts", { ...request, parts, figure }) : null,
    ]);
    const same = (name) => !divided || whole[name] === divided[name];
    energy = whole.energy_state;
    onEnergy(energy);
    if (same("revision") && same("energy_state")) {
      if (!divided || figureOf(ask, energy) === figure) return [whole, divided];
    }
    if (attempt === ATTEMPTS) throw { code: "changing" };
  }
}
