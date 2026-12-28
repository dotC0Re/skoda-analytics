"""Evaluation runs (ANA-05, D-33 to D-39; step 6 of spec 0.2).

A run reads its input state and all evidence of the read roles through the
writer in pages (`evidence.py`), computes in an executor job
(`evaluation.py`), and publishes in one writer transaction that checks the
meta keys it read (`publication.py`). A mismatch discards the result and
schedules the run again; an old generation is never published. A rebuild of
more than `eval_part_rows` observations reads and computes them in parts.
"""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from . import balance, balance_rows, evaluation, publication, segments
from .const import CONF_VEHICLE_ID, CONF_WALLBOX, DOMAIN
from .db import now_us
from .energy_model import EnergyResult
from .entries import read_entries
from .evaluation import Outcome, Scope
from .evidence import (
    Evidence,
    InputState,
    RoleBinding,
    async_read_binding,
    async_read_trips,
    proof_start,
    read_bindings,
    read_first_valued,
    read_input_state,
    read_part,
    window_start,
)

if TYPE_CHECKING:
    from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)
_CONSOLIDATE_AFTER: Final = segments.Params().consolidate_after

CURRENT, OUTDATED, REBUILDING, FAILED = "current", "outdated", "rebuilding", "failed"
# F-30: a repair issue once runs fail persistently, removed by a publication.
ISSUE_FAILED: Final = "evaluation_failed"
FAILURES_FOR_ISSUE: Final = 3


def _where(err: BaseException) -> str:
    """Type and place of an error for the log, without its text (D-43)."""
    frames = traceback.extract_tb(err.__traceback__)
    place = f" ({Path(frames[-1].filename).name}:{frames[-1].lineno})" if frames else ""
    return type(err).__name__ + place


class Run(NamedTuple):
    """What a run has done."""

    run_id: int | None  # None: the inputs changed meanwhile, nothing published
    scope: Scope | None  # None: everything computed anew


async def async_run_once(
    runtime: Runtime,
    execute: Callable[..., Awaitable[Any]],
    on_rebuild: Callable[[], None] = lambda: None,
) -> Run | None:
    """One run from the input state to its publication (ANA-05).

    `execute` runs a function outside of the event loop. None without the
    tables of the evaluation (an older schema in tests).
    """
    started = now_us()
    state = await runtime.async_query(read_input_state)
    if state is None:
        return None
    bindings = await runtime.async_query(read_bindings)
    chash = publication.config_hash(bindings)
    scope = await runtime.async_query(
        lambda db: publication.read_scope(db, state, chash, _CONSOLIDATE_AFTER)
    )
    if scope is not None and state.invalid_from:
        since = scope.since
        first = await runtime.async_query(lambda db: window_start(db, since))
        if state.upper_seq - first >= runtime.params.eval_part_rows:
            scope = None  # old history was imported: too much to read at once
    parts = None
    try:
        if scope is not None:
            found = await _async_compute(runtime, execute, state, bindings, scope)
        else:
            on_rebuild()
            if state.upper_seq <= runtime.params.eval_part_rows:
                found = await _async_compute(runtime, execute, state, bindings, None)
            else:
                found = parts = await execute(publication.Parts, bindings)
                await _async_parts(runtime, execute, state, bindings, chash, parts)
        kind = "rebuild" if scope is None else "incremental"
        run_id = await runtime.async_transaction(
            lambda db, _session: publication.publish(
                db, state, kind, chash, started, found
            )
        )
    finally:
        if parts is not None:
            parts.close()
    return Run(run_id, scope)


