"""The run engine: dataset version x target version x metrics.

A run is a small, boring, durable state machine, and most of this module is about
the four ways such a thing usually goes wrong in production:

**Losing work.** Every case is committed as it finishes, in its own session. A run
that is killed at case 73 of 200 has 73 cases stored, and restarting it is a
decision the operator can make with real information rather than a blank page.

**Retrying the wrong things.** Retries are limited to failures that can plausibly
succeed on a second attempt — transport errors, timeouts, 429s and 5xx. A 401 or a
contract mismatch is a configuration fact; retrying it just spends the target's
quota to learn nothing.

**Running away with the money.** A cost cap is checked before each case is
submitted, and the run stops with status ``capped`` — the completed cases are kept
and the remaining ones are marked ``skipped``, because "we stopped" is not "these
cases failed".

**Fighting the database.** The engine opens short-lived sessions per operation and
never holds a transaction across an HTTP call. SQLite in the dev stack has one
writer; a session held open across a 3-second target call would serialise the whole
run behind it.

Concurrency is a thread pool, not asyncio: connectors are blocking HTTP calls and
the worker model here is a handful of cases at a time. ``concurrency`` is per run,
bounded at 32 by the wire schema.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server import connectors
from tracelab_server.alerts import service as alerts_service
from tracelab_server.config import get_settings
from tracelab_server.connectors.base import ConnectorError, ConnectorRequest, ConnectorResult
from tracelab_server.core import traceparent as traceparent_module
from tracelab_server.core.errors import ApiError, forbidden, invalid_payload, not_found
from tracelab_server.credentials.service import CredentialError
from tracelab_server.datasets import service as dataset_service
from tracelab_server.db.models import (
    CaseScore,
    Dataset,
    DatasetItem,
    DatasetVersion,
    Run,
    RunCase,
    Target,
    TargetVersion,
)
from tracelab_server.db.session import session_scope
from tracelab_server.evaluation import judge as judge_module
from tracelab_server.evaluation import metrics as metrics_module
from tracelab_server.evaluation import service as scoring
from tracelab_server.runs import evidence
from tracelab_server.runs import simulator as simulator_module
from tracelab_server.targets import service as target_service
from tracelab_server.targets.service import TargetSnapshot
from tracelab_server.tenancy.service import AuthContext

logger = logging.getLogger("tracelab.runs")

#: Failure classes worth another attempt. Everything else is a fact about the
#: target or the configuration, and retrying it only spends quota.
RETRYABLE: Final = frozenset({"transport_error", "timeout", "rate_limited", "server_error"})

#: Observability levels, weakest first. A run reports the weakest level any case
#: reached, because a metric only some cases could feed must not look universal.
LEVEL_ORDER: Final = {"L0": 0, "L1": 1, "L2": 2}

#: The warning an operator must acknowledge before a non-sandbox target is called.
SIDE_EFFECT_WARNING: Final = (
    "This target is not marked as a sandbox. Running a dataset against it may "
    "trigger real side effects - it can write to production data, send messages, "
    "spend money or call tools with real consequences. Confirm that you intend "
    "this (confirmSideEffects: true) before the run starts."
)


@dataclass
class _Stop:
    """Why a run stopped early, if it did."""

    cancelled: bool = False
    capped: bool = False


class _RateLimiter:
    """A per-run token bucket, so one run cannot outrun the target's own limit."""

    def __init__(self, per_minute: int | None) -> None:
        self.per_minute = per_minute
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def acquire(self) -> None:
        if not self.per_minute:
            return
        interval = 60.0 / self.per_minute
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + interval
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------


