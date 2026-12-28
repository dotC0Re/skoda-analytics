"""Redacted diagnostics (OPS-06): the means to check the data set on R (DBS-09)."""

from __future__ import annotations

import os
import stat
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SkodaAnalyticsConfigEntry
from .const import CONF_VEHICLE_ID
from .entries import counts
from .runtime import db_path

if TYPE_CHECKING:
    from .db import Database
    from .energy_model import VehicleEnergy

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


def _energy_counts(vehicle: VehicleEnergy | None) -> dict[str, Any] | None:
    """Counts and shares only, never an energy or SoC value (ANA-08.8, D-43)."""
    if vehicle is None:
        return None
    items = [*vehicle.trips.values(), *vehicle.charges.values()]
    share = vehicle.assumed_share
    return {
        "conflicts": vehicle.conflicts,
        "source_conflicts": vehicle.source_conflicts,
        "assumed_share": None if share is None else round(share, 3),
        "reasons": dict(Counter(i.reason for i in items if i.reason)),
        "flags": dict(Counter(f for i in items for f in i.flags)),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SkodaAnalyticsConfigEntry
) -> dict[str, Any]:
    """Counters, queue and storage, sessions and gaps, roles, versions."""
    runtime = entry.runtime_data
    monitor = runtime.monitor
    capture = runtime.capture
    path = db_path(hass)
    energy = runtime.energy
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
                "capacity_set": runtime.capacity(vehicle_id) is not None,
                "energy": _energy_counts(
                    energy.vehicles.get(vehicle_id) if energy else None
                ),
            }
        )

    async def read(fn: Callable[[Database], Any]) -> Any:
        try:
            return await runtime.async_query(fn)
        except Exception as err:  # noqa: BLE001 - diagnostics must not fail
            return {"unavailable": type(err).__name__}

    ids = [s.data[CONF_VEHICLE_ID] for s in runtime.vehicle_subentries()]
    database = await read(lambda db: db.overview())
    entries = await read(lambda db: counts(db, runtime.logbooks, ids))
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
        "entries": entries,  # of the logbook, per state only (SEC-07.4)
        # The computation in memory; `error` names why one failed (ANA-08.7).
        "energy": None
        if energy is None
        else {
            "energy_version": energy.energy_version,
            "algorithm_version": energy.algorithm_version,
            "error": energy.error,
        },
    }
    return async_redact_data(data, TO_REDACT)
