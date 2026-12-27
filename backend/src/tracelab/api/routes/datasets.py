"""Golden dataset endpoints."""

from __future__ import annotations

from fastapi import APIRouter, status

from tracelab.api.deps import CurrentPrincipal, CurrentProject, DbSession
from tracelab.api.schemas import (
    DatasetCreate,
    DatasetRead,
    DatasetVersionCreate,
)
from tracelab.core.clock import iso
from tracelab.core.errors import not_found
from tracelab.datasets.models import Dataset
from tracelab.datasets.service import (
    ItemInput,
    create_dataset,
    create_version,
    get_dataset,
    items_for_version,
    list_datasets,
    list_versions,
)

router = APIRouter(prefix="/v1/datasets", tags=["datasets"])


def _dataset_read(dataset: Dataset, latest_version: int | None) -> dict[str, object]:
    return {
        "id": dataset.id,
        "name": dataset.name,
        "slug": dataset.slug,
        "description": dataset.description,
        "createdAt": iso(dataset.created_at),
        "latestVersion": latest_version,
    }


@router.post("", response_model=DatasetRead, status_code=status.HTTP_201_CREATED)
def new_dataset(
    payload: DatasetCreate, session: DbSession, principal: CurrentPrincipal, project: CurrentProject
) -> dict[str, object]:
    principal.require("write")
    dataset = create_dataset(
        session,
        principal,
        project.id,
        name=payload.name,
        description=payload.description,
        actor_id=principal.key_id,
    )
    return _dataset_read(dataset, None)


@router.get("", response_model=list[DatasetRead])
def all_datasets(
    session: DbSession, principal: CurrentPrincipal, project: CurrentProject
) -> list[dict[str, object]]:
    principal.require("read")
    datasets = list_datasets(session, principal, project.id)
    return [
        _dataset_read(
            dataset,
            (
                versions[0].version
                if (versions := list_versions(session, principal, dataset.id))
                else None
            ),
        )
        for dataset in datasets
    ]


@router.post("/{dataset_id}/versions", status_code=status.HTTP_201_CREATED)
def add_version(
    dataset_id: str, payload: DatasetVersionCreate, session: DbSession, principal: CurrentPrincipal
) -> dict[str, object]:
    principal.require("write")
    dataset = get_dataset(session, principal, dataset_id)
    version, created = create_version(
        session,
        principal,
        dataset,
        [
            ItemInput(
                key=item.key,
                input=item.input,
                expected=item.expected,
                metadata=item.metadata,
                split=item.split,
            )
            for item in payload.items
        ],
        changelog=payload.changelog,
        actor_id=principal.key_id,
    )
    return {
        "id": version.id,
        "datasetId": dataset.id,
        "version": version.version,
        "contentHash": version.content_hash,
        "rowCount": version.row_count,
        "changelog": version.changelog,
        "createdAt": iso(version.created_at),
        "deduplicated": not created,
    }


@router.get("/{dataset_id}/versions")
def all_versions(
    dataset_id: str,
    session: DbSession,
    principal: CurrentPrincipal,
) -> list[dict[str, object]]:
    principal.require("read")
    dataset = get_dataset(session, principal, dataset_id)
    return [
        {
            "id": version.id,
            "version": version.version,
            "contentHash": version.content_hash,
            "rowCount": version.row_count,
            "changelog": version.changelog,
            "createdAt": iso(version.created_at),
            "deduplicated": False,
        }
        for version in list_versions(session, principal, dataset.id)
    ]


@router.get("/{dataset_id}/versions/{version_number}/items")
def version_items(
    dataset_id: str, version_number: int, session: DbSession, principal: CurrentPrincipal
) -> dict[str, object]:
    principal.require("read")
    dataset = get_dataset(session, principal, dataset_id)
    match = next(
        (
            version
            for version in list_versions(session, principal, dataset.id)
            if version.version == version_number
        ),
        None,
    )
    if match is None:
        raise not_found("dataset version", str(version_number))
    items = items_for_version(session, match.id)
    return {
        "datasetId": dataset.id,
        "version": match.version,
        "contentHash": match.content_hash,
        "items": [
            {
                "key": item.item_key,
                "input": item.input,
                "expected": item.expected,
                "metadata": item.metadata_json or {},
                "split": item.split,
            }
            for item in items
        ],
    }
