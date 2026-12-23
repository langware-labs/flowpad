"""``flow_sdk/core/md_sync``: every way syncmd can be absent or fail is a state, never an exception."""

import json
from pathlib import Path

import pytest

from flow_sdk.builtin import project_dependencies
from flow_sdk.builtin.project import Project
from flow_sdk.core import md_sync
from flow_sdk.core.md_sync import projects_status, root_to_write
from flow_sdk.schema.data_spec.flow_json_spec import DependencyState, FlowDependency
from flow_sdk.schema.data_spec.md_sync_spec import MdSyncState
from flow_sdk.stream_inbox._locks import keyed_loop_lock
from tests.unit._project_names import unique_project_name

REPORT = {
    "groups": [
        {"name": "instructions", "type": "claude_md", "status": "diverged_resolved", "winner_path": "CLAUDE.md",
         "mounts": [{"path": "AGENTS.md", "action": "backup"}, {"path": "AGENTS.md", "action": "write"},
                    {"path": "CLAUDE.md", "action": "skip"}]},
        {"name": "slick", "type": "skill", "status": "in_sync", "mounts": []},
    ],
    "summary": {"written": 0},
    "unconfigured": [{"source": "cursor", "kind": "unsynced_copy", "paths": [".cursorrules"]}],
    "sources": ["claude"],
}


@pytest.fixture
def repo(tmp_path):
    (tmp_path / ".git").mkdir()
    return str(tmp_path)


def fake_syncmd(monkeypatch, *, version="syncmd 0.4.0", written=1, fail=""):
    """Stand in for the executable; returns the argument lists it was run with."""
    calls = []

    async def run(exe, *args):
        calls.append(args)
        if fail:
            return 2, "", fail
        if args[0] == "sync":
            return 0, json.dumps({"groups": [], "summary": {"written": written}}), ""
        return 0, json.dumps(REPORT) if args[0] == "plan" else "", ""

    async def version_of(exe):
        return version

    monkeypatch.setattr(md_sync, "_version_of", version_of)
    monkeypatch.setattr(md_sync.shutil, "which", lambda name: "/bin/syncmd")
    monkeypatch.setattr(md_sync, "_run", run)
    return calls


async def test_not_installed_is_a_state_with_the_install_command(repo, monkeypatch):
    monkeypatch.setattr(md_sync.shutil, "which", lambda name: None)
    answer = await md_sync.status(repo)
    assert (answer.state, answer.install_hint) == (MdSyncState.UNAVAILABLE, md_sync.INSTALL_HINT)


async def test_old_version_is_outdated_and_never_runs_a_plan(repo, monkeypatch):
    calls = fake_syncmd(monkeypatch, version="syncmd 0.1.0")
    answer = await md_sync.status(repo)
    assert (answer.state, answer.version) == (MdSyncState.OUTDATED, "0.1.0")
    assert calls == []


async def test_a_folder_outside_git_is_not_asked_about(tmp_path, monkeypatch):
    calls = fake_syncmd(monkeypatch)
    assert (await md_sync.status(str(tmp_path))).state == MdSyncState.NOT_A_REPO
    assert (await md_sync.status(None)).state == MdSyncState.NOT_A_REPO
    assert calls == []


async def test_report_becomes_stale_rows_and_unsynced_sources(repo, monkeypatch):
    fake_syncmd(monkeypatch)
    answer = await md_sync.status(repo)
    assert answer.state == MdSyncState.OK
    assert [(s.name, s.source, s.targets) for s in answer.stale] == [("instructions", "CLAUDE.md", ["AGENTS.md"])]
    assert [(u.source, u.paths) for u in answer.unsynced] == [("cursor", [".cursorrules"])]


async def test_a_stale_row_previews_its_change_and_the_active_sources_are_named(repo, monkeypatch):
    fake_syncmd(monkeypatch)
    (Path(repo) / "CLAUDE.md").write_text("# Rules v2\nsame\n")
    (Path(repo) / "AGENTS.md").write_text("# Old rules\nsame\n")
    answer = await md_sync.status(repo)
    assert answer.stale[0].preview == ["-# Old rules", "+# Rules v2"]
    assert answer.active == ["claude"]


async def test_one_group_is_synced_by_name(repo, monkeypatch):
    calls = fake_syncmd(monkeypatch)
    await md_sync.sync(repo, "instructions")
    assert ("sync", repo, "--backup=false", "--group", "instructions", "--json") in calls


async def test_sync_writes_without_backups_and_reports_what_it_wrote(repo, monkeypatch):
    calls = fake_syncmd(monkeypatch, written=7)
    answer = await md_sync.sync(repo)
    assert answer.written == 7
    assert ("sync", repo, "--backup=false", "--json") in calls


@pytest.mark.parametrize("verb", ["add", "delete"])
async def test_a_source_is_added_or_deleted_in_the_project(repo, monkeypatch, verb):
    calls = fake_syncmd(monkeypatch)
    assert (await md_sync.edit_source(repo, verb, "cursor")).state == MdSyncState.OK
    assert ("source", verb, "cursor", "--path", repo) in calls


