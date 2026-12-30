// Pure functions of the page: locale, times, uncertain spans, axis (LOG-07,
// LOG-08). No DOM and no text: everything visible comes from translations.

export const HOUR = 3_600_000_000; // all times are µs UTC
export const MILE = 1.609344; // km

const NUMBER_LOCALES = {
  comma_decimal: ["en-US"],
  decimal_comma: ["de"],
  space_comma: ["fr"],
  quote_decimal: ["de-CH"],
};

/** Formatters for the profile's language, number and time format. */
export function createFormat(locale, timeZone) {
  const language = locale?.language || "en";
  // Texts exist in German and English only; dates must match them.
  const lang = /^(de|en)\b/.test(language) ? language : "en";
  const style = locale?.number_format;
  const numbers =
    style === "system" ? undefined : NUMBER_LOCALES[style] || [language];
  const clock = { 12: "h12", 24: "h23" }[locale?.time_format];
  const base = { timeZone };
  const cache = new Map();
  const dates = (options) => {
    const key = JSON.stringify(options);
    if (!cache.has(key)) {
      cache.set(key, new Intl.DateTimeFormat(lang, { ...base, ...options }));
    }
    return cache.get(key);
  };
  const at = (us) => new Date(us / 1000);
  const cycle = clock ? { hourCycle: clock } : {};
  const { hour12 } = dates({ hour: "numeric", ...cycle }).resolvedOptions();
  // "7:05 AM" and "07:05"; a time is never split at the end of a line.
  const time = (us) =>
    dates({ hour: hour12 ? "numeric" : "2-digit", minute: "2-digit", ...cycle })
      .format(at(us))
      .replace(/\s/g, "\u00a0");
  const iso = (us) => {
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat("en", {
        ...base,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      })
        .formatToParts(at(us))
        .map((p) => [p.type, p.value]),
    );
    return `${parts.year}-${parts.month}-${parts.day}`;
  };
  // A calendar date has no time zone: noon UTC is the same day everywhere used.
  const day = (date, options) =>
    new Intl.DateTimeFormat(lang, { timeZone: "UTC", ...options }).format(
      new Date(`${date}T12:00:00Z`),
    );
  const number = (value, digits = 0) =>
    new Intl.NumberFormat(numbers, {
      maximumFractionDigits: digits,
      ...(style === "none" ? { useGrouping: false } : {}),
    }).format(value);
  // Energies always show their decimal places, also 0.0 and 52.0.
  const fixed = (value, digits) =>
    new Intl.NumberFormat(numbers, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
      ...(style === "none" ? { useGrouping: false } : {}),
    }).format(Math.abs(value) < 0.5 / 10 ** digits ? 0 : value);
  const tenth = (value) => fixed(value, 1);
  const percent = (value) =>
    new Intl.NumberFormat(numbers, {
      style: "percent",
      maximumFractionDigits: 0,
    }).format(value);
  // "+8%"; what rounds to 0 has no sign.
  const signed = (value) =>
    new Intl.NumberFormat(numbers, {
      style: "percent",
      maximumFractionDigits: 0,
      signDisplay: "exceptZero",
    }).format(value);
  const plural = new Intl.PluralRules(lang);
  return {
    lang,
    time,
    iso,
    day,
    /** Two calendar dates as one range, e.g. "19 – 25 May 2031". */
    dates: (first, last) =>
      new Intl.DateTimeFormat(lang, {
        timeZone: "UTC", day: "numeric", month: "short", year: "numeric",
      }).formatRange(new Date(`${first}T12:00:00Z`), new Date(`${last}T12:00:00Z`)),
    week: isoWeek,
    number,
    percent,
    signed,
    plural: (n) => (plural.select(n) === "one" ? "one" : "other"),
    distance: (value, unit) => `${number(value, 1)} ${unit || "km"}`,
    /** A speed or distance given in km/h or km, in the unit of the odometer. */
    speed: (value, unit) => (unit === "mi" ? `${number(value / MILE)} mph` : `${number(value)} km/h`),
    length: (value, unit) => (unit === "mi" ? `${number(value / MILE, 1)} mi` : `${number(value)} km`),
    power: (value) => `${number(value, 1)} kW`,
    tenth,
    hundredth: (value) => fixed(value, 2),
    decimal: tenth(0).replace(/\p{Nd}/gu, ""),
    temperature: (value) => `${number(value)} °C`,
    energy: (value) => `${tenth(value)} kWh`,
    consumption: (value) => `${tenth(value)} kWh/100 km`,
    hour: (us) =>
      Number(
        new Intl.DateTimeFormat("en", {
          ...base,
          hour: "2-digit",
          hourCycle: "h23",
        }).format(at(us)),
      ),
    period: (granularity, start, end) =>
      granularity === "week"
        ? dates({ day: "numeric", month: "short", year: "numeric" }).formatRange(
            at(start),
            at(end - HOUR),
          )
        : dates(
            granularity === "month"
              ? { month: "long", year: "numeric" }
              : { year: "numeric" },
          ).format(at(start)),
  };
}