async def _async_parts(
    runtime: Runtime,
    execute: Callable[..., Awaitable[Any]],
    state: InputState,
    bindings: Sequence[RoleBinding],
    chash: str,
    parts: publication.Parts,
) -> None:
    """A rebuild in parts: each a bounded run after the one before (ANA-05)."""
    rows, after = runtime.params.eval_part_rows, 0
    while after < state.upper_seq:
        part, earliest = await runtime.async_query(
            lambda db, a=after: read_part(db, state, a, rows)
        )
        scope = await execute(parts.scope, part, chash, _CONSOLIDATE_AFTER)
        if scope is not None and earliest is not None and earliest < scope.cutoff:
            scope = None  # the clock was set far back: from the beginning
        outcome = await _async_compute(runtime, execute, part, bindings, scope)
        await execute(parts.add, part, chash, outcome)
        after = part.upper_seq


async def _async_compute(
    runtime: Runtime,
    execute: Callable[..., Awaitable[Any]],
    state: InputState,
    bindings: Sequence[RoleBinding],
    scope: Scope | None,
) -> Outcome:
    """Read what an input state and a scope need, and compute it."""
    evidence = await _async_read(runtime, state, bindings, scope)
    trips = await async_read_trips(runtime, state, runtime.params.eval_page_rows)
    return await execute(
        evaluation.compute, bindings, evidence, trips, scope, state.clock
    )


async def _async_read(
    runtime: Runtime,
    state: InputState,
    bindings: Sequence[RoleBinding],
    scope: Scope | None,
) -> dict[int, list[Evidence]]:
    """All evidence, or the window of a bounded run (D-39)."""
    rows = runtime.params.eval_page_rows
    if scope is None:
        return {
            b.binding_id: await async_read_binding(runtime, b.binding_id, state, rows)
            for b in bindings
        }
    cutoff = scope.cutoff
    proof = await runtime.async_query(
        lambda db: proof_start(db, bindings, cutoff, state.upper_import)
    )
    since = scope.since = min(scope.since, proof)
    first_seq = await runtime.async_query(lambda db: window_start(db, since))
    evidence = {}
    for b in bindings:
        if b.role == "sensor.mileage" and b.vehicle_id:
            first = await runtime.async_query(
                lambda db, bid=b.binding_id: read_first_valued(db, bid)
            )
            known = scope.first.get(b.vehicle_id)
            if first is not None and (
                known is None or (first.at, first.key) < (known.at, known.key)
            ):
                scope.first[b.vehicle_id] = first
        ended = b.valid_to is not None and b.valid_to < since
        if ended and b.role == "sensor.mileage":
            continue  # ended before the window: nothing to continue
        evidence[b.binding_id] = await async_read_binding(
            runtime, b.binding_id, state, rows, (since, first_seq)
        )
    return evidence


