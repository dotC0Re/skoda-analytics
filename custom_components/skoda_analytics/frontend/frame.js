// What surrounds every area: header, row of areas and what the page needs to
// say about itself.

import { h } from "./dom.js";
import { errorText } from "./reading.js";

/** The button of a small window that opens the menu of Home Assistant. */
const menuButton = (c, onclick) =>
  h(
    "button",
    { class: "menu", "data-id": "menu", "aria-label": c.t("menu"), onclick },
    h("i"),
    h("i"),
    h("i"),
  );

function vehicleList(c, { vehicles, vehicle, setVehicle }) {
  return h(
    "select",
    {
      "data-id": "vehicle",
      "aria-label": c.t("vehicle_label"),
      onchange: (event) => {
        const { value } = event.target;
        event.target.value = vehicle; // unless it is allowed
        setVehicle(value);
      },
    },
    vehicles.map((v) => h("option", { value: v.id, selected: v.id === vehicle }, v.label)),
  );
}

/** `areas` are the names in their order, `openMenu` is null without a button. */
export function header(c, about) {
  const { areas, area, vehicles, openMenu } = about;
  return h(
    "header",
    {},
    h(
      "div",
      { class: "bar" },
      h(
        "div",
        { class: "title" },
        openMenu ? menuButton(c, openMenu) : null,
        h("h1", {}, c.t("title")),
        vehicles.length > 1 ? vehicleList(c, about) : null,
      ),
      h(
        "nav",
        { "aria-label": c.t("areas") },
        areas.map((name) =>
          h(
            "button",
            {
              "data-id": `area-${name}`,
              "aria-current": name === area ? "page" : null,
              onclick: () => c.go(name),
            },
            c.tv("area", name),
          ),
        ),
      ),
    ),
  );
}

/** Keep the row of areas in place, but its current one visible (LOG-18.1). */
export function showArea(nav, scrolled) {
  nav.scrollLeft = scrolled;
  const row = nav.getBoundingClientRect();
  const own = nav.querySelector("[aria-current]").getBoundingClientRect();
  if (own.left < row.left) nav.scrollLeft += own.left - row.left;
  else if (own.right > row.right) nav.scrollLeft += own.right - row.right;
}

/** The value of a bar of a chart, above it. */
export class Tip {
  #root;
  #element = null;

  constructor(root) {
    this.#root = root;
  }

  hide() {
    this.#element?.remove();
    this.#element = null;
  }

  /** Without a target it only hides. */
  show(target, value, label) {
    this.hide();
    if (!target) return;
    const tip = h("div", { class: "tip", role: "presentation" }, h("b", {}, value), label);
    this.#element = tip;
    this.#root.append(tip);
    const box = target.getBoundingClientRect();
    const x = box.x + box.width / 2 - tip.offsetWidth / 2;
    tip.style.left = `${Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, x))}px`;
    tip.style.top = `${Math.max(8, box.y - tip.offsetHeight - 8)}px`;
  }
}

/** What the page needs to say about itself, at most one message. */
export function banner(c, { outdated, error, retry }) {
  const button = (key, onclick) =>
    h("button", { class: "link", "data-id": key, onclick }, c.t(key));
  const card = (text, action) =>
    h("section", { class: "card banner", role: "status" }, text, action);
  if (outdated) return card(c.t("new_version"), button("reload", () => location.reload()));
  if (error) {
    return card(errorText(c, error), error === "unauthorized" ? null : button("retry", retry));
  }
  if (c.live && !c.live.loaded) return card(c.tv("error", "not_loaded"));
  if (c.live?.paused) return card(c.tv("error", "paused"));
  return null;
}
