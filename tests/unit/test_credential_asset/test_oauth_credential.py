"""A connection is never a Credential: what needs one names it (a source's driver, an agent, the project's own
``flow.json``), and setup lists it from those needs. A ``credential.json`` that keeps a sign-in as a Credential
(``kind: oauth``, from before) is refused, and one Rewrite moves it out.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from flow_sdk.schema.data_spec.credential_spec import CredentialSpec

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


def test_a_sign_in_kept_as_a_credential_is_a_load_error():
    with pytest.raises(ValueError, match="keeps a sign-in as a Credential"):
        CredentialSpec.model_validate({"schema": 2, "name": "google", "kind": "oauth", "provider": "google"})


def _signin_file(project, name: str, **more) -> Path:
    file = Path(project.fs_storage_mount_path) / "agentic-assets" / "credential" / name / "credential.json"
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps({"schema": 2, "name": name, "kind": "oauth", "provider": "slack", **more}))
    return file


@pytest.mark.asyncio
async def test_rewrite_moves_the_projects_own_sign_in_into_its_flow_json_and_a_derived_one_just_goes(project):
    from flow_sdk.assets import flow_json
    from flow_sdk.builtin import credential_service

    own = _signin_file(project, "chat", scopes=["chat:write"], needed_for="Posts to the team channel.")
    derived = _signin_file(project, "slack", derived=True)
    refused = {r.name: r for r in await credential_service.refused_files(project)}
    assert set(refused) == {"chat", "slack"} and refused["chat"].signin
    assert "flow credentials rewrite chat" in refused["chat"].reason

    await credential_service.rewrite_file("chat", str(project.id))
    await credential_service.rewrite_file("slack", str(project.id))

    assert not own.parent.exists() and not derived.parent.exists()
    assert await credential_service.refused_files(project) == []
    (name, need), = flow_json.read(Path(project.fs_storage_mount_path)).declared().items()
    assert (name, need.connection.provider, need.connection.scopes, need.why) == (
        "chat", "slack", ["chat:write"], "Posts to the team channel.")


# ── declared by the project, its status read from the connection ─────────────

DRIVE = "https://www.googleapis.com/auth/drive.readonly"
GCS = "https://www.googleapis.com/auth/devstorage.read_only"


def _grants(monkeypatch, state=None, missing=()):
    """The connection list says ``state`` for google (None: no row), its grant covering all but ``missing``."""
    from flow_sdk.core.connections import specs
    from flow_sdk.schema.data_spec.connection_spec import ConnectionKind, ConnectionSpec

    async def listed():
        if state is None:
            return []
        return [ConnectionSpec(provider="google", display_name="Google", kind=ConnectionKind.OAUTH, state=state,
                               connected=state.value == "connected",
                               scopes=[s for s in (DRIVE, GCS) if s not in missing])]

    monkeypatch.setattr(specs, "_list_connection_specs_local", listed)


@pytest.mark.asyncio
async def test_creating_a_source_declares_no_credential_and_setup_still_lists_its_connection(project):
    from flow_sdk.builtin import project_setup
    from flow_sdk.builtin.credential_resolver import credentials_in_scope
    from flow_sdk.builtin.data_source import DataSource

    source = DataSource(name="drive", provider="gdrive", project_id=str(project.id), read_only=True,
                        config={})
    await source.save()

    assert not [spec for spec, scope in await credentials_in_scope(project) if scope.project_id and spec.is_oauth]
    (google,) = [r for r in await project_setup.collect_requirements(project) if r.name == "google"]
    assert google.credential_kind == "oauth" and DRIVE in google.scopes


@pytest.mark.asyncio
async def test_a_connection_a_source_outside_the_project_needs_is_skipped_locally_only(project, monkeypatch):
    from flow_sdk.builtin import project_setup
    from flow_sdk.builtin.data_source import DataSource

    rows = [DataSource(name="drive", provider="gdrive")]

    async def of_project(_project):
        return rows

    monkeypatch.setattr(project_setup, "project_sources", of_project)
    _grants(monkeypatch, None)

    (google,) = [r for r in await project_setup.collect_requirements(project) if r.name == "google"]
    assert google.is_oauth and [r.name for r in google.roots] == ["drive"]
    assert not google.can_skip_always and "'drive' is not declared" in google.why_not_always
    with pytest.raises(project_setup.SkipRefused, match="not declared"):
        await project_setup.skip_requirement(project, google.typeid, scope="always")

    await project_setup.skip_requirement(project, google.typeid, scope="local")
    readiness = await project_setup.readiness_of(project)
    assert [r.name for r in readiness.skipped] == ["google"] and "google" not in [r.name for r in readiness.to_do]


@pytest.mark.asyncio
async def test_a_missing_dependency_is_skipped_on_the_project_row(project, monkeypatch):
    from flow_sdk.builtin import project_setup
    from flow_sdk.builtin.project import Project
    from flow_sdk.schema.data_spec.flow_json_spec import DependencyState

    async def deps(self, **_kw):
        return [DependencyState(name="shared-lib", source="git+https://example.invalid/lib", state="missing")]

    monkeypatch.setattr(Project, "dependencies", deps)
    (dep,) = [r for r in await project_setup.collect_requirements(project) if r.kind == "dependency"]
    assert dep.typeid == str(project.typeid) and dep.required

    await project_setup.skip_requirement(project, dep.typeid, scope="local", name="shared-lib")

    stored = await Project.get_by_id(str(project.id))
    assert "shared-lib" in stored.setup_skipped
    readiness = await project_setup.readiness_of(project)
    assert [r.name for r in readiness.skipped] == ["shared-lib"] and readiness.to_do == []
