"""A fake `energy_model.VehicleEnergy` with fixed answers; all numbers invented.

For tests of what reads `Runtime.energy` (read API, diagnostics, sensors).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from custom_components.skoda_analytics.energy_model import (
    ChargeEnergy,
    PeriodEnergy,
    TripEnergy,
)


@dataclass
class FakeVehicle:
    """`periods` answers by the start of a period; `asked` records the calls."""

    trips: dict[int, TripEnergy] = field(default_factory=dict)
    charges: dict[int, ChargeEnergy] = field(default_factory=dict)
    periods: dict[int, PeriodEnergy] = field(default_factory=dict)
    conflicts: int = 0
    source_conflicts: int = 0
    assumed_share: float | None = None
    capacity: float = 61.234
    asked: list[tuple[int, int, bool]] = field(default_factory=list)

    def period(self, start: int, end: int, has_evidence: bool) -> PeriodEnergy:
        self.asked.append((start, end, has_evidence))
        return self.periods.get(start, PeriodEnergy())

    def total(self) -> PeriodEnergy:
        return PeriodEnergy()
