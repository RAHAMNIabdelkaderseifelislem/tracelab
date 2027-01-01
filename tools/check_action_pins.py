"""Every workflow ``uses:`` is pinned to a full commit SHA (#33).

A floating tag (``actions/checkout@v4``) is a supply-chain hole: the tag
can move and unreviewed code runs with this repo's permissions. The rule:

- remote actions: ``owner/repo[/path]@<40-hex-sha>  # v<major>`` — the
  trailing comment names the version line the SHA was taken from, which
  is also what Dependabot (``github-actions`` ecosystem) reads to
  propose pin bumps;
- local actions (``./.github/actions/...``) are exempt — they are this
  repo's own code.

Exits 1 listing every offending line; 0 when all pins hold.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))

_USES_RE = re.compile(r"uses:\s*(\S+)")
_SHA_RE = re.compile(r"@[0-9a-f]{40}$")
_VERSION_COMMENT_RE = re.compile(r"#\s*v\d")


def check_file(path: Path) -> list[str]:
    problems: list[str] = []
    for lineno, line in enumerate(path.read_text().splitlines(), start=1):
        match = _USES_RE.search(line)
        if not match:
            continue
        ref = match.group(1)
        if ref.startswith("./"):
            continue  # local action: this repo's own code
        where = f"{path.relative_to(ROOT)}:{lineno}"
        if not _SHA_RE.search(ref):
            problems.append(f"{where}: not pinned to a full SHA: {ref}")
        elif not _VERSION_COMMENT_RE.search(line):
            problems.append(f"{where}: SHA pin without a '# v<major>' comment: {ref}")
    return problems


def main() -> int:
    problems: list[str] = []
    for workflow in WORKFLOWS:
        problems.extend(check_file(workflow))
    if problems:
        print("Action pins must be full SHAs with a version comment (#33):")
        for problem in problems:
            print(f"  {problem}")
        return 1
    print(f"ok: {len(WORKFLOWS)} workflows fully SHA-pinned")
    return 0


if __name__ == "__main__":
    sys.exit(main())
