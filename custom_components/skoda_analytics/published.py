"""Times of the published rows as SQL: the only place that names their bounds.

Every start and end is an interval and may be open on one side (TRP-04), so
each question to it has its own expression. Two readers that ask the same must
get the same row, which is why no other module writes these expressions.
"""

from __future__ import annotations

from typing import Final

# Begin of a row (LOG-05): it decides the day it belongs to and which runs keep
# it (ANA-05). A charge may have no upper bound of its start.
SEGMENT_BEGIN: Final = "start_hi"
SESSION_BEGIN: Final = "start_hi"
CHARGE_BEGIN: Final = "coalesce(start_hi, start_lo, end_lo, end_hi)"
FINDING_BEGIN: Final = "coalesce(at_lo, at_hi)"

# The earliest known end, for the days that a row touches (LOG-05).
SEGMENT_END: Final = "coalesce(end_lo, end_hi, start_hi)"
CHARGE_END: Final = f"coalesce(end_lo, end_hi, {CHARGE_BEGIN})"

CHARGE_ENDED: Final = "coalesce(end_hi, end_lo)"  # NULL while it lasts

# The widest times, for the entries of a person (LOG-22.2, 22.7).
CHARGE_FIRST: Final = "coalesce(start_lo, start_hi, end_lo, end_hi)"
CHARGE_LAST: Final = "coalesce(end_hi, end_lo, start_hi, start_lo)"
SESSION_LAST: Final = "coalesce(end_hi, end_lo, start_hi)"
