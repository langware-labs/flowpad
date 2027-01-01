"""A non-prod instance writes and finds its user-scope repo assets under its own
``user_asset_root`` — never in prod's ``~/agentic-assets`` — while harness assets
(``~/.claude/skills``) stay in the shared home."""
from __future__ import annotations

import dataclasses

import pytest

from flow_sdk.assets.placement import Scope
from flow_sdk.builtin.asset_placement import resolve_destination
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer.functions.repo_assets import repo_assets_fn
from flow_sdk.fs_store.indexer.index_function import IndexerOptions
from flow_sdk.fs_store.record_types import RecordType


@pytest.fixture
def own_root(tmp_path, monkeypatch):
    from flow_sdk.instance_settings import get_instance_settings

    settings = dataclasses.replace(get_instance_settings(), user_home=tmp_path / "home",
                                   user_asset_home=tmp_path / "own")
    monkeypatch.setattr("flow_sdk.instance_settings.get_instance_settings", lambda: settings)
    return settings


def test_user_scope_repo_asset_lands_in_the_instance_root(own_root):
    spec = resolve_destination("spec", Scope.USER, default_worker="claude")
    skill = resolve_destination("skill", Scope.USER, default_worker="claude")

    assert spec == own_root.user_asset_root / "agentic-assets" / "spec"
    assert skill == own_root.user_home / ".claude" / "skills"


def test_the_user_home_walk_finds_the_instance_root(own_root):
    folder = own_root.user_asset_root / "agentic-assets" / "spec" / "mine"
    folder.mkdir(parents=True)
    (folder / "spec.md").write_text("---\ntitle: mine\nspec_type: plan\n---\n\nbody\n")
    own_root.user_home.mkdir()

    refs = repo_assets_fn([FSRef(own_root.user_home, record_type=RecordType.USER_HOME_FOLDER)], IndexerOptions())

    assert [ref._path for ref in refs] == [folder]


@pytest.mark.asyncio
async def test_a_key_stored_on_an_instance_never_replaces_the_persons(own_root):
    """A test instance's `flow credentials set` wrote ~/.env.local: a test bot's key replaced the real app's.
    The instance has no folder of its own yet, as a new one has not."""
    from flow_sdk.builtin.credential_store import user_scope
    from flow_sdk.secrets import SecretStore

    async def read() -> dict[str, str]:
        held = await SecretStore.from_ref(user_scope().env_file_ref()).load(["SHARED", "ONLY_THEIRS"])
        return {name: value.get_secret_value() for name, value in held.items()}

    own_root.user_home.mkdir()
    theirs = own_root.user_home / ".env.local"
    theirs.write_text("SHARED=theirs\nONLY_THEIRS=kept\n")

    assert await read() == {"SHARED": "theirs", "ONLY_THEIRS": "kept"}, "an instance with no file of its own"

    await SecretStore.from_ref(user_scope().env_file_ref()).save({"SHARED": "the test's"})

    assert await read() == {"SHARED": "the test's", "ONLY_THEIRS": "kept"}
    assert theirs.read_text() == "SHARED=theirs\nONLY_THEIRS=kept\n"
    assert user_scope().env_files()[1:] == [(theirs, "")], "read here, and declared by no project"
