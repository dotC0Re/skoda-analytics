"""Read functions of the statistics (STA-12): figures and earlier years.

:func:`read` runs as one read job in the writer thread and only reads rows
(D-91). The answers are computed from what it returns outside of that thread:
:func:`statistics` for all figures of one period, :func:`statistics_parts` for
one figure of all parts of a period.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Final

from . import comparison, logbook_rows, spans, views
from .comparison import (
    COMPARED,
    DISTANCES,
    FIGURES,
    FILTERED,
    LENGTHS,
    OPEN,
    Charge,
    Compared,
    Comparison,
    Entry,
    Figure,
    Period,
    Plan,
    Selection,
    Source,
    Trip,
)
from .evidence import mileage_evidence, mileage_range
from .published import CHARGE_BEGIN, SEGMENT_END
from .segments import UNALLOCATED
from .units import rounded

if TYPE_CHECKING:
    from .corrections import Logbook
    from .db import Database
    from .spans import Span
    from .views import Context

BASIS: Final = dict.fromkeys(DISTANCES, "observed") | {  # STA-07.1
    "used": "balance",
    "total_consumption": "balance",
    "driving": "allocated",
    "driving_consumption": "allocated",
    "converted_consumption": "estimated",  # STA-13.1
    "standby": "allocated",
    "estimated": "estimated",
    "charged": "balance",
    "wallbox": "metered",
}


@dataclass(frozen=True, slots=True)
class Ask:
    """A checked request (STA-12.1, 12.2)."""

    vehicle: str
    kind: str
    day: date
    last: date | None = None  # of a range
    select: Selection = Selection()
    parts: str | None = None  # the kind of the parts
    figure: str | None = None


def check(ask: Ask) -> None:
    """Refuse what cannot be asked for (STA-12.3)."""
    if (
        ask.kind not in spans.PARTS
        or (ask.kind == "range") != (ask.last is not None)
        or (ask.last is not None and ask.last < ask.day)
        or (ask.select.kind == "length" and ask.select.value not in LENGTHS)
    ):
        raise views.ReadError("invalid_format")
    if ask.parts is not None and (
        ask.parts not in spans.PARTS[ask.kind]
        or ask.figure not in (FILTERED if ask.select.kind else COMPARED)
    ):
        raise views.ReadError("invalid_format")


@dataclass(slots=True)
class Data:
    """What one answer is made of: one run, its energy, one state of the log."""

    head: dict[str, Any]
    versions: dict[str, int | None]
    source: Source
    plans: list[Plan]  # of the period, or of its parts
    whole: Plan
    drivers: list[dict[str, Any]]


# ----------------------------------------------------------------- database


def read(db: Database, ctx: Context, ask: Ask) -> Data:
    """The rows of a vehicle and the periods that belong together."""
    if ask.select.kind == "driver" and ask.select.value != OPEN:
        known = db.conn.execute(
            "SELECT 1 FROM driver WHERE driver_id = ?", (ask.select.value,)
        ).fetchone()
        if known is None:
            raise views.ReadError("not_found")
    head = views.read_head(db, ctx)
    state, energy = views.vehicle_energy(db, ctx, ask.vehicle)
    unit = views.newest_unit(db, ask.vehicle)
    trips, other = [], []
    first, newest = mileage_range(db, ask.vehicle)
    if newest is not None:  # STA-12.4: not beyond what the run has seen
        newest = min(newest, views.read_horizon(db))
    for row in db.conn.execute(
        "SELECT unit, segment_id, class, source, odo_end - odo_start, start_lo,"
        f" start_hi, end_lo, {SEGMENT_END} FROM segment"
        " WHERE vehicle_id = ? ORDER BY start_hi, odo_start",
        (ask.vehicle,),
    ):
        trip = Trip(*row[1:4], round(row[4], 3), *row[5:8])
        # The app export names odometer values as well.
        first = trip.begin if first is None else min(first, trip.begin)
        newest = row[8] if newest is None else max(newest, row[8])
        if row[0] == unit:
            trips.append(trip)
        else:
            other.append(trip.begin)
    charges = [
        Charge(*row)
        for row in db.conn.execute(
            f"SELECT charge_id, site, {CHARGE_BEGIN} AS begin"
            " FROM charging_segment WHERE vehicle_id = ? AND begin IS NOT NULL"
            " ORDER BY begin",
            (ask.vehicle,),
        )
    ]
    whole = comparison.plan(span_of(ctx, ask, first), newest, ctx.now, ctx.tz)
    plans = [whole]
    if ask.parts is not None:
        plans = [
            comparison.plan(part, newest, ctx.now, ctx.tz)
            for part in whole.span.parts(ask.parts)
        ]
    begins = [t.begin for t in trips]
    empty = {
        w
        for p in (whole, *plans)
        for w in p.windows()
        if bisect_left(begins, w[0]) == bisect_left(begins, w[1]) and w[0] <= ctx.now
    }
    evidence = mileage_evidence(db, ask.vehicle, sorted(empty))[1] if empty else []
    source = Source(
        unit,
        trips,
        _entries(ctx.books.get(db, ask.vehicle), unit),
        charges,
        other,
        evidence,
        first,
        newest,
        energy,
        state,
    )
    versions = views.read_versions(db, ctx)
    drivers = logbook_rows.read_drivers(db, ctx)["drivers"]
    head |= {"energy_state": state}
    return Data(head, versions, source, plans, whole, drivers)


def span_of(ctx: Context, ask: Ask, first: int | None) -> Span:
    """The days that are asked for (STA-06.1)."""
    if ask.last is not None:
        return spans.day_range(ask.day, ask.last)
    if ask.kind == "all":
        today = spans.today(ctx.now, ctx.tz)
        start = today if first is None else spans.today(first, ctx.tz)
        return spans.all_years(start, today)
    return spans.span_of(ask.kind, ask.day)


def _entries(book: Logbook, unit: str | None) -> list[Entry]:
    """The rows of the logbook for the filter by driver (STA-11.1, 11.4)."""
    shared = {r.segment_id for r in book.rows if r.command is not None}
    return [
        Entry(
            r.segment_id,
            round(r.distance, 3),
            None
            if r.cls == UNALLOCATED
            else r.driver
            if r.driver_state == "assigned"
            else OPEN,
            r.whole is None and r.segment_id not in shared,
        )
        for r in book.rows
        if r.unit == unit
    ]


# ------------------------------------------------------------------ answers


def _figure(f: Figure) -> dict[str, Any]:
    return {
        "value": rounded(f.value),
        "lo": rounded(f.lo),
        "hi": rounded(f.hi),
        "reason": f.reason,
        "share": rounded(f.share),
        "without": f.without,
        "assumed": f.assumed,
    }


def _comparison(c: Comparison) -> dict[str, Any]:
    """Current value, previous year, mean, differences, single years (12.1)."""

    def difference(d: comparison.Difference | None) -> dict[str, Any] | None:
        return d and {
            "value": rounded(d.value),
            "relative": rounded(d.relative),
            "lo": rounded(d.lo),
            "hi": rounded(d.hi),
            "certain": d.certain,
        }

    years = [
        {"year": y.year, **_figure(y.figure), "obstacle": y.reason} for y in c.years
    ]
    return {
        "current": _figure(c.current) | {"obstacle": c.reason},
        "previous": years[0] if years else None,
        "mean": c.mean and {"years": list(c.mean.years), **_figure(c.mean.figure)},
        "to_previous": difference(c.to_previous),
        "to_mean": difference(c.to_mean),
        "years": years,
    }


def _plan(p: Plan) -> dict[str, Any]:
    return {
        "kind": p.span.kind,
        "first": p.span.first.isoformat(),
        "last": (p.span.after - timedelta(days=1)).isoformat(),
        "year": p.span.year,
        "start": p.own[0],
        "end": p.own[1],
        "state": p.state,
        "compared_until": p.current and p.current[1],
    }


def _selection(select: Selection) -> dict[str, str] | None:
    return {select.kind: select.value} if select.kind else None


def statistics(data: Data, ask: Ask) -> dict[str, Any]:
    """`statistics`: one period with all its figures (STA-12.1)."""
    source = data.source
    of = Compared(source, data.whole, ask.select)
    names = FILTERED if ask.select.kind else COMPARED
    own = of.own
    period = _plan(data.whole)
    known = source.first is not None and source.first < data.whole.own[0]
    for name, day in zip(
        ("earlier", "later"),
        spans.neighbours(data.whole.span, known, data.whole.state),
        strict=True,
    ):
        period[name] = day and day.isoformat()
    figures = charges = groups = unassigned = None
    if own is not None:
        doubts = own.doubts if source.energy else None
        period |= {
            "myskoda": rounded(own.imported()),
            "assumed_uncharged": rounded(own.assumed()),
            "charge_possible": doubts and doubts.possible,
            "charge_assumed_absent": doubts and doubts.assumed,
        }
        figures = {n: _figure(own[n]) | {"basis": BASIS[n]} for n in FIGURES}
        if ask.select.kind:
            unassigned = rounded(own.rest(ask.select))
        else:
            charges = _charges(own)
            groups = {f"{kind}s": _groups(own, kind) for kind in ("driver", "length")}
    return {
        **data.head,
        "versions": data.versions,
        "unit": source.unit,
        "period": period,
        "filter": _selection(ask.select),
        "unassigned": unassigned,
        "drivers": data.drivers,
        "figures": figures,
        "charges": charges,
        "groups": groups,
        "comparisons": {n: _comparison(of[n]) for n in names}
        if data.whole.earlier
        else None,
    }


def _charges(own: Period) -> dict[str, int] | None:
    found = own.source.charged(own.start, own.end)
    if not found and not own.seen:
        return None
    return {
        site: sum(c.site == site for c in found)
        for site in ("wallbox", "elsewhere", "unknown")
    }


def _groups(own: Period, kind: str) -> dict[str, Any]:
    found, rest = comparison.groups(own, kind)
    return {
        "groups": [
            {
                kind: g.value,
                "distance": rounded(g.distance),
                "trips": g.trips,
                "driving": _figure(g.driving),
                "driving_consumption": _figure(g.consumption),
                "converted_consumption": _figure(g.converted),
            }
            for g in found
        ],
        "rest": rounded(rest),
    }


def statistics_parts(data: Data, ask: Ask) -> dict[str, Any]:
    """`statistics_parts`: one figure of all parts of a period (STA-12.2)."""
    name = ask.figure
    assert name is not None
    parts = []
    for p in data.plans:
        of = Compared(data.source, p, ask.select)
        parts.append(
            _plan(p)
            | {"figure": None if of.own is None else _figure(of.own[name])}
            | _comparison(of[name])
        )
    return {
        **data.head,
        "versions": data.versions,
        "unit": data.source.unit,
        "period": _plan(data.whole),
        "filter": _selection(ask.select),
        "figure": name,
        "basis": BASIS[name],
        "parts": parts,
    }
