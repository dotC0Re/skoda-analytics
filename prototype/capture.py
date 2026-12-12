"""Listeners, copy in the callback and the bounded queue (CAP-01 to CAP-06, WRT-01).

Runs in the event loop only: no I/O, no blocking. The writer thread takes
observations from `ObsQueue`.
"""

from __future__ import annotations

import json
import math
import queue
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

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
    """Bounded by items and estimated bytes; never displaces entries."""

    def __init__(self, max_items: int, max_bytes: int) -> None:
        self._queue: queue.Queue[Observation] = queue.Queue(max_items)
        self._max_bytes = max_bytes
        self._bytes = 0
        self._lock = threading.Lock()

    def put_nowait(self, obs: Observation) -> bool:
        """Queue the observation; False if a limit is reached."""
        with self._lock:
            if self._bytes + obs.size > self._max_bytes:
                return False
            try:
                self._queue.put_nowait(obs)
            except queue.Full:
                return False
            self._bytes += obs.size
            return True

    def get(self, timeout: float | None = None) -> Observation:
        """Take the oldest observation; raises queue.Empty on timeout."""
        obs = self._queue.get(timeout=timeout)
        with self._lock:
            self._bytes -= obs.size
        return obs

    def qsize(self) -> int:
        """Number of pending observations."""
        return self._queue.qsize()


def _us(value: float | datetime | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        value = value.timestamp()
    return round(value * 1_000_000)


def _dumps(value: Any) -> str:
    """Canonical JSON (DBS-04): sorted keys, compact, no NaN/Inf."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _number(state: str) -> float | None:
    try:
        number = float(state)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


class Capture:
    """Listeners for a set of bindings; assigns ordinals on receipt (CAP-06)."""

    def __init__(
        self,
        hass: HomeAssistant,
        bindings: Mapping[int, Binding],
        obs_queue: ObsQueue,
        *,
        payload_max: int = 4096,
        heartbeat: float = 300.0,
    ) -> None:
        self._hass = hass
        self._bindings = dict(bindings)
        self._by_entity = {b.entity_id: bid for bid, b in self._bindings.items()}
        self._queue = obs_queue
        self._payload_max = payload_max
        self._heartbeat = heartbeat
        self._last: dict[int, tuple[str, str | None, float]] = {}
        self._unsub: list[Callable[[], None]] = []
        self.ordinal = 0
        self.received = 0
        self.dropped: list[int] = []  # ordinals of discarded messages
        self.throttled = 0

    @callback
    def async_start(self) -> None:
        """Register the listeners, then take the snapshot (CAP-04)."""
        entity_ids = list(self._by_entity)
        self._unsub = [
            async_track_state_change_event(self._hass, entity_ids, self._on_changed),
            async_track_state_report_event(self._hass, entity_ids, self._on_reported),
        ]
        for binding_id, binding in self._bindings.items():
            state = self._hass.states.get(binding.entity_id)
            kind = "snapshot" if state is not None else "absent"
            self._accept(binding_id, kind, state, None, None)

    @callback
    def async_stop(self) -> None:
        """Remove the listeners."""
        for unsub in self._unsub:
            unsub()
        self._unsub = []

    @callback
    def _on_changed(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None:
            kind = "removed"
        elif old is None or old.state != new.state:
            kind = "changed"
        elif old.attributes != new.attributes:
            kind = "attributes"
        else:
            kind = "forced"
        binding_id = self._by_entity[event.data["entity_id"]]
        self._accept(binding_id, kind, new, event.time_fired_timestamp, None)

    @callback
    def _on_reported(self, event: Event[EventStateReportedData]) -> None:
        binding_id = self._by_entity[event.data["entity_id"]]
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
        flags, attrs = self._copy_attributes(binding, state)
        raw = state.state if state is not None else None
        mono = time.monotonic()
        if binding.policy is Policy.CHANGES_HEARTBEAT and raw is not None:
            last = self._last.get(binding_id)
            if last and last[:2] == (raw, attrs) and mono - last[2] < self._heartbeat:
                self.throttled += 1  # before the ordinal: no loss (SRC-12)
                return
            self._last[binding_id] = (raw, attrs, mono)
        self.received += 1
        self.ordinal += 1
        obs = Observation(
            ordinal=self.ordinal,
            binding_id=binding_id,
            kind=kind,
            state=raw,
            value_num=_number(raw) if raw is not None else None,
            attrs=attrs,
            flags=flags,
            event_at=_us(fired),
            ha_last_changed_at=_us(state.last_changed_timestamp) if state else None,
            ha_last_updated_at=_us(state.last_updated_timestamp) if state else None,
            ha_last_reported_at=_us(reported),
            captured_at=time.time_ns() // 1000,
            captured_mono=round(mono * 1_000_000),
        )
        if not self._queue.put_nowait(obs):
            self.dropped.append(self.ordinal)

    def _copy_attributes(
        self, binding: Binding, state: State | None
    ) -> tuple[int, str | None]:
        if state is None:
            return 0, None
        flags = FLAG_RESTORED if state.attributes.get(RESTORED) else 0
        allowed: dict[str, Any] = {}
        for key in sorted(binding.attributes & state.attributes.keys()):
            try:  # each value alone: a bad one keeps the rest (CAP-03, F-05)
                allowed[key] = json.loads(_dumps(state.attributes[key]))
            except TypeError, ValueError:
                flags |= FLAG_COPY_ERROR
        if not allowed:
            return flags, None
        text = _dumps(allowed)
        if len(text.encode()) > self._payload_max:
            return flags | FLAG_ATTRS_OVERSIZE, None
        return flags, text
