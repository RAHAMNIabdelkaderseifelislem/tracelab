"""Shared primitives for the TraceLab Python packages.

This distribution exists because two packages must agree on three policies that
are invisible on the wire but expensive to get wrong:

* **redaction** — a secret that one path forgets to scrub is an incident;
* **cost accounting** — a price book that drifts between the SDK and the server
  produces two different answers to "what did this cost?";
* **ids and timestamps** — the format every join key and every log line uses.

Duplicating them would be cheaper today and unmaintainable next month: the
TypeScript monorepo solves the same problem by extracting `packages/core`. The
SDK imports this, the server imports this, and a change lands once.
"""

from __future__ import annotations

__all__ = ["VERSION"]
VERSION = "0.2.0"