def create(
    session: Session,
    auth: AuthContext,
    *,
    dataset_version_id: str,
    target_version_id: str | None,
    metrics: list[str],
    concurrency: int,
    retries: int,
    cost_cap_usd: float | None,
    confirm_side_effects: bool,
    judge_payload: dict[str, Any] | None,
    metric_params: dict[str, dict[str, Any]] | None = None,
    split: str | None = None,
    user_simulator: dict[str, Any] | None = None,
) -> Run:
    """Validate everything before a single request is sent.

    A run that starts and then discovers its metrics are unknown, or that the
    operator never acknowledged the side-effect warning, has already cost the
    operator time and trust. Every check here is a 400 before the first call.
    """
    # A dataset version belongs to its dataset, and *that* is what carries the
    # tenancy columns; the join is the scoping.
    version = session.scalar(
        select(DatasetVersion)
        .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
        .where(
            DatasetVersion.id == dataset_version_id,
            Dataset.org_id == auth.org_id,
            Dataset.project_id == auth.project_id,
        )
    )
    if version is None:
        raise invalid_payload(
            [{"path": "datasetVersionId", "message": "Unknown dataset version in this project"}]
        )

    pinned = _resolve_target_version(session, auth, target_version_id)

    unknown = [metric for metric in metrics if metrics_module.get(metric) is None]
    if unknown:
        raise invalid_payload(
            [
                {
                    "path": "metrics",
                    "message": (
                        f"Unknown metric(s) {unknown}; GET /v1/metrics lists what this build has"
                    ),
                }
            ]
        )
    judge_config = judge_module.JudgeConfig.from_wire(judge_payload)
    graded = [
        metric
        for metric in metrics
        if (spec := metrics_module.get(metric)) is not None and spec.kind == "model_graded"
    ]
    if graded:
        key = _judge_key(judge_config)
        if not key and not judge_config.keyless:
            if judge_config.api_key_env:
                detail = f"{judge_config.api_key_env} is not set"
            else:
                detail = (
                    f"provider {judge_config.provider!r} needs an API key "
                    "(set apiKeyEnv to the env var holding it)"
                )
            raise ApiError(
                400,
                {
                    "error": "judge_not_configured",
                    "message": (
                        f"{graded[0]} is a model-graded metric and {detail}. "
                        "Either configure the judge (a local OpenAI-compatible endpoint "
                        "such as Ollama needs none) or run without model-graded "
                        "metrics: deterministic metrics need no credentials."
                    ),
                },
            )

    cases_to_run = dataset_service.items_in_split(session, version, split)
    item_count = len(cases_to_run)
    if item_count == 0:
        # Two different empties: a version with no cases at all, and a split filter
        # that matched none. The second is a configuration mistake worth naming.
        message = (
            f"This version has no cases in the {split!r} split"
            if split
            else "This version has no cases"
        )
        raise invalid_payload(
            [{"path": "split" if split else "datasetVersionId", "message": message}]
        )

    # Adversarial packs (v0.8.0, ADR-0032): cases tagged `adversarial` try
    # to make the target leak data, misuse its tools or obey injected
    # instructions. They run only against a target an admin has explicitly
    # authorised for adversarial testing — the authorisation is the record
    # that the operator owns the target or is authorised to test it. Checked
    # before anything is sent anywhere.
    if not pinned["adversarial_authorized"] and any(
        "adversarial" in (item.tags or []) for item in cases_to_run
    ):
        raise forbidden(
            "This dataset contains adversarial cases (tag 'adversarial'), which attempt "
            "prompt injection, tool misuse and data exfiltration against the target. "
            "They run only against targets an admin has authorised for adversarial "
            "testing: POST /v1/targets/{id}/authorize-adversarial with confirm=true, "
            "confirming you own this target or are authorised to test it."
        )

    # Multi-turn (v0.8.0): validate the simulated-user policy and every
    # conversation-shaped case in the split *before* the run exists, so a
    # malformed pack fails as a 400 naming the line, not as a half-run.
    simulator_cfg = simulator_module.parse_config(
        user_simulator,
        judge_configured=bool(_judge_key(judge_config)) or judge_config.keyless,
    )
    shape_issues: list[dict[str, str]] = []
    for item in cases_to_run:
        try:
            simulator_module.plan_for(item.input, simulator_cfg)
        except simulator_module.SimulatorError as exc:
            shape_issues.append(
                {"path": f"dataset.items[{item.line_no}].input", "message": str(exc)}
            )
    if shape_issues:
        raise invalid_payload(shape_issues)

    if pinned["environment"] != "sandbox" and not confirm_side_effects:
        raise ApiError(
            400,
            {
                "error": "confirmation_required",
                "message": SIDE_EFFECT_WARNING,
                "environment": pinned["environment"],
            },
        )

    run = Run(
        id=new_id("evr"),
        org_id=auth.org_id,
        project_id=auth.project_id,
        target_version_id=pinned["version_id"],
        dataset_version_id=version.id,
        status="queued",
        config={
            "concurrency": concurrency,
            "retries": retries,
            "judge": judge_config.to_wire(),
            "metricParams": metric_params or {},
            "targetEnvironment": pinned["environment"],
            "connectorKind": pinned["connector_kind"],
            "datasetDigest": version.digest,
            "targetDigest": pinned["digest"],
            "metricVersion": metrics_module.METRIC_VERSION,
            "split": split,
            "userSimulator": simulator_cfg.to_wire() if user_simulator is not None else None,
        },
        metrics=list(metrics),
        concurrency=concurrency,
        retries=retries,
        cost_cap_usd=cost_cap_usd,
        confirmed_side_effects=bool(confirm_side_effects),
        total_cases=item_count,
    )
    session.add(run)
    session.flush()
    # One case row per item up front: progress is then a count of rows in a state,
    # and a cancelled run still shows what it was going to do.
    for item in cases_to_run:
        session.add(
            RunCase(
                id=new_id("rca"),
                run_id=run.id,
                org_id=auth.org_id,
                project_id=auth.project_id,
                dataset_item_id=item.id,
                line_no=item.line_no,
                status="pending",
                input=item.input,
                expected_output=item.expected_output,
                tool_calls=[],
            )
        )
    session.flush()
    return run


