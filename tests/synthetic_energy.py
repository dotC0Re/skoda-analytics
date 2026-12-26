"""A fake `energy_model.VehicleEnergy` with fixed answers; all numbers invented.

For the tests of what reads `Runtime.energy`: sensors, read API, diagnostics.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.energy_model import (
    ChargeEnergy,
    PeriodEnergy,
    TripEnergy,
)


@dataclass
class FakeVehicle:
    """A period answers from `periods` by its start, else `previous` if it has
    ended and `current` if not. `broken` makes every sum fail.

    `calls` records (has_evidence, thread), `asked` (start, end, has_evidence).
    """

    current: PeriodEnergy = field(default_factory=PeriodEnergy)
    previous: PeriodEnergy = field(default_factory=PeriodEnergy)
    periods: dict[int, PeriodEnergy] = field(default_factory=dict)
    trips: dict[int, TripEnergy] = field(default_factory=dict)
    charges: dict[int, ChargeEnergy] = field(default_factory=dict)
    conflicts: int = 0
    source_conflicts: int = 0
    assumed_share: float | None = None
    capacity: float = 61.234
    broken: bool = False
    calls: list = field(default_factory=list)
    asked: list = field(default_factory=list)

    def period(self, start: int, end: int, has_evidence: bool) -> PeriodEnergy:
        if self.broken:
            raise ValueError(self.capacity)
        self.calls.append((has_evidence, threading.current_thread()))
        self.asked.append((start, end, has_evidence))
        if start in self.periods:
            return self.periods[start]
        return self.previous if end <= now_us() else self.current

    def total(self) -> PeriodEnergy:
        return self.current
