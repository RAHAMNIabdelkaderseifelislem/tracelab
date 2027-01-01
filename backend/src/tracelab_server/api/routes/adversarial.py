"""Adversarial packs (v0.8.0, M19): list built-ins; materialise into a dataset.

Materialising is annotator work (it curates a dataset); *running* the
resulting cases against a target needs the target's adversarial
authorisation, which is an admin act enforced in the run engine, not here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from tracelab_server.adversarial import service as adversarial_service
from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.datasets import service as dataset_service

router = APIRouter()


@router.get("/v1/adversarial/packs")
def list_packs(session: DbSession, auth: Auth) -> dict[str, Any]:
    return {"items": adversarial_service.list_packs()}


@router.post("/v1/adversarial/packs/{pack}/materialize", status_code=201)
def materialize_pack(pack: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    pack_row, dataset, version = adversarial_service.materialize(session, auth=auth, pack_id=pack)
    return {
        **dataset_service.to_wire(dataset, latest=version),
        "version": dataset_service.version_to_wire(version),
        "pack": pack_row.to_wire(),
    }
