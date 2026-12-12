"""Redacted diagnostics (OPS-06): the means to check the data set on R (DBS-09)."""

from __future__ import annotations

import os
import stat
from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SkodaAnalyticsConfigEntry
from .runtime import db_path

# Never included in the first place; redacted as a second line of defence.
TO_REDACT = {
    "vin",
    "unique_id",
    "entity_reg_id",
    "entity_id",
    "device_id",
    "entry_id",
    "latitude",
    "longitude",
    "licence_plate",
    "zone",
}


def _mode(path: Any) -> str | None:
    try:
        return oct(stat.S_IMODE(os.stat(path).st_mode))
    except OSError:
        return None


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SkodaAnalyticsConfigEntry
) -> dict[str, Any]:
    """Counters, queue and storage, sessions and gaps, roles, versions."""
    runtime = entry.runtime_data
    monitor = runtime.monitor
    capture = runtime.capture
    path = db_path(hass)
    vehicles = []
    for index, subentry in enumerate(runtime.vehicle_subentries(), 1):
        vehicle_id = subentry.data["vehicle_id"]
        inventory = runtime.vehicles.get(vehicle_id)
        state, ages = monitor.vehicle_status.get(vehicle_id, ("unbound", {}))
        vehicles.append(
            {
                "vehicle": index,
                "consents": sorted(subentry.data.get("consents", [])),
                "source_status": state,
                "report_age_s": ages,
                "bound_roles": sorted(
                    b.role
                    for b in runtime.bindings.values()
                    if b.vehicle_id == vehicle_id
                ),
                "regular_roles": sorted(
                    b.role
                    for bid, b in runtime.bindings.items()
                    if b.vehicle_id == vehicle_id and bid in capture.regular
                ),
                "missing_core": inventory.missing_core if inventory else None,
                "disabled": sorted(inventory.disabled) if inventory else None,
                "not_consented": sorted(inventory.not_consented) if inventory else None,
                "unknown_roles": sorted(inventory.unknown) if inventory else None,
                "suspended": len(inventory.suspended) if inventory else None,
            }
        )
    try:
        database: Any = await runtime.async_query(lambda db: db.overview())
    except Exception as err:  # noqa: BLE001 - diagnostics must not fail
        database = {"unavailable": type(err).__name__}
    data = {
        "versions": runtime.versions,
        "recording_status": monitor.recording,
        "error": monitor.error_reason,
        "issues": monitor.issues,
        "writer": asdict(monitor.writer_status),
        "queue": {
            "pending": runtime.queue.qsize(),
            "bytes": runtime.queue.bytes,
            "fill": round(runtime.queue.fill(), 4),
        },
        "capture": {
            "received": capture.received,
            "dropped": capture.dropped,
            "throttled": capture.throttled,
            "copy_errors": capture.copy_errors,
            "oversize": capture.oversize,
        },
        "storage": {
            "path": str(path),
            "file_mode": await hass.async_add_executor_job(_mode, path),
            "dir_mode": await hass.async_add_executor_job(_mode, path.parent),
            "free_bytes": monitor.free_bytes,
        },
        "vehicles": vehicles,
        "context": {
            "bound_roles": sorted(
                b.role for b in runtime.bindings.values() if b.scope == "installation"
            ),
            "unavailable": sorted(runtime.context.unavailable),
        },
        "database": database,
    }
    return async_redact_data(data, TO_REDACT)
