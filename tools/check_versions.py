"""One version, everywhere (#31): the repo-root ``VERSION`` file is the
single source of truth for the product version.

Every version-bearing artifact must equal it:

- ``package.json`` (root), ``apps/*/package.json``, ``packages/*/package.json``
  and the matching ``package-lock.json`` entries;
- ``backend/pyproject.toml``, ``sdk/python/pyproject.toml``,
  ``shared/pyproject.toml`` (``[project] version``);
- the ``VERSION``/``__version__`` constants in the backend, Python SDK and
  shared package ``__init__`` modules;
- ``export const VERSION`` in ``packages/core/src/index.ts``.

``METRIC_VERSION`` in the evaluation catalogue is deliberately NOT covered:
it versions the metric definitions, not the product.

Usage: ``check_versions.py [expected]`` — with an argument (the release
workflow passes the tag without its ``v``), the VERSION file itself must
also equal it. Exits 1 listing every drifted artifact.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_PY_VERSION_RE = re.compile(r'^(?:VERSION|__version__)\s*=\s*"([^"]+)"', re.MULTILINE)
_TS_VERSION_RE = re.compile(r"export const VERSION = '([^']+)'")
_TOML_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


def _toml_project_version(path: Path) -> str | None:
    text = path.read_text()
    try:
        import tomllib
    except ModuleNotFoundError:  # very old python3: first version line wins
        match = _TOML_VERSION_RE.search(text)
        return match.group(1) if match else None
    project = tomllib.loads(text).get("project", {})
    version = project.get("version")
    return str(version) if version is not None else None


def _json_version(path: Path) -> str | None:
    value = json.loads(path.read_text()).get("version")
    return str(value) if value is not None else None


def _regex_version(path: Path, pattern: re.Pattern[str]) -> str | None:
    match = pattern.search(path.read_text())
    return match.group(1) if match else None


def collect() -> list[tuple[str, str | None]]:
    """(artifact label, version found there) for every tracked spot."""
    found: list[tuple[str, str | None]] = []

    def add(label: str, value: str | None) -> None:
        found.append((label, value))

    add("package.json", _json_version(ROOT / "package.json"))
    for path in sorted(ROOT.glob("apps/*/package.json")):
        add(str(path.relative_to(ROOT)), _json_version(path))
    for path in sorted(ROOT.glob("packages/*/package.json")):
        add(str(path.relative_to(ROOT)), _json_version(path))

    lock = json.loads((ROOT / "package-lock.json").read_text())
    add("package-lock.json (root)", lock.get("version"))
    for key in ("apps/api", "apps/web", "packages/core", "packages/evaluators", "packages/sdk"):
        entry = lock.get("packages", {}).get(key, {})
        add(f"package-lock.json ({key})", entry.get("version"))

    for rel in ("backend/pyproject.toml", "sdk/python/pyproject.toml", "shared/pyproject.toml"):
        add(rel, _toml_project_version(ROOT / rel))

    add(
        "backend/src/tracelab_server/__init__.py",
        _regex_version(ROOT / "backend/src/tracelab_server/__init__.py", _PY_VERSION_RE),
    )
    add(
        "sdk/python/src/tracelab/__init__.py",
        _regex_version(ROOT / "sdk/python/src/tracelab/__init__.py", _PY_VERSION_RE),
    )
    add(
        "shared/src/tracelab_core/__init__.py",
        _regex_version(ROOT / "shared/src/tracelab_core/__init__.py", _PY_VERSION_RE),
    )
    add(
        "packages/core/src/index.ts",
        _regex_version(ROOT / "packages/core/src/index.ts", _TS_VERSION_RE),
    )
    return found


def main(argv: list[str]) -> int:
    expected = argv[1] if len(argv) > 1 else None
    version_file = (ROOT / "VERSION").read_text().strip()
    if expected is None:
        expected = version_file
    elif version_file != expected:
        print(f"VERSION file holds {version_file!r} but {expected!r} was expected")
        return 1

    drift = [(label, value) for label, value in collect() if value != expected]
    if drift:
        print(f"Version drift from {expected} (VERSION file, #31):")
        for label, value in drift:
            print(f"  {label}: {value!r}")
        return 1
    print(f"ok: every tracked artifact is at {expected}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
