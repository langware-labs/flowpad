"""A project folder that IS a git checkout publishes its own history, never a copy.

The hub remote and the project's own remote ("GitHub") are local bare
repositories; the checkout, the mirror and every git decision are real.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError, GitAuthor
from flow_sdk.assets.hub_repo_sync import (
    HubRepoMirror,
    git_source_state,
    push_failure,
    sync_asset_with_hub,
    sync_project_with_hub,
)
from flow_sdk.builtin.faas.git_repo import GitRepo

AUTHOR = GitAuthor(name="Alice", email="alice@example.com", typeid="user-alice")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=a", "-c", "user.email=a@x", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


def _bare(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(path)], check=True)
    return path


@pytest.fixture
def world(tmp_path: Path):
    hub = _bare(tmp_path / "hub.git")
    project = tmp_path / "project"
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    (project / "README.md").write_text("hello\n")
    (project / ".gitignore").write_text("node_modules/\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-qm", "first")
    mirror = HubRepoMirror(
        root=tmp_path / "mirror", clone_url=str(hub), branch="main", token="hub-token", open_repo=GitRepo.local
    )
    return hub, project, mirror


async def _publish(mirror, project):
    return (
        await sync_project_with_hub(mirror=mirror, checkout=project, author=AUTHOR, project_typeid="project-1")
    ).head_commit


async def test_without_a_remote_the_hub_gets_the_persons_own_commits(world):
    hub, project, mirror = world

    head = await _publish(mirror, project)

    assert head == _git(project, "rev-parse", "HEAD")
    assert _git(hub, "rev-parse", "main") == head, "the hub branch IS the person's commit, not a snapshot of it"
    (project / "README.md").write_text("hello again\n")
    _git(project, "commit", "-qam", "second")
    assert await _publish(mirror, project) == _git(hub, "rev-parse", "main") == _git(project, "rev-parse", "HEAD")
    assert _git(hub, "log", "--format=%s", "main").splitlines() == ["second", "first"]


async def test_uncommitted_work_is_refused_with_what_to_do(world):
    hub, project, mirror = world
    (project / "README.md").write_text("edited\n")
    (project / "new.txt").write_text("new\n")
    (project / "node_modules").mkdir()
    (project / "node_modules" / "x.js").write_text("ignored\n")
    (project / ".env").write_text("SECRET=1\n")

    with pytest.raises(AssetPublishError) as raised:
        await _publish(mirror, project)

    assert raised.value.code is AssetPublishCode.NOT_COMMITTED
    # Ignored files and secrets never travel, so they never block either.
    assert str(raised.value) == "2 changes not committed — commit, then deploy"
    assert sorted(raised.value.data["uncommitted"]) == ["README.md", "new.txt"]
    assert _git(hub, "branch", "--list") == "", "nothing reached the hub"


async def test_with_a_remote_only_a_pushed_commit_deploys(world, tmp_path):
    hub, project, mirror = world
    github = _bare(tmp_path / "github.git")
    _git(project, "remote", "add", "origin", str(github))
    (project / "README.md").write_text("two\n")
    _git(project, "commit", "-qam", "second")

    with pytest.raises(AssetPublishError) as raised:
        await _publish(mirror, project)
    assert raised.value.code is AssetPublishCode.NOT_PUSHED
    assert str(raised.value) == "2 commits not pushed — push, then deploy"

    _git(project, "push", "-q", "origin", "main")
    head = await _publish(mirror, project)
    assert head == _git(github, "rev-parse", "main") == _git(hub, "rev-parse", "main")

    (project / "README.md").write_text("dirty\n")
    with pytest.raises(AssetPublishError) as raised:
        await _publish(mirror, project)
    assert str(raised.value) == "1 change not committed — commit and push, then deploy"


async def test_old_snapshot_commits_are_replaced_and_a_hub_edit_is_merged(world, tmp_path):
    hub, project, mirror = world
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(hub), str(other))
    (other / "snap.txt").write_text("snapshot\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", "Publish FlowPad project p\n\nFlowPad-Project: project-1")
    _git(other, "push", "-q", "origin", "HEAD:main")

    head = await _publish(mirror, project)
    assert _git(hub, "rev-parse", "main") == head == _git(project, "rev-parse", "HEAD")

    _git(other, "fetch", "-q", "origin")
    _git(other, "reset", "-q", "--hard", "origin/main")
    (other / "hub.txt").write_text("edited on the hub\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", "edited on the hub")
    _git(other, "push", "-q", "origin", "HEAD:main")
    (project / "README.md").write_text("diverged\n")
    _git(project, "commit", "-qam", "diverged")

    assert await _publish(mirror, project) == _git(hub, "rev-parse", "main") == _git(project, "rev-parse", "HEAD")
    assert _git(hub, "show", "main:README.md") == "diverged"
    assert (project / "hub.txt").read_text() == "edited on the hub\n"


async def test_a_push_the_hub_refuses_says_why_and_is_not_called_a_conflict(world):
    hub, project, mirror = world
    hook = hub / "hooks" / "update"
    hook.write_text("#!/bin/sh\necho no workflow files here\nexit 1\n")
    hook.chmod(0o755)

    with pytest.raises(AssetPublishError) as raised:
        await _publish(mirror, project)

    assert raised.value.code is AssetPublishCode.HUB_REJECTED
    assert str(raised.value) == "The hub refused the project's files: hook declined"
    assert "no workflow files here" in raised.value.data["detail"]


async def test_a_hub_that_moves_during_the_push_is_a_conflict(world, tmp_path, monkeypatch):
    hub, project, mirror = world
    synced = mirror.sync

    async def sync_then_the_hub_moves():
        await synced()
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(hub), str(other))
        _git(other, "commit", "-qm", "someone else", "--allow-empty")
        _git(other, "push", "-q", "origin", "HEAD:main")

    monkeypatch.setattr(mirror, "sync", sync_then_the_hub_moves)

    with pytest.raises(AssetPublishError) as raised:
        await _publish(mirror, project)

    assert raised.value.code is AssetPublishCode.ASSET_CONFLICT
    assert _git(hub, "log", "-1", "--format=%s", "main") == "someone else"


@pytest.mark.parametrize(
    ("detail", "code", "message"),
    [
        (
            " ! [remote rejected] 1a2b3c -> main (refusing to allow a GitHub App to create or update workflow "
            "`.github/workflows/ci.yml` without `workflows` permission)\nerror: failed to push some refs to 'https://hub'",
            AssetPublishCode.HUB_REJECTED,
            "The hub refused the project's files: refusing to allow a GitHub App to create or update workflow "
            "`.github/workflows/ci.yml` without `workflows` permission",
        ),
        (
            " ! [remote rejected] 1a2b3c -> main (cannot lock ref 'refs/heads/main': is at 1 but expected 2)",
            AssetPublishCode.ASSET_CONFLICT,
            "The project repository moved while publishing; publish again",
        ),
        (
            "fatal: unable to access 'https://hub/': Could not resolve host: hub",
            AssetPublishCode.HUB_PUBLISH_FAILED,
            "The upload to the hub failed: fatal: unable to access 'https://hub/': Could not resolve host: hub",
        ),
    ],
)
def test_push_failure_reads_what_git_said(detail, code, message):
    failure = push_failure(detail)
    assert (failure.code, str(failure)) == (code, message)


async def test_after_the_history_push_an_unchanged_asset_pushes_nothing(world):
    hub, project, mirror = world
    agent = project / "agentic-assets" / "agent" / "q"
    agent.mkdir(parents=True)
    (agent / "agent.json").write_text("{}\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-qm", "agent")
    head = await _publish(mirror, project)

    synced = await sync_asset_with_hub(
        mirror=mirror,
        asset_root=agent,
        rel_path="agentic-assets/agent/q",
        is_file=False,
        last_tree=None,
        author=AUTHOR,
        asset_typeid="agent-1",
    )

    assert synced.pushed is False
    assert _git(hub, "rev-parse", "main") == head, "the deploy runs the person's commit"


async def test_a_folder_that_is_not_a_checkout_keeps_its_ignored_trees_home(tmp_path):
    """A4: an agent webapp's ``node_modules`` in a plain project folder was copied file by file into
    the mirror (``ignored_under`` answers nothing outside a work tree) — minutes on a real one."""
    _bare(tmp_path / "hub.git")
    project = tmp_path / "project"
    agent = project / "agentic-assets" / "agent" / "q"
    (agent / "webapp" / "node_modules" / "pkg").mkdir(parents=True)
    (agent / "webapp" / "node_modules" / "pkg" / "index.js").write_text("x\n")
    (agent / "agent.json").write_text("{}\n")
    (project / ".gitignore").write_text("node_modules/\n")
    mirror = HubRepoMirror(root=tmp_path / "mirror", clone_url=str(tmp_path / "hub.git"), branch="main", token="t")
    assert git_source_state(project) is None

    await sync_asset_with_hub(
        mirror=mirror,
        asset_root=agent,
        rel_path="agentic-assets/agent/q",
        is_file=False,
        last_tree=None,
        author=AUTHOR,
        asset_typeid="agent-1",
    )

    assert (mirror.root / "agentic-assets/agent/q/agent.json").exists()
    assert not (mirror.root / "agentic-assets/agent/q/webapp/node_modules").exists()


async def test_a_hub_repo_wiped_under_a_used_mirror_takes_the_history_again(world):
    """A release replaced the hub's disk: the repo is re-created empty while this mirror still
    holds the old branch. The mirror must start unborn, not lease against a commit the hub lost."""
    hub, project, mirror = world
    await _publish(mirror, project)
    shutil.rmtree(hub)
    _bare(hub)
    (project / "README.md").write_text("after the wipe\n")
    _git(project, "commit", "-qam", "second")

    assert await _publish(mirror, project) == _git(hub, "rev-parse", "main") == _git(project, "rev-parse", "HEAD")


@pytest.fixture
async def checkout(world, tmp_path: Path):
    """The world's project as a ``Project``, with a remote of its own."""
    from flow_sdk.builtin.project import Project

    _, folder, mirror = world
    remote = _bare(tmp_path / "remote.git")
    _git(folder, "config", "user.name", "a")
    _git(folder, "config", "user.email", "a@x")
    _git(folder, "remote", "add", "origin", str(remote))
    _git(folder, "push", "-qu", "origin", "main")
    project = Project(name=tmp_path.name, fs_storage_mount_path=str(folder))
    await project.save()
    return project, folder, remote, mirror


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.deploy_commits_no_secrets.rules: FAILING? read this tag's rules before
#       changing what a deploy commits or how git status is read
# flowpad:endcapsule tag
async def test_a_deploy_that_commits_takes_every_change_but_the_secrets(checkout):
    project, folder, remote, mirror = checkout
    assert await project.has_work_to_push() is False
    (folder / "README.md").rename(folder / "INTRO.md")
    (folder / "תשובות").mkdir()
    (folder / "תשובות" / "שלום.md").write_text("hi\n")
    (folder / "תשובות" / ".env").write_text("KEY=1\n")
    assert await project.has_work_to_push() is True

    await project.commit_and_push()

    assert _git(remote, "rev-parse", "main") == _git(folder, "rev-parse", "HEAD")
    listed = _git(folder, "-c", "core.quotepath=off", "ls-files").splitlines()
    assert sorted(listed) == [".gitignore", "INTRO.md", "תשובות/שלום.md"], "an .env never travels"
    assert await project.has_work_to_push() is False
    await _publish(mirror, folder)


