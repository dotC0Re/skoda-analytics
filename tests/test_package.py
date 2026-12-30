"""Package metadata and texts (ARC-05, QAS-05)."""

from __future__ import annotations

import json
import re
import struct
import tomllib
from pathlib import Path
from typing import Any

from custom_components.skoda_analytics import (
    api,
    commands,
    comparison,
    corrections,
    drag,
    energy_model,
    evaluator,
    monitor,
    segments,
    spans,
    statistics,
    units,
    views,
)

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "skoda_analytics"
PAGE = PACKAGE / "frontend"


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _keys(tree: Any, prefix: str = "") -> set[str]:
    if not isinstance(tree, dict):
        return {prefix}
    keys = set()
    for key, value in tree.items():
        keys |= _keys(value, f"{prefix}/{key}")
    return keys


def test_manifest() -> None:
    """The manifest carries the values required by ARC-05; the page has the same
    version (LOG-31.14, D-86)."""
    manifest = _json(PACKAGE / "manifest.json")
    own = (PAGE / "version.js").read_text(encoding="utf-8")
    assert re.findall(r'VERSION = "(.*)"', own) == [manifest["version"]]
    assert manifest["domain"] == "skoda_analytics"
    assert manifest["requirements"] == []
    assert manifest["dependencies"] == []
    assert manifest["after_dependencies"] == [
        "file_upload",
        "frontend",
        "http",
        "panel_custom",
        "recorder",
        "skoda",
        "websocket_api",
    ]
    assert manifest["iot_class"] == "calculated"
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "hub"
    assert manifest["single_config_entry"] is True
    assert manifest["categories"] == ["vehicles_transport.cars_evs"]


def test_versions_are_equal() -> None:
    """pyproject.toml carries the version of manifest.json (QAS-05)."""
    manifest = _json(PACKAGE / "manifest.json")
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == manifest["version"]


def test_hacs_json() -> None:
    """hacs.json names the integration and the minimum version (ARC-05)."""
    hacs = _json(ROOT / "hacs.json")
    assert hacs["name"] == _json(PACKAGE / "manifest.json")["name"]
    assert hacs["homeassistant"]


