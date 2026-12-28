// The page in the sidebar: a custom element for Home Assistant (LOG-06).
// It keeps nothing in browser storage; the address names only the area. While
// an input is open, the page is not built anew (LOG-31.9): `#missed` notes what
// was left out until `#close` makes up for it.

import { charges } from "./charging.js";
import { h, nodes } from "./dom.js";
import { Entering } from "./entering.js";
import { described, entries } from "./entries.js";
import { createForm, formId } from "./forms.js";
import { createFormat } from "./format.js";
import { selectionBar, trips } from "./logbook.js";
import { sameRow, Selection } from "./selection.js";
import { choice, figureOf, PARTS, requestOf, statistics } from "./stats.js";
import { CSS as STYLE } from "./style.js";
import { vehicle } from "./vehicle.js";
import { VERSION } from "./version.js";
import { filters, overview, quality } from "./views.js";

const DOMAIN = "skoda_analytics";
const BASE = "/skoda-analytics";
const AREAS = { overview, trips, charges, statistics, vehicle, entries, quality };
// where it is not the name of the area
const COMMANDS = {
  trips: "logbook",
  charges: "charge_entries",
  vehicle: "model",
  entries: "corrections",
};
const BESIDE = { vehicle: "markers", entries: "drivers" }; // a second command
const TIMELESS = ["vehicle", "entries", "quality"]; // without a period and its filter
const PAGED = ["trips", "charges", "entries"];
// of the statistics (LOG-38.3): the date is today as long as there is none
const ASK = { kind: "year", date: null, to: null, filter: "", figure: "distance" };
const NO_FILTER = { driver: null, hidden: false, sessions: false };
const OF_DRIVERS = ["create_driver", "rename_driver", "set_driver_active"];
// Codes with a text of their own; all others are "Not saved" (section Texts).
const REFUSALS = ["name_taken", "driver_inactive", "not_allowed", "outside", "overlap"];
// The content cannot be read now, but will be later: keep what is shown.
const WAITING = ["paused", "no_writer", "not_loaded", "timeout"];
const SMALL = 720;
const ATTEMPTS = 3;
const TEXTS_AGAIN = 5000; // ms

