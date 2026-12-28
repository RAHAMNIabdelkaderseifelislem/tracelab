"""TraceLab Python SDK.

import tracelab

tracelab.init(api_key="tl_...", project="prod")

with tracelab.trace("checkout") as t:
    with tracelab.generation("plan", model="gpt-4o") as g:
        g.set_output("...")
        g.set_usage(input=1200, output=300)
    tracelab.score("helpfulness", 0.9)
"""

from __future__ import annotations

from tracelab.client import (
    Client,
    Span,
    Trace,
    copy_context,
    current_span,
    current_trace,
    flush,
    generation,
    get_client,
    init,
    observe,
    score,
    shutdown,
    span,
    trace,
)
from tracelab.exporter import Exporter, HttpTransport, InMemoryTransport

__all__ = [
    "Client",
    "Exporter",
    "HttpTransport",
    "InMemoryTransport",
    "Span",
    "Trace",
    "copy_context",
    "current_span",
    "current_trace",
    "flush",
    "generation",
    "get_client",
    "init",
    "observe",
    "score",
    "shutdown",
    "span",
    "trace",
]

__version__ = "0.2.0"
