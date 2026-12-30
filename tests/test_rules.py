"""The rules of the specifications 0.3 to 0.6 and the tests that name them (T-QAS-04).

Only the naming is checked; whether a test decides its rule is what
`scripts/fault_sample.py` is for.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).parent.parent
# True from the last step of section 7 of the newest specification on.
REQUIRE_EVERY_RULE = True
REPLACED = {"ENE-33.2", "ENE-33.3"}

_KIND = r"(?:ENE|ANA|LOG|SEC|DBS|STA)"
_FIRST = rf"{_KIND}-\d\d\.\d+"
_NEXT = rf"(?:,\s+|,?\s+and\s+|\s+to\s+)(?:{_KIND}-)?\d\d\.\d+"
_LIST = re.compile(rf"{_FIRST}(?:{_NEXT})*")
_ITEM = re.compile(r"(to\s+)?(?:(ENE|ANA|LOG|SEC|DBS|STA)-)?(\d\d)\.(\d+)")


def _named(text: str) -> set[str]:
    """Rule numbers, also from "ENE-26.1, 26.2" and "ENE-27.1 to 27.6"."""
    out = set()
    for run in _LIST.findall(text):
        kind = group = last = ""
        for to, prefix, number, item in _ITEM.findall(run):
            kind = prefix or kind
            first = int(last) + 1 if to and number == group else int(item)
            out |= {f"{kind}-{number}.{i}" for i in range(first, int(item) + 1)}
            group, last = number, item
    return out


def _texts() -> Iterator[tuple[bool, str]]:
    """(belongs to a test, text) of the docstrings and the page's tests."""
    for path in (ROOT / "tests").rglob("*.py"):
        if path.name == Path(__file__).name:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(
                node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
            ) and (doc := ast.get_docstring(node)):
                yield getattr(node, "name", "").startswith("test_"), doc
    for path in (ROOT / "tests" / "frontend").glob("*.mjs"):
        yield True, path.read_text(encoding="utf-8")


def test_the_forms_of_a_rule_number() -> None:
    for text, numbers in (
        ("T-ENE-09: ENE-05, 14.5 kWh", ""),
        ("ENE-26.1, 26.2 and 27.2.", "ENE-26.1 ENE-26.2 ENE-27.2"),
        ("ENE-23.9 to\n23.11", "ENE-23.9 ENE-23.10 ENE-23.11"),
        ("ANA-08.1 to 08.3, LOG-10.4", "ANA-08.1 ANA-08.2 ANA-08.3 LOG-10.4"),
    ):
        assert _named(text) == set(numbers.split()), text


def test_every_rule_and_only_rules_are_named() -> None:
    rules = set()
    for name, first in (
        ("spec-0.3.md", 4),
        ("spec-0.3.x.md", 3),
        ("spec-0.3-model.md", 4),
        ("spec-0.3-model-views.md", 4),
        ("spec-0.4.md", 4),
        ("spec-0.4.x.md", 4),
        ("spec-0.5.md", 4),
        ("spec-0.5.x.md", 4),
        ("spec-0.6.md", 4),
    ):
        spec = (ROOT / "docs" / name).read_text(encoding="utf-8")
        section = spec.split(f"\n## {first} ")[1].split(f"\n## {first + 1} ")[0]
        rules |= set(re.findall(rf"^\d+\. \*\*({_FIRST})", section, re.M))
    assert {"ENE-23.11", "ENE-33.6", "ANA-08.8", "ANA-09.5", "LOG-10.4"} <= rules
    assert {"LOG-11.7", "LOG-15.4"} <= rules
    assert {"ENE-35.7", "ENE-38.5", "ANA-10.4", "LOG-16.3"} <= rules
    assert {"LOG-17.8", "LOG-18.10", "LOG-19.3"} <= rules
    assert {"LOG-30.1", "LOG-31.3", "LOG-34.4", "LOG-37.3"} <= rules
    assert {"LOG-20.7", "LOG-29.2", "SEC-07.6", "DBS-10.4", "ENE-41.3"} <= rules
    assert {"STA-06.1", "STA-07.7", "STA-09.5", "STA-10.9", "STA-12.6"} <= rules
    assert {"LOG-38.1", "LOG-40.12", "LOG-42.5"} <= rules
    assert {"ENE-42.6", "ENE-44.4", "STA-13.5", "LOG-44.5"} <= rules
    # Replaced by the learned consumption (spec-0.3-model.md, section 8).
    rules -= REPLACED
    mentioned, decided = set(), set()
    for is_test, text in _texts():
        mentioned |= _named(text)
        if is_test:
            decided |= _named(text)
    # Other specifications number their rules alike, apart from these.
    ours = (
        "ENE-",
        "ANA-08.",
        "ANA-09.",
        "ANA-1",
        "LOG-1",
        "LOG-2",
        "LOG-3",
        "LOG-4",
        "SEC-07.",
        "DBS-1",
        "STA-",
    )
    assert not {n for n in mentioned - rules if n.startswith(ours)}
    missing = sorted(rules - decided)
    print(f"{len(missing)} rules without a test: {', '.join(missing)}")  # -s
    assert not (REQUIRE_EVERY_RULE and missing)
