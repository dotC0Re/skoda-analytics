"""Units, times and texts that several modules need in the same way.

No Home Assistant and no other module of the package: the pure modules use it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Final

# All times are µs UTC since the epoch (D-01).
MINUTE: Final = 60_000_000
HOUR: Final = 60 * MINUTE
DAY: Final = 24 * HOUR
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_KM: Final = {"km": 1.0, "mi": 1.609344}


def to_us(at: datetime) -> int:
    """The time of an aware `datetime`, exact."""
    return (at - _EPOCH) // timedelta(microseconds=1)


def km_per(unit: str | None) -> float:
    """Kilometres per unit of the odometer; km if there is none."""
    return _KM.get(unit or "km", 1.0)


def canonical(value: Any, ascii_only: bool = True) -> str:
    """Canonical JSON (DBS-04): the same content is the same text."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=ascii_only
    )


def rounded(value: float | None) -> float | None:
    """Three decimal places, as the read API and the sensors give them."""
    return None if value is None else round(value, 3)
