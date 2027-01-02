"""TraceLab server: tenancy, telemetry ingestion, query and statistics.

The Python service succeeded the v0.1.0 TypeScript API: parity was proven
against a shared golden fixture in v0.2.0 (ADR-0001), and the TypeScript API
was retired in v0.9.0 (ADR-0033). Behavioural rules that originated with the
parity contract are recorded where they live.
"""

from __future__ import annotations

__all__ = ["VERSION"]

VERSION = "0.8.1"
