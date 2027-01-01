"""Wire schemas for v0.3.0: credentials, targets, datasets, runs.

Same rules as :mod:`tracelab_server.api.schemas` — camelCase on the wire,
``extra="forbid"`` — because a client that misspells ``credentialId`` and gets a
silently unauthenticated target is the kind of bug that costs a day.

Two schemas exist where one might do:

``CredentialCreate``
    has a ``value`` field.
``CredentialRead``
    does not, and is what every response is built from. Oral tradition is not a
    security control; the type has no field that could carry a secret.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator

from tracelab_server.api.schemas import WireModel

ConnectorKind = Literal["http_json", "openai_chat", "sse_stream", "mcp"]
RoleName = Literal["viewer", "annotator", "admin"]
Environment = Literal["sandbox", "dev", "staging", "production"]
CredentialKind = Literal["encrypted", "env_ref"]


class CredentialCreate(WireModel):
    name: str = Field(min_length=1, max_length=200)
    kind: CredentialKind
    #: The secret itself, for ``kind=encrypted``. Write-only: no endpoint, ever,
    #: returns this back.
    value: str | None = Field(default=None, min_length=1, max_length=8192)
    #: For ``kind=env_ref``: the name of an environment variable the operator
    #: sets in their own deployment.
    env_var: str | None = Field(default=None, max_length=128)


class ComponentIn(WireModel):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal["agent", "tool", "retriever", "memory", "model"]
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class EdgeIn(WireModel):
    from_: str = Field(alias="from", min_length=1, max_length=64)
    to: str = Field(min_length=1, max_length=64)
    relation: str | None = Field(default=None, max_length=64)


class TargetCreate(WireModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    environment: Environment = "sandbox"
    connector_kind: ConnectorKind
    #: Connector-specific; validated by the connector that will use it.
    config: dict[str, Any]
    credential_id: str | None = None
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    timeout_ms: int = Field(default=30_000, ge=100, le=600_000)
    budget_usd: float | None = Field(default=None, ge=0)
    declared_components: list[ComponentIn] = Field(default_factory=list)
    declared_edges: list[EdgeIn] = Field(default_factory=list)


class TargetUpdate(WireModel):
    """A partial edit.

    ``credentialId`` follows PATCH semantics *with an explicit escape hatch*: omit
    it to leave the credential alone, send ``null`` to clear it. That is why the
    route reads ``model_fields_set`` rather than treating ``None`` as "unchanged".
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    environment: Environment | None = None
    connector_kind: ConnectorKind | None = None
    config: dict[str, Any] | None = None
    credential_id: str | None = None
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    timeout_ms: int | None = Field(default=None, ge=100, le=600_000)
    budget_usd: float | None = Field(default=None, ge=0)
    declared_components: list[ComponentIn] | None = None
    declared_edges: list[EdgeIn] | None = None


class ProbeRequest(WireModel):
    #: What to send as the probe's input. Targets with a rigid request shape need
    #: a real shape here; the default is fine for anything that accepts a string.
    input: Any = "ping"


class DatasetFromFile(WireModel):
    """A dataset import, sent as JSON rather than multipart.

    The file is the client's business: a browser reads the upload and posts its
    text, which keeps the server free of multipart parsing, of a temp directory and
    of the encoding detection that comes with it.
    """

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    format: Literal["jsonl", "csv"]
    content: str = Field(min_length=1)
    #: Optional human note recorded on the version ("baseline after prompt v4").
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("content")
    @classmethod
    def _no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL bytes are not accepted in a dataset file")
        return value