def _resolve_target_version(
    session: Session, auth: AuthContext, target_version_id: str | None
) -> dict[str, Any]:
    if target_version_id is None:
        raise invalid_payload([{"path": "targetVersionId", "message": "Required"}])
    # Versions do not carry tenancy (a version belongs to its target), so the
    # project scope comes from the join: an id from another project must not
    # resolve, and the only way to be sure is to filter on the owner.
    row = session.scalar(
        select(TargetVersion)
        .join(Target, Target.id == TargetVersion.target_id)
        .where(
            TargetVersion.id == target_version_id,
            Target.org_id == auth.org_id,
            Target.project_id == auth.project_id,
        )
    )
    if row is None:
        raise invalid_payload(
            [{"path": "targetVersionId", "message": "Unknown target version in this project"}]
        )
    target = target_service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, target_id=row.target_id
    )
    return {
        "version_id": row.id,
        "digest": row.digest,
        "connector_kind": row.connector_kind,
        "environment": target.environment,
        "target_id": target.id,
        # v0.8.0: adversarial packs may only run against targets an admin has
        # authorised; the flag rides along so create() need not re-derive it.
        "adversarial_authorized": target.adversarial_authorized_at is not None,
    }


def _judge_key(config: judge_module.JudgeConfig) -> str | None:
    """The configured judge credential, when there is one to have.

    ``None`` for an explicitly keyless config (empty ``apiKeyEnv``); the scoring
    path distinguishes "no key configured by design" from "key missing" via
    :attr:`JudgeConfig.keyless`, so a local Ollama judge is never refused for
    lacking a credential it does not use.
    """
    import os

    if not config.api_key_env:
        return None
    return os.environ.get(config.api_key_env) or None


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def start(run_id: str) -> threading.Thread:
    """Run in a background thread and return it (tests join it, the API does not).

    One process, one thread pool per run. A multi-node deployment moves this to the
    job queue, which already exists for exactly this reason; the engine is written
    so that ``execute`` is the only thing that would move.
    """
    thread = threading.Thread(
        target=_execute_guarded, args=(run_id,), name=f"run-{run_id}", daemon=True
    )
    thread.start()
    return thread


def _execute_guarded(run_id: str) -> None:
    try:
        execute(run_id)
    except Exception:  # a crashed run must not take the process with it
        logger.exception("run %s crashed", run_id)
        try:
            with session_scope() as session:
                run = session.get(Run, run_id)
                if run is not None and run.status in {"queued", "running"}:
                    run.status = "failed"
                    run.error = "the run engine crashed; see the server log"
                    run.finished_at = datetime.now(UTC)
        except Exception:  # pragma: no cover - the database is the last thing standing
            logger.exception("could not mark run %s as failed", run_id)


