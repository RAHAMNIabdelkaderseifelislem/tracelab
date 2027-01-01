"""TraceLab server: tenancy, telemetry ingestion, query and statistics.

v0.2.0 exists to make the Python service behave **identically** to the shipped
TypeScript API for the tracing loop, so the TypeScript implementation can be
retired at v0.7.0 without asking users to change anything. Every behavioural
rule in this package cites the parity contract it implements; see
``PARITY.md`` at the repository root and ``tools/parity/`` for the harness that
enforces it.
"""

from __future__ import annotations

__all__ = ["VERSION"]

VERSION = "0.8.1"