class RunCreate(WireModel):
    dataset_version_id: str = Field(min_length=1)
    target_version_id: str | None = None
    #: The metrics to score. Empty means the run records outputs and scores nothing,
    #: which is a legitimate way to collect a baseline.
    metrics: list[str] = Field(default_factory=list)
    concurrency: int = Field(default=4, ge=1, le=32)
    retries: int = Field(default=2, ge=0, le=5)
    cost_cap_usd: float | None = Field(default=None, ge=0)
    #: Required to be ``true`` for a target whose ``environment`` is not
    #: ``sandbox``: the caller states that it knows the target may have real side
    #: effects.
    confirm_side_effects: bool = False
    #: Judge configuration, validated against the metric set.
    judge: dict[str, Any] | None = None
    #: Per-metric parameters, keyed by metric id: ``{"latency.budget": {"maxMs": 3000}}``.
    #: Kept on the run so a stored score can be re-derived from the run alone.
    metric_params: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: Restrict the run to one split of the dataset version. An unknown split name
    #: yields zero cases, which is a 400 naming the split rather than an empty run.
    split: str | None = Field(default=None, max_length=32)
    #: v0.8.0 multi-turn: bounded simulated-user policy for conversation cases,
    #: e.g. ``{"strategy": "scripted"}`` or
    #: ``{"strategy": "llm", "maxTurns": 6, "stopPhrases": ["[DONE]"]}``.
    #: Validated (and bounded) at run creation; stored on the run config.
    user_simulator: dict[str, Any] | None = None


class DatasetVersionCreate(WireModel):
    """A new version of an existing dataset."""

    format: Literal["jsonl", "csv"]
    content: str = Field(min_length=1)
    notes: str | None = Field(default=None, max_length=2000)


class SplitDefinition(WireModel):
    name: str = Field(min_length=1, max_length=32)
    weight: float = Field(gt=0)


class DatasetSplitsRequest(WireModel):
    """Assign every item in a version to a split, deterministically, from a seed."""

    seed: int = Field(ge=0, le=2**31 - 1)
    splits: list[SplitDefinition] = Field(min_length=1, max_length=4)


class PromotedItem(WireModel):
    """One production trace promoted into the golden set.

    ``input`` is required: promotion is curation, and an item with no stated input
    is not a test case. The expectation may be filled in later versions.
    """

    trace_id: str = Field(min_length=1, max_length=64)
    input: Any
    expected_output: Any = None
    expected_tools: list[str] = Field(default_factory=list)
    expected_facts: list[str] = Field(default_factory=list)
    expected_context: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class DatasetPromoteRequest(WireModel):
    items: list[PromotedItem] = Field(min_length=1, max_length=500)


class HumanLabelRequest(WireModel):
    """A human score for one case under one metric (calibration, stage E)."""

    label: float = Field(ge=0.0, le=1.0)
    labeler: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=2000)

    @field_validator("label", mode="before")
    @classmethod
    def _reject_bool(cls, value: Any) -> Any:
        # True is 1.0 to a lax float field; a label written `true` is a client
        # bug, not a score of 1.
        if isinstance(value, bool):
            raise ValueError("label must be a number between 0 and 1, not a boolean")
        return value


class MetricPublishRequest(WireModel):
    """Pin the live metric catalog, or just the named metrics."""

    metric_ids: list[str] = Field(default_factory=list, max_length=200)


class DiagnoseRequest(WireModel):
    """Ask the model attributor (v0.6.0) to attribute one case's failure.

    ``judge`` is the same shape as a run's judge configuration; omit it to use
    the server's configured judge. The attributor sees only redacted,
    delimited evidence, and its claims are validated against the spans sent.
    """

    judge: dict[str, Any] | None = None


class BaselineCreate(WireModel):
    """Promote an existing run to a named baseline (v0.7.0, M11)."""

    name: str = Field(min_length=1, max_length=128)
    run_id: str


class PromptCreate(WireModel):
    """Register a prompt name (v0.7.0, M10). Bodies arrive as versions."""

    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=4000)


class PromptVersionCreate(WireModel):
    """Append an immutable body to a prompt (v0.7.0, M10)."""

    body: str = Field(min_length=1, max_length=65536)
    params: dict[str, Any] | None = None


class PromptAliasSet(WireModel):
    """Point an alias at a specific version number (v0.7.0, M10)."""

    version: int = Field(ge=1)