def execute(run_id: str) -> None:
    """The whole run, synchronously. Safe to call twice: a finished run is a no-op."""
    with session_scope() as session:
        run = session.get(Run, run_id)
        if run is None:
            raise not_found(f"No run {run_id}")
        if run.status not in {"queued", "running"}:
            return
        run.status = "running"
        run.started_at = run.started_at or datetime.now(UTC)
        config = dict(run.config or {})
        run_id_local = run.id
        concurrency = int(config.get("concurrency") or get_settings().run_concurrency)
        retries = int(config.get("retries", run.retries))
        cost_cap = float(run.cost_cap_usd) if run.cost_cap_usd is not None else None
        metrics = list(run.metrics)
        judge_config = judge_module.JudgeConfig.from_wire(config.get("judge"))
        # Stored config was validated at create(); judge_configured=True here
        # because re-validating against *current* env keys would make a
        # queued run's replay depend on today's environment.
        simulator_cfg = simulator_module.parse_config(
            config.get("userSimulator"), judge_configured=True
        )
        target_version_id = run.target_version_id

    judge_key = _judge_key(judge_config)

    with session_scope() as session:
        version = session.get(TargetVersion, target_version_id)
        if version is None:  # pragma: no cover - RESTRICT foreign key
            raise not_found(f"No target version {target_version_id}")
        owner = session.get(Target, version.target_id)
        if owner is None:  # pragma: no cover - RESTRICT foreign key
            raise not_found(f"No target {version.target_id}")
        target = target_service.get(
            session, org_id=owner.org_id, project_id=owner.project_id, target_id=version.target_id
        )
        snapshot = target_service.snapshot(session, target, version.version)
        rate_limit = target.rate_limit_per_minute

    limiter = _RateLimiter(rate_limit)
    stop = _Stop()
    level_seen = "L2"

    def should_stop() -> _Stop:
        with session_scope() as session:
            run_row = session.get(Run, run_id_local)
            if run_row is None:
                return _Stop(cancelled=True)
            if run_row.cancel_requested_at is not None:
                return _Stop(cancelled=True)
            if cost_cap is not None and float(run_row.total_cost_usd or 0) >= cost_cap:
                return _Stop(capped=True)
        return _Stop()

    pending: list[tuple[str, int]] = []
    with session_scope() as session:
        cases = session.scalars(
            select(RunCase)
            .where(RunCase.run_id == run_id_local, RunCase.status == "pending")
            .order_by(RunCase.line_no)
        )
        pending = [(case.id, case.line_no) for case in cases]

    with ThreadPoolExecutor(max_workers=max(1, concurrency), thread_name_prefix="case") as pool:
        futures = {}
        for case_id, line_no in pending:
            stop = should_stop()
            if stop.cancelled or stop.capped:
                break
            futures[
                pool.submit(
                    _run_one_case,
                    case_id=case_id,
                    run_id=run_id_local,
                    snapshot=snapshot,
                    metrics=metrics,
                    judge_config=judge_config,
                    judge_key=judge_key,
                    simulator_cfg=simulator_cfg,
                    retries=retries,
                    limiter=limiter,
                    stop_check=should_stop,
                )
            ] = line_no
        for future in as_completed(futures):
            try:
                outcome_level = future.result()
            except Exception:  # one bad case must not stop the run
                logger.exception("case failed in run %s", run_id_local)
                continue
            if outcome_level and LEVEL_ORDER.get(outcome_level, 0) < LEVEL_ORDER.get(level_seen, 2):
                level_seen = outcome_level

    # Read the stop reason *before* opening the closing transaction: on SQLite every
    # transaction takes the write lock at BEGIN, so calling `should_stop` (which
    # opens its own session) from inside this block waits on a lock this very block
    # is holding and dies after the busy timeout. It cost a 5-second stall and
    # `database is locked` on every run before it was moved out here.
    stop = should_stop()
    with session_scope() as session:
        run_row = session.get(Run, run_id_local)
        if run_row is None:  # pragma: no cover
            return
        remaining = session.scalars(
            select(RunCase).where(RunCase.run_id == run_id_local, RunCase.status == "pending")
        ).all()
        if stop.cancelled:
            run_row.status = "cancelled"
        elif stop.capped:
            run_row.status = "capped"
        else:
            # `failed` means the run produced nothing usable. A run where some cases
            # errored but others completed is `succeeded` with `errorCases > 0` —
            # the numbers say what happened, and a partial run is worth reading.
            run_row.status = (
                "failed" if run_row.error_cases and not run_row.completed_cases else "succeeded"
            )
        for case in remaining:
            case.status = "cancelled" if stop.cancelled else "skipped"
            case.finished_at = datetime.now(UTC)
        run_row.level = level_seen
        run_row.finished_at = datetime.now(UTC)
        session.flush()
        # The stored level is what the replies revealed *plus* any span that had
        # already arrived. It is a snapshot: `to_wire` recomputes from the spans
        # table, because exporters batch and evidence that lands a second later is
        # still evidence about the same case.
        finished_cases = list(
            session.scalars(select(RunCase).where(RunCase.run_id == run_id_local))
        )
        run_row.level = str(evidence.run_evidence(session, finished_cases)["level"])
    # Alert evaluation runs after the run's own writes commit, in its own
    # session, and must never fail a finished run: delivery failures are
    # recorded on the delivery row, and anything unexpected is logged (#7).
    try:
        with session_scope() as session:
            finished_run = session.get(Run, run_id_local)
            if finished_run is not None:
                alerts_service.evaluate_project(
                    session, org_id=finished_run.org_id, project_id=finished_run.project_id
                )
    except Exception:  # alerting must not break run completion
        logger.exception("alert evaluation failed for run %s", run_id_local)
    logger.info(
        "run %s finished status=%s cases=%s level=%s",
        run_id_local,
        "done",
        len(pending),
        level_seen,
    )


