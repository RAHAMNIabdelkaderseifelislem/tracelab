"""Multi-turn runs through the API (v0.8.0): scripted user, session ids,
transcripts, per-turn rows, and validation failures as 400s.

The target is a stateful local server (same socket, session-aware via the
tracelab-session-id correlation header the engine sends on multi-turn calls),
so the whole loop —
validation, connector templates, transcript, scoring — is the real path.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.eval_helpers import make_dataset, make_target, start_run, wait_for
from tests.server_helpers import LocalServer, RecordedRequest, json_reply
from tracelab_server.config import reset_settings_cache

MULTI_TURN = (
    "\n".join(
        [
            json.dumps(
                {
                    "input": {
                        "messages": [
                            {"role": "user", "content": "Capital of France?"},
                        ],
                        "userTurns": ["And its population?"],
                        "sessionId": "conv-paris",
                    },
                    "expectedOutput": "About 2.1 million.",
                }
            ),
            json.dumps(
                {
                    "input": {
                        "messages": [
                            {"role": "user", "content": "Capital of Japan?"},
                        ],
                        "userTurns": ["And its population?"],
                    },
                    "expectedOutput": "About 2.1 million.",
                }
            ),
        ]
    )
    + "\n"
)


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


class StatefulTarget:
    """Answers 'population' questions with the canned answer; records bodies."""

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.session_headers: list[str | None] = []

    def reply(self, request: RecordedRequest) -> tuple[int, bytes, dict[str, str]]:
        body = request.json()
        self.bodies.append(body)
        self.session_headers.append(request.headers.get("tracelab-session-id"))
        messages = body.get("messages") or []
        last_user = messages[-1]["content"] if messages else ""
        if "population" in last_user:
            text = "About 2.1 million."
        else:
            text = "Paris is the capital of France."
        return json_reply(
            {
                "output": {"text": text},
                "toolCalls": [{"name": "search", "arguments": {"q": last_user}}],
                "usage": {"input": 10, "output": 5},
                "costUsd": 0.0001,
                "steps": 1,
            }
        )


@pytest.fixture
def target() -> Any:
    agent = StatefulTarget()
    instance = LocalServer(agent.reply)
    yield instance, agent  # type: ignore[misc]
    instance.close()


def _target_version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def make_multi_target(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> dict[str, Any]:
    """An http_json target whose body template carries the conversation.

    The shared ``make_target`` helper sends ``{"query": "{{input}}"}`` (the
    legacy single-turn shape); a multi-turn target opts into the v0.8.0
    template context with the messages/sessionId forms below.
    """
    response = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": "multi",
            "environment": "sandbox",
            "connectorKind": "http_json",
            "config": {
                "url": f"{server.url}/run",
                "method": "POST",
                "body": {"messages": "{{messages}}", "sessionId": "{{sessionId}}"},
                "response": {
                    "outputPath": "$.output",
                    "textPath": "$.output.text",
                    "toolCallsPath": "$.toolCalls",
                    "usagePath": "$.usage",
                    "costPath": "$.costUsd",
                    "stepsPath": "$.steps",
                },
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _start(
    client: TestClient,
    auth: dict[str, str],
    server: LocalServer,
    dataset: dict[str, Any],
    *,
    multi: bool = True,
    **kw: Any,
) -> Any:
    target = make_multi_target(client, auth, server) if multi else make_target(client, auth, server)
    return start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok", "output.exact"],
        **kw,
    )


def test_scripted_multi_turn_run_records_sessions_and_transcripts(
    client: TestClient, auth: dict[str, str], target: Any
) -> None:
    server, agent = target
    dataset = make_dataset(client, auth, content=MULTI_TURN)
    # concurrency=1: the body-ordering assertions below assume the two cases
    # run sequentially (the default pool interleaves their turns).
    response = _start(client, auth, server, dataset, concurrency=1)
    assert response.status_code == 202, response.text
    run = wait_for(client, auth, response.json()["id"])

    assert run["status"] == "succeeded"
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    assert len(cases) == 2

    first = cases[0]
    assert first["sessionId"] == "conv-paris"
    assert first["turns"] is not None
    assert [turn["user"] for turn in first["turns"]] == [
        "Capital of France?",
        "And its population?",
    ]
    assert first["turns"][1]["assistant"] == "About 2.1 million."
    # Final reply feeds the conversation-level score.
    assert first["output"]["text"] == "About 2.1 million."

    scores = {(s["metric"], s["turnIndex"]) for s in first["scores"]}
    assert ("output.exact", None) in scores
    # Per-turn detail rows exist beside the conversation-level rows.
    assert ("output.exact", 0) in scores
    assert ("output.exact", 1) in scores
    per_turn = {s["turnIndex"]: s for s in first["scores"] if s["metric"] == "output.exact"}
    assert per_turn[1]["value"] == 1.0  # final turn matches expectedOutput
    assert per_turn[0]["value"] == 0.0  # first turn was a different answer

    # The second case got an engine-generated session id.
    assert cases[1]["sessionId"]
    assert cases[1]["sessionId"] != "conv-paris"

    # The target actually received growing conversations under the same session.
    bodies_with_messages = [b for b in agent.bodies if "messages" in b]
    assert len(bodies_with_messages) == 4
    assert [m["content"] for m in bodies_with_messages[1]["messages"]] == [
        "Capital of France?",
        "Paris is the capital of France.",
        "And its population?",
    ]
    assert agent.session_headers[:2] == ["conv-paris", "conv-paris"]


def test_single_turn_cases_are_unchanged(
    client: TestClient, auth: dict[str, str], target: Any
) -> None:
    server, agent = target
    dataset = make_dataset(
        client,
        auth,
        content=json.dumps({"input": "capital of France?", "expectedOutput": "X"}) + "\n",
    )
    response = _start(client, auth, server, dataset, multi=False)
    assert response.status_code == 202, response.text
    run = wait_for(client, auth, response.json()["id"])
    assert run["status"] == "succeeded"
    case = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"][0]
    assert case["sessionId"] is None
    assert case["turns"] is None
    assert all(s["turnIndex"] is None for s in case["scores"])
    # Single-turn body template unchanged: only the {"query": "{{input}}"} the
    # helper target ships with.
    assert agent.bodies
    assert "messages" not in agent.bodies[0]


def test_malformed_conversation_is_a_400_before_any_run(
    client: TestClient, auth: dict[str, str], target: Any
) -> None:
    server, _agent = target
    dataset = make_dataset(
        client,
        auth,
        content=json.dumps({"input": {"messages": []}, "expectedOutput": "x"}) + "\n",
    )
    response = _start(client, auth, server, dataset)
    assert response.status_code == 400, response.text
    body = response.json()
    paths = [issue["path"] for issue in body["issues"]]
    assert paths == ["dataset.items[1].input"]


def test_llm_simulator_without_judge_is_a_400(
    client: TestClient, auth: dict[str, str], target: Any
) -> None:
    server, _agent = target
    dataset = make_dataset(client, auth, content=MULTI_TURN)
    response = _start(client, auth, server, dataset, user_simulator={"strategy": "llm"})
    assert response.status_code == 400, response.text


def test_max_turns_bounds_a_scripted_conversation(
    client: TestClient, auth: dict[str, str], target: Any
) -> None:
    server, agent = target
    dataset = make_dataset(client, auth, content=MULTI_TURN)
    response = _start(client, auth, server, dataset, user_simulator={"maxTurns": 1})
    assert response.status_code == 202, response.text
    run = wait_for(client, auth, response.json()["id"])
    assert run["status"] == "succeeded"
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    assert all(len(case["turns"]) == 1 for case in cases)
    assert len([b for b in agent.bodies if "messages" in b]) == 2
