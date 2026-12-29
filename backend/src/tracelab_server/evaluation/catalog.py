"""Pinning metric versions so "1.0.0" keeps meaning one thing.

The catalog lives in code, which is the right place for it: metrics are functions,
they belong in review, and they ship with the server. The cost of that choice is
that a version string is only as trustworthy as the discipline of whoever edits the
file — nothing stops a commit from changing ``output.exact`` while leaving
``METRIC_VERSION`` alone, and then two runs labelled ``1.0.0`` are not comparable
and nothing says so.

Pinning fixes that without moving the catalog into a table. ``POST
/v1/metrics/versions`` records a fingerprint (declaration *and* implementation
source) for each metric id and version. Pin the same pair again and:

* identical fingerprint → ``alreadyPinned``, no write;
* different fingerprint → **409** ``evaluator_version_immutable``, naming both
  hashes. The fix is to bump ``METRIC_VERSION``, which is exactly the review
  conversation the requirement wants to force (PR-M07-01).

Deliberately explicit rather than automatic at boot: a deployment that pinned on
every start would turn a routine code change into a crash loop, and a guard that
stops you from starting a server is a guard people learn to route around.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.core.errors import ApiError
from tracelab_server.db.models import EvaluatorVersion
from tracelab_server.evaluation import metrics as metrics_module


def publish(session: Session, *, metric_ids: list[str] | None = None) -> dict[str, Any]:
    """Pin the live catalog (or a subset of it) and report what changed."""
    wanted = set(metric_ids or [])
    unknown = sorted(wanted - set(metrics_module.REGISTRY))
    if unknown:
        raise ApiError(
            400,
            {
                "error": "invalid_payload",
                "issues": [
                    {"path": "metricIds", "message": f"Unknown metric(s) {unknown}"},
                ],
            },
        )

    created: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    for spec in metrics_module.REGISTRY.values():
        if wanted and spec.id not in wanted:
            continue
        fingerprint = metrics_module.spec_fingerprint(spec)
        existing = session.scalar(
            select(EvaluatorVersion).where(
                EvaluatorVersion.metric_id == spec.id,
                EvaluatorVersion.version == metrics_module.METRIC_VERSION,
            )
        )
        if existing is None:
            session.add(
                EvaluatorVersion(
                    id=new_id("evr"),
                    metric_id=spec.id,
                    version=metrics_module.METRIC_VERSION,
                    spec_hash=fingerprint,
                )
            )
            created.append({"metric": spec.id, "version": metrics_module.METRIC_VERSION})
            continue
        if existing.spec_hash == fingerprint:
            unchanged.append({"metric": spec.id, "version": metrics_module.METRIC_VERSION})
            continue
        conflicts.append(
            {
                "metric": spec.id,
                "version": metrics_module.METRIC_VERSION,
                "pinnedHash": existing.spec_hash,
                "currentHash": fingerprint,
            }
        )

    if conflicts:
        # Nothing is written when any pair conflicts: a half-pinned catalog would be
        # worse than an unpinned one, because the guard would then cover some metrics
        # and silently not others.
        session.rollback()
        raise ApiError(
            409,
            {
                "error": "evaluator_version_immutable",
                "message": (
                    "A metric version changed its implementation without a new version. "
                    "Bump METRIC_VERSION in evaluation/metrics.py and publish again."
                ),
                "conflicts": conflicts,
            },
        )

    session.flush()
    return {"created": created, "alreadyPinned": unchanged}


def pinned(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(select(EvaluatorVersion).order_by(EvaluatorVersion.metric_id))
    return [
        {
            "metric": row.metric_id,
            "version": row.version,
            "specHash": row.spec_hash,
            "pinnedAt": row.pinned_at.isoformat() if row.pinned_at else None,
        }
        for row in rows
    ]
