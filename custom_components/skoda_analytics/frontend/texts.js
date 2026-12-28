// The texts and formats of the page in the language of the user (LOG-07).

import { createFormat } from "./format.js";

const AGAIN = 5000; // ms

export class Texts {
  format = null;
  #domain;
  #changed;
  #hass = null;
  #profile = "";
  #localize = null;

  /** `changed` is called with every new language, format or time zone. */
  constructor(domain, changed) {
    this.#domain = domain;
    this.#changed = changed;
  }

  get ready() {
    return Boolean(this.#localize && this.format);
  }

  /** Called for every state change anywhere: only the profile matters here. */
  update(hass) {
    this.#hass = hass;
    const profile = JSON.stringify([
      hass.language,
      hass.locale,
      hass.config?.time_zone,
      hass.dockedSidebar === "always_hidden",
    ]);
    if (profile === this.#profile) return;
    this.#profile = profile;
    this.#load();
  }

  async #load() {
    const hass = this.#hass;
    const profile = this.#profile;
    this.format = createFormat(
      { ...hass.locale, language: hass.locale?.language || hass.language },
      hass.config?.time_zone,
    );
    let localize;
    try {
      await hass.loadBackendTranslation("issues", this.#domain);
      localize = await hass.loadBackendTranslation("config_panel", this.#domain);
    } catch {
      // The connection was lost: without texts there would be no page at all.
      setTimeout(() => {
        if (profile === this.#profile) this.#load();
      }, AGAIN);
      return;
    }
    if (profile !== this.#profile) return;
    this.#localize = localize;
    this.#changed();
  }

  /** A text of the page. */
  t = (key, values) =>
    this.#localize(`component.${this.#domain}.config_panel.${key}`, values);

  /** The title of a repair issue, or its key. */
  issue = (key) =>
    this.#localize(`component.${this.#domain}.issues.${key}.title`) || key;
}