async def test_a_failed_run_is_an_error_state(repo, monkeypatch):
    fake_syncmd(monkeypatch, fail="syncmd: boom")
    answer = await md_sync.status(repo)
    assert (answer.state, answer.detail) == (MdSyncState.ERROR, "syncmd: boom")


# ── the open project and the packages it uses ───────────────────────────────


def git_repo(root, deps=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / ".git").mkdir(exist_ok=True)
    if deps:
        (root / "flow.json").write_text(json.dumps(deps), encoding="utf-8")
    return str(root.resolve())


async def make_project(root):
    project = Project(name=unique_project_name(root.name), fs_storage_mount_path=str(root))
    await project.save()
    return project


def uses(monkeypatch, *folders):
    async def package_folders(project):
        return [(name, str(path)) for name, path in folders]

    monkeypatch.setattr(project_dependencies, "package_folders", package_folders)


async def test_a_real_package_and_a_this_device_package_come_after_the_project(tmp_path, monkeypatch):
    fake_syncmd(monkeypatch)
    here = git_repo(tmp_path / "pkg-local")
    pkg = git_repo(tmp_path / "pkg")
    a = git_repo(tmp_path / "a", {"dependencies": {"pkg": f"file:{pkg}", "gone": f"file:{tmp_path / 'gone'}"},
                                  "optionalDependencies": {"waits": f"file:{here}"}})
    project = await make_project(tmp_path / "a")
    # A resolve that is running (a clone can take minutes) is not waited for.
    async with keyed_loop_lock(project_dependencies._LOCKS, str(project.id)):
        answer = await projects_status(project)
    assert [(p.name, p.root, p.package) for p in answer.projects] == [(project.name, a, False), ("pkg", pkg, True)]

    project_dependencies.save_local_package(
        str(project.id), FlowDependency(name="mine", source=f"file:{here}", required=False, local=True))
    assert [p.name for p in (await projects_status(project)).projects] == [project.name, "pkg", "mine"]


async def test_an_id_that_names_one_asset_is_not_a_package(tmp_path, monkeypatch):
    project = await make_project(tmp_path / "a")

    async def resolved(*args, **kw):
        return [
            DependencyState(name="pkg", source="file:x", state="ready", local_path="/pkg"),
            DependencyState(name="a-skill", source="x", state="ready", local_path="/other",
                            typeid="skill-7d0fe73b-6143-407d-92f7-8829544ade9a"),
            DependencyState(name="gone", source="file:x", state="missing"),
        ]

    monkeypatch.setattr(project_dependencies, "_resolve", resolved)
    assert await project_dependencies.package_folders(project) == [("pkg", "/pkg")]


async def test_each_repository_is_listed_once(tmp_path, monkeypatch):
    fake_syncmd(monkeypatch)
    a, mono, deep = (git_repo(tmp_path / n) for n in ("a", "mono", "deep"))
    for sub in (tmp_path / "mono" / "x", tmp_path / "mono" / "y", tmp_path / "plain"):
        sub.mkdir()
    project = await make_project(tmp_path / "a")
    uses(monkeypatch, ("x", tmp_path / "mono" / "x"), ("y", tmp_path / "mono" / "y"), ("itself", a),
         ("no-git", tmp_path / "plain"), ("deep", deep))
    assert [(p.name, p.root) for p in (await projects_status(project)).projects[1:]] == [("x", mono), ("deep", deep)]


async def test_a_failing_package_or_package_list_leaves_the_project_answered(tmp_path, monkeypatch):
    fake_syncmd(monkeypatch)
    git_repo(tmp_path / "a")
    bad = git_repo(tmp_path / "bad")
    project = await make_project(tmp_path / "a")
    uses(monkeypatch, ("bad", bad))
    plan = md_sync.status

    async def status(root):
        if root == bad:
            raise OSError("unreadable")
        return await plan(root)

    monkeypatch.setattr(md_sync, "status", status)
    assert [p.status.state for p in (await projects_status(project)).projects] == [MdSyncState.OK, MdSyncState.ERROR]

    async def broken(project):
        raise RuntimeError("boom")

    monkeypatch.setattr(project_dependencies, "package_folders", broken)
    assert [p.status.state for p in (await projects_status(project)).projects] == [MdSyncState.OK]


async def test_a_write_goes_only_to_the_project_or_one_of_its_packages(tmp_path, monkeypatch):
    a, pkg, other = (git_repo(tmp_path / n) for n in ("a", "pkg", "other"))
    project = await make_project(tmp_path / "a")
    uses(monkeypatch, ("pkg", pkg))
    assert await root_to_write(project, "") == a
    assert await root_to_write(project, pkg) == pkg
    assert await root_to_write(project, other) is None
    assert await root_to_write(None, other) is None
