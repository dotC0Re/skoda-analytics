"""Measure the schema draft with synthetic observations (prototype, chapter 12).

Usage: python -m prototype.measure [DIRECTORY]

Writes synthetic observations through the throwaway writer into a fresh
database and prints commit times, throughput and bytes per observation.
Run it on a Linux file system; the numbers are indicative only.
"""

from __future__ import annotations

import statistics
import sys
import tempfile
import time
from pathlib import Path

from .binding import Binding
from .capture import Observation, ObsQueue
from .roles import Consent, Policy
from .writer import Writer

N = 100_000
ROLES = 21  # bindable roles of the reference vehicle with all consents
CLIMATE_ATTRS = '{"current_temperature":14.5,"hvac_action":"off","temperature":21.0}'


def _binding(index: int) -> Binding:
    return Binding(
        role=f"sensor.synthetic_{index}",
        scope="vehicle",
        vehicle_id="veh",
        entity_reg_id=f"{index:032x}",
        device_id="d" * 32,
        entry_id="e" * 26,
        entity_id=f"sensor.synthetic_{index}",
        unit="km",
        consent=Consent.STANDARD,
        policy=Policy.ALL,
        attributes=frozenset(),
        semantics={},
    )


def _observation(ordinal: int, now: int) -> Observation:
    binding_id = ordinal % ROLES + 1
    value = 12345 + ordinal // 1000
    return Observation(
        ordinal=ordinal,
        binding_id=binding_id,
        kind="reported" if ordinal % 7 else "changed",
        state=str(value),
        value_num=float(value),
        attrs=CLIMATE_ATTRS if binding_id == 1 else None,
        flags=0,
        event_at=now,
        ha_last_changed_at=now - 3_600_000_000,
        ha_last_updated_at=now - 3_600_000_000,
        ha_last_reported_at=now if ordinal % 7 else None,
        captured_at=now + 50,
        captured_mono=now // 7,
    )


def main(directory: Path) -> None:
    """Run the measurement and print aggregated numbers."""
    path = directory / "measure.db"
    obs_queue = ObsQueue(N + 1, 1 << 30)
    now = time.time_ns() // 1000
    for ordinal in range(1, N + 1):
        obs_queue.put_nowait(_observation(ordinal, now + ordinal * 25_000_000))
    writer = Writer(
        path, obs_queue, {i: _binding(i) for i in range(1, ROLES + 1)}, batch_wait=0
    )
    started = time.perf_counter()
    writer.start()
    writer.stop()
    writer.join()
    elapsed = time.perf_counter() - started
    if writer.error:
        raise writer.error
    commits = sorted(writer.commit_seconds)
    size = path.stat().st_size
    print(f"observations: {writer.stored}, batches: {len(commits)}")
    print(f"throughput: {writer.stored / elapsed:,.0f} observations/s")
    median, p95 = statistics.median(commits), commits[int(len(commits) * 0.95)]
    print(
        f"commit ms: median {median * 1000:.1f}, p95 {p95 * 1000:.1f},"
        f" max {commits[-1] * 1000:.1f}"
    )
    print(f"bytes per observation: {size / writer.stored:.0f}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        main(Path(sys.argv[1]))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            main(Path(tmp))