def _attempt_call(
    *,
    connector: Any,
    snapshot: TargetSnapshot,
    request: ConnectorRequest,
    retries: int,
    limiter: _RateLimiter,
    stop_check: Callable[[], _Stop],
) -> tuple[ConnectorResult | None, ConnectorError | None, int, bool]:
    """One logical call with retries. Returns (result, failure, attempts, stopped).

    ``stopped`` means cancellation/cost-cap interrupted before a retry could
    start: the caller abandons the case (single-turn) or finalises whatever
    turns exist (multi-turn). The retryable-class and backoff rules are the
    pre-0.8 ones, unchanged.
    """
    attempt = 0
    while attempt <= retries:
        if attempt > 0:
            stop = stop_check()
            if stop.cancelled or stop.capped:
                return None, None, attempt, True
        attempt += 1
        limiter.acquire()
        try:
            return connector.call(snapshot.config, request), None, attempt, False
        except ConnectorError as exc:
            if exc.error_class not in RETRYABLE or attempt > retries:
                return None, exc, attempt, False
            time.sleep(min(2.0 ** (attempt - 1) * 0.25, 2.0))
    return None, None, attempt, False  # pragma: no cover - loop always returns


def _execute_multi_turn(
    *,
    connector: Any,
    snapshot: TargetSnapshot,
    secret: str | None,
    tags: list[str],
    expected: Any,
    traceparent: str,
    run_id: str,
    case_id: str,
    case_line_no: int,
    retries: int,
    limiter: _RateLimiter,
    stop_check: Callable[[], _Stop],
    cfg: simulator_module.SimulatorConfig,
    plan: simulator_module.ConversationPlan,
    judge_config: judge_module.JudgeConfig,
    judge_key: str | None,
) -> dict[str, Any]:
    """Drive one conversation case turn by turn (v0.8.0, PR-M19-26).

    Returns an outcome dict the finalize block in ``_run_one_case`` consumes:
    ``outcome`` is ``result`` (a synthetic ConnectorResult aggregating every
    turn, whose ``output``/``output_text`` describe the final reply),
    ``error`` (no turn completed), or ``abandon`` (cancelled/capped before
    the first reply). A failure *after* ≥1 completed turn finalises those
    turns: the conversation happened, even if its last exchange did not.
    """
    session_id = plan.session_id or f"{run_id}-{case_line_no}"
    conversation: list[dict[str, str]] = [dict(message) for message in plan.initial]
    budget = simulator_module.turn_budget(cfg, plan)

    llm_caller: Any | None = None
    if cfg.strategy == "llm":

        def _simulate(prompt: str) -> str:
            return judge_module.call_model(
                prompt, judge_config, api_key=judge_key, timeout_ms=snapshot.timeout_ms
            )

        llm_caller = _simulate

    transcript: list[dict[str, Any]] = []
    turn_results: list[dict[str, Any]] = []
    usage_total: dict[str, Any] = {}
    tool_calls_all: list[dict[str, Any]] = []
    context_all: list[str] = []
    latency_total = 0.0
    cost_total = 0.0
    level = "L2"
    final: ConnectorResult | None = None
    failure: ConnectorError | None = None
    attempts_total = 0
    scripted_index = 0

    for turn in range(budget):
        stop = stop_check()
        if stop.cancelled or stop.capped:
            if final is None:
                return {"outcome": "abandon"}
            break
        user_text = conversation[-1]["content"]
        request = ConnectorRequest(
            input=user_text,
            expected_output=expected,
            secret=secret,
            timeout_ms=snapshot.timeout_ms,
            tags=tags,
            traceparent=traceparent,
            run_id=run_id,
            case_id=case_id,
            messages=list(conversation),
            session_id=session_id,
        )
        result, fail, attempts, stopped = _attempt_call(
            connector=connector,
            snapshot=snapshot,
            request=request,
            retries=retries,
            limiter=limiter,
            stop_check=stop_check,
        )
        attempts_total += attempts
        if stopped:
            if final is None:
                return {"outcome": "abandon"}
            break
        if result is None:
            failure = fail
            break
        final = result
        assistant_text = result.output_text or ""
        conversation.append({"role": "assistant", "content": assistant_text})
        usage = dict(result.usage or {})
        if result.steps is not None:
            usage["steps"] = result.steps
        for key, value in usage.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                usage_total[key] = float(usage_total.get(key, 0)) + float(value)
            else:
                usage_total[key] = value
        tool_calls_all.extend(result.tool_calls)
        for document in result.context:
            if document not in context_all:
                context_all.append(document)
        latency_total += result.latency_ms or 0.0
        cost_total += float(result.cost_usd or 0.0)
        if LEVEL_ORDER.get(result.level, 0) < LEVEL_ORDER.get(level, 2):
            level = result.level
        turn_results.append(
            {
                "output": result.output,
                "output_text": result.output_text,
                "tool_calls": result.tool_calls,
                "usage": usage,
                "cost_usd": result.cost_usd,
                "latency_ms": result.latency_ms,
                "level": result.level,
                "context": result.context,
            }
        )
        transcript.append(
            {
                "turn": turn,
                "user": user_text,
                "assistant": assistant_text,
                "latencyMs": result.latency_ms,
                "toolCalls": len(result.tool_calls),
            }
        )
        if simulator_module.should_stop(cfg, assistant_text):
            break
        next_user = simulator_module.next_user_message(
            cfg,
            plan,
            conversation=conversation,
            scripted_index=scripted_index,
            llm_caller=llm_caller,
        )
        if next_user is None:
            break
        if cfg.strategy == "scripted":
            scripted_index += 1
        conversation.append({"role": "user", "content": next_user})

    aggregated: ConnectorResult | None = None
    if final is not None:
        aggregated = ConnectorResult(
            output=final.output,
            output_text=final.output_text,
            tool_calls=tool_calls_all,
            usage=usage_total or None,
            cost_usd=cost_total or None,
            steps=None,  # already summed into usage_total["steps"]
            level=level,
            latency_ms=latency_total,
            context=context_all,
        )
    return {
        "outcome": "result" if aggregated is not None else "error",
        "result": aggregated,
        "failure": failure,
        "attempts": attempts_total,
        "session_id": session_id,
        "transcript": transcript,
        "turn_results": turn_results,
    }


