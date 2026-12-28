"""Constants and parameters for Škoda Analytics (chapter 11)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

DOMAIN: Final = "skoda_analytics"
TITLE: Final = "Škoda Analytics"

SUBENTRY_VEHICLE: Final = "vehicle"
MAX_VEHICLES: Final = 2

DB_DIR: Final = DOMAIN
DB_FILE: Final = "observations.db"

# Home Assistant minor versions tested with this release (SRC-09, D-26).
TESTED_MINOR_VERSIONS: Final = frozenset({"2026.12"})

# Config entry data and options keys.
CONF_HUB_UUID: Final = "hub_uuid"
CONF_DB_UUID: Final = "db_uuid"
CONF_TEMPERATURE: Final = "temperature"  # list of entity registry IDs
CONF_WALLBOX: Final = "wallbox"  # role -> entity registry ID

# Vehicle subentry data keys.
CONF_VEHICLE_ID: Final = "vehicle_id"
CONF_DEVICE_ID: Final = "device_id"
CONF_LABEL: Final = "label"
CONF_CAPACITY: Final = "battery_capacity"  # usable kWh, optional (ENE-31)
CONF_CONSENTS: Final = "consents"
CONF_HISTORY_LOCATION: Final = "history_location"  # HIS-07, needs location


@dataclass(frozen=True, slots=True)
class Params:
    """Operation parameters PAR-01 to PAR-50 in seconds, items or bytes.

    PAR-30 to PAR-43 are the rule parameters of `segments.py` and `charging.py`.
    """

    batch_max: int = 256  # PAR-01
    batch_wait: float = 1.0  # PAR-02
    queue_max: int = 10_000  # PAR-03
    obs_payload_max: int = 4096  # PAR-04
    queue_bytes_max: int = 16 * 1024 * 1024  # PAR-05
    busy_timeout: float = 5.0  # PAR-06
    retry_backoff_min: float = 1.0  # PAR-07
    retry_backoff_max: float = 300.0  # PAR-07
    backup_pause_wait: float = 30.0  # PAR-08
    backup_pause_max: float = 3600.0  # PAR-09
    shutdown_flush: float = 10.0  # PAR-10
    ops_interval: float = 60.0  # PAR-11
    write_stall: float = 120.0  # PAR-12
    source_grace: float = 1800.0  # PAR-13
    silence_default: float = 12 * 3600.0  # PAR-14
    silence_regular: float = 1800.0  # PAR-15
    disk_min_free: int = 1024**3  # PAR-16
    loss_hold: float = 3600.0  # PAR-17
    event_hold: float = 604_800.0  # PAR-115
    startup_snapshot_max_wait: float = 120.0  # PAR-18
    queue_warn: float = 0.8  # PAR-19
    status_min_interval: float = 30.0  # PAR-21
    report_heartbeat: float = 300.0  # PAR-23
    import_window: float = 86400.0  # PAR-24
    import_window_min: float = 3600.0  # PAR-25
    import_lag: float = 120.0  # PAR-26
    csv_max_bytes: int = 5 * 1024 * 1024  # PAR-27
    csv_max_rows: int = 20_000  # PAR-28
    odometer_tolerance: int = 1  # PAR-29, km
    eval_debounce: float = 60.0  # PAR-44
    eval_page_rows: int = 5_000  # PAR-45
    eval_interval: float = 900.0  # PAR-47
    eval_part_rows: int = 250_000  # PAR-116
    api_page_days: int = 31  # PAR-50


DEFAULT_PARAMS: Final = Params()
