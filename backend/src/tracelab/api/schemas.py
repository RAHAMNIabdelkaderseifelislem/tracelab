"""Pydantic contracts. These generate `openapi.json`, which the dashboard's
TypeScript types are generated from (ADR-0008)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def to_camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part.capitalize() for part in rest)


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, serialize_by_alias=True, extra="forbid"
    )


# ---------------------------------------------------------------- meta


class HealthResponse(BaseModel):
    status: str
    version: str
    schemaRevision: str | None = None


class CapabilitiesResponse(BaseModel):
    version: str
    apiVersion: str = "v1"
    observabilityLevels: list[dict[str, str]]
    metricCatalogVersion: str
    defaultMetrics: list[str]
    incompleteFeatures: list[str]


# ---------------------------------------------------------------- targets


class ArchitectureComponent(CamelModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="component", max_length=60)
    description: str | None = Field(default=None, max_length=2000)


class TargetCreate(CamelModel):
    name: str = Field(min_length=1, max_length=120)
    endpoint_url: str = Field(min_length=8, max_length=2000)
    method: Literal["POST", "GET", "PUT"] = "POST"
    auth_mode: Literal["none", "bearer", "header"] = "none"
    auth_header: str = Field(default="Authorization", max_length=80)
    secret_ref: str | None = Field(default=None, max_length=120)
    architecture: dict[str, Any] | None = None
    response_config: dict[str, Any] | None = None
    declared_level: Literal["L0", "L1", "L2"] | None = None

    @field_validator("endpoint_url")
    @classmethod
    def _scheme(cls, value: str) -> str:
        if not (value.startswith("http://") or value.startswith("https://")):
            raise ValueError("endpointUrl must start with http:// or https://")
        return value

    @field_validator("secret_ref")
    @classmethod
    def _secret_ref_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.replace("_", "").isalnum() or value != value.upper():
            raise ValueError(
                "secretRef must be the NAME of an environment variable, e.g. ACME_AGENT_TOKEN"
            )
        return value


class TargetProbeRead(BaseModel):
    id: str
    ok: bool
    httpStatus: int | None
    latencyMs: float | None
    level: str | None
    kind: str | None
    error: dict[str, Any] | None
    createdAt: str


class TargetRead(CamelModel):
    id: str
    name: str
    endpointUrl: str
    method: str
    authMode: str
    authHeader: str
    secretRef: str | None
    architecture: dict[str, Any]
    responseConfig: dict[str, Any]
    declaredLevel: str | None
    observedLevel: str | None
    createdAt: str
    lastProbe: TargetProbeRead | None = None


class TargetProbeResponse(TargetRead):
    """Probe result: the target plus what the observed level actually means.

    `levelMeaning` is null when the probe failed, because a probe that did not
    observe a level must not describe one.
    """

    levelMeaning: str | None = None


# ---------------------------------------------------------------- datasets


class DatasetItemInput(CamelModel):
    key: str = Field(min_length=1, max_length=200)
    input: Any
    expected: Any = None
    metadata: dict[str, Any] | None = None
    split: Literal["train", "validation", "test"] = "test"


class DatasetCreate(CamelModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class DatasetRead(CamelModel):
    id: str
    name: str
    slug: str
    description: str | None
    createdAt: str
    latestVersion: int | None = None


class DatasetVersionCreate(CamelModel):
    items: list[DatasetItemInput] = Field(min_length=1, max_length=5000)
    changelog: str | None = Field(default=None, max_length=2000)


class DatasetVersionRead(BaseModel):
    id: str
    datasetId: str
    version: int
    contentHash: str
    rowCount: int
    changelog: str | None
    createdAt: str
    deduplicated: bool = False


# ---------------------------------------------------------------- runs


class RunConfig(CamelModel):
    latency_budget_ms: float | None = Field(default=None, gt=0, le=600_000)
    token_budget: int | None = Field(default=None, gt=0)
    timeout_seconds: float | None = Field(default=None, gt=0, le=120)


class RunCreate(CamelModel):
    name: str = Field(min_length=1, max_length=120)
    target_id: str
    dataset_version_id: str
    metrics: list[str] = Field(min_length=1, max_length=20)
    config: RunConfig = Field(default_factory=RunConfig)


class ScoreRead(BaseModel):
    metricId: str
    value: float | None
    passed: bool | None
    reason: str | None
    unavailableReason: str | None
    requiredLevel: str | None


class FindingRead(BaseModel):
    rank: int
    component: str
    componentKind: str
    hypothesis: str
    confidence: float
    level: str
    evidence: list[dict[str, Any]]


class CaseRead(BaseModel):
    caseKey: str
    status: str
    level: str
    httpStatus: int | None
    latencyMs: float | None
    input: Any = None
    expected: Any = None
    output: Any = None
    error: dict[str, Any] | None = None
    evidence: dict[str, Any]
    scores: list[ScoreRead] = Field(default_factory=list)
    findings: list[FindingRead] = Field(default_factory=list)


class AggregatedFindingRead(BaseModel):
    component: str
    componentKind: str
    cases: int
    shareOfFailures: float
    confidence: float
    hypothesis: str
    level: str
    evidence: list[dict[str, Any]]


class RunRead(BaseModel):
    id: str
    name: str
    status: str
    observabilityLevel: str | None
    targetId: str
    targetName: str | None = None
    datasetVersionId: str
    metrics: list[str]
    caseCount: int
    passedCount: int
    failedCount: int
    errorCount: int
    unknownCount: int
    meanScore: float | None
    summary: dict[str, Any]
    createdAt: str
    startedAt: str | None
    finishedAt: str | None


class RunListResponse(BaseModel):
    items: list[RunRead]
    nextCursor: str | None = None


class RunDetailResponse(BaseModel):
    run: RunRead
    metricCoverage: list[dict[str, Any]]
    likelyFaults: list[AggregatedFindingRead]
    cases: list[CaseRead]


class MetricCatalogItem(BaseModel):
    id: str
    name: str
    description: str
    requiresLevel: str
    requiresExpected: bool
    catalogVersion: str


class MetricCatalogResponse(BaseModel):
    items: list[MetricCatalogItem]
    catalogVersion: str
    defaultMetrics: list[str]
