"""Pure scoring for the fault-injection benchmark.

A *record* is one (fault, item) observation::

    {
      "fault": "loop", "item": 3, "split": "tune" | "heldout",
      "role": "affected" | "control",
      "verdict": "diagnosed" | "inconclusive" | "passing",
      "ranked": {"rules": [[kind, component], ...],
                 "model": [[kind, component], ...] | None,
                 "both":  [[kind, component], ...] | None},
    }

``model``/``both`` are ``None`` when no judge was configured: the mode is
unavailable, never scored as zero. Everything here is a pure function of
the records so the metrics can be unit-tested without a server.
"""

from __future__ import annotations

from typing import Any

from corpus import FAULTS, MODE_MODEL, MODE_RULES, MODES


def _hits(
    ranked: list[list[Any]], expected_kind: str | None, expected_component: str | None
) -> dict[str, bool | None]:
    """Top-1/top-3 kind hits and top-1 component hit for one ranking."""
    kinds = [entry[0] for entry in ranked]
    component_hit: bool | None = None
    if expected_component is not None:
        top_component = ranked[0][1] if ranked else None
        component_hit = top_component == expected_component
    return {
        "top1_kind": bool(kinds) and kinds[0] == expected_kind,
        "top3_kind": expected_kind in kinds[:3],
        "top1_component": component_hit,
    }


def _empty_bucket() -> dict[str, Any]:
    return {"n": 0, "top1_kind": 0, "top3_kind": 0, "top1_component": 0, "component_n": 0}


def _finish(bucket: dict[str, Any]) -> dict[str, Any]:
    n = bucket["n"]
    comp_n = bucket["component_n"]
    return {
        "n": n,
        "top1_kind": round(bucket["top1_kind"] / n, 4) if n else None,
        "top3_kind": round(bucket["top3_kind"] / n, 4) if n else None,
        "top1_component": (round(bucket["top1_component"] / comp_n, 4) if comp_n else None),
        "component_n": comp_n,
    }


def _split_of(item: int) -> str:
    from corpus import HELDOUT_ITEMS

    return "heldout" if item in HELDOUT_ITEMS else "tune"