class PromptRenderRequest(WireModel):
    """Render one prompt version with variables (v0.8.1, #38).

    Exactly one of ``version`` / ``alias`` may pin the body; neither means
    the latest version. ``{{name}}`` placeholders (dotted paths allowed)
    are substituted from ``variables``; a placeholder with no value is a
    ``409 missing_variable``, per API_DESIGN §20.
    """

    version: int | None = Field(default=None, ge=1)
    alias: str | None = Field(default=None, max_length=128)
    variables: dict[str, Any] = Field(default_factory=dict)


class ConfigVersionCreate(WireModel):
    """Append a payload version to a named configuration (v0.7.0, M10)."""

    kind: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any]


class ReplayRequest(WireModel):
    """Re-execute one case against its run's target version (v0.6.0).

    ``confirm_side_effects`` mirrors run creation: replaying sends real
    requests again, so a non-sandbox target needs the acknowledgement again
    rather than inheriting the original run's.
    """

    confirm_side_effects: bool = False


# --- v0.8.0: identity, audit, retention, adversarial ------------------------


class LoginRequest(WireModel):
    """Email + password -> session token (ADR-0031)."""

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)
    project_slug: str | None = Field(default=None, max_length=128)


class MemberCreate(WireModel):
    """Provision a member. HTTP-minted members default to viewer."""

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=1024)
    role: RoleName = "viewer"
    display_name: str | None = Field(default=None, max_length=200)


class MemberRoleUpdate(WireModel):
    role: RoleName


class ApiKeyCreate(WireModel):
    """Mint a project-scoped key. The plaintext is returned exactly once.

    Defaults to viewer: least privilege for keys minted over HTTP. Rotation
    (create successor + revoke predecessor) is the supported path to a new
    secret; there is no endpoint that reads a key back.
    """

    name: str = Field(min_length=1, max_length=200)
    role: RoleName = "viewer"


class ApiKeyRotate(WireModel):
    #: Role for the successor key; inherits the old key's role when absent.
    role: RoleName | None = None


class RetentionPolicyPut(WireModel):
    """Set keep-N-days windows. ``null`` clears a window (keep forever)."""

    traces_days: int | None = Field(default=None, ge=1, le=36500)
    runs_days: int | None = Field(default=None, ge=1, le=36500)


class RetentionDryRun(WireModel):
    """What-if windows for one planning pass; absent = the stored policy."""

    traces_days: int | None = Field(default=None, ge=1, le=36500)
    runs_days: int | None = Field(default=None, ge=1, le=36500)


class AlertRuleCreate(WireModel):
    """A threshold rule over a project window (v0.8.1, #7).

    ``signingSecret`` is optional: omitted, the server generates one and
    returns it exactly once in the create response. Either way it is
    sealed at rest and never readable afterwards.
    """

    name: str = Field(min_length=1, max_length=128)
    metric_kind: str = Field(min_length=1, max_length=16)
    metric_name: str | None = Field(default=None, max_length=128)
    comparator: str = Field(min_length=1, max_length=4)
    threshold: float
    window_minutes: int = Field(ge=1, le=43200)
    webhook_url: str = Field(min_length=1, max_length=2048)
    signing_secret: str | None = Field(default=None, min_length=8, max_length=512)
    enabled: bool = True


class AlertRuleUpdate(WireModel):
    """Partial rule update; ``signingSecret`` present rotates the secret."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    metric_kind: str | None = Field(default=None, max_length=16)
    metric_name: str | None = Field(default=None, max_length=128)
    comparator: str | None = Field(default=None, max_length=4)
    threshold: float | None = None
    window_minutes: int | None = Field(default=None, ge=1, le=43200)
    webhook_url: str | None = Field(default=None, max_length=2048)
    signing_secret: str | None = Field(default=None, min_length=8, max_length=512)
    enabled: bool | None = None


class AdversarialAuthorize(WireModel):
    """The ownership confirmation adversarial packs demand (ADR-0032).

    ``confirm`` must be literally true — the act is recorded with the
    confirmer's identity, so a missing/false field is a 400, not a default.
    """

    confirm: bool


class PackMaterialize(WireModel):
    """Create a dataset from a built-in adversarial pack."""

    name: str = Field(min_length=1, max_length=200)