def _run_one_case(
    *,
    case_id: str,
    run_id: str,
    snapshot: TargetSnapshot,
    metrics: list[str],
    judge_config: judge_module.JudgeConfig,
    judge_key: str | None,
    simulator_cfg: simulator_module.SimulatorConfig,
    retries: int,
    limiter: _RateLimiter,
    stop_check: Callable[[], _Stop],
) -> str | None:
    """Attempt one case, store it, score it. Returns the observability level seen.

    Cancellation and the cost cap are re-read *per case* rather than only when the
    case is submitted, because the pool submits every case immediately: a submit-time
    check alone lets a cancelled or over-budget run finish all the work it already
    queued. Asking the database before each attempt is what makes the stop real.
    """
    stop = stop_check()
    if stop.cancelled or stop.capped:
        _abandon_case(
            case_id=case_id,
            status="cancelled" if stop.cancelled else "skipped",
        )
        return None
    with session_scope() as session:
        case = session.get(RunCase, case_id)
        if case is None or case.status != "pending":
            return None
        case.status = "running"
        case.started_at = datetime.now(UTC)
        item = session.get(DatasetItem, case.dataset_item_id) if case.dataset_item_id else None
        request_input = item.input if item else case.input
        expected = item.expected_output if item else case.expected_output
        tags = list(item.tags) if item else []
        case_line_no = case.line_no
        secret: str | None = None
        if snapshot.credential is not None:
            from tracelab_server.credentials import service as credentials_service

            try:
                secret = credentials_service.resolve_secret(snapshot.credential)
                credentials_service.mark_used(session, snapshot.credential)
            except CredentialError as exc:
                case.status = "error"
                case.error_class = "credential_unresolved"
                case.error_message = exc.message
                case.finished_at = datetime.now(UTC)
                _bump_counters(session, run_id, status="error")
                return None

    connector = connectors.get(snapshot.connector_kind)
    attempt = 0
    result: ConnectorResult | None = None
    failure: ConnectorError | None = None
    multi: dict[str, Any] | None = None
    #: One trace id per case, reused across attempts, so a retry's spans still
    #: join the case that caused them — the case is what the user cares about, and
    #: three attempts are three pieces of evidence about the same question.
    trace_id, parent_id = traceparent_module.new_ids()
    # Multi-turn (v0.8.0): a conversation-shaped case is driven turn by turn
    # by _execute_multi_turn; anything else takes the legacy single call.
    # Shapes were validated at create(), so a SimulatorError here is a race
    # with a dataset edit, not user error — recorded as a contract failure.
    plan: simulator_module.ConversationPlan | None = None
    plan_error: str | None = None
    try:
        plan = simulator_module.plan_for(request_input, simulator_cfg)
    except simulator_module.SimulatorError as exc:
        plan_error = str(exc)
    if plan_error is not None:
        failure = ConnectorError("contract_mismatch", plan_error)
    elif plan is not None:
        multi = _execute_multi_turn(
            connector=connector,
            snapshot=snapshot,
            secret=secret,
            tags=tags,
            expected=expected,
            traceparent=traceparent_module.format_traceparent(trace_id, parent_id),
            run_id=run_id,
            case_id=case_id,
            case_line_no=case_line_no,
            retries=retries,
            limiter=limiter,
            stop_check=stop_check,
            cfg=simulator_cfg,
            plan=plan,
            judge_config=judge_config,
            judge_key=judge_key,
        )
        if multi["outcome"] == "abandon":
            stop = stop_check()
            _abandon_case(
                case_id=case_id,
                status="cancelled" if stop.cancelled else "skipped",
            )
            return None
        result = multi["result"]
        failure = multi["failure"]
        attempt = int(multi["attempts"])
    else:
        single_request = ConnectorRequest(
            input=request_input,
            expected_output=expected,
            secret=secret,
            timeout_ms=snapshot.timeout_ms,
            tags=tags,
            traceparent=traceparent_module.format_traceparent(trace_id, parent_id),
            run_id=run_id,
            case_id=case_id,
        )
        result, failure, attempt, stopped = _attempt_call(
            connector=connector,
            snapshot=snapshot,
            request=single_request,
            retries=retries,
            limiter=limiter,
            stop_check=stop_check,
        )
        if stopped:
            stop = stop_check()
            _abandon_case(
                case_id=case_id,
                status="cancelled" if stop.cancelled else "skipped",
            )
            return None
    with session_scope() as session:
        case = session.get(RunCase, case_id)
        if case is None:  # pragma: no cover
            return None
        run_row = session.get(Run, run_id)
        case.attempt = attempt
        # Recorded even when the call failed: a target that errored still traced
        # the error, and those spans are the most interesting ones in the run.
        case.trace_id = trace_id
        case.finished_at = datetime.now(UTC)
        if result is not None:
            case.status = "succeeded"
            case.level = result.level
            case.output = result.output
            case.output_text = result.output_text
            case.tool_calls = result.tool_calls
            case.context = result.context
            usage = dict(result.usage or {})
            if result.steps is not None:
                # Steps live inside usage because they are metadata the target
                # revealed, and a separate column would be NULL for the L0 targets
                # that never reveal them.
                usage["steps"] = result.steps
            case.usage = usage or None
            case.latency_ms = result.latency_ms
            case.cost_usd = result.cost_usd
            if multi is not None:
                # The conversation this case ran: session + transcript. The
                # case-level output fields above describe the final reply,
                # which is what every pre-0.8 reader (diagnosis, comparison,
                # gate) already understands.
                case.session_id = multi["session_id"]
                case.turns = multi["transcript"]
            if result.cost_usd:
                _add_cost(session, run_id, float(result.cost_usd))
            _bump_counters(session, run_id, status="succeeded")
        else:
            case.status = "error"
            case.error_class = failure.error_class if failure else "unknown"
            case.error_message = failure.message if failure else "the case produced no result"
            _bump_counters(session, run_id, status="error")
        level = result.level if result is not None else "L0"
        item = session.get(DatasetItem, case.dataset_item_id) if case.dataset_item_id else None
        session.flush()
        owner_run = run_row or session.get(Run, run_id)
        if owner_run is not None:
            scoring.score_case(
                session,
                run=owner_run,
                case=case,
                item=item,
                judge_config=judge_config,
                judge_key=judge_key,
            )
            session.flush()
            if multi is not None and multi["turn_results"]:
                # Per-turn deterministic detail beside the conversation-level
                # rows score_case just wrote (turn_index NULL).
                scoring.score_turns(
                    session,
                    run=owner_run,
                    case=case,
                    item=item,
                    turns=multi["turn_results"],
                )
                session.flush()
            # A case that answered but missed a check is a *failed* case, distinct
            # from an *error* (no answer). The score rows are the source of truth,
            # so the counter is derived here rather than inferred at report time.
            # Conversation-level rows only: a turn-level miss inside a passing
            # conversation is detail, not a failed case.
            missed = session.scalar(
                select(func.count())
                .select_from(CaseScore)
                .where(
                    CaseScore.run_case_id == case.id,
                    CaseScore.passed.is_(False),
                    CaseScore.turn_index.is_(None),
                )
            )
            if missed:
                _bump_counters(session, run_id, status="failed")
    return level


