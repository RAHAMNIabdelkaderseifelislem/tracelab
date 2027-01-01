"""Alert rules: threshold evaluation over project windows, signed webhooks.

A rule watches one measurable quantity over a trailing window — run error
rate, p95 span latency, spend, or the average of one named score — and
fires a webhook when the quantity crosses a comparator/threshold pair.
Delivery is HMAC-SHA256-signed over the exact request bytes
(``X-Tracelab-Signature: sha256=<hex>``), retried a bounded number of
times, and recorded on an ``alert_deliveries`` row whose
``(rule, window, kind)`` uniqueness makes evaluation idempotent per
window: re-evaluating inside a window that already fired never pages
twice (#7).

The signing secret is sealed at rest with the credential cipher and is
returned exactly once, at creation (or rotation). Webhook URLs pass the
same SSRF guard as connector targets, both when the rule is saved and
again at delivery time — and delivery dials the addresses that guard
returned (pinned, original name presented in Host/SNI), never resolving
the hostname a second time, so a rebinding resolver cannot steer the
POST to an address that was never validated.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.config import get_settings
from tracelab_server.connectors.base import ConnectorError, send_to_candidates
from tracelab_server.core import crypto, ssrf
from tracelab_server.core.errors import invalid_payload, not_found
from tracelab_server.db.models import Span
from tracelab_server.db.models_eval import AlertDelivery, AlertRule, CaseScore, Run, RunCase
from tracelab_server.tenancy.service import AuthContext

METRIC_KINDS = ("error_rate", "p95_latency", "spend", "score_avg")
COMPARATORS = ("gt", "gte", "lt", "lte")
MAX_ATTEMPTS = 3
_DELIVERY_TIMEOUT_SECONDS = 10.0


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


# --- wire shapes -----------------------------------------------------------


def rule_to_wire(row: AlertRule, *, signing_secret: str | None = None) -> dict[str, Any]:
    wire: dict[str, Any] = {
        "id": row.id,
        "name": row.name,
        "metricKind": row.metric_kind,
        "metricName": row.metric_name,
        "comparator": row.comparator,
        "threshold": float(row.threshold),
        "windowMinutes": row.window_minutes,
        "webhookUrl": row.webhook_url,
        "enabled": row.enabled,
        "hasSigningSecret": row.secret_ciphertext is not None,
        "lastFiredAt": _iso(row.last_fired_at),
        "createdAt": _iso(row.created_at),
        "updatedAt": _iso(row.updated_at),
    }
    if signing_secret is not None:
        wire["signingSecret"] = signing_secret
    return wire


def delivery_to_wire(row: AlertDelivery) -> dict[str, Any]:
    return {
        "id": row.id,
        "ruleId": row.rule_id,
        "kind": row.kind,
        "windowStart": _iso(row.window_start),
        "value": float(row.value) if row.value is not None else None,
        "status": row.status,
        "attempts": row.attempts,
        "lastStatusCode": row.last_status_code,
        "error": row.error,
        "firedAt": _iso(row.fired_at),
        "createdAt": _iso(row.created_at),
    }


# --- secret sealing --------------------------------------------------------


def _seal_secret(rule_id: str, secret: str) -> tuple[str, str, str]:
    try:
        sealed = crypto.seal(rule_id, secret)
    except crypto.CryptoError as exc:
        raise invalid_payload(
            [
                {
                    "path": "signingSecret",
                    "message": f"cannot seal the webhook secret: {exc}",
                }
            ]
        ) from exc
    return sealed.ciphertext, sealed.nonce, sealed.key_id


def _open_secret(rule: AlertRule) -> str:
    if rule.secret_ciphertext is None or rule.secret_nonce is None:
        raise crypto.CryptoError(f"alert rule {rule.id} has no signing secret sealed")
    return crypto.open_sealed(rule.id, ciphertext=rule.secret_ciphertext, nonce=rule.secret_nonce)


def _generate_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def _validate_webhook_url(url: str) -> None:
    settings = get_settings()
    try:
        ssrf.resolve_all(
            url,
            allow_private=settings.allow_private_targets,
            allowlist=ssrf.allowlist_from(settings.target_allowlist),
        )
    except ssrf.SsrfError as exc:
        raise invalid_payload(
            [{"path": "webhookUrl", "message": f"webhook URL refused: {exc}"}]
        ) from exc


def _validate_shape(metric_kind: str, metric_name: str | None) -> None:
    if metric_kind not in METRIC_KINDS:
        raise invalid_payload(
            [{"path": "metricKind", "message": f"expected one of {', '.join(METRIC_KINDS)}"}]
        )
    if metric_kind == "score_avg" and not metric_name:
        raise invalid_payload(
            [{"path": "metricName", "message": "required when metricKind is score_avg"}]
        )


# --- CRUD ------------------------------------------------------------------


def create_rule(
    session: Session,
    *,
    auth: AuthContext,
    name: str,
    metric_kind: str,
    metric_name: str | None,
    comparator: str,
    threshold: float,
    window_minutes: int,
    webhook_url: str,
    signing_secret: str | None,
    enabled: bool,
) -> tuple[AlertRule, str]:
    """Create a rule; returns the row and the one-time signing secret."""
    _validate_shape(metric_kind, metric_name)
    if comparator not in COMPARATORS:
        raise invalid_payload(
            [{"path": "comparator", "message": f"expected one of {', '.join(COMPARATORS)}"}]
        )
    if window_minutes < 1:
        raise invalid_payload([{"path": "windowMinutes", "message": "must be >= 1"}])
    _validate_webhook_url(webhook_url)
    rule_id = new_id("alr")
    secret = signing_secret or _generate_secret()
    ciphertext, nonce, key_id = _seal_secret(rule_id, secret)
    row = AlertRule(
        id=rule_id,
        org_id=auth.org_id,
        project_id=auth.project_id,
        name=name,
        metric_kind=metric_kind,
        metric_name=metric_name if metric_kind == "score_avg" else None,
        comparator=comparator,
        threshold=threshold,
        window_minutes=window_minutes,
        webhook_url=webhook_url,
        secret_ciphertext=ciphertext,
        secret_nonce=nonce,
        secret_key_id=key_id,
        enabled=enabled,
    )
    session.add(row)
    session.flush()
    return row, secret


def get_rule(session: Session, *, auth: AuthContext, rule_id: str) -> AlertRule:
    row = session.scalar(
        select(AlertRule).where(
            AlertRule.id == rule_id,
            AlertRule.org_id == auth.org_id,
            AlertRule.project_id == auth.project_id,
        )
    )
    if row is None:
        raise not_found(f"alert rule {rule_id} not found")
    return row


def list_rules(session: Session, *, auth: AuthContext) -> list[AlertRule]:
    return list(
        session.scalars(
            select(AlertRule)
            .where(AlertRule.org_id == auth.org_id, AlertRule.project_id == auth.project_id)
            .order_by(AlertRule.created_at)
        ).all()
    )


def update_rule(
    session: Session,
    *,
    auth: AuthContext,
    rule: AlertRule,
    changes: dict[str, Any],
) -> tuple[AlertRule, str | None]:
    """Apply a partial update; a new signing secret is resealed and returned once."""
    secret_once: str | None = None
    if "webhookUrl" in changes:
        _validate_webhook_url(changes["webhookUrl"])
    metric_kind = changes.get("metricKind", rule.metric_kind)
    metric_name = changes.get("metricName", rule.metric_name)
    _validate_shape(metric_kind, metric_name)
    if "comparator" in changes and changes["comparator"] not in COMPARATORS:
        raise invalid_payload(
            [{"path": "comparator", "message": f"expected one of {', '.join(COMPARATORS)}"}]
        )
    field_map = {
        "name": "name",
        "metricKind": "metric_kind",
        "metricName": "metric_name",
        "comparator": "comparator",
        "threshold": "threshold",
        "windowMinutes": "window_minutes",
        "webhookUrl": "webhook_url",
        "enabled": "enabled",
    }
    for wire_key, attr in field_map.items():
        if wire_key in changes:
            setattr(rule, attr, changes[wire_key])
    if metric_kind != "score_avg":
        rule.metric_name = None
    if changes.get("signingSecret"):
        secret_once = changes["signingSecret"]
        rule.secret_ciphertext, rule.secret_nonce, rule.secret_key_id = _seal_secret(
            rule.id, secret_once
        )
    session.flush()
    return rule, secret_once


def delete_rule(session: Session, *, auth: AuthContext, rule: AlertRule) -> None:
    session.delete(rule)
    session.flush()


def list_deliveries(
    session: Session, *, auth: AuthContext, rule_id: str | None = None, limit: int = 100
) -> list[AlertDelivery]:
    stmt = (
        select(AlertDelivery)
        .where(AlertDelivery.org_id == auth.org_id, AlertDelivery.project_id == auth.project_id)
        .order_by(AlertDelivery.created_at.desc())
        .limit(limit)
    )
    if rule_id is not None:
        stmt = stmt.where(AlertDelivery.rule_id == rule_id)
    return list(session.scalars(stmt).all())


# --- measurement -----------------------------------------------------------


def window_start_for(now: datetime, window_minutes: int) -> datetime:
    span_seconds = window_minutes * 60
    aligned = math.floor(now.timestamp() / span_seconds) * span_seconds
    return datetime.fromtimestamp(aligned, tz=UTC)


def _compare(value: float, comparator: str, threshold: float) -> bool:
    if comparator == "gt":
        return value > threshold
    if comparator == "gte":
        return value >= threshold
    if comparator == "lt":
        return value < threshold
    return value <= threshold  # lte (validated at write time)


def compute_value(
    session: Session, rule: AlertRule, *, start: datetime, end: datetime
) -> float | None:
    """The rule's quantity over [start, end]; None when nothing was measured.

    No measurement is never silently zero: a window with no runs, spans or
    scores cannot fire a rule (the same honesty rule as unavailable scores).
    """
    if rule.metric_kind == "error_rate":
        statuses = session.scalars(
            select(Run.status).where(
                Run.org_id == rule.org_id,
                Run.project_id == rule.project_id,
                Run.created_at >= start,
                Run.created_at < end,
            )
        ).all()
        terminal = [s for s in statuses if s in ("succeeded", "failed")]
        if not terminal:
            return None
        failed = sum(1 for s in terminal if s == "failed")
        return failed / len(terminal)
    if rule.metric_kind == "p95_latency":
        durations = session.scalars(
            select(Span.duration_ms).where(
                Span.org_id == rule.org_id,
                Span.project_id == rule.project_id,
                Span.start_time >= start,
                Span.start_time < end,
                Span.duration_ms.is_not(None),
            )
        ).all()
        if not durations:
            return None
        ordered = sorted(float(d) for d in durations if d is not None)
        rank = max(1, math.ceil(0.95 * len(ordered)))
        return ordered[rank - 1]
    if rule.metric_kind == "spend":
        runs_seen = session.scalar(
            select(func.count(Run.id)).where(
                Run.org_id == rule.org_id,
                Run.project_id == rule.project_id,
                Run.created_at >= start,
                Run.created_at < end,
            )
        )
        if not runs_seen:
            return None
        total = session.scalar(
            select(func.coalesce(func.sum(Run.total_cost_usd), 0)).where(
                Run.org_id == rule.org_id,
                Run.project_id == rule.project_id,
                Run.created_at >= start,
                Run.created_at < end,
            )
        )
        return float(total or 0)
    # score_avg
    value = session.scalar(
        select(func.avg(CaseScore.value))
        .join(RunCase, CaseScore.run_case_id == RunCase.id)
        .join(Run, RunCase.run_id == Run.id)
        .where(
            Run.org_id == rule.org_id,
            Run.project_id == rule.project_id,
            CaseScore.metric == rule.metric_name,
            CaseScore.turn_index.is_(None),
            CaseScore.value.is_not(None),
            CaseScore.created_at >= start,
            CaseScore.created_at < end,
        )
    )
    return float(value) if value is not None else None


# --- delivery --------------------------------------------------------------


def build_payload(
    rule: AlertRule,
    *,
    delivery_id: str,
    kind: str,
    value: float | None,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    return {
        "type": "tracelab.alert.test" if kind == "test" else "tracelab.alert.fired",
        "deliveryId": delivery_id,
        "projectId": rule.project_id,
        "rule": {
            "id": rule.id,
            "name": rule.name,
            "metricKind": rule.metric_kind,
            "metricName": rule.metric_name,
            "comparator": rule.comparator,
            "threshold": float(rule.threshold),
            "windowMinutes": rule.window_minutes,
        },
        "value": value,
        "threshold": float(rule.threshold),
        "window": {"start": _iso(start), "end": _iso(end)},
        "firedAt": _iso(end),
    }


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _deliver_http(
    candidates: list[ssrf.ResolvedTarget],
    body: bytes,
    secret: str,
    delivery_id: str,
) -> tuple[int, int | None, str | None]:
    """POST to the validated addresses; returns (attempts, last_status, error).

    ``candidates`` comes from the SSRF guard in :func:`_fire` and is the only
    addressing used: the hostname is never resolved again (no
    DNS-rebinding window between validation and dialling), redirects are
    not followed, and a non-2xx answer — 3xx included — is a failed attempt
    the retry loop may repeat, never a pointer to chase.
    """
    attempts = 0
    last_status: int | None = None
    error: str | None = None
    headers = {
        "content-type": "application/json",
        "X-Tracelab-Signature": sign(secret, body),
        "X-Tracelab-Delivery-Id": delivery_id,
        "X-Tracelab-Event": "alert.fired",
    }
    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempts = attempt
        try:
            response = send_to_candidates(
                candidates=candidates,
                method="POST",
                headers=headers,
                content=body,
                timeout_ms=int(_DELIVERY_TIMEOUT_SECONDS * 1000),
                secret=secret,
                user_agent="tracelab-alerts/0.8",
            )
            last_status = response.status_code
            if 200 <= response.status_code < 300:
                return attempts, last_status, None
            error = f"webhook answered HTTP {response.status_code}"
        except ConnectorError as exc:
            # Already scrubbed of the signing secret by the transport helper.
            error = f"{exc.error_class}: {exc.message}"[:500]
        if attempt < MAX_ATTEMPTS:
            time.sleep(0.25 * (2 ** (attempt - 1)))
    return attempts, last_status, error


def _fire(
    session: Session,
    rule: AlertRule,
    *,
    kind: str,
    window_start: datetime,
    value: float | None,
    now: datetime,
) -> AlertDelivery:
    delivery_id = new_id("ald")
    payload = build_payload(
        rule, delivery_id=delivery_id, kind=kind, value=value, start=window_start, end=now
    )
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    row = AlertDelivery(
        id=delivery_id,
        org_id=rule.org_id,
        project_id=rule.project_id,
        rule_id=rule.id,
        kind=kind,
        window_start=window_start,
        value=value,
        status="failed",
        attempts=0,
        payload=payload,
    )
    session.add(row)
    session.flush()

    settings = get_settings()
    try:
        candidates = ssrf.resolve_all(
            rule.webhook_url,
            allow_private=settings.allow_private_targets,
            allowlist=ssrf.allowlist_from(settings.target_allowlist),
        )
    except ssrf.SsrfError as exc:
        row.error = f"webhook URL refused at delivery: {exc}"[:500]
        return row
    try:
        secret = _open_secret(rule)
    except crypto.CryptoError as exc:
        row.error = f"signing secret unavailable: {exc}"[:500]
        return row
    attempts, last_status, error = _deliver_http(candidates, body, secret, delivery_id)
    row.attempts = attempts
    row.last_status_code = last_status
    row.error = error
    row.status = "delivered" if error is None else "failed"
    if kind == "alert":
        rule.last_fired_at = now
    session.flush()
    return row


def evaluate_project(
    session: Session, *, org_id: str, project_id: str, now: datetime | None = None
) -> list[AlertDelivery]:
    """Fire every enabled rule whose window condition holds and has not fired.

    Idempotent per window: a rule with a delivery row for the current
    aligned window is skipped, so evaluating twice (run completion plus a
    manual trigger, say) pages at most once.
    """
    moment = now or datetime.now(UTC)
    fired: list[AlertDelivery] = []
    rules = session.scalars(
        select(AlertRule).where(
            AlertRule.org_id == org_id,
            AlertRule.project_id == project_id,
            AlertRule.enabled.is_(True),
        )
    ).all()
    for rule in rules:
        start = window_start_for(moment, rule.window_minutes)
        existing = session.scalar(
            select(AlertDelivery.id).where(
                AlertDelivery.rule_id == rule.id,
                AlertDelivery.window_start == start,
                AlertDelivery.kind == "alert",
            )
        )
        if existing is not None:
            continue
        value = compute_value(session, rule, start=start, end=moment)
        if value is None or not _compare(value, rule.comparator, float(rule.threshold)):
            continue
        fired.append(
            _fire(session, rule, kind="alert", window_start=start, value=value, now=moment)
        )
    return fired


def fire_test(session: Session, *, auth: AuthContext, rule: AlertRule) -> AlertDelivery:
    """Send a labelled sample payload now; never consumes the window's alert slot."""
    moment = datetime.now(UTC)
    start = window_start_for(moment, rule.window_minutes)
    value = compute_value(session, rule, start=start, end=moment)
    return _fire(session, rule, kind="test", window_start=moment, value=value, now=moment)
