"""Private-data check of the repository (T-SEC-04; SEC-06, GRD-06).

All identifiers here are synthetic. Values that must trip the check are
assembled at run time, so this file itself passes the check.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_private_data as cpd

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_private_data.py"

# Synthetic denylist entry, as the owner would write a licence plate.
DENY_ENTRY = "QX-SY 4711"


def _with_check_digit(base: str) -> str:
    """Return the 17-character VIN-like base with a valid check digit."""
    for digit in "0123456789X":
        vin = base[:8] + digit + base[9:]
        if cpd.vin_check_digit_valid(vin):
            return vin
    raise AssertionError("no check digit found")


def _valid_vin() -> str:
    return _with_check_digit("SYNTHABC" + "0" + "ZZ123456")


def _invalid_vin() -> str:
    vin = _valid_vin()
    wrong = "1" if vin[8] != "1" else "2"
    return vin[:8] + wrong + vin[9:]


def _precise_coordinates() -> str:
    return f"{12}.{3456}, {45}.{6789}"


def _leaking_fixture() -> str:
    return (
        "{\n"
        f'  "vin": "{_valid_vin()}",\n'
        f'  "position": "{_precise_coordinates()}",\n'
        f'  "plate": "{DENY_ENTRY.replace("-", "").lower()}"\n'
        "}\n"
    )


def _run(
    args: list[str], cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        env={**_GIT_ENV, **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )


# Git variables of the surrounding checkout (scripts/check.ps1 in a worktree)
# must never reach the throwaway repository: `git init` would hit the shared one.
_GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A throwaway git repository with the check as its pre-commit hook."""
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True, env=_GIT_ENV)
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{SCRIPT}" --staged\n')
    hook.chmod(0o755)
    (tmp_path / ".private-denylist").write_text(f"# synthetic\n{DENY_ENTRY}\n")
    return tmp_path


def _commit(repo: Path, name: str, content: str) -> subprocess.CompletedProcess:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=Test"]
    git += ["-c", "user.email=test@example.invalid"]
    subprocess.run([*git, "add", name], check=True, env=_GIT_ENV)
    return subprocess.run(
        [*git, "commit", "-q", "-m", "test"],
        capture_output=True,
        text=True,
        env=_GIT_ENV,
    )


def test_check_digit_reference() -> None:
    """The check digit follows ISO 3779 (public textbook example)."""
    assert cpd.vin_check_digit_valid("1M8GDM9A" + "X" + "KP042788")
    assert not cpd.vin_check_digit_valid("1M8GDM9A" + "1" + "KP042788")


def test_commit_with_real_looking_data_is_rejected(repo: Path) -> None:
    """T-SEC-04: the pre-commit check rejects VIN, coordinates and denylist."""
    result = _commit(repo, "tests/fixtures/leak.json", _leaking_fixture())

    assert result.returncode != 0
    assert "VIN with a valid check digit" in result.stderr
    assert "coordinate with more than three decimals" in result.stderr
    assert "denylist entry 1" in result.stderr
    # Findings never repeat the values.
    assert _valid_vin() not in result.stderr
    assert "4711" not in result.stderr


def test_ci_mode_rejects_with_denylist_from_secret(repo: Path) -> None:
    """T-SEC-04: in CI the denylist comes from the secret and is required."""
    (repo / ".private-denylist").unlink()
    fixture = repo / "leak.txt"
    fixture.write_text(f"plate {DENY_ENTRY.lower()}\n", encoding="utf-8")
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "add", "leak.txt"], check=True, env=_GIT_ENV)

    without = _run([], repo, {"PRIVATE_DENYLIST": ""})
    required = _run(["--require-denylist"], repo, {"PRIVATE_DENYLIST": ""})
    secret = {"PRIVATE_DENYLIST": DENY_ENTRY}
    with_secret = _run(["--require-denylist"], repo, secret)

    assert without.returncode == 0
    assert "generic patterns only" in without.stderr
    assert required.returncode == 2  # F-14: no silent pass without the secret
    assert with_secret.returncode == 1
    assert "leak.txt:1: denylist entry 1" in with_secret.stderr


def test_synthetic_fixture_passes(repo: Path) -> None:
    """Synthetic data with an invalid check digit and coarse coordinates."""
    content = (
        f'{{"vin": "{_invalid_vin()}", "lat": 12.345, "lon": 45.678,\n'
        ' "energy_kwh": 0.77, "version": "2026.12.2"}\n'
    )
    result = _commit(repo, "tests/fixtures/synthetic.json", content)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "template",
    ["latitude: {a}", '"longitude": -{b}', "{a},{b}", "{a} {b}", "({a}; {b})"],
)
def test_coordinate_forms(template: str) -> None:
    """Coordinates are found as key/value and as a pair."""
    line = template.format(a=f"{12}.{3456}", b=f"{45}.{67891}")
    assert list(cpd.scan_text("x", line, []))


@pytest.mark.parametrize(
    "line",
    ["version 0.13.375", "pi 3.14159", "1.2345 kWh", "lat = 12.345"],
)
def test_no_false_coordinates(line: str) -> None:
    """Single numbers and three decimals are no coordinates."""
    assert not list(cpd.scan_text("x", line, []))


def test_denylist_ignores_case_and_separators() -> None:
    """Denylist entries match regardless of case, spaces and hyphens."""
    patterns = cpd.compile_denylist([DENY_ENTRY + "  # comment", "", "# x"])
    assert len(patterns) == 1
    for line in ("qxsy4711", "QX SY-4711", "QX_SY_4711"):
        assert list(cpd.scan_text("x", line, patterns))
    assert not list(cpd.scan_text("x", "QX SY 4712", patterns))


def test_short_denylist_entry_is_refused() -> None:
    """Too short entries would match everywhere."""
    with pytest.raises(ValueError, match="entry 1"):
        cpd.compile_denylist(["ab"])


def test_pre_commit_and_ci_run_the_check() -> None:
    """The hook and the CI workflow both call the check (SEC-06)."""
    hook = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "validate.yml").read_text(
        encoding="utf-8"
    )
    assert "entry: python scripts/check_private_data.py" in hook
    assert "python scripts/check_private_data.py" in workflow
    assert "secrets.PRIVATE_DENYLIST" in workflow
    assert "--require-denylist" in workflow
