"""Config flows: hub, context sources, vehicle subentries (SRC-01, SRC-04, SRC-06).

The hub flow creates the data set only after explicit confirmation or takes
over an existing one (DBS-06); "Start over" renames an existing data set and
deletes nothing (BAK-07). The vehicle reconfiguration also imports the
MyŠkoda trip export (HIS-06).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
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
from homeassistant.util import dt as dt_util

from .binding import bind_vehicle, context_entity_ok, is_skoda_device, propose_easee
from .const import (
    CONF_CAPACITY,
    CONF_CONSENTS,
    CONF_DEVICE_ID,
    CONF_HISTORY_LOCATION,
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
from .history import SKIPPED, HistoryImportError, Plan, async_import, plan
from .roles import TEMPERATURE_ROLE, WALLBOX_ROLES, Consent
from .runtime import db_path
from .trips import Analysis, ParsedFile, TripFileError, analyse, parse, store

_WALLBOX_DEVICE = "wallbox_device"
_INCLUDE_WALLBOX = "include_wallbox"
_CONSENT_FIELDS = {
    "standard": Consent.STANDARD,
    "optional_charging_switch": Consent.OPTIONAL,
    "activity": Consent.ACTIVITY,
    "location": Consent.LOCATION,
}
_HISTORY_FIELD = "location_history"  # HIS-07
_FILE = "file"
_YES, _NO = "✓", "–"
_START, _END = "start", "end"
_CAPACITY = selector.NumberSelector(  # ENE-31.1, both limits included
    selector.NumberSelectorConfig(
        min=10,
        max=150,
        step="any",
        unit_of_measurement="kWh",
        mode=selector.NumberSelectorMode.BOX,
    )
)
_LOGGER = logging.getLogger(__name__)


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


def _suggest(value: Any) -> dict[str, Any]:
    """A value to start from that can be cleared; a default would come back."""
    return {"suggested_value": value} if value else {}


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
        known = {
            CONF_TEMPERATURE: defaults.get(CONF_TEMPERATURE, []),
            _INCLUDE_WALLBOX: bool(defaults.get(CONF_WALLBOX)),
        }
        if user_input is not None:
            known = user_input  # stays after an error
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
                    CONF_TEMPERATURE,
                    description=_suggest(known.get(CONF_TEMPERATURE)),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain="sensor", device_class="temperature", multiple=True
                    )
                ),
                vol.Optional(
                    _INCLUDE_WALLBOX, default=bool(known.get(_INCLUDE_WALLBOX))
                ): selector.BooleanSelector(),
                vol.Optional(
                    _WALLBOX_DEVICE, description=_suggest(known.get(_WALLBOX_DEVICE))
                ): selector.DeviceSelector(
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
                elif reg_id in selection.values():
                    errors[role] = "used_twice"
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
        if user_input is not None:
            defaults = user_input  # stays after an error
        fields: dict[Any, Any] = {}
        for role, spec in WALLBOX_ROLES.items():
            marker = vol.Required if spec.required else vol.Optional
            key = marker(role, description=_suggest(defaults.get(role)))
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
        self._start_over = False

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
        """Rename the existing data set after confirmation (BAK-07).

        Not before the last step: a closed dialog changes nothing.
        """
        if user_input is not None:
            self._start_over = True
            return await self.async_step_context()
        return self.async_show_form(step_id="start_over")

    async def _async_done(self) -> ConfigFlowResult:
        if self._start_over:
            await self.hass.async_add_executor_job(_retire, db_path(self.hass))
        return self.async_create_entry(
            title=TITLE, data={CONF_HUB_UUID: str(uuid.uuid4())}, options=self._context
        )


class HubOptionsFlow(_ContextSteps, OptionsFlow):
    """Change the context sources; import the Home Assistant history (HIS-05)."""

    def __init__(self) -> None:
        self._context: dict[str, Any] = {}
        self._proposal: dict[str, str] = {}
        self._plan: Plan | None = None
        self._task: asyncio.Task | None = None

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
        """Context sources, the history import or a rebuild of the evaluation."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["context", "import_history", "rebuild_evaluation"],
        )

    async def async_step_rebuild_evaluation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """ANA-05: raise the generation and recalculate everything (D-35)."""
        runtime = self._runtime()
        if runtime is None:
            return self.async_abort(reason="hub_not_ready")
        if user_input is None:
            return self.async_show_form(step_id="rebuild_evaluation")
        await runtime.evaluator.async_rebuild()
        return self.async_abort(reason="evaluation_rebuilding")

    async def _async_done(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._context)

    def _runtime(self) -> Any:
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return None
        runtime = entry.runtime_data
        return runtime if runtime.activated else None

    async def async_step_import_history(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the period; default: the 30 days before own recording (HIS-05)."""
        runtime = self._runtime()
        if runtime is None:
            return self.async_abort(reason="hub_not_ready")
        latest = dt_util.utcnow() - timedelta(seconds=runtime.params.import_lag)
        errors: dict[str, str] = {}
        if user_input is not None:
            start = dt_util.parse_datetime(user_input[_START])
            end = dt_util.parse_datetime(user_input[_END])
            if start is None or end is None:
                errors["base"] = "invalid_period"
            else:
                tz = dt_util.get_default_time_zone()
                start, end = (
                    (d if d.tzinfo else d.replace(tzinfo=tz)) for d in (start, end)
                )
                end = min(end, latest)
                if start >= end:
                    errors["base"] = "invalid_period"
                else:
                    self._plan = plan(
                        self.hass,
                        runtime.bindings,
                        round(start.timestamp() * 1_000_000),
                        round(end.timestamp() * 1_000_000),
                    )
                    return await self.async_step_import_history_preview()
        if user_input is None:
            first = await runtime.async_query(
                lambda db: db.conn.execute(
                    "SELECT min(activated_at) FROM session"
                ).fetchone()[0]
            )
            until = latest
            if first:
                until = min(datetime.fromtimestamp(first / 1e6, UTC), latest)
            user_input = {
                key: dt_util.as_local(at).strftime("%Y-%m-%d %H:%M:%S")
                for key, at in ((_START, until - timedelta(days=30)), (_END, until))
            }
        schema = vol.Schema(
            {
                vol.Required(key, default=user_input[key]): selector.DateTimeSelector()
                for key in (_START, _END)
            }
        )
        return self.async_show_form(
            step_id="import_history", data_schema=schema, errors=errors
        )

    async def async_step_import_history_preview(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Counts per group and skipped roles with reasons; no IDs (HIS-08)."""
        assert self._plan is not None
        if user_input is not None:
            return await self.async_step_import_history_run()
        groups = self._plan.groups()
        return self.async_show_form(
            step_id="import_history_preview",
            data_schema=vol.Schema({}),
            description_placeholders={
                "vehicle": str(groups["vehicle"]),
                "context": str(groups["installation"]),
                "skipped": str(sum(self._plan.skipped.values()) or _NO),
                **{k: str(self._plan.skipped[k]) for k in SKIPPED},
                "start": _day_time(self._plan.start_us),
                "end": _day_time(self._plan.end_us),
            },
        )

    async def async_step_import_history_run(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Run in a task; the flow shows progress meanwhile."""
        if self._task is None:
            runtime = self._runtime()
            if runtime is None:
                return self.async_abort(reason="hub_not_ready")
            assert self._plan is not None
            self._task = self.hass.async_create_task(
                runtime.evaluator.async_imported(
                    async_import(self.hass, runtime, self._plan)
                )
            )
        if not self._task.done():
            return self.async_show_progress(
                step_id="import_history_run",
                progress_action="import_history",
                progress_task=self._task,
            )
        return self.async_show_progress_done(next_step_id="import_history_result")

    async def async_step_import_history_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Counts per status; a failed run keeps its committed windows."""
        assert self._task is not None
        try:
            status, counts = self._task.result()
        except HistoryImportError as err:
            return self.async_abort(reason=err.reason)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("History import failed: %s", type(err).__name__)
            return self.async_abort(reason="history_failed")
        return self.async_abort(
            reason="history_partial" if status == "partial" else "history_imported",
            description_placeholders={
                key: str(counts[key])
                for key in ("roles", "imported", "matched", "duplicate", "conflict")
            },
        )


def _consent_schema(defaults: set[Consent], history: bool) -> dict[Any, Any]:
    return {
        **{
            vol.Optional(name, default=consent in defaults): (
                selector.BooleanSelector()
            )
            for name, consent in _CONSENT_FIELDS.items()
        },
        vol.Optional(_HISTORY_FIELD, default=history): selector.BooleanSelector(),
    }


def _capacity(user_input: dict[str, Any]) -> dict[str, float]:
    """The capacity of the vehicle data; an empty field stores none."""
    if CONF_CAPACITY not in user_input:
        return {}
    return {CONF_CAPACITY: user_input[CONF_CAPACITY]}


def _history(user_input: dict[str, Any], had_location: bool) -> bool | None:
    """HIS-07: needs location; revoking location revokes it. None = error."""
    wanted = bool(user_input.get(_HISTORY_FIELD))
    if wanted and not user_input.get("location"):
        return False if had_location else None
    return wanted


def _read_upload(hass: HomeAssistant, file_id: str, params: Any, tz: Any) -> Any:
    """Read the uploaded export in an executor job; HA deletes it afterwards."""
    from homeassistant.components.file_upload import (  # noqa: PLC0415
        process_uploaded_file,
    )

    try:
        with process_uploaded_file(hass, file_id) as path:
            if path.stat().st_size > params.csv_max_bytes:
                raise TripFileError("file_too_large")
            data = path.read_bytes()
    except ValueError:
        raise TripFileError("upload_failed") from None
    return parse(
        data, tz, params.csv_max_bytes, params.csv_max_rows, params.odometer_tolerance
    )


def _consents(user_input: dict[str, Any]) -> list[str]:
    return sorted(str(c) for name, c in _CONSENT_FIELDS.items() if user_input.get(name))


class VehicleSubentryFlow(ConfigSubentryFlow):
    """Add a vehicle: Škoda device, label, consents; re-attach known vehicles."""

    def __init__(self) -> None:
        self._vehicle: dict[str, Any] = {}
        self._orphans: dict[str, str] = {}
        self._parsed: ParsedFile | None = None
        self._analysis: Analysis | None = None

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
        errors: dict[str, str] = {}
        if user_input is not None:
            history = _history(user_input, had_location=False)
            if history is not None:
                return self.async_create_entry(
                    title=self._vehicle[CONF_LABEL],
                    data={
                        **self._vehicle,
                        CONF_CONSENTS: _consents(user_input),
                        CONF_HISTORY_LOCATION: history,
                        **_capacity(user_input),
                    },
                )
            errors["base"] = "history_needs_location"
        preview = bind_vehicle(
            self.hass,
            self._vehicle[CONF_VEHICLE_ID],
            self._vehicle[CONF_DEVICE_ID],
            set(Consent),
        )
        return self.async_show_form(
            step_id="consents",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Optional(CONF_CAPACITY): _CAPACITY,
                        **_consent_schema({Consent.STANDARD}, history=False),
                    }
                ),
                user_input,
            ),
            description_placeholders=_role_overview(preview),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Vehicle settings or the import of the MyŠkoda trip export."""
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["settings", "import_trips"]
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Label, capacity and consents; a revocation ends bindings (SEC-03)."""
        subentry = self._get_reconfigure_subentry()
        current = {Consent(c) for c in subentry.data.get(CONF_CONSENTS, [])}
        errors: dict[str, str] = {}
        if user_input is not None:
            history = _history(user_input, Consent.LOCATION in current)
            if history is not None:
                return self.async_update_and_abort(
                    self._get_entry(),
                    subentry,
                    title=user_input[CONF_LABEL],
                    data={
                        **{
                            k: v for k, v in subentry.data.items() if k != CONF_CAPACITY
                        },
                        CONF_LABEL: user_input[CONF_LABEL],
                        CONF_CONSENTS: _consents(user_input),
                        CONF_HISTORY_LOCATION: history,
                        **_capacity(user_input),
                    },
                )
            errors["base"] = "history_needs_location"
        schema = vol.Schema(
            {
                vol.Required(CONF_LABEL, default=subentry.data[CONF_LABEL]): (
                    selector.TextSelector()
                ),
                vol.Optional(CONF_CAPACITY): _CAPACITY,
                **_consent_schema(
                    current, bool(subentry.data.get(CONF_HISTORY_LOCATION))
                ),
            }
        )
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                schema, subentry.data if user_input is None else user_input
            ),
            errors=errors,
        )

    async def async_step_import_trips(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Upload of the MyŠkoda trip export (HIS-06, F-17)."""
        runtime = self._runtime()
        if runtime is None:
            return self.async_abort(reason="hub_not_ready")
        if "file_upload" not in self.hass.config.components:
            return self.async_abort(reason="upload_unavailable")
        errors: dict[str, str] = {}
        if user_input is not None:
            params = runtime.params
            tz = dt_util.get_default_time_zone()
            vehicle_id = self._get_reconfigure_subentry().data[CONF_VEHICLE_ID]
            try:
                parsed = await self.hass.async_add_executor_job(
                    _read_upload, self.hass, user_input[_FILE], params, tz
                )
            except TripFileError as err:
                errors[_FILE] = err.reason
            else:
                self._parsed = parsed
                self._analysis = await runtime.async_query(
                    lambda db: analyse(
                        db, vehicle_id, parsed, tz, params.odometer_tolerance
                    )
                )
                if self._analysis.plausibility == "odometer_mismatch":
                    return self.async_abort(reason="odometer_mismatch")
                return await self.async_step_import_preview()
        schema = vol.Schema(
            {
                vol.Required(_FILE): selector.FileSelector(
                    selector.FileSelectorConfig(accept=".csv")
                )
            }
        )
        return self.async_show_form(
            step_id="import_trips", data_schema=schema, errors=errors
        )

    async def async_step_import_preview(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show counts and dates only (HIS-08); write on confirmation."""
        assert self._parsed is not None and self._analysis is not None
        parsed, analysis = self._parsed, self._analysis
        subentry = self._get_reconfigure_subentry()
        location = bool(subentry.data.get(CONF_HISTORY_LOCATION))
        if user_input is not None:
            runtime = self._runtime()
            if runtime is None:
                return self.async_abort(reason="hub_not_ready")
            params = runtime.params
            tz = dt_util.get_default_time_zone()
            vehicle_id = subentry.data[CONF_VEHICLE_ID]
            try:
                result = await runtime.evaluator.async_imported(
                    runtime.async_transaction(
                        lambda db, session_no: store(
                            db,
                            session_no,
                            vehicle_id,
                            parsed,
                            tz,
                            params.odometer_tolerance,
                            location,
                        )
                    )
                )
            except TripFileError as err:
                return self.async_abort(reason=err.reason)
            return self.async_abort(
                reason="trips_imported",
                description_placeholders={
                    "new": str(result.new),
                    "duplicate": str(result.duplicate),
                    "conflict": str(result.conflict),
                },
            )
        return self.async_show_form(
            step_id="import_preview",
            data_schema=vol.Schema({}),
            description_placeholders={
                "new": str(analysis.new),
                "duplicate": str(analysis.duplicate),
                "conflict": str(analysis.conflict),
                "rejected": str(sum(parsed.rejected.values())),
                "incomplete": str(parsed.incomplete),
                "flagged": str(parsed.flagged_times),
                "first_day": analysis.first_day or _NO,
                "last_day": analysis.last_day or _NO,
                "checked": _YES if analysis.plausibility == "ok" else _NO,
                "known_file": _YES if analysis.already_imported else _NO,
                "coordinates": _YES if location else _NO,
            },
        )


def _day_time(us: int) -> str:
    return dt_util.as_local(datetime.fromtimestamp(us / 1e6, UTC)).strftime(
        "%Y-%m-%d %H:%M"
    )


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
