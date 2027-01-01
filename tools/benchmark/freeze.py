"""Corpus freeze manifest for the fault-injection benchmark (#39).

The benchmark corpus (fault expectations + golden items) is frozen before
results are measured against it. ``docs/benchmarks/corpus-manifest.json``
records the sha256 of every corpus file; CI verifies the manifest on every
push (``run_benchmark.py --verify-only``), and the benchmark refuses to
write results when the corpus has drifted from the manifest. Re-freezing
is a deliberate, separate commit (``--refreeze-corpus``) that lands
*before* any results rerun, so a corpus tweak and a results change can
never hide inside one commit. See ``docs/benchmarks/README.md``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

#: Corpus files, relative to the repository root. The harness itself
#: (``run_benchmark.py``/``scoring.py``) is deliberately not pinned: what
#: freezes is the measured-against data — expectations and golden items.
CORPUS_FILES: tuple[str, ...] = (
    "tools/benchmark/corpus.py",
    "examples/demo-agent/golden.jsonl",
)

MANIFEST_RELATIVE = "docs/benchmarks/corpus-manifest.json"


def corpus_hashes(root: Path) -> dict[str, dict[str, Any]]:
    """Current sha256 + byte size for every corpus file."""
    out: dict[str, dict[str, Any]] = {}
    for relative in CORPUS_FILES:
        data = (root / relative).read_bytes()
        out[relative] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return out


def manifest_path(root: Path) -> Path:
    return root / MANIFEST_RELATIVE


def load_manifest(root: Path) -> dict[str, Any]:
    return json.loads(manifest_path(root).read_text())


def write_manifest(root: Path) -> dict[str, Any]:
    """(Re)freeze: record the corpus exactly as it is now."""
    manifest: dict[str, Any] = {
        "schema": 1,
        "corpus": corpus_hashes(root),
        "results_file": "docs/benchmarks/v0.7.0-results.json",
        "policy": (
            "Update via `run_benchmark.py --refreeze-corpus` in its own commit, "
            "before any results rerun. CI verifies these hashes on every push; "
            "the benchmark refuses to write results while the corpus drifts."
        ),
    }
    manifest_path(root).write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def verify(root: Path) -> list[str]:
    """Problems with the freeze, or [] when corpus and results agree.

    Checks the manifest against the corpus files, and — when the frozen
    results embed the corpus hashes they were generated with — that those
    match the manifest too.
    """
    problems: list[str] = []
    try:
        manifest = load_manifest(root)
    except (OSError, ValueError) as exc:
        return [f"cannot read {MANIFEST_RELATIVE}: {exc}"]
    recorded: dict[str, Any] = manifest.get("corpus") or {}
    current = corpus_hashes(root)
    for relative in CORPUS_FILES:
        want = (recorded.get(relative) or {}).get("sha256")
        got = current[relative]["sha256"]
        if want != got:
            problems.append(
                f"{relative} drifted from the freeze manifest "
                f"(manifest {str(want)[:12]}…, current {got[:12]}…); "
                "land a separate --refreeze-corpus commit first"
            )
    results_rel = manifest.get("results_file")
    if results_rel:
        results_path = root / results_rel
        if results_path.exists():
            try:
                results = json.loads(results_path.read_text())
            except ValueError:
                results = {}
            embedded = (results.get("meta") or {}).get("corpus_sha256") or {}
            for relative in CORPUS_FILES:
                pinned = ((embedded.get(relative) or {}).get("sha256")) or embedded.get(relative)
                want = (recorded.get(relative) or {}).get("sha256")
                if pinned is not None and want is not None and pinned != want:
                    problems.append(
                        f"{results_rel} was generated against a different corpus "
                        f"({relative} in results {str(pinned)[:12]}…, manifest "
                        f"{str(want)[:12]}…); rerun the benchmark or revert"
                    )
    return problems
