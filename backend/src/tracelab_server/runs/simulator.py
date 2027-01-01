"""Bounded simulated user for multi-turn cases (v0.8.0, PR-M19-26).

A multi-turn case is a dataset item whose ``input`` is an object with a
``messages`` list (the opening conversation), optionally ``userTurns``
(scripted follow-ups), ``sessionId`` and ``userGoal``. The run engine feeds
the conversation to the target turn by turn; between turns it asks this
module for the next user message:

- ``scripted`` — the case's own ``userTurns``, in order. Deterministic, no
  model call, the budget is exactly the script length.
- ``llm`` — a model plays the user toward ``userGoal`` (the v0.6.0 judge
  transport is reused). Hard-bounded: ``maxTurns`` (default 5, ceiling 20),
  an explicit ``[DONE]`` reply, or an empty reply ends the conversation.

The bound is the point: an unbounded simulated user is an unbounded bill
and, against a looping target, an unbounded loop. Every exit is checked
here or in the engine loop, never trusted to the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tracelab_server.core.errors import invalid_payload

STRATEGIES: tuple[str, ...] = ("scripted", "llm")
HARD_MAX_TURNS = 20
DEFAULT_LLM_MAX_TURNS = 5
DONE_MARKER = "[DONE]"
_ROLES = frozenset({"system", "user", "assistant"})
_CONFIG_KEYS = frozenset({"strategy", "maxTurns", "stopPhrases"})


class SimulatorError(ValueError):
    """A case/run simulator shape the engine must refuse, with the reason."""


@dataclass(frozen=True)
class SimulatorConfig:
    strategy: str = "scripted"
    max_turns: int | None = None
    stop_phrases: tuple[str, ...] = field(default_factory=tuple)

    def to_wire(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "maxTurns": self.max_turns,
            "stopPhrases": list(self.stop_phrases),
        }


def parse_config(raw: dict[str, Any] | None, *, judge_configured: bool) -> SimulatorConfig:
    """Validate a run's ``userSimulator`` block. Raises ``ApiError`` (400)."""
    if raw is None:
        return SimulatorConfig()
    unknown = set(raw) - _CONFIG_KEYS
    if unknown:
        raise invalid_payload(
            [{"path": "userSimulator", "message": f"Unknown keys {sorted(unknown)}"}]
        )
    strategy = raw.get("strategy", "scripted")
    if strategy not in STRATEGIES:
        raise invalid_payload(
            [
                {
                    "path": "userSimulator.strategy",
                    "message": f"Expected one of {list(STRATEGIES)}, got {strategy!r}",
                }
            ]
        )
    max_turns = raw.get("maxTurns")
    if max_turns is not None:
        if not isinstance(max_turns, int) or isinstance(max_turns, bool):
            raise invalid_payload(
                [{"path": "userSimulator.maxTurns", "message": "Expected an integer"}]
            )
        if not 1 <= max_turns <= HARD_MAX_TURNS:
            raise invalid_payload(
                [
                    {
                        "path": "userSimulator.maxTurns",
                        "message": f"Bounded simulated users run at most {HARD_MAX_TURNS} turns",
                    }
                ]
            )
    stop_phrases_raw = raw.get("stopPhrases") or []
    if not isinstance(stop_phrases_raw, list) or not all(
        isinstance(phrase, str) and phrase for phrase in stop_phrases_raw
    ):
        raise invalid_payload(
            [
                {
                    "path": "userSimulator.stopPhrases",
                    "message": "Expected a list of non-empty strings",
                }
            ]
        )
    if strategy == "llm" and not judge_configured:
        raise invalid_payload(
            [
                {
                    "path": "userSimulator.strategy",
                    "message": (
                        "The llm simulated user needs a judge model: configure `judge` "
                        "on the run (or use the scripted strategy, which needs none)"
                    ),
                }
            ]
        )
    return SimulatorConfig(
        strategy=strategy,
        max_turns=max_turns,
        stop_phrases=tuple(stop_phrases_raw),
    )


@dataclass(frozen=True)
class ConversationPlan:
    initial: tuple[dict[str, str], ...]
    followups: tuple[str, ...] = ()
    session_id: str | None = None
    goal: str | None = None


