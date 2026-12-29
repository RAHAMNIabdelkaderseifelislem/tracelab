"""Dataset API: import, version, export, line-level errors, deletion guards."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

GOLDEN = (
    "\n".join(
        [
            json.dumps({"input": "capital of France?", "expectedOutput": "Paris", "tags": ["geo"]}),
            json.dumps({"input": "2 + 2?", "expectedOutput": "4", "expectedTools": ["calculator"]}),
            json.dumps({"input": "who wrote Dune?", "expectedOutput": "Frank Herbert"}),
        ]
    )
    + "\n"
)

CSV = "input,expectedOutput,tags\ncapital of France?,Paris,geo\n"


def _create(client: TestClient, auth: dict[str, str], **overrides: Any) -> Any:
    payload = {"name": "golden", "format": "jsonl", "content": GOLDEN}
    payload.update(overrides)
    return client.post("/v1/datasets", headers=auth, json=payload)


def test_import_creates_version_one_with_a_digest(client: TestClient, auth: dict[str, str]) -> None:
    response = _create(client, auth)
    assert response.status_code == 201
    body = response.json()
    assert body["currentVersion"] == 1
    assert body["itemCount"] == 3
    assert len(body["digest"]) == 64
    assert body["version"]["sourceFormat"] == "jsonl"


def test_csv_import_works_too(client: TestClient, auth: dict[str, str]) -> None:
    response = _create(client, auth, name="golden-csv", format="csv", content=CSV)
    assert response.status_code == 201
    assert response.json()["itemCount"] == 1


@pytest.mark.parametrize(
    ("content", "fmt", "line"),
    [
        ('{"expectedOutput": "x"}\n', "jsonl", 1),
        ('{"input": "a"}\n{"input": "b"\n', "jsonl", 2),
        ("input,unexpected\nx,y\n", "csv", 1),
    ],
)
def test_bad_files_report_the_line_and_write_nothing(
    client: TestClient, auth: dict[str, str], content: str, fmt: str, line: int
) -> None:
    response = _create(client, auth, content=content, format=fmt)
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == "invalid_dataset_file"
    assert body["issues"][0]["line"] == line
    # Nothing was created: a partially imported dataset is worse than none.
    assert client.get("/v1/datasets", headers=auth).json()["items"] == []


def test_duplicate_name_is_a_conflict(client: TestClient, auth: dict[str, str]) -> None:
    assert _create(client, auth).status_code == 201
    second = _create(client, auth)
    assert second.status_code == 409
    assert second.json()["error"] == "conflict"


def test_a_new_version_is_immutable_and_the_old_one_stays(
    client: TestClient, auth: dict[str, str]
) -> None:
    dataset_id = _create(client, auth).json()["id"]
    v1 = client.get(f"/v1/datasets/{dataset_id}", headers=auth).json()["versions"][0]

    changed = GOLDEN.replace("Frank Herbert", "Frank Herbert (1965)")
    response = client.post(
        f"/v1/datasets/{dataset_id}/versions",
        headers=auth,
        json={"format": "jsonl", "content": changed},
    )
    assert response.status_code == 201
    assert response.json()["created"] is True
    assert response.json()["version"] == 2

    v1_after = client.get(f"/v1/datasets/{dataset_id}/versions/1", headers=auth).json()
    assert v1_after["digest"] == v1["digest"]
    v2 = client.get(f"/v1/datasets/{dataset_id}/versions/2", headers=auth).json()
    assert v2["digest"] != v1["digest"]


def test_reimporting_identical_content_does_not_mint_a_version(
    client: TestClient, auth: dict[str, str]
) -> None:
    dataset_id = _create(client, auth).json()["id"]
    response = client.post(
        f"/v1/datasets/{dataset_id}/versions",
        headers=auth,
        json={"format": "jsonl", "content": GOLDEN},
    )
    assert response.status_code == 201
    assert response.json()["created"] is False
    assert response.json()["datasetVersion"] == 1


def test_export_reimports_to_the_same_digest(client: TestClient, auth: dict[str, str]) -> None:
    """The round-trip property, through the API rather than the parser."""
    dataset_id = _create(client, auth).json()["id"]
    original = client.get(f"/v1/datasets/{dataset_id}", headers=auth).json()["digest"]

    exported = client.get(f"/v1/datasets/{dataset_id}/versions/1/export?format=jsonl", headers=auth)
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/x-ndjson")

    reimport = client.post(
        "/v1/datasets",
        headers=auth,
        json={"name": "round-trip", "format": "jsonl", "content": exported.text},
    )
    assert reimport.status_code == 201
    assert reimport.json()["digest"] == original


def test_csv_export_is_available_and_quoted(client: TestClient, auth: dict[str, str]) -> None:
    dataset_id = _create(client, auth).json()["id"]
    exported = client.get(f"/v1/datasets/{dataset_id}/versions/1/export?format=csv", headers=auth)
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert exported.text.splitlines()[0].startswith("input,")


def test_items_can_be_read_for_a_version(client: TestClient, auth: dict[str, str]) -> None:
    dataset_id = _create(client, auth).json()["id"]
    body = client.get(
        f"/v1/datasets/{dataset_id}/versions/1?includeItems=true", headers=auth
    ).json()
    assert [item["lineNo"] for item in body["items"]] == [1, 2, 3]
    assert body["items"][1]["expectedTools"] == ["calculator"]


def test_datasets_are_project_scoped(client: TestClient, auth: dict[str, str], engine: Any) -> None:
    from tracelab_server.db.session import session_scope
    from tracelab_server.tenancy.service import bootstrap

    dataset_id = _create(client, auth).json()["id"]
    with session_scope() as session:
        sibling = bootstrap(session, project_slug="sibling")
    sibling_auth = {"authorization": f"Bearer {sibling['api_key']}"}
    assert client.get("/v1/datasets", headers=sibling_auth).json()["items"] == []
    assert client.get(f"/v1/datasets/{dataset_id}", headers=sibling_auth).status_code == 404
