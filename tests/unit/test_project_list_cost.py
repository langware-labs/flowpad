"""What a project costs when nobody asked about it.

2026-12-13: an eval left 2,600 projects on one instance, one per temp folder a turn ran in.
Each turn then built every project to learn that its own folder had none, and building one
resolved its folder on the filesystem, so the event loop stalled for seconds at a time.

Counts, never milliseconds: a spy counts the projects built and the filesystem lookups made.
"""

import os

import pytest
import pytest_asyncio

import flow_sdk.fs_store.path_utils as path_utils
import flow_sdk.server.search_filters as search_filters
from flow_sdk.builtin.project import Project
from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver
from flow_sdk.fs_store.indexer.roots import load_project_mounts
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.server.routes.assets import _markdown_vaults

from .test_workspace_projects import project_db  # noqa: F401 -- fixture

PROJECTS = 25


@pytest_asyncio.fixture
async def projects(project_db, tmp_path, monkeypatch):  # noqa: F811
    # pytest's tmp_path is itself a temp folder. ``work`` stands for the user's own folders,
    # ``scratch`` for a temp one.
    monkeypatch.setattr(path_utils, "is_indexable_project_folder", lambda path: "/work/" in str(path))
    made = []
    for i in range(PROJECTS):
        folder = tmp_path / "work" / f"p{i}"
        folder.mkdir(parents=True)
        made.append(await Project(name=f"p{i}", fs_storage_mount_path=str(folder)).save())
    return made


@pytest.fixture
def built(monkeypatch):
    """The entity types built from database rows while the test runs."""
    seen: list[str] = []
    real = SQLiteDBDriver._schema_to_entity

    def spy(self, schema):
        seen.append(schema.type)
        return real(self, schema)

    monkeypatch.setattr(SQLiteDBDriver, "_schema_to_entity", spy)
    return seen


@pytest.fixture
def vaults_of_projects_only(monkeypatch):
    async def no_dependency_folders():
        return []

    monkeypatch.setattr(search_filters, "plain_dependency_roots", no_dependency_folders)


@pytest.mark.asyncio
async def test_looking_up_a_folder_builds_only_its_own_project(projects, built, tmp_path):
    assert await Project.find_by_cwd(str(tmp_path / "work" / "nobody-here")) is None
    assert built.count("project") == 0

    found = await Project.find_by_cwd(projects[7].fs_storage_mount_path)
    assert found.id == projects[7].id
    assert built.count("project") == 1


@pytest.mark.asyncio
async def test_the_folder_map_and_the_vault_list_build_no_project(projects, built, vaults_of_projects_only):

    mounts = dict(await load_project_mounts())
    vaults = await _markdown_vaults()

    assert built.count("project") == 0
    for project in projects:
        assert mounts[project.fs_storage_mount_path] == project.id
        assert any(v["project_id"] == project.id for v in vaults)


@pytest.mark.asyncio
async def test_a_temp_folder_is_a_project_that_is_not_listed_for_documents(projects, tmp_path, vaults_of_projects_only):
    scratch = tmp_path / "scratch" / "turn-1"
    scratch.mkdir(parents=True)

    minted = await Project(name="turn-1", fs_storage_mount_path=str(scratch)).save()

    assert (await Project.recover_by_path(str(scratch))).id == minted.id
    assert dict(await load_project_mounts())[minted.fs_storage_mount_path] == minted.id
    assert not any(v["project_id"] == minted.id for v in await _markdown_vaults())


@pytest.mark.asyncio
async def test_loading_projects_looks_nothing_up_on_disk(projects, tmp_path, monkeypatch):
    looked_up: list[str] = []
    real = os.lstat

    def spy(path, *args, **kwargs):
        looked_up.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", spy)
    loaded = await Project.get_all()
    assert len(loaded) == PROJECTS
    assert looked_up == []


@pytest.mark.asyncio
async def test_a_new_project_is_still_stored_under_its_resolved_folder(project_db, tmp_path):  # noqa: F811
    (tmp_path / "work" / "real").mkdir(parents=True)
    roundabout = tmp_path / "work" / "detour" / ".." / "real"

    saved = await Project(name="real", fs_storage_mount_path=str(roundabout)).save()

    stored = (await Project.get_all_rows(["fs_storage_mount_path"]))[0]["fs_storage_mount_path"]
    assert stored == saved.fs_storage_mount_path == canonical_posix_path(tmp_path / "work" / "real")
