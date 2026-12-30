"""The interface around the energy balance (ANA-08 to ANA-10, LOG-10; D-54, D-55).

Two contracts that the other modules share; no computation, no I/O:

* the **evidence** under the key `energy` of the JSON column `evidence`,
  written by the evaluation and read by the balance, and
* the **result** of one published run, held in memory as `Runtime.energy` and
  read by the sensors, the read API and the diagnostics.

Evidence (ANA-08.1). Measured values and times only, never a result that
depends on a parameter of the energy computation. Times are µs UTC, SoC is in
percent, energy in kWh, power in kW, temperature in °C. `Point` is a list
`[at, value]`, `null` stands for "no value"; a key may be missing instead.

Segment::

    {"departure": {"kind": "soc" | "range" | "none",
                   "soc": Point,        # q of ENE-23.1 and 23.2
                   "report": Point},    # q_r, only for "range"
     "parked": Point,                   # first SoC from `soc_lag` on (23.3)
     "temp": Point,                     # ENE-33.5, lowest valid sensor
     "trip": Watch, "park": Watch,
     "readings": [Point, ...]}          # mileage at every accepted increase,
                                       # in its own unit (ENE-42.1)

    For an imported trip `departure.kind` is "app" and `departure.soc` and
    `parked` hold the start and end SoC of the export; it has no `readings`.

Charge (only `reported` and `hidden`; a hidden one has neither `q1`, `q2`
nor `last`)::

    {"q0": Point, "q1": Point, "q2": Point,   # ENE-23.4 and 23.5; `q2` only
                                             # if `q1` came before `soc_lag`
     "last": Point,                           # last SoC while charging (23.6)
     "start": [lo, hi], "end": [lo, hi],      # of the vehicle, before the link
     "peak": kW, "limit": percent, "park": Watch}

Session::

    {"reset": bool, "first": Point,    # start value (ENE-28.2), 0 after a
                                       # reset, null if unknown
     "high": Point,                    # first report of the highest value
     "peak": kW,
     "missing": kWh | null,            # missing step of the session before,
                                       # 0 after a reset, null if unknown
     "counter": [start, end]}          # ENE-28.4 and 28.6: the counter at the
                                       # lower bound of the start and
                                       # `meter_lag` after the end, null if the
                                       # wallbox was not observed then

`Watch` describes a trip, or the parking after a trip or charge, as lists of
intervals in time order (ANA-08.2)::

    {"climate": [[from, to], ...],     # climate control can have been on
     "blind": [[from, to], ...],       # climate control not observed, longer
                                       # than `charge_gap_max`
     "gaps": [[from, to, charging_before, charging_after,
               soc_before, soc_after], ...]}

`gaps` holds the parts in which charging is not excluded by ENE-25.1; the two
flags are true, false or null (unknown). A gap is cut to the watch. If it goes
on beyond the end, `charging_after` is null and `soc_after` the SoC there; if
it began earlier, `charging_before` stays the last known state and `soc_before`
is the SoC at the begin of the watch. For an imported trip these are its start
and end SoC, so they contain the gain of a public charge (ENE-25.5).
"""

from __future__ import annotations

from collections.abc import Container, Mapping
from dataclasses import dataclass, field
from typing import Final, Protocol

ENERGY_VERSION: Final = 7
"""Version of the energy computation (ENE-31.4), apart from ALGORITHM_VERSION."""

REASONS: Final = (
    "conflict",
    "charging_possible",
    "charge_bridged",
    "below_resolution",
    "no_anchor",
    "end_open",
)
FLAGS: Final = (
    "provisional",
    "assumed_uncharged",
    "charge_bridged",
    "start_unsettled",
    "near_full",
    "implausible",
    "wallbox_candidate",
    "source_conflict",
    "meter_conflict",
    "power_conflict",
)

Range = tuple[float | None, float | None]


