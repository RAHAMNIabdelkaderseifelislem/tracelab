"""Health, readiness, version and capabilities."""

from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import text

from tracelab import __version__
from tracelab.api.schemas import CapabilitiesResponse, HealthResponse
from tracelab.catalog.metrics import CATALOG, CATALOG_VERSION, DEFAULT_METRICS
from tracelab.core.levels import DESCRIPTIONS, LEVELS
from tracelab.db.session import get_session_factory

router = APIRouter(tags=["meta"])

#: Features that exist in the API surface but are not finished in this release.
#: Stated here, in the API, so a client cannot claim TraceLab promised them.
INCOMPLETE_FEATURES = [
    "L2 ingestion: OpenTelemetry span ingest from targets (planned v0.3)",
    "Background worker: runs execute inline in the API process in v0.2 (ADR-0028)",
    "Multi-user authentication and roles (planned v0.4)",
]


def _expected_revision() -> str | None:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(Config("alembic.ini"))
        heads = script.get_heads()
        return heads[0] if len(heads) == 1 else None
    except Exception:  # pragma: no cover - alembic.ini absent in a wheel install
        return None


@router.get("/healthz", response_model=HealthResponse)
def healthz() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__)


@router.get("/readyz", response_model=HealthResponse)
def readyz(request: Request) -> HealthResponse:
    factory = getattr(request.app.state, "session_factory", None) or get_session_factory()
    expected = _expected_revision()
    with factory() as session:
        session.execute(text("SELECT 1"))
        actual = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    if expected and actual != expected:
        # Serving traffic on a half-migrated schema produces wrong answers rather
        # than errors, which is worse than failing readiness.
        return HealthResponse(
            status=f"schema_mismatch:{actual}!=expected:{expected}",
            version=__version__,
            schemaRevision=actual,
        )
    return HealthResponse(status="ready", version=__version__, schemaRevision=actual)


@router.get("/version", response_model=HealthResponse)
def version() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__, schemaRevision=_expected_revision())


@router.get("/v1/meta/capabilities", response_model=CapabilitiesResponse)
def capabilities() -> CapabilitiesResponse:
    return CapabilitiesResponse(
        version=__version__,
        observabilityLevels=[{"id": level, "description": DESCRIPTIONS[level]} for level in LEVELS],
        metricCatalogVersion=CATALOG_VERSION,
        defaultMetrics=list(DEFAULT_METRICS),
        incompleteFeatures=INCOMPLETE_FEATURES,
    )


@router.get("/v1/metrics/catalog")
def metric_catalog() -> dict[str, object]:
    return {
        "items": [CATALOG[metric_id].as_dict() for metric_id in sorted(CATALOG)],
        "catalogVersion": CATALOG_VERSION,
        "defaultMetrics": list(DEFAULT_METRICS),
    }
