"""Structured JSON logs with correlation ids.

Rules (ARCHITECTURE.md section 18): JSON only, one line per event, and every line
carries `request_id` so a log line can be joined to an HTTP response, an audit row
and (once OTel lands) a span. No f-string log bodies; extra data goes in `extra`.
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from typing import Any

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
_LOGGER_NAME = "tracelab"

# Never allow these to reach a log line, whatever a caller passes.
_REDACT_KEYS = {
    "authorization",
    "api_key",
    "apikey",
    "password",
    "secret",
    "token",
    "credentials",
    "db_pass",
}


def set_request_id(value: str) -> None:
    request_id_var.set(value)


def current_request_id() -> str:
    return request_id_var.get()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            for key, value in extra.items():
                if key.lower() in _REDACT_KEYS:
                    continue
                payload[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            exc_type = record.exc_info[0]
            exc_value = record.exc_info[1]
            payload["error"] = {
                "type": exc_type.__name__,
                "message": str(exc_value) if exc_value else "",
            }
        return json.dumps(payload, default=str, separators=(",", ":"))


def configure(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger(_LOGGER_NAME)
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())
    root.propagate = False


def get_logger(name: str = "app") -> logging.Logger:
    return logging.getLogger(f"{_LOGGER_NAME}.{name}")
