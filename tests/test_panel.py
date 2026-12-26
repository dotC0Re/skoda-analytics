"""The page in the sidebar: files, registration, removal (LOG-06; T-LOG-04).

The test environment does not contain the frontend's files; a stand-in in
`hass.config.components` marks it as running.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.components import frontend, panel_custom
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.skoda_analytics.panel import URL_PATH

from .conftest import rows, setup_hub, until, vehicle
from .synthetic import add_skoda_vehicle


def _page(hass: HomeAssistant) -> Any:
    return hass.data.get(frontend.DATA_PANELS, {}).get(URL_PATH)


async def _frontend(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")


async def test_lifecycle(hass: HomeAssistant, hass_client_no_auth: Any) -> None:
    """One page, also during a reload; none after disabling and removing."""
    await _frontend(hass)
    entry = await setup_hub(hass, [vehicle(add_skoda_vehicle(hass).device_id)])
    page = _page(hass)
    assert page.require_admin and page.sidebar_title == "Škoda Analytics"
    url = page.config["_panel_custom"]["module_url"]
    version = entry.runtime_data.version
    assert f"/{version}/" in url and page.config["version"] == version
    response = await (await hass_client_no_auth()).get(url)
    assert response.status == 200 and "javascript" in response.content_type
    routes = len(hass.http.app.router.resources())

    removed = []
    hass.bus.async_listen("panels_updated", lambda _e: removed.append(1))
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert _page(hass) is page and not removed
    assert len(hass.http.app.router.resources()) == routes

    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    assert _page(hass) is None
    await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    assert _page(hass) is not None
    await hass.config_entries.async_remove(entry.entry_id)
    assert _page(hass) is None


@pytest.mark.parametrize("missing", ["http", "frontend", "failure"])
async def test_recording_without_a_page(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    missing: str,
) -> None:
    """D-46: a warning, and the recorder works unchanged."""
    if missing == "http":
        hass.config.components.add("frontend")
    elif missing == "frontend":
        assert await async_setup_component(hass, "http", {})
    else:
        await _frontend(hass)

        async def fail(*_args: Any, **_kwargs: Any) -> None:
            raise ValueError("synthetic")

        monkeypatch.setattr(panel_custom, "async_register_panel", fail)
    car = add_skoda_vehicle(hass)
    entry = await setup_hub(hass, [vehicle(car.device_id)])
    assert _page(hass) is None
    assert caplog.text.count("No page in the sidebar") == 1
    hass.states.async_set(car.entity_ids[("sensor", "mileage")], "4242")
    found = "SELECT count(*) FROM observation WHERE value_num = 4242"
    assert await rows(hass, entry, found) == [(1,)]
    await until(hass, lambda: entry.runtime_data.monitor.recording == "recording")