def _messages_from(value: Any) -> tuple[dict[str, str], ...]:
    if not isinstance(value, list) or not value:
        raise SimulatorError("messages must be a non-empty list")
    cleaned: list[dict[str, str]] = []
    for entry in value:
        if not isinstance(entry, dict):
            raise SimulatorError("every message must be an object {role, content}")
        role = entry.get("role")
        content = entry.get("content")
        if role not in _ROLES:
            raise SimulatorError(f"message role must be one of {sorted(_ROLES)}, got {role!r}")
        if not isinstance(content, str) or not content:
            raise SimulatorError("every message needs non-empty string content")
        cleaned.append({"role": role, "content": content})
    return tuple(cleaned)


def plan_for(item_input: Any, cfg: SimulatorConfig) -> ConversationPlan | None:
    """The conversation plan for one case, or None for a single-turn case.

    Raises SimulatorError on a malformed multi-turn shape — run creation
    surfaces that as a 400 naming the line, so a bad pack is caught before
    a single request is sent.
    """
    if not isinstance(item_input, dict):
        if cfg.strategy == "llm" and isinstance(item_input, str) and item_input:
            return ConversationPlan(initial=({"role": "user", "content": item_input},))
        return None
    has_messages = "messages" in item_input
    has_turns = "userTurns" in item_input
    if not has_messages and not has_turns and cfg.strategy != "llm":
        return None
    if has_messages:
        initial = _messages_from(item_input.get("messages"))
    else:
        prompt = item_input.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            raise SimulatorError(
                "llm-simulated conversations need `messages` or a string `prompt` to open with"
            )
        initial = ({"role": "user", "content": prompt},)
    followups_raw = item_input.get("userTurns") or []
    if not isinstance(followups_raw, list) or not all(
        isinstance(turn, str) and turn for turn in followups_raw
    ):
        raise SimulatorError("userTurns must be a list of non-empty strings")
    session_id = item_input.get("sessionId")
    if session_id is not None and not isinstance(session_id, str):
        raise SimulatorError("sessionId must be a string when present")
    goal = item_input.get("userGoal")
    if goal is not None and not isinstance(goal, str):
        raise SimulatorError("userGoal must be a string when present")
    return ConversationPlan(
        initial=initial,
        followups=tuple(followups_raw),
        session_id=session_id,
        goal=goal,
    )


def turn_budget(cfg: SimulatorConfig, plan: ConversationPlan) -> int:
    """How many assistant replies this conversation may produce. Always bounded."""
    if cfg.max_turns is not None:
        return cfg.max_turns
    if cfg.strategy == "llm":
        return DEFAULT_LLM_MAX_TURNS
    return max(1, len(plan.initial) + len(plan.followups))


def should_stop(cfg: SimulatorConfig, assistant_text: str) -> bool:
    lowered = assistant_text.lower()
    return any(phrase.lower() in lowered for phrase in cfg.stop_phrases)


def next_user_message(
    cfg: SimulatorConfig,
    plan: ConversationPlan,
    *,
    conversation: list[dict[str, str]],
    scripted_index: int,
    llm_caller: Any | None,
) -> str | None:
    """The next user turn, or None when the conversation should end."""
    if cfg.strategy == "scripted":
        if scripted_index < len(plan.followups):
            return plan.followups[scripted_index]
        return None
    if llm_caller is None:
        return None
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in conversation)
    goal_line = f"Your goal: {plan.goal}\n" if plan.goal else ""
    prompt = (
        "You are simulating the user in a conversation with an AI assistant. "
        f"{goal_line}"
        "Reply with ONLY your next message as the user (one or two sentences), "
        f"or exactly {DONE_MARKER} if your goal is met or unreachable.\n\n"
        f"Conversation so far:\n{transcript}\n\nYour next user message:"
    )
    try:
        reply = str(llm_caller(prompt) or "")
    except Exception:  # a failed simulation ends the conversation, not the case
        return None
    reply = reply.strip()
    if not reply or reply == DONE_MARKER:
        return None
    return reply[:4000]
