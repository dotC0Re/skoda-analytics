"""Listeners, copy in the callback and the bounded queue (CAP-01 to CAP-06, WRT-01).

Runs in the event loop only: no I/O, no blocking (ARC-04). The writer thread
takes observations from `ObsQueue`.
"""

from __future__ import annotations

import collections
import json
import math
import queue
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from homeassistant.core import (
    Event,
    EventStateChangedData,
    EventStateReportedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_state_report_event,
)

from .binding import Binding
from .roles import RESTORED, Policy
from .units import to_us

FLAG_RESTORED = 1
FLAG_ATTRS_OVERSIZE = 2
FLAG_COPY_ERROR = 4

OVERHEAD_BYTES = 200  # rough per-item estimate for queue_bytes_max


@dataclass(frozen=True, slots=True)
class Observation:
    """Immutable copy of one Home Assistant message (CAP-05)."""

    ordinal: int
    binding_id: int
    kind: str
    state: str | None
    value_num: float | None
    attrs: str | None
    flags: int
    event_at: int | None
    ha_last_changed_at: int | None
    ha_last_updated_at: int | None
    ha_last_reported_at: int | None
    captured_at: int
    captured_mono: int

    @property
    def size(self) -> int:
        """Estimated size in bytes."""
        return OVERHEAD_BYTES + len(self.state or "") + len(self.attrs or "")


class ObsQueue:
    """Bounded by items and estimated bytes; never displaces entries (WRT-01)."""

    def __init__(self, max_items: int, max_bytes: int) -> None:
        self._items: collections.deque[Observation] = collections.deque()
        self.max_items = max_items
        self.max_bytes = max_bytes
        self.bytes = 0
        self._cond = threading.Condition()
        self._woken = False

    def put_nowait(self, obs: Observation) -> bool:
        """Queue the observation; False if a limit is reached."""
        with self._cond:
            if (
                len(self._items) >= self.max_items
                or self.bytes + obs.size > self.max_bytes
            ):
                return False
            self._items.append(obs)
            self.bytes += obs.size
            self._cond.notify()
            return True

    def get(self, timeout: float) -> Observation:
        """Take the oldest observation; raises queue.Empty on timeout.

        A `wake()` ends a waiting or the next empty `get` early.
        """
        with self._cond:
            if timeout > 0:
                self._cond.wait_for(lambda: self._items or self._woken, timeout)
            if not self._items:
                self._woken = False
                raise queue.Empty
            obs = self._items.popleft()
            self.bytes -= obs.size
            return obs

    def wake(self) -> None:
        """Let the consumer stop waiting, e.g. for a query (HIS-05)."""
        with self._cond:
            self._woken = True
            self._cond.notify_all()

    def qsize(self) -> int:
        """Number of pending observations."""
        return len(self._items)

    def oldest_mono(self) -> float | None:
        """Monotonic capture time of the oldest pending observation, seconds."""
        with self._cond:
            head = self._items[0] if self._items else None
        return head.captured_mono / 1_000_000 if head else None

    def fill(self) -> float:
        """Fill level as the larger share of both limits."""
        return max(self.qsize() / self.max_items, self.bytes / self.max_bytes)


class CaptureHooks(Protocol):
    """Callbacks from the capture into the runtime (event loop only)."""

    def on_value(self, binding_id: int, binding: Binding, value: float | None) -> None:
        """A message with its numeric value was accepted."""

    def on_attributes(self, binding_id: int, binding: Binding, names: dict) -> None:
        """First message of a vehicle binding in this session: attribute names."""

    def on_loss(self, start_at: int, end_at: int, lost: int) -> None:
        """An overflow episode ended (or the capture stopped during one)."""


