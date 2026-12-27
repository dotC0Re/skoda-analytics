// The page in the sidebar: a custom element for Home Assistant (LOG-06).
// It keeps nothing in browser storage; the address names only the area.

import { h, nodes } from "./dom.js";
import { createFormat } from "./format.js";
import { CSS as STYLE } from "./style.js";
import { vehicle } from "./vehicle.js";
import { charges, filters, overview, quality, trips } from "./views.js";

const DOMAIN = "skoda_analytics";
const BASE = "/skoda-analytics";
const AREAS = { overview, trips, charges, vehicle, quality };
// where it is not the name of the area
const COMMANDS = { trips: "logbook", charges: "charge_entries", vehicle: "model" };
const TIMELESS = ["vehicle", "quality"]; // without a period and its filter
const PAGED = ["trips", "charges"];
// The content cannot be read now, but will be later: keep what is shown.
const WAITING = ["paused", "no_writer", "not_loaded", "timeout"];
const SMALL = 720;
const ATTEMPTS = 3;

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
  #root = h("div", {});
  #resize = new ResizeObserver(() => this.#measure());
  #onReady = () => this.#start();

  constructor() {
    super();
    const style = document.createElement("style");
    style.textContent = STYLE;
    this.attachShadow({ mode: "open" }).append(style, this.#root);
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
      this.#pages = null;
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
    this.#run += 1;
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
    return request;
  }

  /** The visible area with as many pages as wanted, all of one revision. */
  async #fetch(area, request, wanted) {
    const name = COMMANDS[area] ?? area;
    for (let attempt = 1; ; attempt += 1) {
      try {
        const pages = [await this.#call(name, request)];
        while (pages.length < wanted && pages.at(-1).cursor) {
          const { revision, cursor } = pages.at(-1);
          pages.push(await this.#call(name, { ...request, revision, cursor }));
        }
        return pages;
      } catch (error) {
        if (error?.code !== "revision_changed" || attempt === ATTEMPTS) throw error;
      }
    }
  }

  async #load(info = false, extra = 0) {
    if (!this.#hass || !this.isConnected) return;
    this.#run += 1;
    const run = this.#run;
    const area = this.#area;
    this.#render();
    try {
      if (info || !this.#info) {
        const found = await this.#call("info");
        if (run !== this.#run) return;
        this.#info = found;
        this.#live = found.live;
      }
      const ids = this.#info.vehicles.map((v) => v.id);
      if (!ids.includes(this.#vehicle)) this.#vehicle = ids[0] ?? null;
      if (this.#vehicle === null) {
        this.#pages = null;
        this.#error = null;
        this.#render();
        return;
      }
      const request = this.#request();
      const id = JSON.stringify([area, request]);
      const loaded = id === this.#shown && this.#pages ? this.#pages.length : 1;
      const wanted = PAGED.includes(area) ? loaded + extra : 1;
      const pages = await this.#fetch(area, request, wanted);
      if (run !== this.#run) return;
      this.#pages = pages; // in one step
      this.#shown = id;
      this.#loadedAt = Date.now() * 1000;
      this.#waiting = Boolean(pages[0].database?.reason);
      this.#error = null;
      this.#render();
    } catch (error) {
      if (run === this.#run) this.#fail(error);
    }
  }

  #fail(error) {
    this.#error = error?.code || "unknown";
    this.#waiting = WAITING.includes(this.#error);
    if (this.#error === "unauthorized") this.#pages = null;
    this.#render();
  }

  // -- texts ----------------------------------------------------------------

  async #loadTexts() {
    const hass = this.#hass;
    const profile = this.#profile;
    this.#format = createFormat(
      { ...hass.locale, language: hass.locale?.language || hass.language },
      hass.config?.time_zone,
    );
    await hass.loadBackendTranslation("issues", DOMAIN);
    const localize = await hass.loadBackendTranslation("config_panel", DOMAIN);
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
      go: (area) => this.#go(area),
      toggle: (key) => this.#toggle(this.#open, key),
      toggleTable: (id) => this.#toggle(this.#tables, id),
      setGranularity: (granularity) => {
        this.#granularity = granularity;
        this.#date = null;
        this.#load();
      },
      setDate: (date) => {
        this.#date = date;
        this.#load();
      },
      loadMore: () => this.#load(false, 1),
    };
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
    if (!this.#texts || !this.#format) return;
    const c = this.#context();
    const focused = this.shadowRoot.activeElement?.dataset?.id;
    this.#showTip(null);
    this.#root.className = this.#small ? "small" : "";
    const scrolled = this.#root.querySelector("nav")?.scrollLeft ?? 0;
    this.#root.replaceChildren(this.#header(c), this.#main(c));
    this.#showArea(scrolled);
    if (focused) {
      this.#root
        .querySelector(`[data-id="${CSS.escape(focused)}"]`)
        ?.focus({ preventScroll: true });
    }
  }

  /** Keep the row of areas in place, but its current one visible (LOG-18.1). */
  #showArea(scrolled) {
    const nav = this.#root.querySelector("nav");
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
                    this.#vehicle = event.target.value;
                    this.#pages = null;
                    this.#load();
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
                onclick: () => this.#go(area),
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
    const ready = this.#pages && this.#shown.startsWith(`["${area}"`);
    let content = null;
    if (ready) content = AREAS[area](c);
    else if (this.#info && !this.#info.vehicles.length) {
      content = h("section", { class: "card" }, c.t("no_vehicle"));
    } else if (!this.#error) {
      content = h("section", { class: "card" }, c.t("loading"));
    }
    return h(
      "main",
      { "aria-busy": String(!ready && !this.#error) },
      nodes([
        this.#banner(c),
        !TIMELESS.includes(area) && this.#error !== "unauthorized" && this.#vehicle
          ? filters(ready ? c : { ...c, period: null })
          : null,
        content,
      ]),
    );
  }

  /** What the page needs to say about itself, at most one message. */
  #banner(c) {
    const button = (key, onclick) =>
      h("button", { class: "link", "data-id": key, onclick }, c.t(key));
    const card = (text, action) =>
      h("section", { class: "card banner", role: "status" }, text, action);
    const version = this.#panel?.config?.version;
    if (this.#info && version && this.#info.version !== version) {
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