/** The calendar date before another one, also where a day has 23 or 25 hours. */
export const dayBefore = (date) =>
  new Date(Date.parse(`${date}T12:00:00Z`) - 86_400_000).toISOString().slice(0, 10);

/** The number of the ISO week of a date: that of its Thursday in its year. */
function isoWeek(date) {
  const at = new Date(`${date}T12:00:00Z`);
  at.setUTCDate(at.getUTCDate() + 3 - ((at.getUTCDay() + 6) % 7));
  return 1 + Math.floor((at - Date.UTC(at.getUTCFullYear(), 0, 1, 12)) / 604_800_000);
}

const known = (values) => values.filter((v) => v !== null && v !== undefined);

/**
 * The parts of an item to draw on one day: certain, or lighter where only
 * the bounds are known. Clipped to the day; a point has no length.
 */
export function spans(item, published, dayStart, dayEnd) {
  const { lo, hi } = item.start;
  const last = item.end.lo;
  let end = item.end.hi;
  if (end === null && item.state === "open" && published !== null) {
    end = Math.max(published, ...known([lo, hi, last]));
  }
  const parts = [];
  if (hi !== null && last !== null && last >= hi) {
    if (lo !== null && lo < hi) parts.push([lo, hi, false]);
    parts.push([hi, last, true]);
    if (end !== null && end > last) parts.push([last, end, false]);
  } else {
    const all = known([lo, hi, last, end]);
    if (all.length) parts.push([Math.min(...all), Math.max(...all), false]);
  }
  return parts
    .filter(([a, b]) => b >= dayStart && a < dayEnd && (a === b || b > dayStart))
    .map(([a, b, sure]) => ({
      from: Math.max(a, dayStart),
      to: Math.min(b, dayEnd),
      sure,
    }));
}

const EXACT = ["myskoda", "wallbox"];

/**
 * The short time of a row: which words and which times. `form` is `range`,
 * `since`, `after`, `before` or `unknown`.
 */
export function rowTime(item) {
  const start = item.start.hi ?? item.start.lo;
  let end = item.end.lo ?? item.end.hi;
  if (end !== null && start !== null && end < start) end = item.end.hi ?? end;
  const approx =
    !EXACT.includes(item.start.basis) ||
    (end !== null && !EXACT.includes(item.end.basis));
  if (start === null && end === null) return { form: "unknown", approx: false };
  if (start === null) return { form: "before", approx, end };
  if (item.state === "open") return { form: "since", approx, start };
  if (end === null) return { form: "after", approx, start };
  return { form: "range", approx, start, end };
}

/** An interval of one boundary: `at`, `range`, `before`, `after`, `unknown`. */
export function boundTime(bound) {
  const { lo, hi } = bound;
  if (lo === null && hi === null) return { form: "unknown" };
  if (lo === null) return { form: "before", end: hi };
  if (hi === null) return { form: "after", start: lo };
  return hi - lo < 60_000_000
    ? { form: "at", start: lo }
    : { form: "range", start: lo, end: hi };
}

/** Positions (0 to 1) of the local hours 0, 6, 12, 18 and 24 of a day. */
export function hourTicks(dayStart, dayEnd, hourOf) {
  return [0, 6, 12, 18, 24].map((hour) => {
    let at = hour === 24 ? dayEnd : dayStart + hour * HOUR;
    // On the day of a clock change the wall time is shifted.
    if (hour > 0 && hour < 24) at += (hour - hourOf(at)) * HOUR;
    return { hour, at: (at - dayStart) / (dayEnd - dayStart) };
  });
}

const STEPS = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000];

/** A round axis from `from` or 0 over all values: at most four steps. */
function round(from, top) {
  const over = (step) => {
    const min = Math.floor(from / step) * step;
    return { step, min, max: Math.max(Math.ceil(top / step) * step, min + step) };
  };
  const fits = ({ step, min, max }) => (max - min) / step <= 4;
  let step = STEPS.find((s) => fits(over(s))) ?? STEPS.at(-1);
  while (!fits(over(step))) step *= 2;
  return over(step);
}

/** The axis of a chart that begins at 0. */
export const axis = (values) => round(0, Math.max(...known(values), 1));

/** The axis of a chart that shows only the range of its values (LOG-18.9). */
export function span(values) {
  const numbers = values.filter(Number.isFinite); // with others no step would fit
  return numbers.length ? round(Math.min(...numbers), Math.max(...numbers)) : round(0, 1);
}

/** Heights of names in their order, at least `gap` apart and above `bottom`. */
export function apart(heights, gap, bottom) {
  const places = [];
  for (const y of heights) places.push(Math.max(y, (places.at(-1) ?? -Infinity) + gap));
  for (let i = places.length - 1, limit = bottom; i >= 0; i -= 1, limit = places[i + 1] - gap) {
    places[i] = Math.min(places[i], limit);
  }
  return places;
}
