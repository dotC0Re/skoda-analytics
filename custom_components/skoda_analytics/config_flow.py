"""Config flows: hub, context sources, vehicle subentries (SRC-01, SRC-04, SRC-06).

The hub flow creates the data set only after explicit confirmation or takes
over an existing one (DBS-06); "Start over" renames an existing data set and
deletes nothing (BAK-07).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .binding import bind_vehicle, context_entity_ok, is_skoda_device, propose_easee
from .const import (
    CONF_CONSENTS,
    CONF_DEVICE_ID,
    CONF_HUB_UUID,
    CONF_LABEL,
    CONF_TEMPERATURE,
    CONF_VEHICLE_ID,
    CONF_WALLBOX,
    DOMAIN,
    MAX_VEHICLES,
    SUBENTRY_VEHICLE,
    TITLE,
)
from .roles import TEMPERATURE_ROLE, WALLBOX_ROLES, Consent
from .runtime import db_path

_WALLBOX_DEVICE = "wallbox_device"
_INCLUDE_WALLBOX = "include_wallbox"
_CONSENT_FIELDS = {
    "standard": Consent.STANDARD,
    "optional_charging_switch": Consent.OPTIONAL,
    "activity": Consent.ACTIVITY,
    "location": Consent.LOCATION,
}


def _retire(path: Path) -> None:
    """Rename the data set and its journal (BAK-07); never deletes."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    for suffix in ("", "-journal"):
        source = path.with_name(path.name + suffix)
        if source.exists():
            source.rename(path.with_name(f"observations.{stamp}.retired.db{suffix}"))


def _reg_id(hass: HomeAssistant, entity_id: str) -> str | None:
    entry = er.async_get(hass).async_get(entity_id)
    return entry.id if entry else None


def _entity_id(hass: HomeAssistant, reg_id: str) -> str | None:
    entry = er.async_get(hass).async_get(reg_id)
    return entry.entity_id if entry else None


