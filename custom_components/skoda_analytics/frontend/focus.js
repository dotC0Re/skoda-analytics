// What must survive that the page is built anew: the focus and an open list
// (LOG-31.15).

const LIST_OPEN = 30_000; // ms

export class Focus {
  #root;
  #page;

  /** `root` is the shadow root, `page` the part that is built anew. */
  constructor(root, page) {
    this.#root = root;
    this.#page = page;
  }

  /** Where the focus stands, to find it or what took its place; or null. */
  place() {
    const element = this.#root.activeElement;
    if (!this.#page.contains(element)) return null;
    const row = element.closest("[data-row]");
    return {
      id: element.dataset.id,
      from: element.closest("[data-from]")?.dataset.from,
      row: row?.dataset.row,
      index: row ? [...this.#page.querySelectorAll("[data-row]")].indexOf(row) : -1,
    };
  }

  /** The ID of the element in `part` that has it, or null. */
  within(part) {
    const element = this.#root.activeElement;
    return part.contains(element) ? element.dataset.id : null;
  }

  /** Set it to the element with this ID, if there is one. */
  set(id, within = this.#page) {
    const found = id && within.querySelector(`[data-id="${CSS.escape(id)}"]`);
    found?.focus({ preventScroll: true });
    return Boolean(found) && this.#root.activeElement === found;
  }

  /** Set it to a place, its row, the row that took its place or the heading. */
  find({ id, from, row, index = -1 }) {
    if (this.set(id) || this.set(from)) return;
    const rows = [...this.#page.querySelectorAll("[data-row]")];
    const found = rows.find((r) => r.dataset.row === row) ?? rows[Math.min(index, rows.length - 1)];
    const target =
      found?.querySelector("button") ?? found ?? this.#page.querySelector("main .area");
    target?.focus({ preventScroll: true });
  }
}

/** Whether a list of the page may be open: drawing would close it. */
export class OpenList {
  #root;
  #draw;
  #choosing = false;
  #timer = null;

  /** `draw` is called when it was left or has been open for long. */
  constructor(root, page, draw) {
    this.#root = root;
    this.#draw = draw;
    // before the handlers of the lists, which draw
    for (const type of ["pointerdown", "keydown", "change", "focusout"]) {
      page.addEventListener(type, (event) => this.#on(event), true);
    }
  }

  get open() {
    return this.#choosing && Boolean(this.#root.activeElement?.matches("select"));
  }

  #on(event) {
    if (!event.target.matches?.("select")) return;
    const opens = event.type === "pointerdown" || event.type === "keydown";
    this.#choosing = opens && !["Escape", "Tab"].includes(event.key);
    clearTimeout(this.#timer);
    if (this.#choosing) {
      // closed without a choice: no event, but the page must go on
      this.#timer = setTimeout(() => {
        this.#choosing = false;
        this.#draw();
      }, LIST_OPEN);
    }
    if (event.type === "focusout") this.#draw();
  }
}