class Evaluator:
    """Schedules runs of one hub: at most one at a time (ANA-05)."""

    def __init__(self, hass: HomeAssistant, runtime: Runtime) -> None:
        self.hass = hass
        self.runtime = runtime
        self.view = OUTDATED
        self.published_run = 0
        self.listeners: list[Callable[[], None]] = []
        self._task: asyncio.Task | None = None
        self._again = False
        self._paused = 0
        self._unsub: list[CALLBACK_TYPE] = []
        self._state_unsub: CALLBACK_TYPE | None = None
        self._following: list[str] = []
        self._debounce: CALLBACK_TYPE | None = None
        self._retry: CALLBACK_TYPE | None = None
        self._pending_since: float | None = None  # first unpublished change
        self._failures = 0  # consecutive failed runs (F-30)
        self._energy_stale = False  # a capacity changed (ENE-31.3)

    @callback
    def async_start(self, entity_ids: Sequence[str]) -> None:
        """Triggers: start, changes of read roles, the periodic tick.

        The first run may read before the writer has stored the whole start
        snapshot; a second one after the debounce sees all of it.
        """
        params = self.runtime.params
        self._unsub.append(
            async_track_time_interval(
                self.hass,
                self._on_tick,
                timedelta(seconds=params.eval_interval),
            )
        )
        self._follow(entity_ids)
        self._on_change(None)
        self.async_schedule()

    @callback
    def async_bindings_changed(self, entity_ids: Sequence[str], changed: bool) -> None:
        """Follow the bound entities; a changed binding triggers a run (ANA-05).

        The configuration hash covers the bindings, so that run is a rebuild;
        the debounce lets the writer persist the binding change first.
        """
        self._follow(entity_ids)
        if changed:
            self._on_change(None)

    def _follow(self, entity_ids: Sequence[str]) -> None:
        if list(entity_ids) == self._following:
            return
        self._following = list(entity_ids)
        if self._state_unsub is not None:
            self._state_unsub()
            self._state_unsub = None
        if entity_ids:
            self._state_unsub = async_track_state_change_event(
                self.hass, list(entity_ids), self._on_change
            )

    @callback
    def async_stop(self) -> None:
        """Cancel timers and a running run (its result is discarded)."""
        for unsub in (*self._unsub, self._state_unsub, self._debounce, self._retry):
            if unsub is not None:
                unsub()
        self._unsub = []
        self._state_unsub = None
        self._following = []
        if self._task is not None:
            self._task.cancel()
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_FAILED)

    @callback
    def _on_tick(self, _now: Any) -> None:
        """ANA-05: `outdated` after two intervals with unpublished inputs."""
        pending = self._pending_since
        limit = 2 * self.runtime.params.eval_interval
        if (
            self.view == CURRENT
            and pending is not None
            and time.monotonic() - pending > limit
        ):
            self._set_view(OUTDATED)
        self.async_schedule()

    @callback
    def _on_change(self, _event: Event | None) -> None:
        if self._pending_since is None:
            self._pending_since = time.monotonic()
        if self._debounce is not None:
            self._debounce()
        self._debounce = async_call_later(
            self.hass, self.runtime.params.eval_debounce, self._fire
        )

    @callback
    def _fire(self, _now: Any) -> None:
        self._debounce = None
        self.async_schedule()

    @callback
    def _on_retry(self, _now: Any) -> None:
        self._retry = None
        self.async_schedule()

    @callback
    def async_pause(self) -> None:
        """No run starts while an import runs (ANA-05)."""
        self._paused += 1

    @callback
    def async_resume(self) -> None:
        """End of an import: schedule a run."""
        self._paused = max(self._paused - 1, 0)
        self.async_schedule()

    @callback
    def async_schedule(self) -> None:
        """Start a run, or run once more after the current one."""
        if self._paused or self.runtime.stopping or not self.runtime.activated:
            return
        if self._task is not None and not self._task.done():
            self._again = True
            return
        self._task = self.hass.async_create_background_task(
            self._async_run(), "skoda_analytics evaluation"
        )

    async def async_imported(self, import_task: Any) -> Any:
        """Run an import without evaluation runs, then invalidate (ANA-05)."""
        self.async_pause()
        try:
            return await import_task
        finally:
            try:
                await self.runtime.async_transaction(
                    lambda db, _session: publication.invalidate_imports(db)
                )
            finally:
                self._set_view(OUTDATED)  # an invalid range is pending
                self.async_resume()

    @callback
    def async_capacity_changed(self) -> None:
        """ENE-31.3: compute the energy again, without an evaluation run.

        A task that is running does it before it ends.
        """
        self._energy_stale = True
        if self.runtime.stopping or (self._task is not None and not self._task.done()):
            return
        self._task = self.hass.async_create_background_task(
            self._async_recompute(), "skoda_analytics energy"
        )

    @callback
    def async_entries_changed(self, energy: bool) -> None:
        """A command was stored (LOG-28.2): announce it, with new energies if any.

        Without a change of an energy the listeners read again at once
        (ANA-11.4); otherwise they are told after the computation, too.
        """
        self._set_view(self.view)
        if energy:
            self.async_capacity_changed()

    async def _async_recompute(self) -> None:
        await self._async_energy(published=False)
        self._set_view(self.view)  # the notice; the view stays as it is
        self._run_again()

    async def _async_energy(self, published: bool = True) -> None:
        """Compute the energy of the published run (ANA-08.5 to 08.7, D-54).

        It never fails a run: a failure leaves a result with its reason code.
        Without a publication just now the rows can come from another algorithm
        version, without evidence for the energy: then the next one computes.
        """
        runtime = self.runtime
        self._energy_stale = False
        revision = 1 + (0 if runtime.energy is None else runtime.energy.revision)
        run_id = 0
        try:
            if not published and not await runtime.async_query(
                publication.rows_are_current
            ):
                return
            rows = await balance_rows.async_read_rows(
                runtime, evaluation.ALGORITHM_VERSION
            )
            run_id = rows.run_id
            if run_id == 0:
                return  # nothing published yet
            ids = [s.data[CONF_VEHICLE_ID] for s in runtime.vehicle_subentries()]
            capacities = {v: c for v in ids if (c := runtime.capacity(v))}
            # A command stored from here on computes once more (LOG-28.2).
            entries = await runtime.async_query(
                lambda db: read_entries(db, runtime.logbooks, ids)
            )
            runtime.energy = await self.hass.async_add_executor_job(
                partial(
                    balance.compute,
                    rows,
                    capacities,
                    dt_util.get_default_time_zone(),
                    revision,
                    bool(runtime.entry.options.get(CONF_WALLBOX)),
                    entries=entries,
                )
            )
        except Exception as err:  # noqa: BLE001 - reason code only (D-43)
            reason = type(err).__name__
            _LOGGER.warning("Energy computation failed: %s", _where(err))
            _LOGGER.debug("Energy computation failure", exc_info=True)
            runtime.energy = EnergyResult(run_id, revision, error=reason)

    def _run_again(self) -> None:
        if self._again or self._energy_stale:
            recompute = not self._again
            self._again = False
            self.hass.loop.call_soon(
                self.async_capacity_changed if recompute else self.async_schedule
            )

    async def async_rebuild(self) -> None:
        """Hub option "Rebuild evaluation": raise the generation (D-35)."""
        await self.runtime.async_transaction(
            lambda db, _session: publication.invalidate(db, raise_generation=True)
        )
        self.async_schedule()

    async def _async_run(self) -> None:
        pending, self._pending_since = self._pending_since, None
        try:
            run = await async_run_once(
                self.runtime,
                self.hass.async_add_executor_job,
                lambda: self._set_view(REBUILDING),
            )
            if run is None:
                return
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - reason code only (D-43)
            reason = type(err).__name__
            _LOGGER.warning("Evaluation failed: %s", _where(err))
            _LOGGER.debug("Evaluation failure", exc_info=True)
            self._failures += 1
            if self._failures >= FAILURES_FOR_ISSUE:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    ISSUE_FAILED,
                    config_entry_id=self.runtime.entry.entry_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_FAILED,
                    translation_placeholders={"reason": reason},
                )
            self._set_view(FAILED)
            self._restore_pending(pending)
            if self._retry is not None:
                self._retry()
            self._retry = async_call_later(
                self.hass, self.runtime.params.retry_backoff_max, self._on_retry
            )
            if self._energy_stale or self.runtime.energy is None:  # D-54
                self.hass.loop.call_soon(self.async_capacity_changed)
            return
        if run.run_id is None:
            self._again = True  # inputs changed meanwhile: discard, run again
            self._restore_pending(pending)
        else:
            await self._async_energy()  # before the notice (ANA-08.6)
            self.published_run = run.run_id
            if self._retry is not None:  # a retry of an earlier failure
                self._retry()
                self._retry = None
            if self._failures:
                self._failures = 0
                ir.async_delete_issue(self.hass, DOMAIN, ISSUE_FAILED)
            self._set_view(CURRENT)
        self._run_again()

    def _restore_pending(self, pending: float | None) -> None:
        if pending is not None and (
            self._pending_since is None or pending < self._pending_since
        ):
            self._pending_since = pending

    def _set_view(self, view: str) -> None:
        self.view = view
        for listener in self.listeners:
            listener()
