"""Config flow for Škoda Analytics.

Phase 0: one confirmation step that creates the hub entry (ARC-02). It does
not create a database yet; context sources, the database confirmation
(DBS-06) and vehicle subentries follow with Recorder 0.1.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN, TITLE


class SkodaAnalyticsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Hub config flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the creation of the hub."""
        if user_input is not None:
            return self.async_create_entry(title=TITLE, data={})
        return self.async_show_form(step_id="user")