def test_brand_icons() -> None:
    """The brand assets required by the Marketplace validation (ARC-05)."""
    for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
        data = (PACKAGE / "brand" / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", data[16:24]) == (size, size)


def test_translations_in_step() -> None:
    """en.json is a copy of strings.json; de.json has the same keys."""
    strings = _json(PACKAGE / "strings.json")
    assert _json(PACKAGE / "translations" / "en.json") == strings
    assert _keys(_json(PACKAGE / "translations" / "de.json")) == _keys(strings)


def _leaves(tree: Any, prefix: str = "") -> dict[str, str]:
    if isinstance(tree, str):
        return {prefix.removeprefix("."): tree}
    return {
        k: v for n, t in tree.items() for k, v in _leaves(t, f"{prefix}.{n}").items()
    }


def _database_values(table: str, column: str) -> set[str]:
    """The values a CHECK constraint of the evaluation tables allows."""
    sql = (PACKAGE / "migration_3.sql").read_text(encoding="utf-8")
    body = sql.split(f"CREATE TABLE {table} (")[1].split("STRICT")[0]
    found = re.search(rf"\({column} IN \(([^)]*)\)", body)
    assert found, (table, column)
    return set(re.findall(r"'(\w+)'", found[1]))


def test_constants_of_the_page() -> None:
    """D-84: what the page repeats has the value of the program."""

    def found(file: str, pattern: str) -> list[str]:
        match = re.search(pattern, (PAGE / file).read_text(encoding="utf-8"), re.DOTALL)
        assert match, (file, pattern)
        return re.findall(r"[\w.]+", match[1])

    years = found("forms.js", r"const YEARS = \{(.*?)\}")
    assert years == ["first", str(min(api._YEARS)), "last", str(max(api._YEARS))]
    limits = found("stats.js", r"const LIMITS = \[(.*?)\]")
    assert [float(v) for v in limits] == list(comparison.LENGTH_LIMITS)
    assert [float(v) for v in found("format.js", r"const MILE = ([\d.]+)")] == [
        units.km_per("mi")
    ]
    base = [("energy.js", "BASE_SPEED"), ("stats.js", "LONG")]  # LOG-43.2, 44.1
    assert [float(found(f, rf"const {n} = ([\d.]+)")[0]) for f, n in base] == [
        drag.PARAMS.base_speed, drag.PARAMS.base_min_distance
    ]  # fmt: skip
    for file, name in (("bar.js", "REFUSALS"), ("reading.js", "WAITING")):
        codes = found(file, rf"const {name} = \[(.*?)\]")
        assert codes and set(codes) <= set(api.ERRORS), name


def test_refusals_of_the_page() -> None:
    """LOG-31.5, LOG-31.6: after each of these codes nothing was stored, and the
    page knows them all; every other one leaves an entry unclear."""
    entering = (PAGE / "entering.js").read_text(encoding="utf-8")
    refused = re.search(r"const REFUSED = \[(.*?)\]", entering, re.DOTALL)
    assert refused
    unclear = {"timeout", "paused", "no_writer", "failed", "not_loaded", "unauthorized"}
    expected = set(api.ERRORS) - unclear - {"revision_changed"}
    assert set(re.findall(r'"(\w+)"', refused[1])) == expected


def test_texts_of_the_page() -> None:
    """T-LOG-06, T-LOG-14: LOG-11.7; placeholders, used keys, keys from values."""
    english = _json(PACKAGE / "strings.json")
    german = _json(PACKAGE / "translations" / "de.json")
    other = _leaves(german)
    for key, text in _leaves(english).items():
        assert text.strip() and other[key].strip(), key
        # hassfest accepts no other keys
        words = key.split(".")
        assert all(re.fullmatch(r"[a-z0-9]([a-z0-9_-]*[a-z0-9])?", w) for w in words)
        places = [set(re.findall(r"\{(\w+)\}", t)) for t in (text, other[key])]
        assert places[0] == places[1], key
    # the page shows the titles of repairs without values
    assert not [k for k, i in english["issues"].items() if "{" in i["title"]]

    page = english["config_panel"]
    code = "".join(
        file.read_text(encoding="utf-8") for file in sorted(PAGE.glob("*.js"))
    )
    # `named` reads a fixed list like `tv`; the others pass their key to `t`
    names = "t|tv|tn|button|named|amountTile|share|some|line"
    call_of = rf"\b(?=({names})\(((?:[^(){{}}]|\([^()]*\))*))"  # nested ones too
    calls = re.findall(call_of, code)
    used = set()
    for call, args in calls:
        own = re.sub(r"\w+\([^()]*\)", "", args)  # without those of nested calls
        for name in re.findall(r'"([a-z_.]+)"', own):
            if call == "tn":
                used |= {f"{name}.one", f"{name}.other"}
            elif call in ("tv", "named") and name in page:
                used |= {f"{name}.{value}" for value in page[name]}
            elif call not in ("tv", "named"):
                used.add(name)
    # `t` compares values of the API in some calls; only texts have a key
    known = set(_leaves(page))
    assert not {k for k in used - known if "." in k}
    assert not known - used

    flags = {**views.TRIP_MARKS, **views.CHARGE_MARKS}
    bases = {segments.DEPARTURE_REPORT, segments.FIRST_POLL, segments.MYSKODA}
    # every reason that the comparison gives (LOG-39.4)
    source = (PACKAGE / "comparison.py").read_text(encoding="utf-8")
    given = r'(?:reason ?= ?|why = |return |Figure\(\), )"(\w+)"'
    reasons = set(re.findall(given, source))
    values: dict[str, set[str]] = {
        "area": {
            "overview",
            "trips",
            "charges",
            "statistics",
            "vehicle",
            "entries",
            "quality",
        },  # fmt: skip
        "stats_kind": set(spans.PARTS),
        "stats_figure": {*comparison.FIGURES, "charges"},
        "stats_basis": set(statistics.BASIS.values()),
        "stats_reason": reasons - {"filtered"},
        "granularity": set(views.GRANULARITIES),
        "class": _database_values("segment", "class") - {segments.CANDIDATE_TRIP},
        "state": _database_values("segment", "state"),
        "source": _database_values("segment", "source"),
        "kind": _database_values("charging_segment", "kind") - {"reported"},
        "site": _database_values("charging_segment", "site"),
        "charge_type": _database_values("charging_segment", "charge_type"),
        "basis": bases | {"open", "poll", "wallbox"},
        "mark": set(flags),
        "finding": _database_values("finding", "kind"),
        "finding_state": _database_values("finding", "state"),
        "recording": set(monitor.RECORDING_STATES),
        "vehicle": set(monitor.SOURCE_STATES),
        "wallbox": {"online", "offline", "unknown"},
        "view": {
            evaluator.CURRENT,
            evaluator.OUTDATED,
            evaluator.REBUILDING,
            evaluator.FAILED,
        },
        "rate": set(views.RATES),
        "energy_state": set(views.ENERGY_STATES) - {views.READY},
        "energy_reason": {*energy_model.REASONS, "hidden", "imported"},
        "energy_flag": set(energy_model.FLAGS),
        "energy_method": {"window", "allocated", "estimate"},
        "energy_source": {
            "soc",
            "soc_wallbox",
            "wallbox",
            "soc_receipt",
            "soc_wallbox_receipt",
            "wallbox_receipt",
            "receipt",
        },
        "entry_kind": set(corrections.FIELDS) | {"undo"},
        "entry_error": set(api.ERRORS)
        & {"name_taken", "driver_inactive", "not_allowed", "outside", "overlap"},
        "marker": set(commands.MARKERS),
        "receipt": {"conflict", "not_counted", "several"},
        "error": {"paused", "no_writer", "not_loaded", "timeout"}
        | {"unauthorized", "unknown"},
    }
    assert {name: set(page[name]) for name in values} == values
    assert values["state"] == _database_values("charging_segment", "state")
    assert values["error"] - {"unauthorized", "unknown"} <= set(api.ERRORS)


def test_times_of_the_rows_stand_in_one_place() -> None:
    """ANA-05, LOG-05: which day a published row belongs to and which runs keep
    it follow from one expression; no other module writes its own."""
    own = {
        path.name
        for path in PACKAGE.glob("*.py")
        if re.search(
            r"coalesce\((c\.)?(start_|end_lo|end_hi, end)", path.read_text("utf-8")
        )
    }
    assert own == {"published.py"}


def test_no_module_is_taken_for_a_platform() -> None:
    """ARC-05: Home Assistant loads modules with these names from every integration.

    It calls them without asking whether they are meant; `logbook` was an error at
    every start. Of `energy` it asks first.
    """
    reserved = {
        "condition", "group", "intent", "logbook", "onboarding", "recorder",
        "significant_change", "silabs_multiprotocol", "system_health", "trigger",
    }  # fmt: skip
    assert not reserved & {path.stem for path in PACKAGE.iterdir()}
