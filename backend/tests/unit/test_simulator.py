"""Bounded simulated user (v0.8.0): config bounds, plan extraction, sequencing."""

from __future__ import annotations

import pytest

from tracelab_server.core.errors import ApiError
from tracelab_server.runs.simulator import (
    HARD_MAX_TURNS,
    SimulatorConfig,
    SimulatorError,
    next_user_message,
    parse_config,
    plan_for,
    should_stop,
    turn_budget,
)


def test_parse_config_defaults_to_scripted() -> None:
    cfg = parse_config(None, judge_configured=False)
    assert cfg.strategy == "scripted"
    assert cfg.max_turns is None


def test_parse_config_rejects_unknown_keys_and_strategies() -> None:
    with pytest.raises(ApiError):
        parse_config({"bogus": 1}, judge_configured=True)
    with pytest.raises(ApiError):
        parse_config({"strategy": "chaos"}, judge_configured=True)


def test_parse_config_bounds_max_turns() -> None:
    with pytest.raises(ApiError):
        parse_config({"maxTurns": HARD_MAX_TURNS + 1}, judge_configured=True)
    with pytest.raises(ApiError):
        parse_config({"maxTurns": 0}, judge_configured=True)
    cfg = parse_config({"maxTurns": 3}, judge_configured=True)
    assert cfg.max_turns == 3


def test_llm_strategy_requires_a_judge() -> None:
    with pytest.raises(ApiError) as caught:
        parse_config({"strategy": "llm"}, judge_configured=False)
    assert caught.value.status_code == 400
    cfg = parse_config({"strategy": "llm"}, judge_configured=True)
    assert cfg.strategy == "llm"


def test_plan_for_single_turn_inputs_is_none() -> None:
    cfg = SimulatorConfig()
    assert plan_for("capital of France?", cfg) is None
    assert plan_for({"prompt": "capital of France?"}, cfg) is None
    assert plan_for({"query": "2 + 2?"}, cfg) is None


def test_plan_for_extracts_conversation() -> None:
    cfg = SimulatorConfig()
    plan = plan_for(
        {
            "messages": [
                {"role": "system", "content": "Be terse."},
                {"role": "user", "content": "Capital of France?"},
            ],
            "userTurns": ["And its population?"],
            "sessionId": "conv-1",
            "userGoal": "learn about Paris",
        },
        cfg,
    )
    assert plan is not None
    assert [m["role"] for m in plan.initial] == ["system", "user"]
    assert plan.followups == ("And its population?",)
    assert plan.session_id == "conv-1"
    assert plan.goal == "learn about Paris"


@pytest.mark.parametrize(
    "bad",
    [
        {"messages": []},
        {"messages": [{"role": "bot", "content": "hi"}]},
        {"messages": [{"role": "user", "content": ""}]},
        {"messages": [{"role": "user"}]},
        {"messages": [{"role": "user", "content": "hi"}], "userTurns": [42]},
        {"messages": [{"role": "user", "content": "hi"}], "sessionId": 7},
    ],
)
def test_plan_for_rejects_malformed_shapes(bad: dict) -> None:
    with pytest.raises(SimulatorError):
        plan_for(bad, SimulatorConfig())


def test_turn_budget_rules() -> None:
    plan = plan_for(
        {
            "messages": [{"role": "user", "content": "hi"}],
            "userTurns": ["again?", "once more?"],
        },
        SimulatorConfig(),
    )
    assert plan is not None
    # Scripted: initial + follow-ups, exactly.
    assert turn_budget(SimulatorConfig(), plan) == 3
    # LLM: default bound when unset.
    assert turn_budget(SimulatorConfig(strategy="llm"), plan) == 5
    # Explicit bound always wins.
    assert turn_budget(SimulatorConfig(strategy="llm", max_turns=2), plan) == 2


def test_scripted_sequence_exhausts_to_none() -> None:
    cfg = SimulatorConfig()
    plan = plan_for(
        {
            "messages": [{"role": "user", "content": "hi"}],
            "userTurns": ["second", "third"],
        },
        cfg,
    )
    assert plan is not None
    conversation = [dict(plan.initial[0])]
    assert (
        next_user_message(cfg, plan, conversation=conversation, scripted_index=0, llm_caller=None)
        == "second"
    )
    assert (
        next_user_message(cfg, plan, conversation=conversation, scripted_index=1, llm_caller=None)
        == "third"
    )
    assert (
        next_user_message(cfg, plan, conversation=conversation, scripted_index=2, llm_caller=None)
        is None
    )


def test_llm_sequence_and_done_marker() -> None:
    cfg = SimulatorConfig(strategy="llm", max_turns=3)
    plan = plan_for(
        {"messages": [{"role": "user", "content": "hi"}], "userGoal": "book a table"}, cfg
    )
    assert plan is not None
    conversation = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "When?"}]

    def caller(prompt: str) -> str:
        assert "book a table" in prompt
        assert "assistant: When?" in prompt
        return "  Tonight at 7  "

    assert (
        next_user_message(cfg, plan, conversation=conversation, scripted_index=0, llm_caller=caller)
        == "Tonight at 7"
    )
    assert (
        next_user_message(
            cfg, plan, conversation=conversation, scripted_index=0, llm_caller=lambda _p: "[DONE]"
        )
        is None
    )
    assert (
        next_user_message(
            cfg, plan, conversation=conversation, scripted_index=0, llm_caller=lambda _p: "  "
        )
        is None
    )


def test_should_stop_phrases() -> None:
    cfg = SimulatorConfig(stop_phrases=("goodbye",))
    assert should_stop(cfg, "Well, GOODBYE then.")
    assert not should_stop(cfg, "See you soon.")
