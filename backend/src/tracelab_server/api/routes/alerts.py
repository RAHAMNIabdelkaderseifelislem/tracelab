"""Alert rules and webhook deliveries (v0.8.1, #7).

Rules are admin-owned configuration (like retention policies); reading
rules and deliveries is viewer work. ``POST /v1/alerts/evaluate`` runs one
evaluation pass over the caller's project — the run engine also evaluates
on run completion, and both paths are idempotent per window.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from tracelab_server.alerts import service as alerts_service
from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import AlertRuleCreate, AlertRuleUpdate

router = APIRouter()


@router.post("/v1/alerts/rules", status_code=201)
def create_alert_rule(payload: AlertRuleCreate, session: DbSession, auth: Auth) -> dict[str, Any]:
    row, secret = alerts_service.create_rule(
        session,
        auth=auth,
        name=payload.name,
        metric_kind=payload.metric_kind,
        metric_name=payload.metric_name,
        comparator=payload.comparator,
        threshold=payload.threshold,
        window_minutes=payload.window_minutes,
        webhook_url=payload.webhook_url,
        signing_secret=payload.signing_secret,
        enabled=payload.enabled,
    )
    return alerts_service.rule_to_wire(row, signing_secret=secret)


@router.get("/v1/alerts/rules")
def list_alert_rules(session: DbSession, auth: Auth) -> dict[str, Any]:
    rows = alerts_service.list_rules(session, auth=auth)
    return {"items": [alerts_service.rule_to_wire(row) for row in rows]}


@router.get("/v1/alerts/rules/{rule_id}")
def get_alert_rule(rule_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = alerts_service.get_rule(session, auth=auth, rule_id=rule_id)
    return alerts_service.rule_to_wire(row)


@router.put("/v1/alerts/rules/{rule_id}")
def update_alert_rule(
    rule_id: str, payload: AlertRuleUpdate, session: DbSession, auth: Auth
) -> dict[str, Any]:
    row = alerts_service.get_rule(session, auth=auth, rule_id=rule_id)
    changes = payload.model_dump(exclude_unset=True, by_alias=True)
    updated, secret = alerts_service.update_rule(session, auth=auth, rule=row, changes=changes)
    return alerts_service.rule_to_wire(updated, signing_secret=secret)


@router.delete("/v1/alerts/rules/{rule_id}", status_code=204)
def delete_alert_rule(rule_id: str, session: DbSession, auth: Auth) -> Response:
    row = alerts_service.get_rule(session, auth=auth, rule_id=rule_id)
    alerts_service.delete_rule(session, auth=auth, rule=row)
    return Response(status_code=204)


@router.post("/v1/alerts/rules/{rule_id}/test")
def test_alert_rule(rule_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = alerts_service.get_rule(session, auth=auth, rule_id=rule_id)
    delivery = alerts_service.fire_test(session, auth=auth, rule=row)
    return alerts_service.delivery_to_wire(delivery)


@router.get("/v1/alerts/deliveries")
def list_alert_deliveries(
    session: DbSession, auth: Auth, rule_id: str | None = None, limit: int = 100
) -> dict[str, Any]:
    rows = alerts_service.list_deliveries(session, auth=auth, rule_id=rule_id, limit=limit)
    return {"items": [alerts_service.delivery_to_wire(row) for row in rows]}


@router.post("/v1/alerts/evaluate")
def evaluate_alerts(session: DbSession, auth: Auth) -> dict[str, Any]:
    fired = alerts_service.evaluate_project(session, org_id=auth.org_id, project_id=auth.project_id)
    return {"fired": [alerts_service.delivery_to_wire(row) for row in fired]}