async def test_staged_renames_and_removals_are_committed_and_a_removed_secret_stays_out(checkout):
    project, folder, remote, _ = checkout
    (folder / "secret.json").write_text("{}\n")
    (folder / "old.md").write_text("old\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "more")
    _git(folder, "mv", "README.md", "INTRO.md")
    _git(folder, "rm", "-q", "old.md")
    _git(folder, "rm", "-q", "--cached", "secret.json")
    (folder / ".gitignore").write_text("node_modules/\nsecret.json\n")

    await project.commit_and_push()

    assert _git(remote, "ls-tree", "--name-only", "main").splitlines() == [".gitignore", "INTRO.md"]
    assert (folder / "secret.json").exists()
    assert await project.has_work_to_push() is False


async def test_a_new_folder_holding_only_an_env_file_holds_nothing_back(checkout):
    project, folder, _, mirror = checkout
    (folder / "conf").mkdir()
    (folder / "conf" / ".env").write_text("KEY=1\n")
    assert await project.has_work_to_push() is False
    await _publish(mirror, folder)


async def test_a_repository_inside_the_project_is_named_not_committed_as_an_empty_link(checkout):
    project, folder, remote, _ = checkout
    before = _git(remote, "rev-parse", "main")
    (folder / "vendor").mkdir()
    _git(folder / "vendor", "init", "-q")
    (folder / "vendor" / "a.md").write_text("a\n")
    with pytest.raises(AssetPublishError, match="vendor/ has a git repository of its own"):
        await project.commit_and_push()
    assert _git(remote, "rev-parse", "main") == before


async def test_a_push_that_fails_stops_with_gits_reason(checkout):
    project, folder, remote, _ = checkout
    (folder / "README.md").write_text("edited\n")
    shutil.rmtree(remote)
    with pytest.raises(AssetPublishError, match="Could not commit and push your changes") as refused:
        await project.commit_and_push()
    assert refused.value.code is AssetPublishCode.NOT_PUSHED


async def test_the_commit_step_leads_the_deploy_only_when_asked_and_stops_it(checkout, monkeypatch):
    from flow_sdk.activity import monitor
    from flow_sdk.builtin import agent_cloud_deploy

    project, folder, remote, _ = checkout
    (folder / "README.md").write_text("edited\n")
    ran, ended = [], []
    publish = agent_cloud_deploy.DeployStep("publish", "Publish", lambda _: _ran(ran), inline=True)
    monkeypatch.setattr(agent_cloud_deploy, "DEPLOYMENT_STEPS", [publish])
    shutil.rmtree(remote)
    stop = monitor.subscribe(lambda root, _: ended.append(root.spec()) if root.is_terminal else None)
    try:
        with pytest.raises(AssetPublishError, match="Could not commit and push"):
            await agent_cloud_deploy.run_deployment_steps(project, project.typeid, commit_changes=True)
    finally:
        stop()
    assert [(step.name, step.state) for step in ended[-1].children] == [
        ("commit", "failed"),
        ("publish", "interrupted"),
    ]
    assert ran == []


async def _ran(log: list[str]) -> None:
    log.append("publish")
