"""Regression gate (v0.7.0): comparison document -> CI verdict.

``evaluate`` is a pure function over the comparison payload; the CLI in
``gate.cli`` (``tracelab gate``) fetches that payload from a server and
maps the verdict to a process exit code: pass 0, regression 1,
inconclusive 2, gate error 3.
"""
