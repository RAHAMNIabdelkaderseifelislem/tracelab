"""Error envelope.

The wire shape is the TypeScript one, because v0.2.0 is a parity release:

    {"error": "invalid_payload", "issues": [{"path": "traces.0.name", "message": "..."}]}
    {"error": "unauthorized", "message": "Invalid or missing API key"}
    {"error": "not_found", "message": "No trace trc_..."}

The richer envelope designed in ``API_DESIGN.md`` (a stable ``code`` plus a
``requestId``) arrives with the v0.4.0 API, together with request-id middleware;
shipping it now would break the parity guarantee this release exists to prove.
"""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """An error with a status code and a ready-to-serialise body."""

    def __init__(
        self,
        status_code: int,
        body: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(body.get("message", body.get("error", "error")))
        self.status_code = status_code
        self.body = body
        self.headers = headers


def invalid_payload(issues: list[dict[str, str]]) -> ApiError:
    return ApiError(400, {"error": "invalid_payload", "issues": issues})


def unauthorized(message: str = "Invalid or missing API key") -> ApiError:
    return ApiError(401, {"error": "unauthorized", "message": message})


def too_many_requests(retry_after_s: int) -> ApiError:
    """Rate limit exceeded (SECURITY_MODEL §9.5): 429 with ``Retry-After``."""
    return ApiError(
        429,
        {"error": "too_many_requests", "message": "Too many requests; retry later"},
        headers={"Retry-After": str(retry_after_s)},
    )


def not_found(message: str) -> ApiError:
    return ApiError(404, {"error": "not_found", "message": message})


def forbidden(message: str) -> ApiError:
    return ApiError(403, {"error": "forbidden", "message": message})


def conflict(message: str) -> ApiError:
    return ApiError(409, {"error": "conflict", "message": message})


def missing_variable(names: list[str]) -> ApiError:
    """A prompt template referenced variables the caller did not supply."""
    return ApiError(
        409,
        {
            "error": "missing_variable",
            "message": f"Missing template variables: {', '.join(names)}",
            "missing": names,
        },
    )


def payload_too_large(limit_bytes: int) -> ApiError:
    """A request body larger than the configured cap.

    Not part of the reference contract (the prototype has no cap at all); it is
    a deliberate hardening difference, documented in SECURITY_MODEL.md §6.2.
    """
    return ApiError(
        413,
        {
            "error": "payload_too_large",
            "message": f"Request body exceeds {limit_bytes} bytes",
        },
    )