class SkodaAnalyticsPanel extends HTMLElement {
  #hass = null;
  #panel = null;
  #area = "overview";
  #granularity = "month";
  #date = null;
  #vehicle = null;
  #info = null;
  #live = null;
  #pages = null; // of the visible area
  #shown = ""; // which request #pages belong to
  #loadedAt = 0;
  #error = null;
  #waiting = false; // content is missing until it can be read again
  #open = new Set();
  #tables = new Set(); // charts shown as a table
  #small = false;
  #narrow = false;
  #texts = null;
  #format = null;
  #profile = "";
  #unsubscribe = null;
  #run = 0;
  #tip = null;
  #beside = {}; // the answer of the second command
  #drivers = []; // the latest ones, for texts in every area
  #from = null; // the button an entry was made with
  #filter = { ...NO_FILTER };
  #ask = { ...ASK };
  #energy = "ready"; // the last known state: which figures exist
  #form = null;
  #choosing = false; // a list is open
  #missed = false; // a loading left out while an input is open
  #infoDue = false; // `info` is to be read with the next loading
  #extra = 0; // further pages asked for
  #loading = false;
  #reopen = null; // an input to open again after loading (LOG-31.8)
  #selection = null;
  #taking = null; // "All" waits for all pages: only those without a driver?
  #message = null; // what the lower bar says instead of the result
  #entering = new Entering(
    (message) => this.#call("command", message),
    () => this.#onEntering(),
  );
  #page = h("div", { class: "page" });
  #status = h("p");
  #buttons = h("div", { class: "acts" });
  #foot = h("div", { class: "foot", hidden: true }, this.#status, this.#buttons);
  #voice = h("p", { class: "voice", role: "status" }); // reads the bar out
  #said = null; // the answer and the text read out last
  #root = h("div", {}, this.#voice, this.#page, this.#foot);
  #resize = new ResizeObserver(() => this.#measure());
  #onReady = () => this.#start();

  constructor() {
    super();
    const style = document.createElement("style");
    style.textContent = STYLE;
    this.attachShadow({ mode: "open" }).append(style, this.#root);
    // before the handlers of the lists, which draw
    for (const type of ["pointerdown", "keydown", "change", "focusout"]) {
      this.#page.addEventListener(type, (event) => this.#onList(event), true);
    }
  }

  // -- properties set by Home Assistant ------------------------------------

  set hass(hass) {
    const first = this.#hass === null;
    this.#hass = hass;
    this.toggleAttribute("dark", Boolean(hass.themes?.darkMode));
    // Called for every state change anywhere: only the profile matters here.
    const profile = JSON.stringify([
      hass.language,
      hass.locale,
      hass.config?.time_zone,
      hass.dockedSidebar === "always_hidden",
    ]);
    if (profile !== this.#profile) {
      this.#profile = profile;
      this.#loadTexts();
    }
    if (first && this.isConnected) this.#connect();
  }

  get hass() {
    return this.#hass;
  }

  set panel(panel) {
    this.#panel = panel;
  }

  set narrow(narrow) {
    if (narrow !== this.#narrow) {
      this.#narrow = narrow;
      this.#render();
    }
  }

  set route(route) {
    const name = (route?.path || "").split("/")[1];
    const area = Object.hasOwn(AREAS, name) ? name : "overview";
    if (area !== this.#area) {
      this.#area = area;
      this.#leave();
      this.#load();
      this.scrollIntoView({ block: "start" });
    }
  }

  connectedCallback() {
    this.#resize.observe(this);
    this.#measure();
    if (this.#hass) this.#connect();
  }

  disconnectedCallback() {
    this.#resize.disconnect();
    this.#showTip(null);
    this.#hass?.connection.removeEventListener("ready", this.#onReady);
    this.#stop();
    // Home Assistant removes the page after some minutes in the background and
    // puts it back later: an input and a selection stay (LOG-31.10).
    this.#run += 1;
    this.#loading = false;
  }

  // -- connection -----------------------------------------------------------

  #connect() {
    const connection = this.#hass.connection;
    connection.removeEventListener("ready", this.#onReady);
    connection.addEventListener("ready", this.#onReady);
    this.#start();
  }

  #stop() {
    const unsubscribe = this.#unsubscribe;
    this.#unsubscribe = null;
    unsubscribe?.then((end) => end()).catch(() => {});
  }

  /** Subscribe and load; again after every reconnection. */
  async #start() {
    this.#stop();
    const pending = this.#hass.connection.subscribeMessage(
      (event) => this.#onEvent(event),
      { type: `${DOMAIN}/subscribe` },
      { resubscribe: false },
    );
    this.#unsubscribe = pending;
    pending.catch((error) => {
      if (this.#unsubscribe === pending) this.#fail(error);
    });
    await this.#load(true);
  }

  #onEvent(event) {
    if (event.type === "published") {
      this.#load();
      return;
    }
    const before = this.#live;
    this.#live = event.live;
    const readable = (live) => live?.loaded && !live.paused;
    const back =
      this.#waiting &&
      readable(event.live) &&
      (!readable(before) || before.recording !== event.live.recording);
    const moved = before && before.time_zone !== event.live.time_zone;
    const reloaded = before && !before.loaded && event.live.loaded;
    if (reloaded || back || moved || this.#area === "quality") {
      this.#load(Boolean(reloaded));
    } else {
      this.#render();
    }
  }

  #call(name, data = {}) {
    return this.#hass.callWS({ type: `${DOMAIN}/${name}`, ...data });
  }

  // -- content --------------------------------------------------------------

  #request() {
    const request = { vehicle: this.#vehicle };
    if (!TIMELESS.includes(this.#area)) {
      request.granularity = this.#granularity;
      if (this.#date) request.date = this.#date;
    }
    const { driver, hidden, sessions } = this.#filter;
    if (this.#area === "trips" && driver) request.driver = driver;
    if (this.#area === "trips" && hidden) request.hidden = true;
    if (this.#area === "charges" && sessions) request.sessions = true;
    return request;
  }

  /**
   * The visible area with as many pages as wanted, all of one revision, and at
   * least up to the day `until`: a new day moves the others (LOG-33.4).
   */
  async #fetch(area, request, wanted, until) {
    const name = COMMANDS[area] ?? area;
    for (let attempt = 1; ; attempt += 1) {
      try {
        const pages = [await this.#call(name, request)];
        const reached = () => (pages.at(-1).days?.at(-1)?.date ?? "") <= until;
        while (pages.at(-1).cursor && (pages.length < wanted || !reached())) {
          const { revision, cursor } = pages.at(-1);
          pages.push(await this.#call(name, { ...request, revision, cursor }));
        }
        return pages;
      } catch (error) {
        if (error?.code !== "revision_changed" || attempt === ATTEMPTS) throw error;
      }
    }
  }

  /**
   * A period and its parts, both of one state (LOG-38.2). A figure that does
   * not exist without energy gives way to the distance.
   */
  async #fetchStatistics() {
    const asked = this.#ask;
    const request = {
      vehicle: this.#vehicle,
      ...requestOf(asked, this.#format.iso(Date.now() * 1000)),
    };
    const parts = PARTS[asked.kind];
    for (let attempt = 1; ; attempt += 1) {
      const figure = figureOf(asked, this.#energy);
      const [whole, divided] = await Promise.all([
        this.#call("statistics", request),
        parts ? this.#call("statistics_parts", { ...request, parts, figure }) : null,
      ]);
      const same = (name) => !divided || whole[name] === divided[name];
      this.#energy = whole.energy_state;
      if (same("revision") && same("energy_state")) {
        if (!divided || figureOf(asked, this.#energy) === figure) return [whole, divided];
      }
      if (attempt === ATTEMPTS) throw { code: "changing" };
    }
  }

  /** A driver that is gone cannot be a filter any more (LOG-38.6). */
  #withoutDriver(error) {
    const gone = error?.code === "not_found" && this.#ask.filter.startsWith("driver:");
    if (!gone || this.#area !== "statistics") return false;
    this.#ask = { ...this.#ask, filter: "" };
    return true;
  }

  async #load(info = false, extra = 0) {
    if (!this.#hass || !this.isConnected) return;
    this.#infoDue ||= info || !this.#info;
    this.#extra = Math.max(this.#extra, extra);
    if (this.#form) {
      this.#missed = true;
      return;
    }
    this.#run += 1;
    const run = this.#run;
    this.#loading = true;
    const area = this.#area;
    this.#render();
    try {
      if (this.#infoDue) {
        const found = await this.#call("info");
        if (run !== this.#run) return;
        this.#info = found;
        this.#infoDue = false;
        this.#live = found.live;
      }
      const ids = this.#info.vehicles.map((v) => v.id);
      if (!ids.includes(this.#vehicle)) this.#setVehicle(ids[0] ?? null);
      if (this.#vehicle === null) {
        this.#loading = false;
        this.#pages = null;
        this.#error = null;
        this.#render();
        return;
      }
      const request = area === "statistics" ? this.#ask : this.#request();
      const id = JSON.stringify([area, request]);
      const same = id === this.#shown && this.#pages;
      const some = same && PAGED.includes(area) ? same.length + this.#extra : 1;
      const wanted = this.#taking === null ? some : Infinity;
      const until = (same && same.at(-1).days?.at(-1)?.date) || "9999";
      const second = BESIDE[area];
      const [pages, beside] = await Promise.all([
        area === "statistics"
          ? this.#fetchStatistics()
          : this.#fetch(area, request, wanted, until),
        second
          ? this.#call(second, second === "markers" ? { vehicle: this.#vehicle } : {})
          : {},
      ]);
      if (run !== this.#run) return;
      this.#loading = false;
      this.#extra = 0;
      this.#pages = pages; // in one step
      this.#beside = beside;
      this.#shown = id;
      this.#loadedAt = Date.now() * 1000;
      this.#waiting = Boolean(pages[0].database?.reason);
      this.#error = null;
      this.#afterLoading();
      this.#render();
    } catch (error) {
      if (run !== this.#run) return;
      if (this.#withoutDriver(error)) {
        this.#load();
        return;
      }
      // other figures than those chosen would stand below the choice
      if (area === "statistics" && this.#shown !== JSON.stringify([area, this.#ask])) this.#pages = null;
      this.#fail(error);
    }
  }

  #fail(error) {
    this.#loading = false;
    this.#taking = null;
    this.#extra = 0;
    this.#error = error?.code || "unknown";
    this.#waiting = WAITING.includes(this.#error);
    if (this.#error === "unauthorized") this.#pages = null;
    this.#afterLoading();
    this.#render();
  }

  /** The rows of the area as they are shown, from all its pages. */
  get #rows() {
    return (this.#pages ?? []).flatMap((p) => p.days ?? []).flatMap((d) => d.rows);
  }

  #afterLoading() {
    if (this.#outdated) this.#endSelection(); // nothing can be entered (LOG-31.14)
    if (this.#selection && this.#pages) {
      this.#selection.refresh(this.#rows);
      if (this.#taking !== null) this.#selection.take(this.#rows, this.#taking);
      this.#taking = null;
    }
    const wanted = this.#reopen;
    this.#reopen = null;
    if (wanted) this.#again(wanted);
  }

  // -- inputs ---------------------------------------------------------------

  /** The filter of the statistics ends with the vehicle (LOG-38.6). */
  #setVehicle(vehicle) {
    if (this.#vehicle !== null) this.#ask = { ...this.#ask, filter: "" };
    this.#vehicle = vehicle;
  }

  /** An input or a selection ends with its area, vehicle, period or filter. */
  #leave() {
    this.#pages = null;
    this.#form = null;
    this.#missed = false;
    this.#reopen = null;
    this.#endSelection();
    this.#message = null;
    if (!this.#entering.busy) this.#entering.close();
  }

  /** Whether the selected trips are on their way: no other ones then. */
  get #storingSelection() {
    return this.#entering.busy && this.#entering.running.about.selection === this.#selection;
  }

  #endSelection() {
    this.#selection = null;
    this.#taking = null;
  }

  /** Do something that closes an open input, unless its text would be lost. */
  #act(action) {
    const form = this.#form;
    if ((form?.changed && !form.local) || form?.locked) {
      form.warn(this.#t("entry.first_save"));
      form.element.scrollIntoView({ block: "center" });
      return;
    }
    const missed = form && this.#missed;
    const run = this.#run;
    this.#close(false);
    action();
    if (missed && run === this.#run) this.#load(); // else the action has loaded
  }

  /** Close the input and make up for what it held back, unless told not to. */
  #close(load = true) {
    const form = this.#form;
    if (!form) return;
    const missed = this.#missed;
    this.#form = null;
    this.#missed = false;
    // "Save anyway" would store what was just given up
    if (this.#entering.result?.about.form === form) this.#entering.close();
    if (missed && load) this.#load();
    else this.#render();
  }

  #edit(kind, item, values = null) {
    const c = this.#context();
    const form = createForm(c, kind, item, {
      cancel: () => this.#cancel(),
      save: () => this.#save(),
    });
    if (!form) return false;
    if (values) form.values = values;
    this.#missed = this.#loading;
    if (this.#loading) this.#run += 1;
    this.#loading = false;
    this.#form = form;
    if (item?.key) this.#open.add(item.key);
    this.#draw();
    this.#markBusy();
    form.element.scrollIntoView({ block: "center" });
    form.focus();
    return true;
  }

  #endForm() {
    this.#form = null;
    this.#missed = false;
  }

  #cancel() {
    if (!this.#form.locked) this.#close();
  }

  #save() {
    if (this.#form.local) {
      const found = this.#form.read();
      if (!found) return;
      this.#endForm();
      this.#choose(found);
      return;
    }
    if (this.#entering.busy) return;
    const fields = this.#form.read();
    this.#from = this.#form.id;
    if (fields) this.#store(fields, { form: this.#form });
  }

  /** The input of a changed row again, with its text (LOG-31.8). */
  #again({ area, vehicle, kind, item, values, text }) {
    const same = (row) =>
      item.type
        ? JSON.stringify([row.type, row.start, row.end]) ===
          JSON.stringify([item.type, item.start, item.end])
        : sameRow(row) === sameRow(item);
    const here = area === this.#area && vehicle === this.#vehicle;
    const found = here ? this.#rows.find(same) : undefined;
    const there = found && (!kind || this.#edit(kind, found, values));
    const says = this.#t(there || !here ? "entry.check" : "entry.gone");
    this.#message = there || !text ? says : `${says}: ${text}`;
    this.#drawFoot();
  }

  // -- storing --------------------------------------------------------------

  /** Send an entry; `about` is what its result needs to know again. */
  async #store(fields, about = {}) {
    if (this.#entering.busy) return;
    this.#message = null;
    const vehicle = OF_DRIVERS.includes(fields.kind) ? {} : { vehicle: this.#vehicle };
    this.#settle(
      await this.#entering.send(
        { ...vehicle, ...fields },
        { area: this.#area, ...about },
      ),
    );
  }

  /** What follows from a clear answer; null as long as there is none. */
  #settle(result) {
    if (!result) return;
    const { state, about, answer, message } = result;
    const form = about.form && about.form === this.#form ? about.form : null;
    const selection = about.selection === this.#selection ? this.#selection : null;
    if (state === "stored") {
      if (selection) this.#endSelection();
      if (form) this.#endForm();
      this.#load();
      return;
    }
    if (selection) {
      const lost = selection.drop(answer.targets ?? []);
      selection.reason = lost ? "" : this.#resultText(result);
      this.#entering.close();
      if (state !== "refused") this.#load();
      return;
    }
    if (state === "outdated") {
      const item = about.form?.item ?? about.item;
      if (form) this.#endForm();
      this.#reopen = item && {
        area: about.area,
        vehicle: message.vehicle ?? this.#vehicle,
        kind: form?.kind,
        item,
        values: form?.values,
        text: message.note,
      };
      this.#load();
    } else if (!form) this.#load(); // a tap shows what is there now
  }

  #onEntering() {
    const { busy } = this.#entering;
    this.#form?.lock(busy && this.#entering.running.about.form === this.#form);
    this.#markBusy();
    this.#drawFoot();
  }

  #markBusy() {
    for (const button of this.shadowRoot.querySelectorAll("[data-stores]")) {
      if (this.#entering.busy) button.setAttribute("aria-disabled", "true");
      else button.removeAttribute("aria-disabled");
    }
  }

  #anyway() {
    const { form } = this.#entering.result.about;
    let now = null;
    if (form && form === this.#form && !(now = form.read())) return;
    this.#entering.anyway(now).then((result) => this.#settle(result));
  }

  #discard() {
    const { form } = this.#entering.running.about;
    if (!this.#entering.discard()) return;
    if (form && form === this.#form) this.#endForm();
    this.#load();
  }

  /** `entry` is a command of the log or the one just stored (LOG-31.4). */
  #undo({ command, kind, redone, vehicle = this.#vehicle }) {
    const again = kind === "undo" && !redone;
    this.#store({ kind: "undo", concerns: command, vehicle }, { redone: again });
  }

  // -- the lower bar ----------------------------------------------------------

  /** Why nothing was stored, or what was. */
  #resultText({ state, code, message, about, answer }) {
    const c = this.#context();
    const { t } = c;
    if (state === "outdated") return t("entry.check");
    if (state === "refused") {
      if (code === "not_ended") return c.tv("state", "open");
      return REFUSALS.includes(code) ? c.tv("entry_error", code) : t("entry.not_saved");
    }
    if (state === "conflict") {
      return [t("entry.changed"), this.#present(c, message, answer)]
        .filter(Boolean)
        .join(" · ");
    }
    if (message.kind === "undo") return t(about.redone ? "entry.redone" : "entry.undone");
    const { kind, driver = null } = message;
    const fields = { ...message, unit: about.form?.item?.unit };
    const many = about.selection || message.targets?.length > 1;
    return [
      t("entry.saved"),
      OF_DRIVERS.includes(kind)
        ? ""
        : described(c, { kind, driver, fields, concerned: null }),
      many ? c.tn("entry.trips", message.targets.length) : "",
    ]
      .filter(Boolean)
      .join(" · ");
  }

  /** The present value of a conflict, if the answer has one. */
  #present(c, { kind }, { rows, driver }) {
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

  #bar(c) {
    const e = this.#entering;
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
      const known = [...WAITING, "unauthorized"].includes(code);
      // Only a lost connection has no code of its own.
      const lost = typeof code !== "string";
      const reason = known || lost ? c.tv("error", known ? code : "unknown") : "";
      return {
        text: [c.t("entry.unclear"), reason].filter(Boolean).join(" · "),
        buttons: [
          button("again", "entry.try_again", () =>
            e.again().then((result) => this.#settle(result)),
          ),
          button("discard", "entry.discard", () => this.#discard()),
        ],
      };
    }
    if (this.#selection) return selectionBar(c);
    const close = button("close", "entry.close", () => {
      this.#message = null;
      e.close();
    });
    if (this.#message) return { text: this.#message, buttons: [close] };
    const { result } = e;
    if (!result) return null;
    const { message, answer, about } = result;
    const undone = message.kind === "undo" && !about.redone;
    return {
      text: this.#resultText(result),
      buttons: [
        result.undo && c.canEnter
          ? button("undo", undone ? "entry.redo" : "entry.undo", () =>
              this.#undo({ ...message, redone: about.redone, command: answer.command }),
              true,
            )
          : null,
        e.renewable && c.canEnter
          ? button("anyway", "entry.anyway", () => this.#anyway(), true)
          : null,
        close,
      ],
    };
  }

  /** The bar changes in place, so that its text is announced (LOG-31.15). */
  #drawFoot() {
    if (!this.#texts || !this.#format) return;
    // The last result stays until there is an answer to the next entry.
    if (this.#entering.busy && !this.#entering.unclear && !this.#selection) return;
    const bar = this.#bar(this.#context());
    const active = this.shadowRoot.activeElement;
    const id = this.#buttons.contains(active) ? active.dataset.id : null;
    const text = bar?.text ?? "";
    if (this.#status.textContent !== text) this.#status.textContent = text;
    this.#say(text);
    this.#buttons.replaceChildren(...nodes(bar?.buttons ?? []));
    this.#foot.hidden = !bar;
    if (!id || this.#focus(this.#buttons, id)) return;
    if (this.#form) this.#form.focus(); // drawing finds its button if it closes
    else this.#find({ id: this.#from });
  }

  /** Read out what the bar says, the same text again for another result. */
  #say(text) {
    const answer = this.#entering.result ?? this.#entering.running;
    if (this.#said?.text === text && this.#said.answer === answer) return;
    this.#said = { text, answer };
    this.#voice.textContent = "";
    setTimeout(() => {
      if (this.#said.text === text) this.#voice.textContent = text;
    }, 100);
  }

  // -- texts ----------------------------------------------------------------

  async #loadTexts() {
    const hass = this.#hass;
    const profile = this.#profile;
    this.#format = createFormat(
      { ...hass.locale, language: hass.locale?.language || hass.language },
      hass.config?.time_zone,
    );
    let localize;
    try {
      await hass.loadBackendTranslation("issues", DOMAIN);
      localize = await hass.loadBackendTranslation("config_panel", DOMAIN);
    } catch {
      // The connection was lost: without texts there would be no page at all.
      setTimeout(() => {
        if (profile === this.#profile) this.#loadTexts();
      }, TEXTS_AGAIN);
      return;
    }
    if (profile !== this.#profile) return;
    this.#texts = localize;
    this.#render();
  }

  #t = (key, values) =>
    this.#texts(`component.${DOMAIN}.config_panel.${key}`, values);

  // -- rendering ------------------------------------------------------------

  #measure() {
    const small = this.offsetWidth < SMALL;
    if (small !== this.#small) {
      this.#small = small;
      this.#render();
    }
  }

  #context() {
    const t = this.#t;
    const f = this.#format;
    const act = (action) => (...args) => this.#act(() => action(...args));
    const drivers = this.#beside.drivers ?? this.#pages?.[0].drivers ?? this.#drivers;
    this.#drivers = drivers;
    return {
      t,
      f,
      tv: (group, value, values) => t(`${group}.${value}`, values),
      tn: (key, n) => t(`${key}.${f.plural(n)}`, { count: f.number(n) }),
      issue: (key) =>
        this.#texts(`component.${DOMAIN}.issues.${key}.title`) || key,
      now: () => Date.now() * 1000,
      loadedAt: this.#loadedAt,
      live: this.#live,
      pages: this.#pages,
      period: this.#pages?.[0].period ?? null,
      granularity: this.#granularity,
      open: this.#open,
      tables: this.#tables,
      small: this.#small,
      tip: (target, value, label) => this.#showTip(target, value, label),
      go: act((area) => this.#go(area)),
      toggle: act((key) => this.#toggle(this.#open, key)),
      toggleTable: act((id) => this.#toggle(this.#tables, id)),
      setGranularity: act((granularity) => {
        this.#granularity = granularity;
        this.#date = null;
        this.#narrowed();
      }),
      setDate: act((date) => {
        this.#date = date;
        this.#narrowed();
      }),
      stats: { ask: this.#ask, set: act((changes) => this.#choose(changes)) },
      loadMore: act(() => this.#load(false, 1)),
      // entering (LOG-31 to LOG-37)
      canEnter: this.#info?.version === VERSION,
      limits: this.#info?.limits,
      zone: this.#hass.config?.time_zone,
      drivers,
      driverName: (id) => drivers.find((d) => d.driver === id)?.name ?? "",
      markers: this.#beside.markers ?? [],
      filter: this.#filter,
      setFilter: act((changes) => {
        this.#filter = { ...this.#filter, ...changes };
        this.#narrowed();
      }),
      form: this.#form,
      formId,
      edit: act((kind, item) => this.#edit(kind, item)),
      busy: () => this.#entering.busy,
      from: (id) => (this.#from = id),
      store: act((fields, item) => this.#store(fields, { item })),
      undo: act((entry) => this.#undo(entry)),
      refusedUndo: (command) => {
        const { state, message } = this.#entering.result ?? {};
        return state === "refused" && message.kind === "undo" && message.concerns === command
          ? this.#resultText(this.#entering.result)
          : "";
      },
      selection: this.#selection,
      select: act(() => {
        this.#message = null; // the bar is for the selection now
        if (!this.#entering.busy) this.#entering.close();
        this.#selection = new Selection(this.#info.limits.items);
        this.#render();
      }),
      tick: (row) => {
        if (this.#storingSelection) return;
        this.#selection.toggle(row);
        this.#render();
      },
      selectAll: (openOnly) => {
        this.#taking = openOnly;
        this.#load();
      },
      storeSelected: (fields) => this.#store(fields, { selection: this.#selection }),
      endSelection: () => {
        this.#endSelection();
        this.#render();
      },
    };
  }

  /** Another period, filter or figure of the statistics. */
  #choose(changes) {
    this.#ask = { ...this.#ask, ...changes };
    this.#load();
  }

  /** Another period or filter: other rows. */
  #narrowed() {
    this.#endSelection();
    this.#load();
  }

  #toggle(set, key) {
    if (!set.delete(key)) set.add(key);
    this.#render();
  }

  #go(area) {
    history.pushState(null, "", `${BASE}/${area}`);
    window.dispatchEvent(
      new CustomEvent("location-changed", { detail: { replace: false } }),
    );
  }

  #showTip(target, value, label) {
    this.#tip?.remove();
    this.#tip = null;
    if (!target) return;
    this.#tip = h("div", { class: "tip", role: "presentation" }, h("b", {}, value), label);
    this.shadowRoot.append(this.#tip);
    const box = target.getBoundingClientRect();
    const { offsetWidth: w, offsetHeight: height } = this.#tip;
    const x = box.x + box.width / 2 - w / 2;
    this.#tip.style.left = `${Math.max(8, Math.min(innerWidth - w - 8, x))}px`;
    this.#tip.style.top = `${Math.max(8, box.y - height - 8)}px`;
  }

  #render() {
    // An open list would close; leaving it or choosing draws.
    if (this.#choosing && this.shadowRoot.activeElement?.matches("select")) return;
    if (!this.#form) this.#draw(); // closing it draws in any case
  }

  /** Whether a list of the page may be open: no event tells when it closes. */
  #onList(event) {
    if (!event.target.matches?.("select")) return;
    const opens = event.type === "pointerdown" || event.type === "keydown";
    this.#choosing = opens && !["Escape", "Tab"].includes(event.key);
    if (event.type === "focusout") this.#render();
  }

  #draw() {
    if (!this.#texts || !this.#format) return;
    const c = this.#context();
    const active = this.shadowRoot.activeElement;
    const place = this.#page.contains(active) ? this.#place(active) : null;
    this.#showTip(null);
    this.#root.className = this.#small ? "root small" : "root";
    const scrolled = this.#page.querySelector("nav")?.scrollLeft ?? 0;
    this.#page.replaceChildren(this.#header(c), this.#main(c));
    this.#showArea(scrolled);
    if (place) this.#find(place);
    this.#drawFoot();
  }

  // -- focus (LOG-31.15) ------------------------------------------------------

  /** Where an element stands, to find it or what took its place. */
  #place(element) {
    const row = element.closest("[data-row]");
    return {
      id: element.dataset.id,
      from: element.closest("[data-from]")?.dataset.from,
      row: row?.dataset.row,
      index: row ? [...this.#page.querySelectorAll("[data-row]")].indexOf(row) : -1,
    };
  }

  #focus(within, id) {
    const found = id && within.querySelector(`[data-id="${CSS.escape(id)}"]`);
    found?.focus({ preventScroll: true });
    return Boolean(found) && this.shadowRoot.activeElement === found;
  }

  #find({ id, from, row, index = -1 }) {
    if (this.#focus(this.#page, id) || this.#focus(this.#page, from)) return;
    const rows = [...this.#page.querySelectorAll("[data-row]")];
    const found = rows.find((r) => r.dataset.row === row) ?? rows[Math.min(index, rows.length - 1)];
    const target = found?.querySelector("button") ?? found ?? this.#page.querySelector("main .area");
    target?.focus({ preventScroll: true });
  }

  /** Keep the row of areas in place, but its current one visible (LOG-18.1). */
  #showArea(scrolled) {
    const nav = this.#page.querySelector("nav");
    nav.scrollLeft = scrolled;
    const row = nav.getBoundingClientRect();
    const own = nav.querySelector("[aria-current]").getBoundingClientRect();
    if (own.left < row.left) nav.scrollLeft += own.left - row.left;
    else if (own.right > row.right) nav.scrollLeft += own.right - row.right;
  }

  #header(c) {
    const vehicles = this.#info?.vehicles ?? [];
    const menu = this.#narrow || this.#hass.dockedSidebar === "always_hidden";
    return h(
      "header",
      {},
      h(
        "div",
        { class: "bar" },
        h(
          "div",
          { class: "title" },
          menu
            ? h(
                "button",
                {
                  class: "menu",
                  "data-id": "menu",
                  "aria-label": c.t("menu"),
                  onclick: () =>
                    this.dispatchEvent(
                      new CustomEvent("hass-toggle-menu", {
                        bubbles: true,
                        composed: true,
                      }),
                    ),
                },
                h("i"),
                h("i"),
                h("i"),
              )
            : null,
          h("h1", {}, c.t("title")),
          vehicles.length > 1
            ? h(
                "select",
                {
                  "data-id": "vehicle",
                  "aria-label": c.t("vehicle_label"),
                  onchange: (event) => {
                    const { value } = event.target;
                    event.target.value = this.#vehicle; // unless it is allowed
                    this.#act(() => {
                      this.#setVehicle(value);
                      this.#leave();
                      this.#load();
                    });
                  },
                },
                vehicles.map((v) =>
                  h(
                    "option",
                    { value: v.id, selected: v.id === this.#vehicle },
                    v.label,
                  ),
                ),
              )
            : null,
        ),
        h(
          "nav",
          { "aria-label": c.t("areas") },
          Object.keys(AREAS).map((area) =>
            h(
              "button",
              {
                "data-id": `area-${area}`,
                "aria-current": area === this.#area ? "page" : null,
                onclick: () => c.go(area),
              },
              c.tv("area", area),
            ),
          ),
        ),
      ),
    );
  }

  #main(c) {
    const area = this.#area;
    const heading = h("h2", { class: "area", tabindex: -1 }, c.tv("area", area));
    if (this.#outdated && this.#panel?.config?.version === this.#info.version) {
      const card = h("section", { class: "card banner", role: "status" }, c.t("restart"));
      return h("main", { "aria-busy": "false" }, heading, card);
    }
    const ready = this.#pages && this.#shown.startsWith(`["${area}"`);
    let content = null;
    if (ready) content = AREAS[area](c);
    else if (this.#info && !this.#info.vehicles.length) {
      content = h("section", { class: "card" }, c.t("no_vehicle"));
    } else if (!this.#error) {
      content = h("section", { class: "card" }, c.t("loading"));
    }
    const bar = area === "statistics" ? choice : TIMELESS.includes(area) ? null : filters;
    return h(
      "main",
      { "aria-busy": String(!ready && !this.#error) },
      nodes([
        heading,
        this.#banner(c),
        bar && this.#error !== "unauthorized" && this.#vehicle
          ? bar(ready ? c : { ...c, period: null, pages: null })
          : null,
        content,
      ]),
    );
  }

  /** The files are of another version than the program (LOG-31.14, D-86). */
  get #outdated() {
    return Boolean(this.#info) && this.#info.version !== VERSION;
  }

  /** What the page needs to say about itself, at most one message. */
  #banner(c) {
    const button = (key, onclick) =>
      h("button", { class: "link", "data-id": key, onclick }, c.t(key));
    const card = (text, action) =>
      h("section", { class: "card banner", role: "status" }, text, action);
    if (this.#outdated) {
      return card(
        c.t("new_version"),
        button("reload", () => location.reload()),
      );
    }
    if (this.#error) {
      const known = [...WAITING, "unauthorized"].includes(this.#error);
      return card(
        c.tv("error", known ? this.#error : "unknown"),
        this.#error === "unauthorized"
          ? null
          : button("retry", () => this.#start()),
      );
    }
    if (this.#live && !this.#live.loaded) return card(c.tv("error", "not_loaded"));
    if (this.#live?.paused) return card(c.tv("error", "paused"));
    return null;
  }
}

if (!customElements.get("skoda-analytics-panel")) {
  customElements.define("skoda-analytics-panel", SkodaAnalyticsPanel);
}