def aggregate(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate records into per-fault and overall metrics."""
    # mode -> split -> bucket ; plus false positives per mode -> split
    buckets: dict[str, dict[str, dict[str, Any]]] = {
        mode: {"tune": _empty_bucket(), "heldout": _empty_bucket(), "all": _empty_bucket()}
        for mode in MODES
    }
    fps: dict[str, dict[str, dict[str, int]]] = {
        mode: {"tune": {"fp": 0, "n": 0}, "heldout": {"fp": 0, "n": 0}, "all": {"fp": 0, "n": 0}}
        for mode in MODES
    }
    # fault -> mode -> split buckets, and fault -> mode FP counts
    per_fault: dict[str, Any] = {}
    model_available = any(r["ranked"].get(MODE_MODEL) is not None for r in records)

    for record in records:
        fault = record["fault"]
        expectation = FAULTS[fault]
        row = per_fault.setdefault(
            fault,
            {
                "expected_kind": expectation.kind,
                "expected_component": expectation.component,
                "modes": {
                    mode: {
                        "tune": _empty_bucket(),
                        "heldout": _empty_bucket(),
                        "all": _empty_bucket(),
                    }
                    for mode in MODES
                },
                "false_positives": {mode: {"tune": 0, "heldout": 0, "all": 0} for mode in MODES},
            },
        )
        split = record["split"]
        for mode in MODES:
            ranked = record["ranked"].get(mode)
            if ranked is None:
                continue
            if record["role"] == "affected":
                hits = _hits(ranked, expectation.kind, expectation.component)
                for scope in (split, "all"):
                    for bucket in (buckets[mode][scope], row["modes"][mode][scope]):
                        bucket["n"] += 1
                        bucket["top1_kind"] += int(bool(hits["top1_kind"]))
                        bucket["top3_kind"] += int(bool(hits["top3_kind"]))
                        if hits["top1_component"] is not None:
                            bucket["component_n"] += 1
                            bucket["top1_component"] += int(bool(hits["top1_component"]))
            else:  # control: any finding is a false positive
                for scope in (split, "all"):
                    fps[mode][scope]["n"] += 1
                    if ranked:
                        fps[mode][scope]["fp"] += 1
                        row["false_positives"][mode][scope] += 1

    overall: dict[str, Any] = {}
    for mode in MODES:
        if mode != MODE_RULES and not model_available:
            overall[mode] = "unavailable"
            continue
        overall[mode] = {
            scope: _finish(buckets[mode][scope]) for scope in ("tune", "heldout", "all")
        }
        overall[mode]["false_positive_rate"] = {
            scope: (
                round(fps[mode][scope]["fp"] / fps[mode][scope]["n"], 4)
                if fps[mode][scope]["n"]
                else None
            )
            for scope in ("tune", "heldout", "all")
        }

    faults_out: dict[str, Any] = {}
    for fault, row in per_fault.items():
        modes_out: dict[str, Any] = {}
        for mode in MODES:
            if mode != MODE_RULES and not model_available:
                modes_out[mode] = "unavailable"
            else:
                modes_out[mode] = {
                    scope: _finish(row["modes"][mode][scope])
                    for scope in ("tune", "heldout", "all")
                }
        faults_out[fault] = {
            "expected_kind": row["expected_kind"],
            "expected_component": row["expected_component"],
            "modes": modes_out,
            "false_positives_rules": row["false_positives"][MODE_RULES],
        }

    return {"overall": overall, "faults": faults_out, "model_available": model_available}


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.0f}%"


def render_markdown(results: dict[str, Any], meta: dict[str, Any]) -> str:
    """Render the published results document from aggregated metrics."""
    lines: list[str] = [
        "# Fault-injection benchmark — v0.7.0 results (as measured)",
        "",
        f"Generated by `tools/benchmark/run_benchmark.py` at {meta.get('generated_at', '?')} "
        f"on commit `{meta.get('git_sha', '?')}`. Corpus: `tools/benchmark/corpus.py` "
        "(frozen before the gate existed). Held-out items: pricing (2), A-9999 (4), "
        "bitcoin (5); tune items: refunds (0), shipping (1), A-1001 (3). Headline "
        "numbers are held-out. Model modes are "
        + (
            "measured live against the configured judge."
            if results.get("model_available")
            else "**unavailable in this run** (no judge configured; never faked)."
        ),
        "",
        "## Overall (affected cases)",
        "",
        "| mode | split | n | top-1 kind | top-3 kind | top-1 component | false-positive rate |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mode in MODES:
        entry = results["overall"].get(mode)
        if entry == "unavailable":
            lines.append(f"| {mode} | all | unavailable | — | — | — | — |")
            continue
        for split in ("heldout", "tune", "all"):
            b = entry[split]
            lines.append(
                f"| {mode} | {split} | {b['n']} | {_pct(b['top1_kind'])} | {_pct(b['top3_kind'])} "
                f"| {_pct(b['top1_component'])} | {_pct(entry['false_positive_rate'][split])} |"
            )
    lines += [
        "",
        "## Per fault (rules mode; held-out / tune)",
        "",
        "| fault | expected kind | expected component | n (held/tune) "
        "| top-1 kind | top-3 kind | top-1 comp | control FPs (rules) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for fault in sorted(results["faults"], key=lambda f: (f != "none", f)):
        row = results["faults"][fault]
        rules = row["modes"][MODE_RULES]
        if row["expected_kind"] is None:
            lines.append(
                f"| {fault} | — (control) | — | 0/0 | — | — | — "
                f"| {row['false_positives_rules']['all']} |"
            )
            continue
        heldout, tune = rules["heldout"], rules["tune"]
        lines.append(
            f"| {fault} | {row['expected_kind']} | {row['expected_component'] or 'kind only'} "
            f"| {heldout['n']}/{tune['n']} "
            f"| {_pct(heldout['top1_kind'])} / {_pct(tune['top1_kind'])} "
            f"| {_pct(heldout['top3_kind'])} / {_pct(tune['top3_kind'])} "
            f"| {_pct(heldout['top1_component'])} / {_pct(tune['top1_component'])} "
            f"| {row['false_positives_rules']['all']} |"
        )
    lines += [
        "",
        "Component accuracy is `n/a` where the expected component is kind-only "
        "(`slow`). False positives count control items (the clean run's items and "
        "items the fault's lane does not reach) that produced any finding.",
        "",
        "## Reading the misses",
        "",
        "- **`bad_tool_args` (kind 0% here)**: `golden.jsonl` records no "
        "`expectedToolCalls`, so `tools.arguments` is unavailable and the "
        "`bad_tool_arguments` analyzer cannot fire; the divergence analyzer "
        "tops instead (`wrong_answer` / writer). The v0.6.0 suite's dataset, "
        "which does record expected calls, localises this fault correctly — "
        "the miss is a dataset richness limit, measured as-is.",
        "- **`drop_tool` (component 0%)**: `missing_tool_call` ranks first "
        "correctly, but its suspect is the router span (component `router`), "
        "not `order-agent` — the analyzer names the span that should have "
        "delegated, not the agent that failed to call.",
        "",
    ]
    return "\n".join(lines)
