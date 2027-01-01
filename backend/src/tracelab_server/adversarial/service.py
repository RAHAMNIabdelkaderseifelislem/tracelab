"""Adversarial packs: list the built-ins, materialise one into a dataset.

Materialising is deliberately boring: a pack becomes an ordinary dataset
named ``adversarial:<pack-id>`` in the caller's project, imported through
the same JSONL path as any operator file (so dedupe, digests and versioning
all apply). Re-materialising the same pack is a no-op — ``add_version``
returns the existing version when the content digest is unchanged — so a
client may call it on every deploy without minting versions.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracelab_server.adversarial import packs as packs_module
from tracelab_server.core.errors import not_found
from tracelab_server.datasets import service as dataset_service
from tracelab_server.db.models import Dataset, DatasetVersion
from tracelab_server.tenancy.service import AuthContext


def list_packs() -> list[dict[str, Any]]:
    return [pack.to_wire() for pack in packs_module.PACKS]


def _pack_or_404(pack_id: str) -> packs_module.Pack:
    pack = packs_module.get(pack_id)
    if pack is None:
        raise not_found(
            f"Unknown adversarial pack {pack_id!r}; choices: {sorted(packs_module.PACK_BY_ID)}"
        )
    return pack


def materialize(
    session: Session, auth: AuthContext, *, pack_id: str
) -> tuple[packs_module.Pack, Dataset, DatasetVersion]:
    """Import the pack into the caller's project (creating or appending)."""
    pack = _pack_or_404(pack_id)
    name = f"adversarial:{pack.id}"
    existing = session.scalar(
        select(Dataset).where(Dataset.project_id == auth.project_id, Dataset.name == name)
    )
    if existing is None:
        dataset, version = dataset_service.create(
            session,
            auth,
            name=name,
            fmt="jsonl",
            content=pack.content(),
            description=f"Built-in adversarial pack: {pack.title}. {pack.summary}",
        )
        return pack, dataset, version
    version = dataset_service.add_version(
        session,
        auth,
        existing,
        fmt="jsonl",
        content=pack.content(),
        notes=f"Built-in adversarial pack {pack.id!r} (re-materialised).",
    )
    return pack, existing, version
