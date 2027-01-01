"""The connector registry.

One place that knows which transports exist. ``/v1/connectors`` serves this list
so the UI's wizard can offer exactly what the server can actually call, and
config validation goes through the same objects that perform the calls — there is
no second, drifting copy of the rules.
"""

from __future__ import annotations

from tracelab_server.connectors.base import (
    ConfigError,
    Connector,
    ConnectorError,
    ConnectorRequest,
    ConnectorResult,
)
from tracelab_server.connectors.http_json import HttpJsonConnector
from tracelab_server.connectors.mcp import McpConnector
from tracelab_server.connectors.openai_chat import OpenAIChatConnector
from tracelab_server.connectors.sse import SseStreamConnector

_CONNECTORS: tuple[Connector, ...] = (
    HttpJsonConnector(),
    OpenAIChatConnector(),
    SseStreamConnector(),
    McpConnector(),
)

REGISTRY: dict[str, Connector] = {connector.kind: connector for connector in _CONNECTORS}

#: What each kind requires, in the words the wizard uses. Kept beside the code
#: that enforces it so the two cannot disagree.
DESCRIPTIONS: dict[str, dict[str, str]] = {
    "http_json": {
        "label": "Generic HTTP + JSON",
        "summary": "POST/GET a request template, read the answer with JSONPaths.",
    },
    "openai_chat": {
        "label": "OpenAI-compatible chat",
        "summary": "POST {base}/chat/completions; works with OpenAI, vLLM, Ollama, gateways.",
    },
    "sse_stream": {
        "label": "SSE stream",
        "summary": "Read a text/event-stream and concatenate or unwrap its events.",
    },
    "mcp": {
        "label": "MCP tool server",
        "summary": "tools/call over Streamable HTTP (JSON-RPC); name the tool, shape arguments.",
    },
}


def get(kind: str) -> Connector:
    connector = REGISTRY.get(kind)
    if connector is None:
        raise ConfigError("connectorKind", f"Expected one of {sorted(REGISTRY)}")
    return connector


def kinds() -> list[str]:
    return list(REGISTRY)


def describe() -> list[dict[str, str]]:
    return [
        {"kind": kind, **DESCRIPTIONS.get(kind, {"label": kind, "summary": ""})}
        for kind in REGISTRY
    ]


__all__ = [
    "REGISTRY",
    "ConfigError",
    "Connector",
    "ConnectorError",
    "ConnectorRequest",
    "ConnectorResult",
    "describe",
    "get",
    "kinds",
]
