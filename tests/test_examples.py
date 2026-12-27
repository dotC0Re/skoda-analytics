"""Examples of energy for the tests of the page (T-LOG-15, T-LOG-19).

The page is tested with what the balance really delivers, not with invented
combinations: `tests/frontend/energy.json` holds the answers of the read API
for the synthetic rows below, and `model.json` those for simulated vehicles.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from custom_components.skoda_analytics import views
from custom_components.skoda_analytics.consumption import Consumption
from custom_components.skoda_analytics.energy_model import (
    FLAGS,
    REASONS,
    ChargingEfficiency,
    Learned,
    Quantity,
)

from . import synthetic_consumption as simulated
from .synthetic_energy import FakeVehicle
from .test_balance import DAY, TZ, Log, _ene_10, gap, us

FILE = Path(__file__).parent / "frontend" / "energy.json"
MODELS = FILE.with_name("model.json")
NOW = 1_937_143_800_000_000  # that of the page's tests, 2031-05-21


def _trips(**logs: tuple[Log, int]) -> dict[str, Any]:
    return {n: views.trip_energy(log.vehicle(), i) for n, (log, i) in logs.items()}


def _charges(**logs: tuple) -> dict[str, Any]:
    """Charges by (rows, ID, energy of the receipt)."""

    def energy(log: Log, i: int, kwh: float | None = None) -> dict[str, Any] | None:
        receipts = {} if kwh is None else {i: kwh}
        return views.charge_energy(log.entered(receipts).vehicles["v"], i)

    return {n: energy(*log) for n, log in logs.items()}


def _drive(*trips: tuple, **changes: Any) -> Log:
    """Trips of (start, km, SoC before, SoC after), 20 minutes each."""
    log = Log()
    for start, km, before, after in trips:
        log.trip(start, start + 20, km, before, after, **changes)
    return log


def _estimated(**last: Any) -> Log:
    """120 km with values, then a short trip without one of its own."""
    log = _drive((0, 60, 90, 78), (60, 60, 78, 66))
    log.charge(100, 200, 66, 66, 80, gain=14)
    log.trip(300, 310, 6, 80, 79, **last)
    log.charge(330, 400, 79, 79, 90, gain=11)
    return log


def _bridged() -> Log:
    """120 km with values, then a trip that a charge without a start follows."""
    log = _drive((0, 60, 90, 74), (100, 60, 74, 58), (200, 10, 58, None))
    log.charge(230, 300, None, None, 80, gain=None)
    log.trip(400, 460, 60, 80, 64)
    return log


def _unobserved(after: int, parked: int | None = 47) -> Log:
    """A gap in the recording after a trip, with this SoC at its end."""
    log = _drive((0, 20, 50, parked), (300, 20, after, 43))
    log.rows.segments[0].energy["park"] = {
        "gaps": [gap(40, 80, False, False, 47, after)]
    }
    return log


def _hidden() -> Log:
    log = _drive((0, 20, 50, 47), (300, 20, 57, 53))
    log.charge(250, 250, None, None, None, kind="hidden", gain=10, start_lo=30.0)
    log.session(100, 200, {"reset": True, "high": [us(200), 9.0], "peak": 11.0},
                link="none")  # fmt: skip
    return log


def _inside() -> Log:
    """A charge that a trip surrounds, shorter than its power would need."""
    log = _drive((0, 100, 80, 70), (200, 20, 70, 66))
    log.rows.segments[0] = log.rows.segments[0]._replace(
        end_lo=us(100),
        end_hi=us(100),
        first_increase_at=us(5),
        last_increase_at=us(100),
    )
    log.charge(50, 70, 65, 65, 78, gain=13)
    return log


def _wallbox_only() -> Log:
    """A charge without a SoC; the counter of the wallbox says a bit more."""
    log = _ene_10(None, None)
    log.rows.sessions[0].energy["counter"] = [0, 12.6]
    return log


def _full() -> Log:
    log = _drive((0, 20, 90, 86))
    log.charge(100, 200, 86, 86, 100, gain=14)
    log.trip(300, 320, 20, 100, 96)
    return log


def _partly() -> Log:
    """Two charges at the wallbox, one of them with an unknown energy."""
    log = _ene_10()
    session = log.session(1000, 1100, {})
    log.charge(1000, 1100, 70, 70, 80, gain=10, session=session)
    return log


def _public(own: bool) -> Log:
    """A journey of the export with a public charge, or with an own one in it."""
    log = Log()
    if own:
        log.trip(0, 100, 100, 80, 60)
        log.charge(110, 140, 60, 60, 90, gain=30, type_="dc", peak=120.0)
        log.trip(150, 300, 100, 90, 70)
    else:
        log.trip(0, 300, 200, 80, 70, kind="app", source="myskoda", chain="myskoda")
    log.charge(300, 300, None, None, None, kind="imported_public", gain=30, stops=2,
               start_lo=0.0, peak=None)  # fmt: skip
    return log


def _open_end() -> Log:
    log = _drive((0, 20, 50, 47))
    log.charge(60, 340, 47, 47, 60, gain=13, end_lo=100.0)
    log.trip(400, 420, 20, 60, 56)
    log.rows.charges[0].energy.update(
        end=[us(100), us(340)], last=[us(100), 55],
        park={"gaps": [gap(100, 340, True, False, 55, 60)]},
    )  # fmt: skip
    return log


def _period(log: Log, evidence: bool = True, days: float = 30) -> dict[str, Any] | None:
    window = (us(0), us(days * DAY))
    known = SimpleNamespace(known_distance=0.0 if evidence else None)
    return views._sums(log.vehicle(), window, known)  # type: ignore[arg-type]


def _month() -> Log:
    """Unexplained energy, wallbox energy and a charge without a value."""
    log = _ene_10()
    log.trip(DAY, DAY + 60, 60, 80, 68)
    log.trip(DAY + 100, DAY + 120, 12, 68, 65, cls="unallocated")
    log.trip(DAY + 200, DAY + 220, 20, 65, 61)
    log.charge(DAY + 400, DAY + 400, None, None, None, kind="hidden", gain=10,
               start_lo=DAY + 230.0)  # fmt: skip
    log.trip(DAY + 500, DAY + 520, 20, 71, 67)
    return log


def _examples() -> dict[str, Any]:
    several = _drive((0, 20, 60, 57), (60, 30, 57, 51))
    return {
        "trips": _trips(
            window=(_ene_10(), 1),
            allocated=(several, 2),
            implausible=(_drive((0, 20, 60, 45)), 1),
            estimate=(_estimated(), 3),
            unexplained=(
                _drive((0, 20, 60, 56), (60, 20, 56, 52), cls="unallocated"), 1),
            conflict=(_drive((0, 5, 90, 30)), 1),
            assumed=(_unobserved(47), 1),
            possible=(_unobserved(48, None), 1),
            replaced=(_bridged(), 3),
            bridged=(_public(False), 1),
            nothing=(_drive((0, 20, None, None)), 1),
            surrounding=(_inside(), 1),
            after_full=(_full(), 2),
        ),
        "charges": _charges(
            wallbox=(_ene_10(), 1),
            elsewhere=(_ene_10(wallbox=False), 1),
            contradiction=(_ene_10(high=20.0), 1),
            hidden=(_hidden(), 1),
            public=(_public(False), 1),
            covered=(_public(True), 2),
            open_end=(_open_end(), 1),
            inside=(_inside(), 1),
            wallbox_only=(_wallbox_only(), 1),
            full=(_full(), 1),
            soc_receipt=(_ene_10(wallbox=False), 1, 11.5),
            all_sources=(_ene_10(), 1, 11.5),
            wallbox_receipt=(_wallbox_only(), 1, 11.5),
            receipt=(_ene_10(None, None, wallbox=False), 1, 11.5),
            refuted=(_ene_10(wallbox=False), 1, 200.0),
            not_counted=(_public(True), 2, 40.0),
        ),
        "periods": {
            "month": _period(_month()),
            "estimated": _period(_bridged()),
            "partly": _period(_partly()),
            "parked": _period(Log()),
            "short": _period(_drive((0, 12, 60, 57))),
            "steady": _period(_drive((0, 6, 60, 59))),
            "nothing": _period(Log(), evidence=False),
        },
    }  # fmt: skip


def test_examples_of_the_page() -> None:
    """T-LOG-15: the examples of the page are answers of the balance."""
    examples = _examples()
    found = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else None
    if found != examples:
        print(json.dumps(examples, indent=2))  # the new content of the file
    assert found == examples

    rows = [*examples["trips"].values(), *examples["charges"].values()]
    assert {r["reason"] for r in rows} == {*REASONS, None}
    assert {f for r in rows for f in r["flags"]} == set(FLAGS)
    methods = {r["method"] for r in examples["trips"].values()}
    assert methods == {"window", "allocated", "estimate", None}
    sources = {r["source"] for r in examples["charges"].values()}
    assert sources == {
        "soc", "soc+wallbox", "wallbox", "soc+receipt", "soc+wallbox+receipt",
        "wallbox+receipt", "receipt", None,
    }  # fmt: skip
    receipts = {r["receipt"] for r in examples["charges"].values()}
    assert receipts == {"used", "conflict", "not_counted", None}


# ---------------------------------------------------- learned consumption


def _learned(
    seed: int = 0,
    first: int = 0,
    known: float = -math.inf,
    charges: int = 7,
    wallbox: bool = True,
    **kind: Any,
) -> dict[str, Any]:
    """`model` for a vehicle that is recorded from a day on until `NOW`."""
    shift = 1461 * simulated.DAY  # four years: the same seasons
    rows = [
        replace(s, start=s.start + shift, end=s.end + shift)
        for s in simulated.sections(simulated.drive(seed, 446, **kind), known)
        if s.start >= simulated.at(first * 24) and s.end + shift <= NOW
    ]
    model = Consumption(rows, simulated.POINT, TZ)
    efficiency = Quantity(0.89, 0.86, 0.92), 86.5
    car = FakeVehicle(capacity=77.0)
    car.shown = Learned(
        model.model(NOW),
        model.history(NOW),
        model.changes(NOW),
        model.examined,
        ChargingEfficiency(charges, *(efficiency if charges >= 5 else ())),
        model.usual(NOW),
        model.temperature_missing(NOW),
    )
    return views.learned_answer(car, wallbox, NOW)


def test_examples_of_the_model() -> None:
    """T-LOG-19: LOG-18: what the page can have to show, really learned."""
    raised = {"changes": ((375, 1.15),)}
    examples = {
        "learned": _learned(6, **raised),
        "partly": _learned(1, charges=3, **raised),  # not the energy per start
        "young": _learned(3, first=400, charges=0),
        "nothing": _learned(first=446, charges=0),
        "no_temperature": _learned(3, known=math.inf, wallbox=False),
        "flat": _learned(g=0.0),  # no influence of the cold
    }
    found = json.loads(MODELS.read_text(encoding="utf-8")) if MODELS.exists() else None
    if found != examples:
        print(json.dumps(examples, indent=1))  # the new content of the file
    assert found == examples
    states = {
        name: "".join(e["current"][k]["state"][0] for k in ("base", "start", "cold"))
        for name, e in examples.items()
    }
    assert states == {
        "learned": "lll", "partly": "lul", "young": "uul", "nothing": "uuu",
        "no_temperature": "luu", "flat": "lll",
    }  # fmt: skip
    curves = {name for name, e in examples.items() if e["curve"]}
    assert curves == {"learned", "flat"}
    changes = {name: len(e["changes"]) for name, e in examples.items()}
    assert [n for n, count in changes.items() if count] == ["learned", "partly"]