class _ContextSteps:
    """Steps "context" and "wallbox", shared by the hub flow and its options."""

    hass: HomeAssistant
    _context: dict[str, Any]
    _proposal: dict[str, str]

    def _context_defaults(self) -> dict[str, Any]:
        return {}

    def _show(self, **kwargs: Any) -> Any:
        raise NotImplementedError

    async def _async_done(self) -> Any:
        raise NotImplementedError

    async def async_step_context(self, user_input: dict[str, Any] | None = None) -> Any:
        """Outdoor temperature and wallbox (SRC-04, SRC-10)."""
        errors: dict[str, str] = {}
        defaults = self._context_defaults()
        if user_input is not None:
            temperature = []
            for entity_id in user_input.get(CONF_TEMPERATURE, []):
                reg_id = _reg_id(self.hass, entity_id)
                if reg_id is None or not context_entity_ok(
                    self.hass, TEMPERATURE_ROLE, entity_id
                ):
                    errors[CONF_TEMPERATURE] = "unsuitable"
                else:
                    temperature.append(reg_id)
            if not errors:
                self._context = {CONF_TEMPERATURE: temperature, CONF_WALLBOX: {}}
                device = user_input.get(_WALLBOX_DEVICE)
                if device or user_input.get(_INCLUDE_WALLBOX):
                    self._proposal = propose_easee(self.hass, device) if device else {}
                    return await self.async_step_wallbox()
                return await self._async_done()
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_TEMPERATURE, default=defaults.get(CONF_TEMPERATURE, [])
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain="sensor", device_class="temperature", multiple=True
                    )
                ),
                vol.Optional(
                    _INCLUDE_WALLBOX, default=bool(defaults.get(CONF_WALLBOX))
                ): selector.BooleanSelector(),
                vol.Optional(_WALLBOX_DEVICE): selector.DeviceSelector(
                    selector.DeviceSelectorConfig(integration="easee")
                ),
            }
        )
        return self._show(step_id="context", data_schema=schema, errors=errors)

    async def async_step_wallbox(self, user_input: dict[str, Any] | None = None) -> Any:
        """Wallbox roles: proposals for an Easee device, checked selection (SRC-11)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            selection: dict[str, str] = {}
            for role, spec in WALLBOX_ROLES.items():
                entity_id = user_input.get(role)
                if not entity_id:
                    continue
                reg_id = _reg_id(self.hass, entity_id)
                if reg_id is None or not context_entity_ok(self.hass, spec, entity_id):
                    errors[role] = "unsuitable"
                else:
                    selection[role] = reg_id
            if "wallbox_energy_total" not in selection and not errors:
                errors["wallbox_energy_total"] = "required"
            if not errors:
                self._context[CONF_WALLBOX] = selection
                return await self._async_done()
        defaults = {
            **{
                role: _entity_id(self.hass, reg_id)
                for role, reg_id in self._context_defaults()
                .get(CONF_WALLBOX, {})
                .items()
            },
            **self._proposal,
        }
        fields: dict[Any, Any] = {}
        for role, spec in WALLBOX_ROLES.items():
            marker = vol.Required if spec.required else vol.Optional
            default = defaults.get(role)
            key = marker(role, default=default) if default else marker(role)
            # no filter if the role also accepts entities without a device class
            device_classes = (
                [] if None in spec.device_classes else sorted(spec.device_classes)
            )
            fields[key] = selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=sorted(spec.domains),
                    **({"device_class": device_classes} if device_classes else {}),
                )
            )
        return self._show(
            step_id="wallbox", data_schema=vol.Schema(fields), errors=errors
        )


class SkodaAnalyticsConfigFlow(_ContextSteps, ConfigFlow, domain=DOMAIN):
    """Hub config flow (ARC-02): one hub per installation."""

    VERSION = 1

    def __init__(self) -> None:
        self._context: dict[str, Any] = {}
        self._proposal: dict[str, str] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Context sources can be changed later (SRC-01)."""
        return HubOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Vehicles are subentries of the hub."""
        return {SUBENTRY_VEHICLE: VehicleSubentryFlow}

    def _show(self, **kwargs: Any) -> ConfigFlowResult:
        return self.async_show_form(**kwargs)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create a data set or take over the existing one (DBS-06)."""
        exists = await self.hass.async_add_executor_job(db_path(self.hass).exists)
        if exists:
            return self.async_show_menu(
                step_id="user", menu_options=["use_existing", "start_over"]
            )
        return await self.async_step_create()

    async def async_step_create(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the creation of the data set; backup notice (BAK-08)."""
        if user_input is not None:
            return await self.async_step_context()
        return self.async_show_form(step_id="create")

    async def async_step_use_existing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Take over the existing data set; it is checked on start (DBS-07)."""
        return await self.async_step_context()

    async def async_step_start_over(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Rename the existing data set after confirmation (BAK-07)."""
        if user_input is not None:
            await self.hass.async_add_executor_job(_retire, db_path(self.hass))
            return await self.async_step_context()
        return self.async_show_form(step_id="start_over")

    async def _async_done(self) -> ConfigFlowResult:
        return self.async_create_entry(
            title=TITLE, data={CONF_HUB_UUID: str(uuid.uuid4())}, options=self._context
        )


class HubOptionsFlow(_ContextSteps, OptionsFlow):
    """Change the context sources of the hub."""

    def __init__(self) -> None:
        self._context: dict[str, Any] = {}
        self._proposal: dict[str, str] = {}

    def _context_defaults(self) -> dict[str, Any]:
        options = self.config_entry.options
        return {
            CONF_TEMPERATURE: [
                e
                for r in options.get(CONF_TEMPERATURE, [])
                if (e := _entity_id(self.hass, r))
            ],
            CONF_WALLBOX: options.get(CONF_WALLBOX, {}),
        }

    def _show(self, **kwargs: Any) -> ConfigFlowResult:
        return self.async_show_form(**kwargs)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start with the context sources."""
        return await self.async_step_context()

    async def _async_done(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._context)


def _consent_schema(defaults: set[Consent]) -> dict[Any, Any]:
    return {
        vol.Optional(name, default=consent in defaults): selector.BooleanSelector()
        for name, consent in _CONSENT_FIELDS.items()
    }


def _consents(user_input: dict[str, Any]) -> list[str]:
    return sorted(str(c) for name, c in _CONSENT_FIELDS.items() if user_input.get(name))


class VehicleSubentryFlow(ConfigSubentryFlow):
    """Add a vehicle: Škoda device, label, consents; re-attach known vehicles."""

    def __init__(self) -> None:
        self._vehicle: dict[str, Any] = {}
        self._orphans: dict[str, str] = {}

    def _runtime(self) -> Any:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return None
        runtime = entry.runtime_data
        return runtime if runtime.activated else None

    def _bound_devices(self) -> set[str]:
        return {
            s.data[CONF_DEVICE_ID]
            for s in self._get_entry().subentries.values()
            if s.subentry_type == SUBENTRY_VEHICLE
        }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Offer re-attachment of vehicles of the data set (SRC-01)."""
        runtime = self._runtime()
        if runtime is None:
            return self.async_abort(reason="hub_not_ready")
        active = [
            s.data[CONF_VEHICLE_ID]
            for s in self._get_entry().subentries.values()
            if s.subentry_type == SUBENTRY_VEHICLE
        ]
        if len(active) >= MAX_VEHICLES:
            return self.async_abort(reason="max_vehicles")
        known = await runtime.async_query(
            lambda db: db.vehicles_with_last_observation()
        )
        self._orphans = {
            vehicle_id: f"{label} ({_when(last)})"
            for vehicle_id, label, last in known
            if vehicle_id not in active
        }
        if self._orphans:
            return self.async_show_menu(
                step_id="user", menu_options=["new_vehicle", "reattach"]
            )
        return await self.async_step_new_vehicle()

    def _check_device(self, device_id: str) -> str | None:
        if not is_skoda_device(self.hass, device_id):
            return "not_skoda"
        if device_id in self._bound_devices():
            return "already_bound"
        return None

    async def async_step_new_vehicle(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Select a Škoda device and a label; the vehicle gets its own UUID."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := self._check_device(user_input[CONF_DEVICE_ID]):
                errors[CONF_DEVICE_ID] = error
            else:
                self._vehicle = {
                    CONF_VEHICLE_ID: str(uuid.uuid4()),
                    CONF_DEVICE_ID: user_input[CONF_DEVICE_ID],
                    CONF_LABEL: user_input[CONF_LABEL],
                }
                return await self.async_step_consents()
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): selector.DeviceSelector(
                    selector.DeviceSelectorConfig(integration="skoda")
                ),
                vol.Required(CONF_LABEL): selector.TextSelector(),
            }
        )
        return self.async_show_form(
            step_id="new_vehicle", data_schema=schema, errors=errors
        )

    async def async_step_reattach(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Re-attach a vehicle of the data set after manual confirmation."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := self._check_device(user_input[CONF_DEVICE_ID]):
                errors[CONF_DEVICE_ID] = error
            else:
                vehicle_id = user_input[CONF_VEHICLE_ID]
                self._vehicle = {
                    CONF_VEHICLE_ID: vehicle_id,
                    CONF_DEVICE_ID: user_input[CONF_DEVICE_ID],
                    CONF_LABEL: self._orphans[vehicle_id].rsplit(" (", 1)[0],
                }
                return await self.async_step_consents()
        schema = vol.Schema(
            {
                vol.Required(CONF_VEHICLE_ID): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=k, label=v)
                            for k, v in self._orphans.items()
                        ]
                    )
                ),
                vol.Required(CONF_DEVICE_ID): selector.DeviceSelector(
                    selector.DeviceSelectorConfig(integration="skoda")
                ),
            }
        )
        return self.async_show_form(
            step_id="reattach", data_schema=schema, errors=errors
        )

    async def async_step_consents(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the detected roles and ask for consents (SRC-04, SRC-06)."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._vehicle[CONF_LABEL],
                data={**self._vehicle, CONF_CONSENTS: _consents(user_input)},
            )
        preview = bind_vehicle(
            self.hass,
            self._vehicle[CONF_VEHICLE_ID],
            self._vehicle[CONF_DEVICE_ID],
            set(Consent),
        )
        return self.async_show_form(
            step_id="consents",
            data_schema=vol.Schema(_consent_schema({Consent.STANDARD})),
            description_placeholders=_role_overview(preview),
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change label and consents; a revocation ends bindings (SEC-03)."""
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_and_abort(
                self._get_entry(),
                subentry,
                title=user_input[CONF_LABEL],
                data={
                    **subentry.data,
                    CONF_LABEL: user_input[CONF_LABEL],
                    CONF_CONSENTS: _consents(user_input),
                },
            )
        current = {Consent(c) for c in subentry.data.get(CONF_CONSENTS, [])}
        schema = vol.Schema(
            {
                vol.Required(CONF_LABEL, default=subentry.data[CONF_LABEL]): (
                    selector.TextSelector()
                ),
                **_consent_schema(current),
            }
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema)


def _when(last: int | None) -> str:
    if last is None:
        return "–"
    return datetime.fromtimestamp(last / 1e6, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _role_overview(preview: Any) -> dict[str, str]:
    def listing(items: list[str]) -> str:
        return ", ".join(sorted(items)) if items else "–"

    return {
        "available": listing([b.role for b in preview.bindings]),
        "disabled": listing(preview.disabled),
        "missing": listing(preview.missing_core),
    }
