"""Load tests T-TRP-08, T-LOG-08 and T-ANA-06 on a synthetic year.

ANA-05, ANA-08.8, QAS-03, LOG-05.

Not part of the default run (marker `load`); run it with
`scripts/check.ps1 -m load -s` before a release.
"""

from __future__ import annotations

import asyncio
import functools
import resource
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.skoda_analytics import api, backup, balance, evaluation, evidence
from custom_components.skoda_analytics.const import (
    CONF_CAPACITY,
    CONF_TEMPERATURE,
    CONF_WALLBOX,
    DOMAIN,
)
from custom_components.skoda_analytics.runtime import db_path

from .conftest import flushed, rows, setup_hub, until, vehicle
from .synthetic import (
    VIN_B,
    add_easee_charger,
    add_skoda_vehicle,
    add_temperature_sensor,
)
from .synthetic_year import DAY_US, YEAR_START_US, fill_year

pytestmark = pytest.mark.load


async def test_rebuild_of_a_year(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    issue_registry: ir.IssueRegistry,
) -> None:
    """No stall or loss during a rebuild with a burst and a backup pause."""
    a = add_skoda_vehicle(hass)
    b = add_skoda_vehicle(hass, VIN_B, "synthetic_b")
    charger = add_easee_charger(hass)
    registry = er.async_get(hass)
    outside = registry.async_get(add_temperature_sensor(hass)).id

    def reg_id(key: str, domain: str = "sensor") -> str:
        return registry.async_get(charger.entity_ids[(domain, key)]).id

    wallbox = {
        "wallbox_energy_total": reg_id("lifetime_energy"),
        "wallbox_session_energy": reg_id("session_energy"),
        "wallbox_power": reg_id("power"),
        "wallbox_status": reg_id("status"),
        "wallbox_online": reg_id("online", "binary_sensor"),
    }
    vehicles = [vehicle(a.device_id), vehicle(b.device_id, "Synthetic B")]
    for v in vehicles:
        v["data"][CONF_CAPACITY] = 77.0
    entry = await setup_hub(
        hass,
        vehicles,
        options={CONF_WALLBOX: wallbox, CONF_TEMPERATURE: [outside]},
    )
    await flushed(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    started = time.monotonic()
    driven = await hass.async_add_executor_job(
        functools.partial(fill_year, db_path(hass), climate=True)
    )
    filled = time.monotonic() - started
    rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    pages: list[int] = []
    for name in ("read_own_page", "read_imported_page", "read_trips_page"):
        original = getattr(evidence, name)

        def spy(*args: Any, _original=original, **kwargs: Any) -> list:
            result = _original(*args, **kwargs)
            pages.append(len(result))
            return result

        monkeypatch.setattr(evidence, name, spy)
    publications: list[float] = []
    original_publish = evaluation.publish

    def publish(*args: Any) -> Any:
        begin = time.monotonic()
        result = original_publish(*args)
        publications.append(time.monotonic() - begin)
        return result

    monkeypatch.setattr(evaluation, "publish", publish)
    computations: list[tuple[float, bool]] = []
    original_compute = balance.compute

    def compute(*args: Any) -> Any:
        begin = time.monotonic()
        result = original_compute(*args)
        in_loop = threading.get_ident() == hass.loop_thread_id
        computations.append((time.monotonic() - begin, in_loop))
        return result

    monkeypatch.setattr(balance, "compute", compute)
    jobs: list[float] = []
    original_read = balance.async_read_rows

    async def read_rows(runtime: Any, version: int) -> Any:
        original_query = runtime.async_query

        async def query(job: Any, *args: Any, **kwargs: Any) -> Any:
            def timed(db: Any) -> Any:
                begin = time.monotonic()
                result = job(db)
                jobs.append(time.monotonic() - begin)
                return result

            return await original_query(timed, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(runtime, "async_query", query)
            return await original_read(runtime, version)

    monkeypatch.setattr(balance, "async_read_rows", read_rows)

    started = time.monotonic()
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    await until(hass, lambda: runtime.activated, 30)
    await until(hass, lambda: runtime.evaluator.view == "rebuilding", 30)
    mileage = a.entity_ids[("sensor", "mileage")]
    for value in range(500):  # a burst during the rebuild
        hass.states.async_set(mileage, str(20_000 + value))
    await backup.async_pre_backup(hass)
    await asyncio.sleep(1)
    await backup.async_post_backup(hass)
    await until(hass, lambda: runtime.evaluator.published_run > 0, 900)
    rebuilt = time.monotonic() - started
    rss_rebuild = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - rss_before
    await flushed(hass, entry)
    rebuild_rows = sum(pages)

    # The next run is incremental: it must read a bounded range (D-39, F-26).
    pages.clear()
    published = runtime.evaluator.published_run
    started = time.monotonic()
    runtime.evaluator.async_schedule()
    await until(hass, lambda: runtime.evaluator.published_run > published, 900)
    incremental = time.monotonic() - started
    incremental_rows = sum(pages)

    status = runtime.writer.status
    assert status.lost == 0 and runtime.capture.dropped == 0
    assert (DOMAIN, "write_stall") not in issue_registry.issues
    assert runtime.monitor.error_reason is None
    page_rows = runtime.params.eval_page_rows
    assert pages and max(pages) <= page_rows
    assert publications and len(publications) <= 3  # a discarded run may repeat
    assert incremental_rows < rebuild_rows // 20  # days, not the year
    segments = await rows(
        hass,
        entry,
        "SELECT vehicle_id, sum(odo_end - odo_start), count(*) FROM segment"
        " WHERE source = 'own' GROUP BY vehicle_id ORDER BY vehicle_id",
    )
    observations = await rows(hass, entry, "SELECT count(*) FROM observation")
    charges = await rows(
        hass,
        entry,
        "SELECT vehicle_id, kind, site, count(*) FROM charging_segment"
        " GROUP BY 1, 2, 3",
    )
    print(  # noqa: T201 - the measurement is the point of this test
        f"\nT-TRP-08: {observations[0][0]} observations, fill {filled:.0f} s,"
        f" rebuild {rebuilt:.0f} s with {rebuild_rows} rows read,"
        f" peak memory +{rss_rebuild // 1024} MiB,"
        f" incremental run {incremental:.1f} s with {incremental_rows} rows read,"
        f" publication {max(publications):.1f} s, segments {segments},"
        f" charging {charges}"
    )
    print(  # noqa: T201
        f"T-ANA-06: energy {max(t for t, _ in computations):.2f} s,"
        f" read job {max(jobs) * 1000:.0f} ms"
    )
    assert runtime.energy.error is None
    assert max(jobs) <= 0.25  # PAR-51
    assert all(t < 1 and not in_loop for t, in_loop in computations)
    for vehicle_id, km in driven.items():  # 1 point for 4 km
        year = runtime.energy.vehicles[vehicle_id].period(
            YEAR_START_US, YEAR_START_US + 365 * DAY_US, True
        )
        # The balance expects 2 W while standing, which these vehicles lack.
        standing = km / 4 * 0.77 - year.driving.value
        assert -0.77 <= standing <= 0.002 * 24 * 365 + 0.77
    await _measure_api(hass, runtime, mileage)
    for vehicle_id, distance, _count in segments:
        # the burst adds one implausible jump to vehicle A, nothing else
        assert distance >= driven[vehicle_id]


async def _measure_api(hass: HomeAssistant, runtime: Any, mileage: str) -> None:
    """T-LOG-08, T-ANA-06: every read job, also with energy, within PAR-51."""
    hub = hass.data[api._HUB]
    (newest,) = await runtime.async_query(
        lambda db: db.conn.execute("SELECT max(start_hi) FROM segment").fetchone()
    )
    day = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=newest, days=-40)
    jobs: list[float] = []
    query = runtime.async_query

    async def timed(fn: Any, **kwargs: Any) -> Any:
        def job(db: Any) -> Any:
            begin = time.monotonic()
            result = fn(db)
            jobs.append(time.monotonic() - begin)
            return result

        return await query(job, **kwargs)

    runtime.async_query = timed
    results = {}
    lists = ("overview", "logbook", "charge_entries")
    requests = [(n, g) for n in lists for g in ("month", "year")]
    for name, granularity in [("info", ""), ("quality", ""), *requests]:
        for value in range(20):
            hass.states.async_set(mileage, str(30_000 + value))
        message = {"vehicle": "vehicle-synthetic-a"}
        if granularity:
            message |= {"granularity": granularity, "date": day.date().isoformat()}
        answer = await api.COMMANDS[name][0](hass, hub, message)
        results[f"{name} {granularity}".strip()] = round(jobs[-1] * 1000)
        if name == "logbook":
            assert answer["days"]
    del runtime.async_query
    print(f"\nT-LOG-08: read jobs in ms {results}")  # noqa: T201
    assert max(jobs) <= 0.25, results  # PAR-51
    assert runtime.writer.status.lost == 0 and runtime.monitor.error_reason is None
