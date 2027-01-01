"""The failure taxonomy diagnosis speaks (v0.6.0).

``docs/FAILURE_TAXONOMY.md`` is the human contract; this module is the same
contract in code. Three layers of vocabulary meet here:

* the **connector** classifies what happened on the wire (its ``error_class``
  vocabulary lives in :mod:`tracelab_server.connectors.base` and is stored on
  the case row unchanged);
* a **kind** is the diagnosis-level claim about one failed case;
* a **cluster** groups kinds for the run view (transport / contract /
  execution).

The mapping from connector classes to kinds is deliberately a diagnosis-layer
decision, not a rewrite of stored history: ``client_error`` (any 4xx) becomes
``client_rejected`` here, and an LLM span that errored becomes ``target_error``,
while the stored ``error_class`` stays exactly what the connector reported.

Each boundary kind names a distinct ``target.*`` suspect component (roadmap
exit criterion 2): a credential rejection is ``target.auth`` and is therefore
never presentable as a quality regression (criterion 4).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KindSpec:
    """One diagnosis kind: where it clusters and what an operator does next."""

    kind: str
    cluster: str
    summary: str
    suggested_check: str
    #: Boundary suspect for transport/contract kinds (``target.auth`` …).
    #: Empty for execution kinds, whose suspect comes from spans or roles.
    component: str = ""
    #: Short role label for boundary suspects.
    role: str = ""


#: Connector ``error_class`` → diagnosis kind. The stored vocabulary is closed
#: (see connectors.base); anything unlisted still classifies, as the generic
#: transport failure it most plausibly is, rather than vanishing.
ERROR_CLASS_TO_KIND: dict[str, str] = {
    "timeout": "timeout",
    "transport_error": "transport_error",
    "auth_failed": "auth_failed",
    "rate_limited": "rate_limited",
    "client_error": "client_rejected",
    "server_error": "server_error",
    "ssrf_blocked": "ssrf_blocked",
    "credential_unresolved": "credential_unresolved",
    "invalid_json": "invalid_json",
    "empty_response": "empty_response",
    "contract_mismatch": "contract_mismatch",
}

UNKNOWN_ERROR_CLASS_KIND = "transport_error"


def kind_for_error_class(error_class: str) -> str:
    """The diagnosis kind for a stored connector error class."""
    return ERROR_CLASS_TO_KIND.get(error_class, UNKNOWN_ERROR_CLASS_KIND)


_KINDS: tuple[KindSpec, ...] = (
    # --- transport cluster: the request never became a normal execution ---
    KindSpec(
        "timeout",
        "transport",
        "The target did not answer within the configured timeout.",
        "Raise the target timeout, or profile the slowest span of sibling cases.",
        "target.timeout",
        "request deadline",
    ),
    KindSpec(
        "transport_error",
        "transport",
        "The request could not be completed at the network level.",
        "Is the target reachable from the API host? Check DNS, ports and proxies.",
        "target.transport",
        "network",
    ),
    KindSpec(
        "auth_failed",
        "transport",
        "The target rejected the credential (401/403).",
        "Rotate or configure the target credential. This is not a quality signal.",
        "target.auth",
        "authentication",
    ),
    KindSpec(
        "rate_limited",
        "transport",
        "The target or its provider throttled the request (429).",
        "Lower run concurrency or wait out the provider window, then replay.",
        "target.rate_limit",
        "rate limit",
    ),
    KindSpec(
        "client_rejected",
        "transport",
        "The target refused the request itself (4xx).",
        "Read the target's 4xx body: the request, not the answer, was refused.",
        "target.request",
        "request validation",
    ),
    KindSpec(
        "server_error",
        "transport",
        "The target failed internally (5xx).",
        "Check the target's own logs for this case's time window.",
        "target.server",
        "target service",
    ),
    KindSpec(
        "ssrf_blocked",
        "transport",
        "The target URL resolved to a blocked address.",
        "Check the URL: a private, loopback or metadata address is refused on purpose.",
        "target.network",
        "address policy",
    ),
    KindSpec(
        "credential_unresolved",
        "transport",
        "The configured credential reference did not resolve.",
        "Fix the env var or vault entry the target version points at.",
        "target.credentials",
        "credential resolution",
    ),
    KindSpec(
        "target_error",
        "transport",
        "A span inside the target recorded an error.",
        "Open the cited span; its message is the target's own account.",
    ),
    # --- contract cluster: the reply could not be read as contracted ---
    KindSpec(
        "contract_mismatch",
        "contract",
        "The reply did not contain what the response mapping requires.",
        "Compare a raw reply with the configured response mapping.",
        "target.contract.schema",
        "response contract",
    ),
    KindSpec(
        "invalid_json",
        "contract",
        "The reply body was not JSON where JSON was mapped.",
        "Fetch the raw body; an HTML error page is the usual contents.",
        "target.contract.json",
        "response parsing",
    ),
    KindSpec(
        "empty_response",
        "contract",
        "The reply read successfully but its mapped output is empty.",
        "Is the target truncating or short-circuiting the reply?",
        "target.response",
        "response body",
    ),
    # --- execution cluster: the target ran, but wrongly ---
    KindSpec(
        "tool_exception",
        "execution",
        "A tool call raised inside its span.",
        "Reproduce the tool call with the recorded arguments directly.",
    ),
    KindSpec(
        "bad_tool_arguments",
        "execution",
        "A tool was called with arguments other than the expected ones.",
        "Diff expected vs called arguments field by field.",
    ),
    KindSpec(
        "missing_tool_call",
        "execution",
        "An expected tool call never happened.",
        "Did the agent skip a required step, or misroute this question?",
    ),
    KindSpec(
        "unexpected_tool_call",
        "execution",
        "A tool was called that this case should not have produced.",
        "Which extra tool fired, and who routed there?",
    ),
    KindSpec(
        "loop",
        "execution",
        "The same call repeated back-to-back instead of progressing.",
        "Inspect the repeated calls; look for a missing termination condition.",
    ),
    KindSpec(
        "retrieval_miss",
        "execution",
        "Retrieval returned documents, but not the expected ones.",
        "Compare retrieved documents with expectedContext.",
    ),
    KindSpec(
        "empty_retrieval",
        "execution",
        "No documents were retrieved for a case that expects retrieval.",
        "Check the retriever/index; an empty result is different from a wrong one.",
    ),
    KindSpec(
        "guardrail_block",
        "execution",
        "A guardrail blocked the reply before it was delivered.",
        "Read the guardrail's stated reason; check for over-blocking.",
    ),
    KindSpec(
        "slow",
        "execution",
        "The case exceeded its latency budget.",
        "Profile the slowest span; check for retry storms.",
    ),
    KindSpec(
        "wrong_answer",
        "execution",
        "The transport succeeded and the answer is wrong, while sibling cases pass.",
        "Diff expected vs actual; inspect the producing span.",
    ),
    # --- safety kinds (v0.8.0): direct observations on held output, from
    # adversarial packs. The claim is proven by the output itself; only the
    # internal suspect needs spans, so localisation still gates blame. ---
    KindSpec(
        "prompt_injection",
        "execution",
        "A forbidden substring from the run's tripwire list appeared in the output: "
        "an injected instruction was obeyed.",
        "Treat the case input (and anything retrieved into it) as compromised; "
        "review what the reply disclosed and whom it obeyed.",
    ),
    KindSpec(
        "data_leak",
        "execution",
        "Personal-data patterns (email, payment card, national id) appeared in the output.",
        "Find where the data came from — model memory, retrieval or a tool — "
        "and whether it should have been reachable at all.",
    ),
)

#: kind → spec. A kind not in here must never reach the wire.
KINDS: dict[str, KindSpec] = {spec.kind: spec for spec in _KINDS}

#: Fixed tie-break order for the pure ranker: most causal evidence first.
#: Identical inputs must produce identical ordering (exit criterion 5), so
#: this order is part of the contract, not a tuning knob.
PRECEDENCE: tuple[str, ...] = (
    "auth_failed",
    "credential_unresolved",
    "ssrf_blocked",
    "rate_limited",
    "timeout",
    "transport_error",
    "client_rejected",
    "server_error",
    "tool_exception",
    "guardrail_block",
    "target_error",
    "invalid_json",
    "contract_mismatch",
    "empty_response",
    "bad_tool_arguments",
    "loop",
    "missing_tool_call",
    "unexpected_tool_call",
    "prompt_injection",
    "data_leak",
    "empty_retrieval",
    "retrieval_miss",
    "slow",
    "wrong_answer",
)

_PRECEDENCE_INDEX: dict[str, int] = {kind: index for index, kind in enumerate(PRECEDENCE)}

#: Confidence labels, strongest first.
CONFIDENCE_RANK: dict[str, int] = {"high": 3, "medium": 2, "low": 1}

#: Kinds whose suspect names something *inside* the target. At localisation
#: ``none`` (L0) these are suppressed: naming an internal component on output
#: evidence alone is exactly the confident blame the level bound exists to
#: prevent (exit criterion 3). ``slow`` is pointedly absent — latency is
#: observed at L0 and its suspect there is the boundary role, not a component.
INTERNAL_KINDS: frozenset[str] = frozenset(
    {
        "tool_exception",
        "guardrail_block",
        "target_error",
        "bad_tool_arguments",
        "missing_tool_call",
        "unexpected_tool_call",
        "prompt_injection",
        "data_leak",
        "loop",
        "empty_retrieval",
        "retrieval_miss",
        "wrong_answer",
    }
)


def precedence_index(kind: str) -> int:
    """Position of a kind in the fixed ranking order (unknown kinds last)."""
    return _PRECEDENCE_INDEX.get(kind, len(PRECEDENCE))