def _abandon_case(*, case_id: str, status: str) -> None:
    """Mark a case that will never be attempted. No counter moves: it neither
    succeeded, failed, nor errored — it did not run."""
    with session_scope() as session:
        case = session.get(RunCase, case_id)
        if case is None or case.status != "pending":
            return
        case.status = status
        case.finished_at = datetime.now(UTC)


#: Counter fields a case may move, by the status it reports.
_COUNTERS: Final[dict[str, str]] = {
    "succeeded": "completed_cases",
    # A quality failure (the target answered, badly) and an error (the target did
    # not answer) are different numbers in every report, so they are different
    # counters here.
    "failed": "failed_cases",
    "error": "error_cases",
}


def _bump_counters(session: Session, run_id: str, *, status: str) -> None:
    """Move one run counter, atomically, in the same transaction as the case.

    Read-modify-write in Python lost counts as soon as cases ran on two threads:
    with READ COMMITTED on PostgreSQL both threads read the same value and one
    increment vanished (it never showed on SQLite, where ``BEGIN IMMEDIATE``
    serialises writers — a backend difference that hid a real bug until the
    Postgres leg of the suite ran). ``UPDATE ... SET n = n + 1`` is the whole fix.
    """
    field_name = _COUNTERS[status]
    column = getattr(Run, field_name)
    session.execute(
        update(Run).where(Run.id == run_id).values(**{field_name: func.coalesce(column, 0) + 1})
    )
    _refresh_run(session, run_id)


