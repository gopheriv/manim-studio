"""Fail unless every DOMPurify copy in a built web bundle is the pinned version.

    python3 .github/scripts/check_web_dompurify.py ASSETS_DIR 3.5.1

Monaco vendors its own DOMPurify, so an npm override alone does not reach the browser. Minified DOMPurify
assigns its version right before its `removed` list (`t.version=`3.5.1`,t.removed=[]`); that signature finds
every copy, whichever chunk it lands in.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

SIGNATURE = re.compile(r"""\.version=[`"'](\d+\.\d+\.\d+)[`"'],[A-Za-z_$][\w$]*\.removed=\[\]""")


def copies(assets: Path) -> Counter:
    found: Counter = Counter()
    for path in sorted(assets.rglob("*.js")):
        for match in SIGNATURE.finditer(path.read_text(encoding="utf-8", errors="replace")):
            found[(path.name, match.group(1))] += 1
    return found


def main() -> int:
    assets, expected = Path(sys.argv[1]), sys.argv[2]
    found = copies(assets)
    for (name, version), count in sorted(found.items()):
        print(f"DOMPurify {version} in {name} ({count})")
    if not found:
        print("No DOMPurify copy found. If the bundle changed shape, update SIGNATURE in this check.")
        return 1
    others = sorted({version for _, version in found if version != expected})
    if others:
        print(f"The bundle ships DOMPurify {', '.join(others)}; only {expected} is allowed.")
        return 1
    print(f"Every DOMPurify copy is {expected}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
