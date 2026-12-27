"""Tenancy is the security boundary: every row hangs off an org, keys carry scopes."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from tracelab.core.errors import ApiError
from tracelab.tenancy.models import ApiKey, Organization, Project, Workspace
from tracelab.tenancy.service import (
    authenticate,
    bootstrap,
    create_api_key,
    hash_key,
    make_key,
    resolve_project,
)


def test_bootstrap_is_idempotent_and_creates_the_tree(session_factory) -> None:
    with session_factory() as session:
        first = bootstrap(session, api_key_plain="tl_live_boot")
        session.commit()
        second = bootstrap(session, api_key_plain="tl_live_boot")
        session.commit()
        assert first["orgId"] == second["orgId"]
        assert session.execute(select(Organization)).scalars().all()
        assert len(session.execute(select(Workspace)).scalars().all()) == 1
        assert len(session.execute(select(Project)).scalars().all()) == 1
        assert len(session.execute(select(ApiKey)).scalars().all()) == 1


def test_bootstrap_returns_the_plaintext_only_once(session_factory) -> None:
    with session_factory() as session:
        created = bootstrap(session, api_key_plain=None)
        session.commit()
        plain = created["apiKey"]
        assert isinstance(plain, str) and plain.startswith("tl_live_")
        again = bootstrap(session, api_key_plain=None)
        assert again["apiKey"] is None, "an existing key is never re-issued in plaintext"


def test_only_the_hash_is_stored(session_factory) -> None:
    with session_factory() as session:
        created = bootstrap(session, api_key_plain="tl_live_hash")
        session.commit()
        key = session.execute(select(ApiKey)).scalar_one()
        assert key.key_hash == hash_key("tl_live_hash")
        assert "tl_live_hash" not in repr(key.key_hash)
        assert created["orgId"] == key.org_id


def test_authentication_rejects_unknown_and_revoked_keys(session_factory) -> None:
    with session_factory() as session:
        bootstrap(session, api_key_plain="tl_live_live")
        session.commit()
        principal = authenticate(session, "tl_live_live")
        assert principal.actor_type == "api_key"

        with pytest.raises(ApiError) as wrong:
            authenticate(session, "tl_live_wrong")
        assert wrong.value.code == "unauthorized"

        with pytest.raises(ApiError):
            authenticate(session, "")

        key = session.execute(select(ApiKey)).scalar_one()
        key.revoked_at = key.created_at
        session.commit()
        with pytest.raises(ApiError):
            authenticate(session, "tl_live_live")


def test_scopes_are_enforced_not_advisory(session_factory) -> None:
    with session_factory() as session:
        created = bootstrap(session, api_key_plain="tl_live_scope")
        session.commit()
        org_id = str(created["orgId"])
        read_only, plain = create_api_key(session, org_id, "ci", scopes=("read",))
        session.commit()
        principal = authenticate(session, plain)
        principal.require("read")
        with pytest.raises(ApiError) as denied:
            principal.require("write")
        assert denied.value.code == "forbidden"
        assert denied.value.status == 403
        assert read_only.scopes == ["read"]


def test_admin_scope_implies_everything(session_factory) -> None:
    with session_factory() as session:
        created = bootstrap(session, api_key_plain="tl_live_admin")
        session.commit()
        _, plain = create_api_key(session, str(created["orgId"]), "root", scopes=("admin",))
        session.commit()
        authenticate(session, plain).require("write")


def test_generated_keys_are_unique_and_prefixed() -> None:
    keys = {make_key()[0] for _ in range(50)}
    assert len(keys) == 50
    assert all(key.startswith("tl_live_") for key in keys)


def test_resolve_project_refuses_another_org_project(session_factory) -> None:
    with session_factory() as session:
        created = bootstrap(session, api_key_plain="tl_live_proj")
        session.commit()
        principal = authenticate(session, "tl_live_proj")
        project = resolve_project(session, principal, None)
        assert project.id == created["projectId"]

        stranger = Organization(id="org_01JABCDEFGHJKMNPQRSTVWXYZ0", name="other", slug="other2")
        session.add(stranger)
        session.flush()
        other_workspace = Workspace(
            id="wsp_01JABCDEFGHJKMNPQRSTVWXYZ2",
            org_id=stranger.id,
            slug="default",
            name="Default",
            is_default=True,
        )
        session.add(other_workspace)
        session.flush()
        foreign = Project(
            id="prj_01JABCDEFGHJKMNPQRSTVWXYZ1",
            org_id=stranger.id,
            workspace_id=other_workspace.id,
            name="foreign",
            slug="foreign",
        )
        session.add(foreign)
        session.commit()

        with pytest.raises(ApiError) as denied:
            resolve_project(session, principal, foreign.id)
        assert denied.value.code == "not_found", "cross-tenant access looks like a 404, not a 403"