def _add_cost(session: Session, run_id: str, amount: float) -> None:
    """Same reasoning as :func:`_bump_counters`: cost is added by the database, so
    two cases finishing at once cannot spend the cap twice or lose a charge."""
    session.execute(
        update(Run)
        .where(Run.id == run_id)
        .values(total_cost_usd=func.coalesce(Run.total_cost_usd, 0) + amount)
    )
    _refresh_run(session, run_id)


def _refresh_run(session: Session, run_id: str) -> None:
    """Drop the cached copy of the run so later reads in this transaction see what
    the database just computed."""
    run_row = session.get(Run, run_id)
    if run_row is not None:
        session.expire(run_row)


def cancel(session: Session, run: Run) -> Run:
    """Ask a run to stop. A finished run cannot be cancelled, and says so."""
    if run.status not in {"queued", "running"}:
        raise forbidden(
            f"run {run.id} is {run.status}; only a queued or running run can be cancelled"
        )
    run.cancel_requested_at = datetime.now(UTC)
    session.flush()
    return run


def get(session: Session, *, org_id: str, project_id: str, run_id: str) -> Run:
    run = session.scalar(
        select(Run).where(Run.id == run_id, Run.org_id == org_id, Run.project_id == project_id)
    )
    if run is None:
        raise not_found(f"No run {run_id}")
    return run


def to_wire(session: Session, run: Run) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return value.astimezone(UTC).isoformat() if value else None

    target_version = session.get(TargetVersion, run.target_version_id)
    dataset_version = session.get(DatasetVersion, run.dataset_version_id)
    # Derived on read, not frozen: an exporter that delivers spans after the run
    # finished is still describing the same run, and a stored level would report
    # `L0` for a target that is in fact fully instrumented.
    cases = list(session.scalars(select(RunCase).where(RunCase.run_id == run.id)))
    evidence_summary = evidence.run_evidence(session, cases)
    return {
        "id": run.id,
        "status": run.status,
        "level": evidence_summary["level"],
        "evidence": evidence_summary,
        "metrics": run.metrics,
        # Stamped into config at creation (v0.3.0); surfaced here so a reader
        # does not have to know to look inside config for the catalog version
        # every stored case score quotes.
        "metricVersion": (run.config or {}).get("metricVersion"),
        "totalCases": run.total_cases,
        "completedCases": run.completed_cases,
        "failedCases": run.failed_cases,
        "errorCases": run.error_cases,
        "totalCostUsd": float(run.total_cost_usd or 0),
        "costCapUsd": float(run.cost_cap_usd) if run.cost_cap_usd is not None else None,
        "concurrency": run.concurrency,
        "retries": run.retries,
        "confirmedSideEffects": run.confirmed_side_effects,
        "datasetVersionId": run.dataset_version_id,
        "datasetDigest": dataset_version.digest if dataset_version else None,
        "targetVersionId": run.target_version_id,
        "targetId": target_version.target_id if target_version else None,
        "targetDigest": target_version.digest if target_version else None,
        "config": run.config,
        "error": run.error,
        "cancelRequestedAt": iso(run.cancel_requested_at),
        "startedAt": iso(run.started_at),
        "finishedAt": iso(run.finished_at),
        "createdAt": iso(run.created_at),
    }
