"""Synthetic MyŠkoda trip exports in the format of `myskoda-trips-en-1`.

Everything is invented (GRD-06): addresses, coordinates, times and values.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from custom_components.skoda_analytics.trips import HEADER

ADDRESS = "1 Example Street, Testtown"
COORDINATES = "12.345,-1.234"


def trip_rows(
    first_start: datetime,
    count: int,
    odo: int = 1000,
    km: int = 12,
    every: timedelta = timedelta(hours=5),
    duration: timedelta = timedelta(minutes=25),
) -> list[list[str]]:
    """Consecutive trips, oldest first; odometer chain without gaps."""
    rows = []
    for i in range(count):
        start = first_start + i * every
        end = start + duration
        rows.append(
            [
                start.strftime("%d.%m.%Y %H:%M"),
                end.strftime("%d.%m.%Y %H:%M"),
                "PERSONAL" if i % 2 else "",
                ADDRESS,
                ADDRESS,
                COORDINATES,
                COORDINATES,
                str(km),
                str(odo),
                str(odo + km),
                str(int(duration.total_seconds() // 60)),
                str(int(duration.total_seconds() // 60) + 3),
                "29",
                f"{2.15 + i / 100:.2f}",
                "17.9",
                str(80 - i % 40),
                str(77 - i % 40),
                "0",
                "0",
                "true" if km < 20 else "false",
            ]
        )
        odo += km
    return rows


def to_csv(rows: list[list[str]], header: tuple[str, ...] = HEADER) -> bytes:
    """Newest first, quoted like the app export, CRLF line ends."""

    def line(cells) -> str:
        return ",".join(f'"{c}"' if "," in c else c for c in cells)

    body = [line(header)] + [line(r) for r in reversed(rows)]
    return ("\r\n".join(body) + "\r\n").encode()
