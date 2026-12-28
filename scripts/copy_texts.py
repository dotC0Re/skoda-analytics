"""Write `translations/en.json` from its source `strings.json` (ARC-05).

Custom integrations load only `translations/`, but `strings.json` is where the
English texts are written. Run it after every change of a text; it also names
the keys that `de.json` lacks or has too many (exit code 1). The test
`test_translations_in_step` finds what was forgotten.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PACKAGE = Path(__file__).parents[1] / "custom_components" / "skoda_analytics"


def keys(tree: object, prefix: str = "") -> set[str]:
    """The paths of all texts."""
    if not isinstance(tree, dict):
        return {prefix}
    return {k for n, t in tree.items() for k in keys(t, f"{prefix}.{n}".strip("."))}


def main() -> int:
    source = (PACKAGE / "strings.json").read_bytes()
    english = keys(json.loads(source))
    (PACKAGE / "translations" / "en.json").write_bytes(source)
    german = keys(json.loads((PACKAGE / "translations" / "de.json").read_bytes()))
    for title, found in (
        ("missing in de.json", english - german),
        ("not in strings.json", german - english),
    ):
        for key in sorted(found):
            print(f"{title}: {key}")
    return int(english != german)


if __name__ == "__main__":
    sys.exit(main())
