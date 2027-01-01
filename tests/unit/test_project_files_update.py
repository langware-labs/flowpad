"""A project's files between this computer and its hub repository: what the project asks of the sync, and answers."""

import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from flow_sdk.assets import hub_repo_sync
from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError
from flow_sdk.builtin.project import Project
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin

ORIGIN = HubRepoOrigin(repo="git_repo-1a2b3c4d-1111-4111-8111-111111111111", rel_path=".")


@pytest.fixture
async def project(tmp_path, monkeypatch):
    folder = tmp_path / "project"
    folder.mkdir()

    async def _followed(self):
        return ORIGIN

    async def _call(*_, **__):
        return {"repo": ORIGIN.repo}

    monkeypatch.setattr(Project, "followed_repo", _followed)
    monkeypatch.setattr(Project, "_hub_mirror", staticmethod(lambda *_: SimpleNamespace()))
    monkeypatch.setattr(HubProxy, "call", _call)
    project = Project(name=tmp_path.name, fs_storage_mount_path=str(folder))
    await project.save()
    return project


async def test_opening_a_shared_asset_waits_for_the_update_that_already_runs(project, monkeypatch):
    began, indexed, steps = asyncio.Event(), asyncio.Event(), []

    async def _update(**_):
        steps.append("update")
        began.set()
        return SimpleNamespace(waiting=[]) if len(steps) == 1 else None

    async def _home(self, *_):
        await indexed.wait()
        steps.append("indexed")

    monkeypatch.setattr(hub_repo_sync, "update_folder_from_hub", _update)
    monkeypatch.setattr(Project, "_files_came_home", _home)
    Project.schedule_files_update(str(project.id))
    await began.wait()
    asked = asyncio.create_task(project.update_files_action())
    await asyncio.sleep(0)
    assert not asked.done()
    indexed.set()

    assert (await asked).data == {"updated": False}
    assert steps == ["update", "indexed", "update"]


async def test_an_update_that_failed_is_said_and_the_next_one_still_runs(project, monkeypatch):
    done, rounds = asyncio.Event(), []

    async def _update(**_):
        rounds.append(1)
        if len(rounds) == 1:
            Project.schedule_files_update(str(project.id))  # announced while this one runs
            await asyncio.sleep(0)
            raise AssetPublishError(AssetPublishCode.HUB_PUBLISH_FAILED, "offline")
        done.set()

    monkeypatch.setattr(hub_repo_sync, "update_folder_from_hub", _update)
    Project.schedule_files_update(str(project.id))
    await done.wait()

    rounds.clear()
    refused = await project.update_files_action()
    assert (refused.status_code, refused.data["code"]) == (502, "hub_publish_failed")


@pytest.mark.parametrize("path", [None, "/nowhere/at/all"])
async def test_a_project_with_no_folder_here_publishes_nothing(project, path, monkeypatch):
    async def _never(**_):
        raise AssertionError("published a folder that is not the project's")

    monkeypatch.setattr(hub_repo_sync, "sync_project_with_hub", _never)
    project.fs_storage_mount_path = path
    with pytest.raises(AssetPublishError) as refused:
        await project.publish_files_to_hub()
    assert refused.value.code is AssetPublishCode.NO_FOLDER


async def test_a_publish_stands_when_the_projects_own_remote_refuses_the_merge(project, tmp_path, monkeypatch):
    folder, remote = project.fs_storage_mount_path, tmp_path / "remote.git"

    def git(*args):
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@x", *args], cwd=folder, check=True)

    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    git("init", "-q", "-b", "main")
    git("remote", "add", "origin", str(remote))
    git("commit", "-q", "--allow-empty", "-m", "first")
    git("push", "-qu", "origin", "main")
    hook = remote / "hooks" / "update"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)

    async def _merged(**_):
        git("commit", "-q", "--allow-empty", "-m", "what others published")
        return hub_repo_sync.HubProjectSync("head", [])

    monkeypatch.setattr(hub_repo_sync, "sync_project_with_hub", _merged)
    monkeypatch.setattr(hub_repo_sync, "remember_project", lambda *_, **__: None)
    assert await project.publish_files_to_hub() == ORIGIN
