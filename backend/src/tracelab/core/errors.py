"""The API error taxonomy.

One envelope, stable codes, and a single place that decides the HTTP status. The
codes come from `API_DESIGN.md` section 2 / spec Appendix A.2: clients branch on
`code`, humans read `message`, and support quotes `requestId`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ErrorSpec:
    code: str
    status: int
    default_message: str


SPECS: dict[str, ErrorSpec] = {
    spec.code: spec
    for spec in [
        ErrorSpec("invalid_payload", 400, "The request body failed validation."),
        ErrorSpec("payload_too_large", 413, "The request exceeds the size limit."),
        ErrorSpec("unauthorized", 401, "A valid API key is required."),
        ErrorSpec("forbidden", 403, "This credential is not permitted to do that."),
        ErrorSpec("project_mismatch", 403, "The credential does not cover this project."),
        ErrorSpec("not_found", 404, "Not found."),
        ErrorSpec("identity_conflict", 409, "An immutable identity was changed."),
        ErrorSpec("target_unreachable", 502, "The target endpoint could not be reached."),
        ErrorSpec(
            "target_auth_failed",
            502,
            "The target rejected TraceLab's credentials.",
        ),
        ErrorSpec("target_error", 502, "The target returned an error status."),
        ErrorSpec("target_timeout", 504, "The target did not respond in time."),
        ErrorSpec("target_not_probed", 409, "Probe the target before running it."),
        ErrorSpec("dataset_version_referenced", 409, "This version is used by a retained run."),
        ErrorSpec("rate_limited", 429, "Too many requests."),
        ErrorSpec("store_unavailable", 503, "The database is unavailable; nothing was written."),
        ErrorSpec("audit_immutable", 405, "Audit records cannot be modified."),
        ErrorSpec("run_not_finished", 409, "The run has not finished yet."),
        ErrorSpec("internal_error", 500, "An unexpected error occurred."),
    ]
}


@dataclass
class ApiError(Exception):
    """Raised anywhere in the service layer; the middleware renders it."""

    code: str
    message: str | None = None
    issues: list[dict[str, Any]] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.code not in SPECS:
            raise ValueError(f"unknown error code: {self.code}")
        super().__init__(self.message or self.code)

    @property
    def status(self) -> int:
        return SPECS[self.code].status

    @property
    def public_message(self) -> str:
        return self.message or SPECS[self.code].default_message

    def to_payload(self, request_id: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": self.code,
            "code": self.code,
            "message": self.public_message,
            "requestId": request_id,
        }
        if self.issues:
            payload["issues"] = self.issues
        if self.details:
            payload["details"] = self.details
        return payload


def not_found(what: str, ident: str) -> ApiError:
    """Cross-tenant reads return 404, never 403: existence is information."""
    return ApiError("not_found", f"{what} {ident!r} was not found.")
