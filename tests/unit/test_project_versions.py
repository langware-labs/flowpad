"""The versions a machine keeps of a deployed project: saved, switched to, and gone back to. Real git, no network."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from flow_sdk.core.compute import project_versions as store

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

PROJECT = "7b0f6c1e-3d2a-4f5b-9c8d-1e2f3a4b5c6d"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        # No upkeep of its own in the background: it writes to ``.git`` while a test copies the folder.
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "maintenance.auto=false", *args],
        cwd=cwd, check=True, capture_output=True,
    )


def _commit(repo: Path, **files: str) -> None:
    for name, text in files.items():
        (repo / f"{name}.md").write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """``(project folder, release)``: a machine running the first delivery, and what saves the next one on it."""
    monkeypatch.setattr(store, "versions_root", lambda pid: tmp_path / "versions" / pid)
    upstream, project = tmp_path / "upstream", tmp_path / "project"
    upstream.mkdir()
    _git(upstream, "init", "-q", "-b", "main")
    _commit(upstream, agent="one")

    shutil.copytree(upstream, project)

    def release(**files: str):
        _commit(upstream, **files)
        tree = Path(shutil.copytree(upstream, tmp_path / "staged"))
        saved = store.save_delivered(PROJECT, tree, project)
        shutil.rmtree(tree)
        return saved

    return project, release


def test_a_delivered_version_is_kept_and_changes_nothing_until_the_switch(machine):
    project, release = machine
    saved = release(agent="two")

    assert saved.number == 2 and store.running(PROJECT).number == 1
    assert (project / "agent.md").read_text() == "one"

    store.switch_to(PROJECT, 2, project)
    assert (project / "agent.md").read_text() == "two"
    assert store.running(PROJECT).number == 2


def test_going_back_returns_the_old_files_and_drops_what_the_new_version_added(machine):
    project, release = machine
    release(agent="two", added="new")
    (project / "agent.md").write_text("one, edited here")
    store.switch_to(PROJECT, 2, project)

    store.switch_to(PROJECT, 1, project)

    assert (project / "agent.md").read_text() == "one, edited here"
    assert not (project / "added.md").exists()


def test_what_the_agent_wrote_is_left_alone_by_a_switch_and_by_going_back(machine):
    project, release = machine
    release(agent="two")
    (project / "data.log").write_text("before")
    store.switch_to(PROJECT, 2, project)
    (project / "data.log").write_text("after")

    store.switch_to(PROJECT, 1, project)

    assert (project / "data.log").read_text() == "after"


def test_only_the_newest_versions_stay_and_the_running_one_always_does(machine):
    project, release = machine
    for n in range(store.KEPT + 2):
        release(agent=f"release {n}")

    numbers = [v.number for v in store.versions(PROJECT)]
    assert len(numbers) == store.KEPT
    assert numbers[0] == 1 and numbers[-1] == store.KEPT + 3
    with pytest.raises(LookupError):
        store.switch_to(PROJECT, 2, project)


def test_a_switch_cut_short_is_undone_by_going_back(machine, monkeypatch):
    project, release = machine
    release(agent="two")
    lay = store._lay

    def _dies(_tree, folder):
        (folder / "agent.md").write_text("half")
        raise OSError("disk")

    monkeypatch.setattr(store, "_lay", _dies)
    with pytest.raises(OSError):
        store.switch_to(PROJECT, 2, project)
    monkeypatch.setattr(store, "_lay", lay)

    store.switch_to(PROJECT, 1, project)
    assert (project / "agent.md").read_text() == "one"
    store.switch_to(PROJECT, 2, project)
    assert (project / "agent.md").read_text() == "two", "the half-laid files never reached version 2's zip"


def test_the_commit_already_running_is_not_kept_twice(machine, tmp_path):
    project, _release = machine
    same = store.save_delivered(PROJECT, tmp_path / "upstream", project)
    assert (same.number, same.state) == (1, "running") and len(store.versions(PROJECT)) == 1


def test_a_folder_without_git_is_refused_and_untouched(machine):
    project, release = machine
    shutil.rmtree(project / ".git")
    with pytest.raises(ValueError, match="not a git checkout"):
        release(agent="two")
    assert store.versions(PROJECT) == [] and (project / "agent.md").read_text() == "one"


def test_what_the_agent_wrote_where_a_version_has_its_own_file_comes_back_with_the_version_before(machine):
    project, release = machine
    (project / "notes.md").write_text("the agent's")
    (project / "יומן").mkdir()
    (project / "יומן" / "a.md").write_text("the agent's too")
    release(notes="the release's", **{"יומן": "x"})
    store.switch_to(PROJECT, 2, project)
    assert (project / "notes.md").read_text() == "the release's"

    store.switch_to(PROJECT, 1, project)

    assert (project / "notes.md").read_text() == "the agent's"
    (project / "notes.md").write_text("newer")
    store.switch_to(PROJECT, 1, project)  # asked again: what is newer stays
    assert (project / "notes.md").read_text() == "newer"
    assert (project / "יומן" / "a.md").read_text() == "the agent's too"


def test_a_version_that_could_not_be_written_leaves_nothing_behind(machine, tmp_path, monkeypatch):
    project, release = machine
    release(agent="two")

    def _full(*_a):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_zip_tree", _full)
        with pytest.raises(OSError):
            release(agent="three")
    shutil.rmtree(tmp_path / "staged")
    assert release(agent="four").number == 3
    assert sorted(p.name for p in store.versions_root(PROJECT).iterdir()) == ["v1", "v2", "v3"]


def test_a_refresh_of_a_versioned_project_is_its_next_version(machine, tmp_path):
    project, release = machine
    release(agent="two")
    _commit(tmp_path / "upstream", agent="three")

    commit = store.refresh(PROJECT, tmp_path / "upstream", project)

    now = store.running(PROJECT)
    assert (now.number, now.commit) == (3, commit) and (project / "agent.md").read_text() == "three"
