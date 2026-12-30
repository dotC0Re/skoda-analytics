"""A fake `energy_model.VehicleEnergy` with fixed answers; all numbers invented.

For the tests of what reads `Runtime.energy`: sensors, read API, diagnostics.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from custom_components.skoda_analytics.db import now_us
from custom_components.skoda_analytics.energy_model import (
    ChargeEnergy,
    Coefficient,
    ConsumptionModel,
    Doubts,
    Learned,
    Part,
    PeriodEnergy,
    Quantity,
    TripEnergy,
)


def _start_values() -> Learned:
    """A vehicle without any trip: start values, nothing learned."""
    values = ((0.2, 0.05), (0.15, 0.1), (0.02, 0.02))
    base, start, cold = (Coefficient(v, u, False) for v, u in values)
    return Learned(ConsumptionModel(0, 0, base, start, cold))


@dataclass
class FakeVehicle:
    """A period answers from `periods` by its start, else `previous` if it has
    ended and `current` if not. `broken` makes every sum fail.

    `calls` records (has_evidence, thread), `asked` (start, end, has_evidence).
    """

    current: PeriodEnergy = field(default_factory=PeriodEnergy)
    previous: PeriodEnergy = field(default_factory=PeriodEnergy)
    periods: dict[int, PeriodEnergy] = field(default_factory=dict)
    taken: dict[int, Part] = field(default_factory=dict)  # `used` by its start
    unsure: Doubts = field(default_factory=Doubts)
    trips: dict[int, TripEnergy] = field(default_factory=dict)
    charges: dict[int, ChargeEnergy] = field(default_factory=dict)
    conflicts: int = 0
    source_conflicts: int = 0
    assumed_share: float | None = None
    capacity: float = 61.234
    shown: Learned = field(default_factory=_start_values)
    broken: bool = False
    calls: list = field(default_factory=list)
    asked: list = field(default_factory=list)
    times: list = field(default_factory=list)  # of the questions for `learned`

    def period(self, start: int, end: int, has_evidence: bool) -> PeriodEnergy:
        if self.broken:
            raise ValueError(self.capacity)
        self.calls.append((has_evidence, threading.current_thread()))
        self.asked.append((start, end, has_evidence))
        if start in self.periods:
            return self.periods[start]
        return self.previous if end <= now_us() else self.current

    def used(self, start: int, end: int) -> Part:
        self.calls.append((None, threading.current_thread()))
        return self.taken.get(start, Part())

    def selected(self, start: int, end: int, segments: Any, seen: bool) -> Part:
        kwh = float(len(segments))
        return Part(Quantity(kwh, kwh, kwh)) if kwh else Part()

    def converted(self, start: int, end: int, segments: Any) -> Part:
        """60 km with 20 kWh/100 km for every trip that is asked for."""
        km = 60.0 * len(segments)
        use = Quantity(20.0, 17.0, 24.0)
        return Part(Quantity(km / 5, km / 5, km / 5), use, km) if km else Part()

    def doubts(self, start: int, end: int) -> Doubts:
        return self.unsure

    def total(self) -> PeriodEnergy:
        return self.current

    def learned(self, now: int) -> Learned:
        self.times.append(now)
        return self.shown
