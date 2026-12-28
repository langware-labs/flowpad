"""Two people publish the same project: nobody's published work is lost, and it reaches the other's folder.

The hub is a local bare repository at a hub-shaped address; both folders, both mirrors and git are real."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError, GitAuthor
from flow_sdk.assets.hub_repo_sync import (
    HubRepoCheckout,
    HubRepoMirror,
    sync_project_with_hub,
    update_folder_from_hub,
)
from flow_sdk.builtin.faas.git_repo import GitRepo
from flow_sdk.utils.git_folder import OnConflict

LINES = "".join(f"line {i}\n" for i in range(12))


def _git(cwd: Path, *args: str) -> str:
    who = ("-c", "user.name=a", "-c", "user.email=a@x")
    return subprocess.run(["git", *who, *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


@pytest.fixture(params=["plain folder", "git checkout"])
async def shared(request, tmp_path: Path):
    """A project its owner published and a member checked out. ``save`` is an edit as the owner's folder keeps it."""
    hub = tmp_path / "git_repo" / "r1" / "git"
    hub.parent.mkdir(parents=True)
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(hub))
    owner = tmp_path / "owner"
    owner.mkdir()
    if request.param == "git checkout":
        _git(owner, "init", "-q", "-b", "main")

    def save(**files: str) -> None:
        for name, text in files.items():
            (owner / f"{name}.md").write_text(text)
        if (owner / ".git").exists():
            _git(owner, "add", "-A")
            _git(owner, "commit", "-qm", "edit")

    def _repo(kind, folder: str):
        return kind(root=tmp_path / folder, clone_url=str(hub), branch="main", token="t", open_repo=GitRepo.local)

    def mirror(folder: Path) -> HubRepoMirror:
        return _repo(HubRepoMirror, f"mirror-{folder.name}")

    async def publish(folder: Path, **choice):
        author = GitAuthor(name="t", email="t@t")
        return await sync_project_with_hub(
            mirror=mirror(folder), checkout=folder, author=author, project_typeid="project-1", **choice
        )

    save(agent=LINES, old="old\n")
    await publish(owner)
    member = _repo(HubRepoCheckout, "member")
    await member.checkout()
    return SimpleNamespace(
        owner=owner,
        member=member.root,
        save=save,
        publish=publish,
        update=lambda folder: update_folder_from_hub(mirror=mirror(folder), checkout=folder),
        on_hub=lambda name: _git(hub, "show", f"main:{name}.md"),
    )


async def test_both_peoples_changes_are_published_and_reach_both_folders(shared):
    (shared.member / "agent.md").write_text(LINES.replace("line 2\n", "member\n"))
    (shared.member / "old.md").unlink()
    await shared.publish(shared.member)  # publishing commits the member's work: nothing else is asked of them
    shared.save(agent=LINES.replace("line 10\n", "owner\n"))

    published = await shared.publish(shared.owner)

    both = LINES.replace("line 2\n", "member\n").replace("line 10\n", "owner\n")
    assert published.came_home == ["agent.md", "old.md"]
    assert shared.on_hub("agent") == (shared.owner / "agent.md").read_text() == both
    assert not (shared.owner / "old.md").exists()
    assert (await shared.update(shared.member)).came_home == ["agent.md"]
    assert (shared.member / "agent.md").read_text() == both
    assert await shared.update(shared.member) is None


async def test_an_unsaved_change_in_a_file_the_others_changed_waits_for_the_publish(shared):
    mine = LINES.replace("line 2\n", "member\n")
    (shared.member / "agent.md").write_text(mine)
    shared.save(agent=LINES.replace("line 10\n", "owner\n"), new="new\n")
    await shared.publish(shared.owner)

    assert await shared.update(shared.member) is None
    assert (shared.member / "agent.md").read_text() == mine, "never merged into a file someone is editing"

    assert (await shared.publish(shared.member)).came_home == ["agent.md", "new.md"]
    assert (shared.member / "agent.md").read_text() == mine.replace("line 10\n", "owner\n")


@pytest.mark.parametrize("shared", ["plain folder"], indirect=True)
@pytest.mark.parametrize("the_member_published", [True, False])
async def test_a_folder_that_became_a_git_checkout_keeps_the_others_work_and_the_others_follow(
    shared, the_member_published
):
    expected = LINES.replace("line 10\n", "owner\n")
    if the_member_published:
        (shared.member / "agent.md").write_text(LINES.replace("line 2\n", "member\n"))
        await shared.publish(shared.member)
        expected = expected.replace("line 2\n", "member\n")
    _git(shared.owner, "init", "-q", "-b", "main")
    shared.save(agent=LINES.replace("line 10\n", "owner\n"))

    await shared.publish(shared.owner)
    await shared.update(shared.member)

    assert shared.on_hub("agent") == (shared.owner / "agent.md").read_text() == expected
    assert (shared.member / "agent.md").read_text() == expected


@pytest.mark.parametrize("keep", [OnConflict.MINE, OnConflict.THEIRS])
async def test_the_same_lines_wait_for_the_person_to_choose(shared, keep):
    (shared.member / "agent.md").write_text("member\n")
    (shared.member / "old.md").unlink()
    await shared.publish(shared.member)
    shared.save(agent="owner\n", old="changed\n")

    waiting = await shared.update(shared.owner)
    assert (waiting.waiting, waiting.came_home) == (["agent.md", "old.md"], []), "nothing is written over here"
    with pytest.raises(AssetPublishError, match="same lines you changed: agent.md, old.md") as refused:
        await shared.publish(shared.owner)
    assert refused.value.code is AssetPublishCode.ASSET_CONFLICT
    assert (shared.on_hub("agent"), (shared.owner / "agent.md").read_text()) == ("member\n", "owner\n")

    await shared.publish(shared.owner, on_conflict=keep)
    kept = "owner\n" if keep is OnConflict.MINE else "member\n"
    assert shared.on_hub("agent") == (shared.owner / "agent.md").read_text() == kept
    assert (shared.owner / "old.md").exists() is (keep is OnConflict.MINE)
    assert await shared.update(shared.owner) is None


@pytest.mark.parametrize("committed", [True, False])
async def test_the_member_is_told_too_and_their_checkout_is_left_as_it_is(shared, committed):
    (shared.member / "agent.md").write_text("member\n")
    if committed:  # as Flowpad does when an agent is saved
        _git(shared.member, "commit", "-qam", "mine")
    head, status = _git(shared.member, "rev-parse", "HEAD"), _git(shared.member, "status", "--porcelain")
    shared.save(agent="owner\n", new="new\n")
    await shared.publish(shared.owner)

    assert (await shared.update(shared.member)).waiting == ["agent.md"]
    assert (shared.member / "agent.md").read_text() == "member\n"
    assert (head, status) == (_git(shared.member, "rev-parse", "HEAD"), _git(shared.member, "status", "--porcelain"))

    await shared.publish(shared.member, on_conflict=OnConflict.THEIRS)
    assert (shared.member / "agent.md").read_text() == "owner\n"
    assert await shared.update(shared.member) is None