@dataclass(frozen=True, slots=True)
class VehicleEntries:
    """What a person has entered for the energy of one vehicle.

    `tyres` are the tyre markers in time order, true from winter tyres on
    (ENE-39.2). `receipts` are kWh delivered by a station, by `charge_id` of
    the published run (ENE-40.1).
    """

    tyres: tuple[tuple[int, bool], ...] = ()
    receipts: Mapping[int, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EnergyEntries:
    """All entries for the energy, placed on the rows of the published run.

    `links` are the wallbox sessions that a person has linked, by `session_id`:
    the `charge_id`, or None for "another vehicle" (ENE-41.1).
    """

    vehicles: Mapping[str, VehicleEntries] = field(default_factory=dict)
    links: Mapping[int, int | None] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Quantity:
    """A value with its range; None is "no value", never 0 (LOG-10.2)."""

    value: float | None = None
    lo: float | None = None
    hi: float | None = None


@dataclass(frozen=True, slots=True)
class AtBaseSpeed:
    """The consumption of a trip converted to PAR-117 (ENE-43), kWh/100 km."""

    value: float
    lo: float
    hi: float
    speed: float  # driven, as it counts for drag (ENE-42.4), km/h


@dataclass(frozen=True, slots=True)
class TripEnergy:
    """Energy of one segment in kWh; `value` only if it is shown (ENE-27.3)."""

    value: float | None = None
    lo: float | None = None
    hi: float | None = None
    estimate: float | None = None  # ENE-32, never in `value`
    consumption: float | None = None  # kWh/100 km
    method: str | None = None  # window, allocated, estimate
    reason: str | None = None
    flags: tuple[str, ...] = ()
    expected: float | None = None  # usual at this distance and temperature (ENE-37)
    converted: AtBaseSpeed | None = None  # only a comparison (ENE-43.6)


@dataclass(frozen=True, slots=True)
class ChargeEnergy:
    """Net energy into the battery of one charge in kWh (ENE-28)."""

    value: float | None = None
    lo: float | None = None
    hi: float | None = None
    # soc, wallbox, receipt, or some of them joined by "+" in this order
    source: str | None = None
    wallbox: Range | None = None
    efficiency: Range | None = None
    reason: str | None = None
    flags: tuple[str, ...] = ()
    receipt: str | None = None  # used, conflict, not_counted (ENE-40.4, 40.6)
    on_cable: Range | None = None  # afterwards from the wallbox, no charge (28.5)


@dataclass(frozen=True, slots=True)
class PeriodEnergy:
    """Sums of a period or of all time (ENE-30)."""

    driving: Quantity = Quantity()
    charging: Quantity = Quantity()
    consumption: Quantity = Quantity()  # kWh/100 km
    estimated: float | None = None
    unexplained: float | None = None
    wallbox: Range | None = None
    coverage: float | None = None  # 0 to 1
    charges_without_energy: int = 0
    reason: str | None = None  # why `driving` has no value
    flags: tuple[str, ...] = ()
    charging_flags: tuple[str, ...] = ()  # those of `charging`
    standby: Quantity = Quantity()  # parked, climate control included (ENE-34)
    standby_coverage: float | None = None  # share of the parked time, 0 to 1
    standby_flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Part:
    """The energy of a part of a period's items (STA-08, STA-11.5, STA-13)."""

    energy: Quantity = Quantity()
    consumption: Quantity = Quantity()  # kWh/100 km
    km: float = 0.0  # of the segments whose energy it contains
    known: float = 0.0  # km of all segments it asks for
    reason: str | None = None  # why it has no value, as in ENE-30
    flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Doubts:
    """What a period assumes about charging (ENE-25.2, 25.3)."""

    assumed_km: float = 0.0  # its energy only if nothing was charged in between
    possible: bool = False  # a charge may have been missed
    assumed: bool = False  # a charge is only assumed absent


@dataclass(frozen=True, slots=True)
class Coefficient:
    """A fitted coefficient; not `learned` is `uncertain` (ENE-35.6)."""

    value: float
    uncertainty: float
    learned: bool


@dataclass(frozen=True, slots=True)
class ConsumptionModel:
    """The learned consumption that applies to the trips of a month (ENE-35)."""

    month: int  # its start in µs UTC
    intervals: int
    base: Coefficient  # kWh/km
    start: Coefficient  # kWh per start from PAR-81 `cold_limit` on
    cold: Coefficient  # kWh more per start and °C below it


@dataclass(frozen=True, slots=True)
class ConsumptionChange:
    """A lasting change of the consumption (ENE-36); times in µs UTC."""

    more: bool
    begin: int
    detected: int
    size: float | None = None  # 0.1 is 10 % more; None while unknown (36.5)
    uncertainty: float | None = None


@dataclass(frozen=True, slots=True)
class ChargingEfficiency:
    """Energy into the battery per energy from the wallbox (ENE-38), 0 to 1."""

    charges: int = 0  # that count
    efficiency: Quantity = Quantity()  # unknown with too few charges
    wallbox_full: float | None = None  # kWh from the wallbox for 100 points
    capacity_doubtful: bool = False


@dataclass(frozen=True, slots=True)
class UsualConsumption:
    """The consumption usual for trips of one distance (LOG-17.4)."""

    distance: float  # km
    points: tuple[tuple[float, float], ...]  # °C, kWh/100 km


@dataclass(frozen=True, slots=True)
class Learned:
    """What the vehicle has shown until a time (ENE-35 to ENE-38)."""

    current: ConsumptionModel  # of the running month
    history: tuple[ConsumptionModel, ...] = ()  # monthly, oldest first
    changes: tuple[ConsumptionChange, ...] = ()  # oldest first
    examined: bool = False  # whether the last closed section was
    charging: ChargingEfficiency = ChargingEfficiency()
    usual: tuple[UsualConsumption, ...] = ()  # empty while unknown (LOG-17.6)
    temperature_missing: bool = False  # enough intervals but for it (LOG-17.3)


class VehicleEnergy(Protocol):
    """The energy of one vehicle with a capacity."""

    capacity: float
    trips: Mapping[int, TripEnergy]  # by segment_id, `unallocated` included
    charges: Mapping[int, ChargeEnergy]  # by charge_id
    conflicts: int
    source_conflicts: int
    assumed_share: float | None

    def period(self, start: int, end: int, has_evidence: bool) -> PeriodEnergy:
        """The sums of [start, end) in µs UTC (ENE-30).

        `has_evidence` is whether the period has a distance (ANA-07): an
        accepted odometer value inside it or a segment.
        """

    def total(self) -> PeriodEnergy:
        """The sums of all time."""

    def used(self, start: int, end: int) -> Part:
        """All energy taken from the battery in [start, end) (STA-08)."""

    def selected(
        self, start: int, end: int, segments: Container[int], has_evidence: bool
    ) -> Part:
        """The driving energy of chosen trips by segment_id (STA-11.5)."""

    def converted(self, start: int, end: int, segments: Container[int]) -> Part:
        """Chosen trips at the base speed (ENE-44); `known` stays 0."""

    def doubts(self, start: int, end: int) -> Doubts:
        """What the period assumes about charging (STA-07.5)."""

    def learned(self, now: int) -> Learned:
        """Consumption model, changes and charging efficiency at `now`."""


@dataclass(frozen=True, slots=True)
class HubEnergy:
    """Wallbox energy that needs no capacity (ENE-28.5, 28.6)."""

    unassigned: Quantity = Quantity()  # `value` is the sum of W_lo
    outside: float | None = None


@dataclass(frozen=True, slots=True)
class EnergyResult:
    """All energy of one published run; replaced as a whole (ANA-08.5).

    Use it only together with rows of the same `run_id` (ANA-08.6).
    `revision` grows with every computation, also for a new capacity.
    A vehicle without a capacity is missing in `vehicles`. `error` is the
    reason code of a failed computation (ANA-08.7), then all else is empty.
    """

    run_id: int
    revision: int
    vehicles: Mapping[str, VehicleEnergy] = field(default_factory=dict)
    hub: HubEnergy | None = None  # None without a wallbox role
    algorithm_version: int = 0
    energy_version: int = ENERGY_VERSION
    error: str | None = None
