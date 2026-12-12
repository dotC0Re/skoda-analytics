#!/usr/bin/env python3
"""Reject files that contain real identifiers (SEC-06, GRD-06).

Checks, for every given file:

* generic patterns: 17-character VINs with a valid check digit (ISO 3779,
  position 9) and coordinates with more than three decimals, as a
  latitude/longitude pair or after a `lat`/`lon` key;
* entries of the local, untracked denylist `.private-denylist` (one entry per
  line, `#` starts a comment). Entries match case-insensitively and ignore
  spaces, hyphens and underscores, so `AB-C 123` also finds `abc123`. In CI
  the denylist comes from the `PRIVATE_DENYLIST` secret.

Findings never print the matched value, only file, line and kind.

Usage:
    python scripts/check_private_data.py             # all tracked files
    python scripts/check_private_data.py FILE ...    # given files (pre-commit)
    python scripts/check_private_data.py --staged    # staged contents (git hook)
    python scripts/check_private_data.py --require-denylist  # CI: fail without one

Synthetic test data must not trip the check: invented VIN-like strings get an
invalid check digit, synthetic coordinates at most three decimals.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

DENYLIST_FILE = ".private-denylist"
DENYLIST_ENV = "PRIVATE_DENYLIST"
MIN_ENTRY_LENGTH = 4

# Files that are never scanned: the denylist itself.
SKIPPED = {DENYLIST_FILE}

_VIN = re.compile(r"(?<![A-Za-z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])")
_VIN_VALUES = {
    **{str(d): d for d in range(10)},
    **dict(zip("ABCDEFGH", range(1, 9), strict=True)),
    **dict(zip("JKLMN", range(1, 6), strict=True)),
    "P": 7,
    "R": 9,
    **dict(zip("STUVWXYZ", range(2, 10), strict=True)),
}
_VIN_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)

_NUMBER = r"-?\d{1,3}\.\d{4,}"
_COORD_PAIR = re.compile(
    rf"(?<![\w.])({_NUMBER})\s*[,;/]?\s+({_NUMBER})(?![\d.])"
    rf"|(?<![\w.])({_NUMBER}),({_NUMBER})(?![\d.])"
)
_COORD_KEY = re.compile(
    rf"\b(?:lat|latitude|lon|lng|long|longitude)\b[\"']?\s*[:=]\s*[\"']?"
    rf"({_NUMBER})(?![\d.])",
    re.IGNORECASE,
)
_SEPARATORS = re.compile(r"[\s\-_]+")


@dataclass(frozen=True)
class Finding:
    """One rejected line."""

    path: str
    line: int
    kind: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}"


def vin_check_digit_valid(vin: str) -> bool:
    """Return whether position 9 of a 17-character VIN is its check digit."""
    if len(vin) != 17 or any(c not in _VIN_VALUES for c in vin):
        return False
    total = sum(_VIN_VALUES[c] * w for c, w in zip(vin, _VIN_WEIGHTS, strict=True))
    expected = total % 11
    return vin[8] == ("X" if expected == 10 else str(expected))


def _is_vin(candidate: str) -> bool:
    # Real VINs mix letters and digits; pure digit runs are other numbers.
    has_letter = any(c.isalpha() for c in candidate)
    has_digit = any(c.isdigit() for c in candidate)
    return has_letter and has_digit and vin_check_digit_valid(candidate)


def _is_coordinate_pair(lat: str, lon: str) -> bool:
    return abs(float(lat)) <= 90 and abs(float(lon)) <= 180


def compile_denylist(lines: Iterable[str]) -> list[re.Pattern[str]]:
    """Compile denylist entries; too short entries are an error."""
    patterns = []
    for number, raw in enumerate(lines, start=1):
        entry = raw.split("#", 1)[0].strip()
        if not entry:
            continue
        compact = _SEPARATORS.sub("", entry)
        if len(compact) < MIN_ENTRY_LENGTH:
            raise ValueError(
                f"denylist entry {number} is shorter than {MIN_ENTRY_LENGTH} characters"
            )
        body = r"[\s\-_]*".join(re.escape(c) for c in compact)
        patterns.append(re.compile(body, re.IGNORECASE))
    return patterns


def load_denylist(path: Path | None = None) -> tuple[list[re.Pattern[str]], str]:
    """Load the denylist from the environment or the local file."""
    content = os.environ.get(DENYLIST_ENV)
    if content:
        return compile_denylist(content.splitlines()), f"${DENYLIST_ENV}"
    path = path or _repo_root() / DENYLIST_FILE
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        return compile_denylist(text.splitlines()), str(path.name)
    return [], ""


def scan_text(
    path: str, text: str, denylist: list[re.Pattern[str]]
) -> Iterator[Finding]:
    """Yield the findings of one file."""
    for number, line in enumerate(text.splitlines(), start=1):
        if any(_is_vin(m.group(0)) for m in _VIN.finditer(line)):
            yield Finding(path, number, "VIN with a valid check digit")
        pair = any(
            _is_coordinate_pair(m.group(1) or m.group(3), m.group(2) or m.group(4))
            for m in _COORD_PAIR.finditer(line)
        )
        if pair or _COORD_KEY.search(line):
            yield Finding(path, number, "coordinate with more than three decimals")
        for index, pattern in enumerate(denylist, start=1):
            if pattern.search(line):
                yield Finding(path, number, f"denylist entry {index}")


def _decode(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def _repo_root() -> Path:
    """Return the top level of the repository in the working directory."""
    try:
        return Path(_git("rev-parse", "--show-toplevel").decode().strip())
    except subprocess.CalledProcessError:
        return Path.cwd()
    except OSError:  # git missing
        return Path.cwd()


def _tracked_files() -> Iterator[tuple[str, bytes]]:
    root = _repo_root()
    names = _git("-C", str(root), "ls-files", "-z").decode().split("\0")
    for name in names:
        if name and (root / name).is_file():
            yield name, (root / name).read_bytes()


def _staged_files() -> Iterator[tuple[str, bytes]]:
    names = _git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
    for name in names.decode().split("\0"):
        if name:
            yield name, _git("show", f":{name}")


def _given_files(paths: Iterable[str]) -> Iterator[tuple[str, bytes]]:
    for name in paths:
        path = Path(name)
        if path.is_file():
            yield name, path.read_bytes()


def check(
    files: Iterable[tuple[str, bytes]], denylist: list[re.Pattern[str]]
) -> list[Finding]:
    """Return all findings in the given files."""
    findings = []
    for name, data in files:
        if Path(name).name in SKIPPED:
            continue
        text = _decode(data)
        if text is not None:
            findings.extend(scan_text(name, text, denylist))
    return findings


def main(argv: list[str] | None = None) -> int:
    """Run the check; return 1 if anything was found."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", help="files to check")
    parser.add_argument(
        "--staged", action="store_true", help="check the staged contents"
    )
    parser.add_argument("--denylist", type=Path, help="path of the denylist")
    parser.add_argument(
        "--require-denylist",
        action="store_true",
        help="fail if no denylist is available (CI with the secret, F-14)",
    )
    args = parser.parse_args(argv)

    try:
        denylist, source = load_denylist(args.denylist)
    except ValueError as err:
        print(f"check_private_data: {err}", file=sys.stderr)
        return 2
    if not source and args.require_denylist:
        print(
            f"check_private_data: no denylist (${DENYLIST_ENV} missing); "
            "required here (F-14)",
            file=sys.stderr,
        )
        return 2
    if not source:
        print(
            f"check_private_data: no denylist ({DENYLIST_FILE} or "
            f"${DENYLIST_ENV}); generic patterns only",
            file=sys.stderr,
        )

    if args.staged:
        files = _staged_files()
    elif args.files:
        files = _given_files(args.files)
    else:
        files = _tracked_files()

    findings = check(files, denylist)
    for finding in findings:
        print(finding, file=sys.stderr)
    if findings:
        print(
            f"check_private_data: {len(findings)} finding(s); remove the real "
            "data or replace it with synthetic data (GRD-06)",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
