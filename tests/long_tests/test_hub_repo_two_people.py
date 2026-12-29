"""Two people publish the same project: nobody's published work is lost, and it reaches the other's folder.

The hub is a local bare repository at a hub-shaped address; both folders, both mirrors and git are real."""

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError, GitAuthor
from flow_sdk.assets.hub_repo_sync import (
    HubRepoCheckout,
    HubRepoMirror,
    sync_asset_with_hub,
    sync_project_with_hub,
    update_folder_from_hub,
)
from flow_sdk.builtin.faas.git_repo import GitRepo
from flow_sdk.utils.git_folder import OnConflict

AUTHOR = GitAuthor(name="t", email="t@t")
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
        return await sync_project_with_hub(
            mirror=mirror(folder), checkout=folder, author=AUTHOR, project_typeid="project-1", **choice
        )

    save(agent=LINES, old="old\n")
    await publish(owner)
    member = _repo(HubRepoCheckout, "member")
    await member.checkout()
    return SimpleNamespace(
        hub=hub,
        mirror=mirror,
        owner=owner,
        member=member.root,
        save=save,
        publish=publish,
        publish_asset=lambda rel, last_tree=None, **choice: sync_asset_with_hub(
            mirror=mirror(owner),
            asset_root=owner / rel,
            rel_path=rel,
            is_file=True,
            last_tree=last_tree,
            author=AUTHOR,
            asset_typeid="agent-1",
            **choice,
        ),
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


@pytest.mark.parametrize("shared", ["plain folder"], indirect=True)
async def test_a_folder_with_no_record_of_its_last_publish_removes_nothing_of_the_others(shared):
    (shared.member / "theirs.md").write_text("theirs\n")
    await shared.publish(shared.member)
    _git(shared.mirror(shared.owner).root, "update-ref", "-d", "refs/flowpad/held")
    shared.save(new="new\n")

    assert (await shared.publish(shared.owner)).came_home == ["theirs.md"]
    assert (shared.on_hub("theirs"), shared.on_hub("new")) == ("theirs\n", "new\n")


@pytest.mark.parametrize("shared", ["git checkout"], indirect=True)
@pytest.mark.parametrize("the_member_published", [True, False])
async def test_a_commit_taken_back_stays_out_and_the_others_work_stays_in(shared, the_member_published):
    shared.save(secret="secret\n")
    await shared.publish(shared.owner)
    if the_member_published:
        (shared.member / "theirs.md").write_text("theirs\n")
        await shared.publish(shared.member)
    _git(shared.owner, "rm", "-q", "secret.md")
    _git(shared.owner, "commit", "-q", "--amend", "--allow-empty", "-m", "without it")

    await shared.publish(shared.owner)

    on_hub = _git(shared.hub, "ls-tree", "--name-only", "main").split()
    assert on_hub == ["agent.md", "old.md"] + ["theirs.md"] * the_member_published
    assert not (shared.owner / "secret.md").exists()
    assert not _git(shared.owner, "log", "--format=%h", "--", "secret.md"), "nor in the history it pushes elsewhere"


@pytest.mark.parametrize("shared", ["git checkout"], indirect=True)
async def test_the_branch_that_is_published_is_what_the_hub_gets_and_no_other_branch_moves(shared):
    _git(shared.owner, "branch", "feature")
    _git(shared.owner, "branch", "hotfix")
    shared.save(on_main="main\n")
    await shared.publish(shared.owner)
    _git(shared.owner, "switch", "-q", "feature")
    shared.save(on_feature="feature\n")
    head = _git(shared.owner, "rev-parse", "HEAD")

    await shared.publish(shared.owner)

    assert _git(shared.hub, "rev-parse", "main") == _git(shared.owner, "rev-parse", "HEAD") == head
    for elsewhere in (["hotfix"], ["--detach", "hotfix"]):
        _git(shared.owner, "switch", "-q", *elsewhere)
        assert await shared.update(shared.owner) is None
        assert _git(shared.owner, "rev-parse", "HEAD") == _git(shared.owner, "rev-parse", "hotfix")


@pytest.mark.parametrize("shared", ["git checkout"], indirect=True)
async def test_a_branch_from_before_the_others_work_came_does_not_remove_it(shared):
    _git(shared.owner, "branch", "feature")
    (shared.member / "theirs.md").write_text("theirs\n")
    await shared.publish(shared.member)
    assert (await shared.update(shared.owner)).came_home == ["theirs.md"]
    _git(shared.owner, "switch", "-q", "feature")
    shared.save(on_feature="feature\n")
    await shared.publish(shared.owner)
    assert (shared.on_hub("theirs"), shared.on_hub("on_feature")) == ("theirs\n", "feature\n")

    # What a member's folder was cloned with is other people's too.
    await shared.update(shared.member)
    _git(shared.member, "switch", "-qc", "early", "HEAD~1")
    (shared.member / "early.md").write_text("early\n")
    await shared.publish(shared.member)
    assert (shared.on_hub("early"), shared.on_hub("on_feature")) == ("early\n", "feature\n")


@pytest.mark.parametrize("shared", ["plain folder"], indirect=True)
async def test_a_member_on_another_branch_publishes_to_the_project(shared):
    _git(shared.member, "switch", "-qc", "mine")
    (shared.member / "תיק").mkdir()
    (shared.member / "תיק" / "קובץ.md").write_text("mine\n")

    await shared.publish(shared.member)

    assert _git(shared.hub, "show", "main:תיק/קובץ.md") == "mine\n"
    assert _git(shared.hub, "branch", "--format=%(refname:short)").split() == ["main"]
    assert (await shared.update(shared.owner)).came_home == ["תיק/קובץ.md"]


async def test_an_asset_published_alone_is_not_someone_elses_change_later(shared):
    shared.save(agent=LINES.replace("line 2\n", "alone\n"))
    assert (await shared.publish_asset("agent.md")).pushed
    shared.save(agent=LINES.replace("line 2\n", "later\n"))

    await shared.publish(shared.owner)

    assert shared.on_hub("agent") == LINES.replace("line 2\n", "later\n")


@pytest.mark.parametrize("shared", ["plain folder"], indirect=True)
@pytest.mark.parametrize("folder_first", [True, False])
async def test_a_folder_and_a_file_of_one_name_take_each_others_place(shared, folder_first):
    def make(folder: bool) -> None:
        shutil.rmtree(shared.member / "x", ignore_errors=True)
        (shared.member / "x").unlink(missing_ok=True)
        if folder:
            (shared.member / "x").mkdir()
        (shared.member / "x" / "in.md" if folder else shared.member / "x").write_text("x\n")

    make(folder_first)
    await shared.publish(shared.member)
    assert await shared.update(shared.owner)
    make(not folder_first)
    await shared.publish(shared.member)

    assert await shared.update(shared.owner)
    assert (shared.owner / "x").is_dir() is not folder_first


@pytest.mark.parametrize("shared", ["plain folder"], indirect=True)
async def test_a_file_that_never_travels_from_a_folder_is_not_removed_for_the_others(shared):
    (shared.owner / ".env").write_text("KEY=mine\n")
    for name in (".env", ".env.example"):
        (shared.member / name).write_text("KEY=\n")
        _git(shared.member, "add", "-f", name)
    _git(shared.member, "commit", "-qm", "the member's own commit")
    await shared.publish(shared.member)
    assert (await shared.update(shared.owner)).came_home == [".env.example"]
    shared.save(new="new\n")

    await shared.publish(shared.owner)

    assert _git(shared.hub, "ls-tree", "--name-only", "main").split()[:2] == [".env", ".env.example"]
    assert (shared.owner / ".env").read_text() == "KEY=mine\n"


@pytest.mark.parametrize("shared", ["plain folder"], indirect=True)
async def test_a_hub_repository_made_anew_removes_nothing_here(shared):
    shutil.rmtree(shared.hub)
    _git(shared.owner.parent, "init", "-q", "--bare", "-b", "main", str(shared.hub))
    shutil.rmtree(shared.member / ".git")
    (shared.member / "theirs.md").write_text("theirs\n")
    (shared.member / "old.md").unlink()
    await shared.publish(shared.member)

    assert (await shared.update(shared.owner)).came_home == ["theirs.md"]
    await shared.publish(shared.owner)

    assert (shared.on_hub("theirs"), shared.on_hub("old")) == ("theirs\n", "old\n")
    assert (shared.owner / "old.md").exists()


@pytest.mark.parametrize("keep", [OnConflict.MINE, OnConflict.THEIRS])
async def test_two_changes_of_one_asset_are_merged_and_the_same_lines_wait_for_a_choice(shared, keep):
    member = LINES.replace("line 2\n", "member\n")
    (shared.member / "agent.md").write_text(member)
    (shared.member / "theirs.md").write_text("theirs\n")
    await shared.publish(shared.member)
    shared.save(agent=LINES.replace("line 10\n", "owner\n"))

    merged = await shared.publish_asset("agent.md")
    both = member.replace("line 10\n", "owner\n")
    assert merged.pushed and merged.pulled_back
    assert shared.on_hub("agent") == (shared.owner / "agent.md").read_text() == both

    (shared.member / "agent.md").write_text(member.replace("line 6\n", "member again\n"))
    await shared.publish(shared.member)
    shared.save(agent=both.replace("line 6\n", "owner again\n"))
    with pytest.raises(AssetPublishError) as refused:
        await shared.publish_asset("agent.md", last_tree=merged.tree)
    assert refused.value.code is AssetPublishCode.ASSET_CONFLICT
    assert (refused.value.data["files"], refused.value.data["rel_path"]) == (["agent.md"], "agent.md")

    await shared.publish_asset("agent.md", last_tree=merged.tree, on_conflict=keep)
    kept = "owner again\n" if keep is OnConflict.MINE else "member again\n"
    assert shared.on_hub("agent") == (shared.owner / "agent.md").read_text() == both.replace("line 6\n", kept)
    assert shared.on_hub("theirs") == "theirs\n"


@pytest.mark.parametrize("shared", ["git checkout"], indirect=True)
async def test_a_first_commit_that_was_amended_does_not_stop_the_member(shared):
    (shared.member / "theirs.md").write_text("theirs\n")
    (shared.owner / "agent.md").write_text("amended\n")
    _git(shared.owner, "commit", "-qa", "--amend", "-m", "first again")
    await shared.publish(shared.owner)

    await shared.publish(shared.member)

    assert (shared.on_hub("agent"), shared.on_hub("theirs")) == ("amended\n", "theirs\n")
    assert (shared.member / "agent.md").read_text() == "amended\n"
