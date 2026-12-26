"""Package metadata and texts (ARC-05, QAS-05)."""

from __future__ import annotations

import json
import struct
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "skoda_analytics"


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
    """The manifest carries the values required by ARC-05."""
    manifest = _json(PACKAGE / "manifest.json")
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
