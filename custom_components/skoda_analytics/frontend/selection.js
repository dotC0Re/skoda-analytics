// Several trips at once (LOG-33), without a view.

/** What makes a row the same one after a refresh: unit, kilometres and times. */
export const sameRow = (row) =>
  JSON.stringify([
    row.unit ?? null, row.odometer?.start ?? null, row.odometer?.end ?? null,
    row.start.lo, row.start.hi, row.end.lo, row.end.hi,
  ]);

export const selectable = (row) => row.class !== "unallocated" && row.state !== "open";

export class Selection {
  #rows = new Map();
  /** Rows that somebody else has changed meanwhile. */
  changed = new Set();
  /** How many trips "All" found, if it could not take them all. */
  all = null;

  /** How many trips dropped out with the last entry, or why it was refused. */
  lost = 0;
  reason = "";

  constructor(limit) {
    this.limit = limit;
  }

  get rows() {
    return [...this.#rows.values()];
  }

  get size() {
    return this.#rows.size;
  }

  get full() {
    return this.size >= this.limit;
  }

  has(row) {
    return this.#rows.has(sameRow(row));
  }

  toggle(row) {
    const id = sameRow(row);
    if (!this.#rows.delete(id)) {
      if (!selectable(row) || this.full) return;
      this.#rows.set(id, row);
      this.changed.delete(id);
    }
    this.all = null;
    this.lost = 0;
    this.reason = "";
  }

  /** Take all given rows, the newest first, beside those already ticked. */
  take(rows, openOnly) {
    const fits = (r) => selectable(r) && (!openOnly || r.driver_state === "open");
    const more = rows.filter((r) => fits(r) && !this.has(r));
    const all = this.size + more.length;
    for (const row of more.slice(0, this.limit - this.size)) {
      this.#rows.set(sameRow(row), row);
    }
    this.all = all > this.size ? all : null;
  }

  /** The rows after a refresh, with their present numbers (LOG-33.4). */
  refresh(rows) {
    const present = new Map(rows.map((r) => [sameRow(r), r]));
    const before = this.size;
    for (const id of [...this.#rows.keys()]) {
      if (present.has(id)) this.#rows.set(id, present.get(id));
      else this.#rows.delete(id);
    }
    if (this.size < before) this.all = null;
  }

  /** Take out the rows that an answer names; how many there were (LOG-33.6). */
  drop(targets) {
    const named = new Set(targets);
    const gone = [...this.#rows].filter(([, row]) => named.has(row.target));
    for (const [id] of gone) {
      this.#rows.delete(id);
      this.changed.add(id);
    }
    this.all = null;
    this.lost = gone.length;
    return gone.length;
  }

  isChanged(row) {
    return this.changed.has(sameRow(row));
  }

  get withDriver() {
    return this.rows.filter((r) => r.driver_state !== "open").length;
  }

  get allHidden() {
    return this.size > 0 && this.rows.every((r) => r.hidden);
  }

  targets(field) {
    return this.rows.map((r) => ({ target: r.target, expected: r.numbers[field] }));
  }
}
