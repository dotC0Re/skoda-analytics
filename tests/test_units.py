"""Shared units and times (D-01, DBS-04), and parameters used in two places."""

from __future__ import annotations

import dataclasses
import importlib
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.skoda_analytics import units

PACKAGE = Path(units.__file__).parent
PARAMETER = re.compile(r"^    (\w+): \w+ = .*#.*?(PAR-\d+)", re.MULTILINE)


def test_times_and_units() -> None:
    """D-01: whole µs UTC; TRP-08: kilometres of an odometer in miles."""
    assert (units.MINUTE, units.HOUR, units.DAY) == (
        60 * 10**6,
        3600 * 10**6,
        86_400 * 10**6,
    )
    at = datetime(2031, 5, 21, 14, 45, 7, 123_457, tzinfo=timezone(timedelta(hours=2)))
    assert units.to_us(at) == 1_937_133_907_123_457
    assert units.to_us(datetime(1970, 1, 1, 0, 0, 0, 1, tzinfo=UTC)) == 1
    for unit, km in (("km", 1.0), ("mi", 1.609344), (None, 1.0), ("other", 1.0)):
        assert units.km_per(unit) == km


@pytest.mark.parametrize(
    ("ascii_only", "text"),
    [(True, '{"a":["\\u00e4"],"b":1}'), (False, '{"a":["ä"],"b":1}')],
)
def test_canonical_and_rounded(ascii_only: bool, text: str) -> None:
    """DBS-04: one text for one content, whatever its order."""
    assert units.canonical({"b": 1, "a": ["ä"]}, ascii_only) == text
    assert units.rounded(1.23456) == 1.235 and units.rounded(None) is None


def test_a_parameter_has_one_value() -> None:
    """PAR numbers of the specifications: the same value wherever one is used."""
    values: dict[str, dict[str, object]] = defaultdict(dict)
    for path in PACKAGE.glob("*.py"):
        names = PARAMETER.findall(path.read_text(encoding="utf-8"))
        if not names:
            continue
        module = importlib.import_module(f"{units.__package__}.{path.stem}")
        defaults = {
            field.name: field.default
            for cls in vars(module).values()
            if isinstance(cls, type)
            and dataclasses.is_dataclass(cls)
            and cls.__module__ == module.__name__
            for field in dataclasses.fields(cls)
        }
        for name, number in names:
            values[number][path.stem] = defaults[name]
    assert {"energy_evidence", "balance_rows"} <= values["PAR-59"].keys()
    assert {n: v for n, v in values.items() if len(set(v.values())) > 1} == {}
