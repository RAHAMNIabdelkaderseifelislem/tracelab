"""Gate report rendering (v0.7.0): JSON, self-contained HTML, human summary.

The HTML report is the human surface of the gate in 0.7.0 (no web UI):
one file, inline CSS, no external assets, every interpolated value
escaped. JSON is the machine surface CI archives as an artefact.
"""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from typing import Any


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def render_json(report: dict[str, Any]) -> str:
    """Deterministic JSON (sorted keys) for artefacts and diffing."""
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def render_summary(report: dict[str, Any]) -> str:
    """One-screen human summary printed to stdout by the CLI."""
    verdict = str(report["verdict"]).upper()
    lines = [
        f"gate: {verdict} (exit {report['exitCode']}) "
        f"candidate {report.get('candidateRunId', '?')}",
        f"  baseline {report.get('baselineRef', '?')} ({report.get('baselineRunId', '?')})",
        f"  thresholds: max drop {report['thresholds']['maxDrop']:g}, "
        f"min measured {report['thresholds']['minMeasured']}",
    ]
    for reason in report.get("reasons") or []:
        lines.append(f"  - {reason}")
    for entry in report.get("metrics") or []:
        marker = (
            "TRIPPED" if entry.get("tripped") else ("n/a" if not entry.get("comparable") else "ok")
        )
        lines.append(
            f"  [{marker}] {entry['metric']}: "
            f"{_fmt(entry.get('baselineMean'))} -> {_fmt(entry.get('candidateMean'))}"
            f" (drop {_fmt(entry.get('drop'))}, "
            f"measured {entry.get('baselineMeasured')}/{entry.get('candidateMeasured')})"
        )
    return "\n".join(lines) + "\n"


_CSS = """
body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 60rem;
  padding: 0 1rem; color: #1a1a1a; }
h1 { font-size: 1.4rem; }
.verdict { padding: 0.8rem 1.2rem; border-radius: 0.4rem; font-weight: 700; font-size: 1.1rem; }
.verdict.pass { background: #e3f4e3; color: #14681c; }
.verdict.regression { background: #fbe3e3; color: #8f1616; }
.verdict.inconclusive { background: #fdf3d7; color: #7a5b00; }
table { border-collapse: collapse; width: 100%; margin: 1rem 0; }
th, td { border: 1px solid #ccc; padding: 0.35rem 0.6rem; text-align: left; font-size: 0.9rem; }
th { background: #f2f2f2; }
tr.tripped td { background: #fdecec; font-weight: 600; }
code { background: #f2f2f2; padding: 0.05rem 0.3rem; border-radius: 0.25rem; }
""".strip()


def render_html(report: dict[str, Any]) -> str:
    """Self-contained HTML: template is ours, every value is escaped."""
    esc = html.escape
    verdict = str(report["verdict"])
    rows = []
    for entry in report.get("metrics") or []:
        status = (
            "tripped" if entry.get("tripped") else ("n/a" if not entry.get("comparable") else "ok")
        )
        css_class = ' class="tripped"' if entry.get("tripped") else ""
        rows.append(
            f"<tr{css_class}><td><code>{esc(str(entry['metric']))}</code></td>"
            f"<td>{esc(_fmt(entry.get('baselineMean')))}</td>"
            f"<td>{esc(_fmt(entry.get('candidateMean')))}</td>"
            f"<td>{esc(_fmt(entry.get('drop')))}</td>"
            f"<td>{entry.get('baselineMeasured')}/{entry.get('candidateMeasured')}</td>"
            f"<td>{esc(status)}</td></tr>"
        )
    reasons = "".join(f"<li>{esc(str(reason))}</li>" for reason in report.get("reasons") or [])
    systematic = "".join(
        f"<li><code>{esc(', '.join(f.get('metrics') or []))}</code> — "
        f"{esc(str(f.get('summary') or ''))} "
        f"(<code>{esc(str(f.get('component') or ''))}</code>)</li>"
        for f in report.get("systematicFindings") or []
    )
    generated_at = esc(str(report.get("generatedAt") or datetime.now(UTC).isoformat()))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Tracelab gate report — {esc(verdict)}</title>
<style>{_CSS}</style>
</head>
<body>
<h1>Tracelab gate report</h1>
<p class="verdict {esc(verdict)}">{esc(verdict.upper())} — exit {esc(str(report["exitCode"]))}</p>
<p>Candidate <code>{esc(str(report.get("candidateRunId") or "?"))}</code> vs
baseline <code>{esc(str(report.get("baselineRef") or "?"))}</code>
(<code>{esc(str(report.get("baselineRunId") or "?"))}</code>) ·
max drop {esc(str(report["thresholds"]["maxDrop"]))} ·
min measured {esc(str(report["thresholds"]["minMeasured"]))} ·
generated {generated_at}</p>
<h2>Reasons</h2>
<ul>{reasons}</ul>
<h2>Metrics</h2>
<table>
<tr><th>Metric</th><th>Baseline mean</th><th>Candidate mean</th><th>Drop</th>
<th>Measured (B/C)</th><th>Status</th></tr>
{"".join(rows)}
</table>
<h2>Systematic findings</h2>
<ul>{systematic or "<li>none</li>"}</ul>
</body>
</html>
"""
