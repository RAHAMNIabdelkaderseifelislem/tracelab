"""Dataset endpoints: import, version, export, delete.

Imports are JSON bodies carrying the file's text rather than multipart uploads.
That keeps the server out of temp files and out of encoding detection, and it makes
the line-level error response trivial to produce: the parser already knows which
line of the user's file it is looking at.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import (
    DatasetFromFile,
    DatasetPromoteRequest,
    DatasetSplitsRequest,
    DatasetVersionCreate,
)
from tracelab_server.datasets import service
from tracelab_server.datasets.service import DatasetFormatError

router = APIRouter()


@router.post("/v1/datasets", status_code=201)
def create_dataset(payload: DatasetFromFile, session: DbSession, auth: Auth) -> dict[str, Any]:
    try:
        dataset, version = service.create(
            session,
            auth,
            name=payload.name,
            fmt=payload.format,
            content=payload.content,
            description=payload.description,
            notes=payload.notes,
        )
    except DatasetFormatError as exc:
        raise exc.to_api_error() from exc
    return {
        **service.to_wire(dataset, latest=version),
        "version": service.version_to_wire(version),
    }


@router.get("/v1/datasets")
def list_datasets(session: DbSession, auth: Auth) -> dict[str, Any]:
    items = []
    for dataset in service.list_for_project(session, project_id=auth.project_id):
        latest = service.get_version(session, dataset=dataset)
        items.append(service.to_wire(dataset, latest=latest))
    return {"items": items}


@router.get("/v1/datasets/{dataset_id}")
def get_dataset(dataset_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    rows = service.versions(session, dataset)
    latest = rows[-1] if rows else None
    body = service.to_wire(dataset, latest=latest)
    body["versions"] = [service.version_to_wire(row) for row in rows]
    return body


@router.post("/v1/datasets/{dataset_id}/versions", status_code=201)
def add_version(
    dataset_id: str, payload: DatasetVersionCreate, session: DbSession, auth: Auth
) -> dict[str, Any]:
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    before = {row.id for row in service.versions(session, dataset)}
    try:
        version = service.add_version(
            session, auth, dataset, fmt=payload.format, content=payload.content, notes=payload.notes
        )
    except DatasetFormatError as exc:
        raise exc.to_api_error() from exc
    current = service.get_version(session, dataset=dataset)
    return {
        **service.version_to_wire(version),
        # False when the file was identical to the last version: the honest answer
        # to "did I actually change anything?".
        "created": version.id not in before,
        "datasetVersion": current.version,
    }


@router.get("/v1/datasets/{dataset_id}/versions/{version}")
def get_version(
    dataset_id: str,
    version: int,
    session: DbSession,
    auth: Auth,
    include_items: Annotated[bool, Query(alias="includeItems")] = False,
) -> dict[str, Any]:
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    row = service.get_version(session, dataset=dataset, version=version)
    body = service.version_to_wire(row)
    if include_items:
        body["items"] = [service.item_to_wire(item) for item in service.items_of(session, row)]
    return body


@router.get(
    "/v1/datasets/{dataset_id}/versions/{version}/export",
    response_class=PlainTextResponse,
)
def export_version(
    dataset_id: str,
    version: int,
    session: DbSession,
    auth: Auth,
    fmt: Annotated[str, Query(alias="format")] = "jsonl",
) -> PlainTextResponse:
    """Export in a form that re-imports to the same digest (PR-M08-04)."""
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    row = service.get_version(session, dataset=dataset, version=version)
    if fmt == "csv":
        return PlainTextResponse(
            service.export_csv(session, row),
            media_type="text/csv",
            headers={
                "content-disposition": (f'attachment; filename="{dataset.name}-v{version}.csv"')
            },
        )
    return PlainTextResponse(
        service.export_jsonl(session, row),
        media_type="application/x-ndjson",
        headers={"content-disposition": f'attachment; filename="{dataset.name}-v{version}.jsonl"'},
    )


@router.delete("/v1/datasets/{dataset_id}/versions/{version}")
def delete_version(dataset_id: str, version: int, session: DbSession, auth: Auth) -> dict[str, Any]:
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    row = service.get_version(session, dataset=dataset, version=version)
    service.assert_not_referenced(session, row)
    session.delete(row)
    session.flush()
    return {"deleted": True, "version": version}


@router.post("/v1/datasets/{dataset_id}/versions/{version}/splits")
def assign_splits(
    dataset_id: str,
    version: int,
    payload: DatasetSplitsRequest,
    session: DbSession,
    auth: Auth,
) -> dict[str, Any]:
    """Assign dev/holdout (or any of the allowed names) by seed (PR-M08-06).

    Assignment mutates the version's items, which is the one place immutability is
    relaxed — and it is relaxed deliberately: a split is metadata about how the
    version will be *used*, not part of its content, so the digest does not change
    and re-importing the same file does not lose the split.
    """
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    row = service.get_version(session, dataset=dataset, version=version)
    config = service.assign_splits(
        session,
        row,
        seed=payload.seed,
        splits=[{"name": item.name, "weight": item.weight} for item in payload.splits],
    )
    return {
        "datasetVersionId": row.id,
        "version": row.version,
        "seed": config["seed"],
        "splits": config["splits"],
        "counts": config["counts"],
    }


@router.get("/v1/datasets/{dataset_id}/versions/{version}/splits")
def get_splits(dataset_id: str, version: int, session: DbSession, auth: Auth) -> dict[str, Any]:
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    row = service.get_version(session, dataset=dataset, version=version)
    return {"datasetVersionId": row.id, "version": row.version, **service.split_summary(row)}


@router.post("/v1/datasets/{dataset_id}/promote", status_code=201)
def promote_traces(
    dataset_id: str, payload: DatasetPromoteRequest, session: DbSession, auth: Auth
) -> dict[str, Any]:
    """Turn production traces into a new version of this dataset (PR-M08-07)."""
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    version = service.promote(
        session,
        auth,
        dataset,
        # by_alias: the service speaks the wire names (traceId, expectedOutput), and a
        # snake_case dump here would silently drop every field but `input`.
        entries=[item.model_dump(by_alias=True) for item in payload.items],
    )
    session.commit()
    return {
        **service.to_wire(dataset, latest=version),
        "version": service.version_to_wire(version),
    }


@router.get("/v1/datasets/{dataset_id}/lineage")
def dataset_lineage(dataset_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    """Which runs used which version, and which items came from which trace."""
    dataset = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, dataset_id=dataset_id
    )
    return service.lineage(session, dataset)
