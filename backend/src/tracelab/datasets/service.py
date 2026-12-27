"""Dataset services. Versions are immutable and content-addressed."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tracelab.audit.service import record
from tracelab.core.errors import ApiError, not_found
from tracelab.core.ids import new_id
from tracelab.datasets.models import Dataset, DatasetItem, DatasetVersion
from tracelab.tenancy.service import Principal


@dataclass(frozen=True)
class ItemInput:
    key: str
    input: Any
    expected: Any = None
    metadata: dict[str, Any] | None = None
    split: str = "test"


def canonical_hash(items: list[ItemInput]) -> str:
    """Hash over the canonical form of the case list.

    Items are sorted by key so that re-uploading the same cases in a different
    order is recognised as the same version instead of creating a duplicate.
    """
    payload = [
        {
            "key": item.key,
            "input": item.input,
            "expected": item.expected,
            "metadata": item.metadata or {},
            "split": item.split,
        }
        for item in sorted(items, key=lambda entry: entry.key)
    ]
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _slugify(name: str) -> str:
    slug = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:48] or "dataset"


def create_dataset(
    session: Session,
    principal: Principal,
    project_id: str,
    *,
    name: str,
    description: str | None,
    actor_id: str,
) -> Dataset:
    slug = _slugify(name)
    clash = session.execute(
        select(Dataset).where(Dataset.project_id == project_id, Dataset.slug == slug)
    ).scalar_one_or_none()
    if clash is not None:
        slug = f"{slug}-{new_id('dts')[-6:].lower()}"
    dataset = Dataset(
        id=new_id("dts"),
        org_id=principal.org_id,
        project_id=project_id,
        slug=slug,
        name=name,
        description=description,
    )
    session.add(dataset)
    record(
        session,
        org_id=principal.org_id,
        actor_type=principal.actor_type,
        actor_id=actor_id,
        action="dataset.create",
        resource_type="dataset",
        resource_id=dataset.id,
        after={"name": name, "slug": slug},
    )
    session.flush()
    return dataset


def get_dataset(session: Session, principal: Principal, dataset_id: str) -> Dataset:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None or dataset.org_id != principal.org_id:
        raise not_found("dataset", dataset_id)
    return dataset


def list_datasets(session: Session, principal: Principal, project_id: str) -> list[Dataset]:
    stmt = (
        select(Dataset)
        .where(Dataset.project_id == project_id, Dataset.org_id == principal.org_id)
        .order_by(Dataset.created_at.desc())
    )
    return list(session.execute(stmt).scalars())


def create_version(
    session: Session,
    principal: Principal,
    dataset: Dataset,
    items: list[ItemInput],
    *,
    changelog: str | None,
    actor_id: str,
) -> tuple[DatasetVersion, bool]:
    """Create a version, or return the existing one when content is identical.

    Returns (version, created). Deduplicating identical content keeps downstream
    runs comparable: the same cases should not produce two "different" versions.
    """
    if not items:
        raise ApiError("invalid_payload", "a dataset version needs at least one item")
    keys = [item.key for item in items]
    duplicates = {key for key in keys if keys.count(key) > 1}
    if duplicates:
        raise ApiError(
            "invalid_payload", f"duplicate item keys in this version: {sorted(duplicates)}"
        )

    content_hash = canonical_hash(items)
    existing = session.execute(
        select(DatasetVersion).where(
            DatasetVersion.dataset_id == dataset.id, DatasetVersion.content_hash == content_hash
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    next_number = (
        session.execute(
            select(func.coalesce(func.max(DatasetVersion.version), 0)).where(
                DatasetVersion.dataset_id == dataset.id
            )
        ).scalar_one()
    ) + 1

    version = DatasetVersion(
        id=new_id("dsv"),
        org_id=principal.org_id,
        dataset_id=dataset.id,
        version=next_number,
        content_hash=content_hash,
        row_count=len(items),
        changelog=changelog,
    )
    session.add(version)
    session.flush()

    for position, item in enumerate(sorted(items, key=lambda entry: entry.key)):
        session.add(
            DatasetItem(
                id=new_id("dti"),
                org_id=principal.org_id,
                dataset_version_id=version.id,
                item_key=item.key,
                split=item.split,
                position=position,
                input=item.input,
                expected=item.expected,
                metadata_json=item.metadata or {},
            )
        )
    record(
        session,
        org_id=principal.org_id,
        actor_type=principal.actor_type,
        actor_id=actor_id,
        action="dataset.version.create",
        resource_type="dataset_version",
        resource_id=version.id,
        after={
            "datasetId": dataset.id,
            "version": next_number,
            "rowCount": len(items),
            "contentHash": content_hash,
        },
    )
    session.flush()
    return version, True


def get_version(session: Session, principal: Principal, version_id: str) -> DatasetVersion:
    version = session.get(DatasetVersion, version_id)
    if version is None or version.org_id != principal.org_id:
        raise not_found("dataset version", version_id)
    return version


def list_versions(session: Session, principal: Principal, dataset_id: str) -> list[DatasetVersion]:
    stmt = (
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset_id, DatasetVersion.org_id == principal.org_id)
        .order_by(DatasetVersion.version.desc())
    )
    return list(session.execute(stmt).scalars())


def items_for_version(session: Session, version_id: str) -> list[DatasetItem]:
    stmt = (
        select(DatasetItem)
        .where(DatasetItem.dataset_version_id == version_id)
        .order_by(DatasetItem.position)
    )
    return list(session.execute(stmt).scalars())
