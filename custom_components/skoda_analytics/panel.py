"""The page in the sidebar (LOG-06): files, registration and removal.

The interface is optional for the recorder (D-46): without the frontend or
after a failed registration a warning is logged and recording continues.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, TITLE

_LOGGER = logging.getLogger(__name__)

URL_PATH: Final = "skoda-analytics"
ELEMENT: Final = "skoda-analytics-panel"
FILES: Final = Path(__file__).parent / "frontend"

_SERVED: HassKey[set[str]] = HassKey(f"{DOMAIN}_served")


async def async_register(hass: HomeAssistant, version: str) -> None:
    """Serve the files once per start and add the page if there is none yet."""
    try:
        if not {"frontend", "http"} <= hass.config.components:
            _LOGGER.warning("No page in the sidebar: the frontend is not running")
            return
        base = f"/{DOMAIN}_files/{version}"
        served = hass.data.setdefault(_SERVED, set())
        if base not in served:
            await hass.http.async_register_static_paths(
                [StaticPathConfig(base, str(FILES), True)]
            )
            served.add(base)
        if URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
            return
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=URL_PATH,
            webcomponent_name=ELEMENT,
            sidebar_title=TITLE,
            sidebar_icon="mdi:car-electric",
            module_url=f"{base}/panel.js",
            config={"version": version},
            require_admin=True,
        )
    except Exception as err:  # noqa: BLE001 - never stops the recorder (D-46)
        _LOGGER.warning("No page in the sidebar: %s", type(err).__name__)


@callback
def async_remove(hass: HomeAssistant) -> None:
    """Remove the page if it exists."""
    if URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, URL_PATH)