def _us(value: float | datetime | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_us(value)
    return round(value * 1_000_000)


def dumps(value: Any) -> str:
    """Canonical JSON (DBS-04): sorted keys, compact, no NaN/Inf."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _number(state: str) -> float | None:
    try:
        number = float(state)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


class Capture:
    """Listeners for the active bindings; assigns ordinals on receipt (CAP-06)."""

    def __init__(
        self,
        hass: HomeAssistant,
        obs_queue: ObsQueue,
        hooks: CaptureHooks,
        *,
        payload_max: int,
        heartbeat: float,
    ) -> None:
        self._hass = hass
        self._queue = obs_queue
        self._hooks = hooks
        self._payload_max = payload_max
        self._heartbeat = heartbeat
        self._bindings: dict[int, Binding] = {}
        self._by_entity: dict[str, int] = {}
        self._last: dict[int, tuple[str, str | None, float]] = {}
        self._unsub: list[Callable[[], None]] = []
        self._attribute_names: dict[int, frozenset[str]] = {}  # SRC-08
        self.last_seen: dict[int, float] = {}  # binding -> monotonic seconds
        self.regular: set[int] = set()  # bindings with unchanged reports
        self.ordinal = 0
        self.received = 0
        self.dropped = 0
        self.throttled = 0
        self.copy_errors = 0
        self.oversize = 0
        self._overflow: tuple[int, int] | None = None  # (start_at, lost)
        self.active = False

    @callback
    def async_set_bindings(
        self, bindings: Mapping[int, Binding], snapshot: list[int] | None
    ) -> None:
        """Replace the bindings; listeners first, then the snapshot (CAP-04)."""
        self._remove_listeners()
        self._bindings = dict(bindings)
        self._by_entity = {b.entity_id: bid for bid, b in self._bindings.items()}
        entity_ids = list(self._by_entity)
        if entity_ids:
            self._unsub = [
                async_track_state_change_event(
                    self._hass, entity_ids, self._on_changed
                ),
                async_track_state_report_event(
                    self._hass, entity_ids, self._on_reported
                ),
            ]
        self.active = True
        if snapshot:
            self.async_snapshot(snapshot)

    @callback
    def async_snapshot(self, binding_ids: list[int]) -> None:
        """Store the state machine for these bindings: snapshot or absent."""
        for binding_id in binding_ids:
            binding = self._bindings.get(binding_id)
            if binding is None:
                continue
            state = self._hass.states.get(binding.entity_id)
            kind = "snapshot" if state is not None else "absent"
            self._accept(binding_id, kind, state, None, None)

    @callback
    def async_stop(self) -> None:
        """Remove the listeners and close an open overflow episode."""
        self._remove_listeners()
        self.active = False
        self._close_overflow()

    def _remove_listeners(self) -> None:
        for unsub in self._unsub:
            unsub()
        self._unsub = []

    @callback
    def _on_changed(self, event: Event[EventStateChangedData]) -> None:
        binding_id = self._by_entity.get(event.data["entity_id"])
        if binding_id is None:
            return
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None:
            kind = "removed"
        elif old is None or old.state != new.state:
            kind = "changed"
        elif old.attributes != new.attributes:
            kind = "attributes"
        else:
            kind = "forced"
        self._accept(binding_id, kind, new, event.time_fired_timestamp, None)

    @callback
    def _on_reported(self, event: Event[EventStateReportedData]) -> None:
        binding_id = self._by_entity.get(event.data["entity_id"])
        if binding_id is None:
            return
        self.regular.add(binding_id)
        self._accept(
            binding_id,
            "reported",
            event.data["new_state"],
            event.time_fired_timestamp,
            event.data["last_reported"],
        )

    def _accept(
        self,
        binding_id: int,
        kind: str,
        state: State | None,
        fired: float | None,
        reported: datetime | None,
    ) -> None:
        binding = self._bindings[binding_id]
        mono = time.monotonic()
        self.last_seen[binding_id] = mono
        flags, attrs = self._copy_attributes(binding, state)
        raw = state.state if state is not None else None
        if binding.policy is Policy.CHANGES_HEARTBEAT and raw is not None:
            last = self._last.get(binding_id)
            if last and last[:2] == (raw, attrs) and mono - last[2] < self._heartbeat:
                self.throttled += 1  # before the ordinal: no loss (SRC-12)
                return
            self._last[binding_id] = (raw, attrs, mono)
        self.received += 1
        self.ordinal += 1
        value = _number(raw) if raw is not None else None
        captured_at = time.time_ns() // 1000
        obs = Observation(
            ordinal=self.ordinal,
            binding_id=binding_id,
            kind=kind,
            state=raw,
            value_num=value,
            attrs=attrs,
            flags=flags,
            event_at=_us(fired),
            ha_last_changed_at=_us(state.last_changed_timestamp) if state else None,
            ha_last_updated_at=_us(state.last_updated_timestamp) if state else None,
            ha_last_reported_at=_us(reported),
            captured_at=captured_at,
            captured_mono=round(mono * 1_000_000),
        )
        if self._queue.put_nowait(obs):
            self._close_overflow(captured_at)
        else:  # the new message is discarded, never an existing one (WRT-01)
            self.dropped += 1
            start, lost = self._overflow or (captured_at, 0)
            self._overflow = (start, lost + 1)
        if (
            state is not None
            and binding.scope == "vehicle"
            and self._attribute_names.get(binding_id) != state.attributes.keys()
        ):  # a changed set of names: report names and types, never values
            self._attribute_names[binding_id] = frozenset(state.attributes)
            names = {k: type(v).__name__ for k, v in state.attributes.items()}
            self._hooks.on_attributes(binding_id, binding, names)
        self._hooks.on_value(binding_id, binding, value)

    def _close_overflow(self, end_at: int | None = None) -> None:
        if self._overflow is not None:
            start, lost = self._overflow
            self._overflow = None
            self._hooks.on_loss(start, end_at or time.time_ns() // 1000, lost)

    def _copy_attributes(
        self, binding: Binding, state: State | None
    ) -> tuple[int, str | None]:
        if state is None:
            return 0, None
        flags = FLAG_RESTORED if state.attributes.get(RESTORED) else 0
        allowed: dict[str, Any] = {}
        for key in sorted(binding.attributes & state.attributes.keys()):
            try:  # each value alone: a bad one keeps the rest (CAP-03, F-05)
                allowed[key] = json.loads(dumps(state.attributes[key]))
            except TypeError, ValueError:
                flags |= FLAG_COPY_ERROR
        if flags & FLAG_COPY_ERROR:
            self.copy_errors += 1
        if not allowed:
            return flags, None
        text = dumps(allowed)
        if len(text.encode()) > self._payload_max:
            self.oversize += 1
            return flags | FLAG_ATTRS_OVERSIZE, None
        return flags, text
