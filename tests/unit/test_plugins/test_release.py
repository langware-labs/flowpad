"""A release from the project's files to a real (local) remote, and back."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.faas.git_repo import GitRepo
from flow_sdk.plugins import checks, history
from flow_sdk.plugins.fixes import FixRefused, take_keys_out, undo, write_readme
from flow_sdk.plugins.ledger import Ledger
from flow_sdk.plugins.parts import PluginHome, parts_of
from flow_sdk.plugins.release import PlaceRefused, Run, changed_since, plan, releases_of, state_of, withdrawal
from flow_sdk.schema.data_spec.agent_plugin_spec import PlaceId, PluginReleaseSpec, ReleasePlaceSpec
from tests.unit.conftest import LocalNode, git_cmd
from tests.utils import support_kit

PLACES = {"flowpad": True, "claude": True, "codex": True}


@pytest.fixture
def kit(git_remote, tmp_path, monkeypatch):
    """The sample project, committed and on "GitHub", with somebody else's work half done in it."""
    monkeypatch.setattr(checks, "_validate", lambda tree: [])
    root = git_remote.make_checkout("support-kit", github_url="https://github.com/northwind/support-kit.git", seed=False)
    support_kit.write_project(root)
    support_kit.write_plugin(root, places=PLACES)
    git_cmd(root, "add", ".")
    git_cmd(root, "commit", "-qm", "Start")
    git_cmd(root, "push", "-qu", "origin", "main")
    published = []

    async def publish(spec):
        published.append(spec)

    async def changed():
        pass

    def home():
        return PluginHome.at(root / "plugin.json")

    ledger = Ledger(tmp_path / "record")

    async def go(release: PluginReleaseSpec, only=None, publish=publish):
        return await Run(home(), "agent_plugin", ledger, GitRepo(str(root), LocalNode()), publish, changed).go(release, only)

    def fresh(version, notes="Notes."):
        return PluginReleaseSpec(version=version, notes=notes, places=[ReleasePlaceSpec(id=p) for p in PlaceId])

    return SimpleNamespace(root=root, remote=git_remote.path, home=home, ledger=ledger, go=go, fresh=fresh, published=published)


def _readme(kit):
    write_readme(kit.home(), parts_of(kit.home()))


def _states(release):
    return {p.id.value: (p.state.value, p.code) for p in release.places}


@pytest.mark.long  # 1.1s, real git
async def test_a_release_reaches_the_remote_and_leaves_the_checkout_alone(kit):
    _readme(kit)
    (kit.root / "docs/notes.md").write_text("mine, not done\n")
    (kit.root / "mine.txt").write_text("staged\n")
    git_cmd(kit.root, "add", "mine.txt")

    out = await kit.go(kit.fresh("1.0.0", "First one."))

    assert (out.error, out.running, [s.value for s in out.steps]) == ("", False, ["checked", "written", "github", "flowpad", "claude", "codex"])
    assert _states(out) == {
        "github": ("live", "tag"), "flowpad": ("live", "use"), "claude": ("needs_you", "submit"), "codex": ("needs_you", "upload"),
    }
    assert out.left_out == ["kit-maintainer", "docs", "tests"]
    # The person's own half-done work is where it was, on the branch they were on.
    assert git_cmd(kit.root, "branch", "--format=%(refname:short)") == "main"
    assert git_cmd(kit.root, "diff", "--cached", "--name-only") == "mine.txt"
    assert git_cmd(kit.root, "diff", "--name-only") == "docs/notes.md"
    # The remote has the release, its tag, and the files each agent installs from on the default branch.
    names = git_cmd(kit.remote, "ls-tree", "-r", "--name-only", "v1.0.0").splitlines()
    assert "claude/.claude-plugin/plugin.json" in names and "CHANGELOG.md" in names
    assert not [n for n in names if "maintainer" in n or n.startswith(("docs", ".claude/", "agentic-assets"))]
    assert git_cmd(kit.remote, "rev-parse", "release") == git_cmd(kit.remote, "rev-parse", "v1.0.0^{commit}")
    market = json.loads(git_cmd(kit.remote, "show", "main:.claude-plugin/marketplace.json"))
    assert (market["name"], market["plugins"][0]["source"]) == ("northwind", {
        "source": "git-subdir", "url": "https://github.com/northwind/support-kit.git", "path": "claude", "ref": "release",
    })
    (spec,) = kit.published
    assert (spec.version, spec.asks, [p.name for p in spec.parts if p.kind == "skill"]) == ("1.0.0", ["HELPDESK_KEY"], ["draft-reply", "triage-ticket"])
    assert next(p for p in spec.parts if p.kind == "mcp").host == "mcp.northwind.example"
    # What is released is what the project has, so nothing waits.
    assert changed_since(kit.home(), parts_of(kit.home()), "1.0.0") == {}


@pytest.mark.long  # 1.3s, real git
async def test_the_next_version_and_its_notes_come_from_what_changed(kit):
    assert plan(kit.home(), parts_of(kit.home()), kit.ledger).versions == {"first": "1.0.0"}
    _readme(kit)
    await kit.go(kit.fresh("1.0.0"))

    support_kit.write_skill(kit.root, "draft-reply", "Use to answer a customer.", "Answer in their language.")
    git_cmd(kit.root, "commit", "-qam", "draft-reply answers in the customer's language")
    fix = plan(kit.home(), parts_of(kit.home()), kit.ledger)
    assert (fix.suggested, fix.versions[fix.suggested], fix.notes) == ("fix", "1.0.1", "draft-reply answers in the customer's language.")

    support_kit.write_skill(kit.root, "weekly-report", "Use for the week.")
    refs = [*support_kit.part_refs(), {"kind": "skill", "path": ".claude/skills/weekly-report"}]
    support_kit.write_plugin(kit.root, places=PLACES, parts=refs)
    new = plan(kit.home(), parts_of(kit.home()), kit.ledger)
    assert (new.suggested, new.versions[new.suggested], new.notes.splitlines()[0]) == ("new", "1.1.0", "New skill: weekly-report.")

    support_kit.write_plugin(kit.root, places=PLACES, parts=refs[1:])
    gone = plan(kit.home(), parts_of(kit.home()), kit.ledger)
    assert (gone.suggested, gone.versions[gone.suggested], [p.name for p in gone.gone]) == ("gone", "2.0.0", ["triage-ticket"])


@pytest.mark.long  # 1.9s, real git
async def test_a_release_that_stopped_goes_on_without_a_second_tag(kit):
    _readme(kit)
    hook = kit.remote / "hooks/pre-receive"
    hook.write_text("#!/bin/sh\nwhile read a b ref; do case $ref in refs/heads/release) echo no >&2; exit 1;; esac; done\n")
    hook.chmod(0o755)
    stopped = await kit.go(kit.fresh("1.0.0"))
    assert (stopped.error_code[:5], [s.value for s in stopped.steps]) == ("push_", ["checked", "written"])
    assert git_cmd(kit.remote, "tag") == ""
    assert [r.version for r in releases_of(kit.home(), kit.ledger)] == ["1.0.0"]
    assert state_of(releases_of(kit.home(), kit.ledger)) == "needs_attention"

    hook.unlink()
    assert (await kit.go(stopped)).error == ""
    # The answer of that push is lost: the same release again finds its tag and moves nothing.
    before = git_cmd(kit.remote, "rev-parse", "release", "v1.0.0", "main")
    again = await kit.go(stopped)
    assert (again.error, git_cmd(kit.remote, "rev-parse", "release", "v1.0.0", "main")) == ("", before)


async def test_one_place_that_refuses_stops_no_other_and_is_tried_alone(kit):
    async def refuse(_spec):
        raise PlaceRefused("offline", "No answer.")

    out = await kit.go(kit.fresh("1.0.0"), publish=refuse)
    assert _states(out)["flowpad"] == ("failed", "offline")
    # Its README is still too short for this one place.
    assert _states(out)["claude"] == ("not_accepted", "readme_short")
    assert _states(out)["github"] == ("live", "tag")
    before = git_cmd(kit.remote, "rev-parse", "v1.0.0", "main")
    out = await kit.go(out, only=PlaceId.FLOWPAD)
    assert (_states(out)["flowpad"], git_cmd(kit.remote, "rev-parse", "v1.0.0", "main")) == (("live", "use"), before)


@pytest.mark.long  # 2.6s, real git
async def test_withdrawing_releases_the_version_before_again(kit):
    _readme(kit)
    await kit.go(kit.fresh("1.0.0"))
    support_kit.write_skill(kit.root, "draft-reply", "Use to answer a customer.", "Wrong.")
    await kit.go(kit.fresh("1.1.0"))
    back = withdrawal(releases_of(kit.home(), kit.ledger), "1.1.0", "It counts twice.")
    assert (back.version, back.same_as) == ("1.1.1", "1.0.0")
    out = await kit.go(back.model_copy(update={"places": kit.fresh("x").places}))
    assert out.error == ""
    changed = git_cmd(kit.remote, "diff", "--name-only", "v1.0.0", "v1.1.1").splitlines()
    assert {Path(p).name for p in changed} == {"plugin.json", "CHANGELOG.md"}
    newest, withdrawn, first = releases_of(kit.home(), kit.ledger)
    assert (newest.version, newest.same_as, newest.why) == ("1.1.1", "1.0.0", "It counts twice.")
    assert (withdrawn.version, withdrawn.withdrawn, first.withdrawn) == ("1.1.0", "It counts twice.", "")
    # The project still holds the wrong text, so it is a change that waits.
    assert list(changed_since(kit.home(), parts_of(kit.home()), "1.1.1").values()) == ["changed"]


async def test_a_key_goes_to_the_projects_secrets_and_undo_brings_it_back(kit):
    support_kit.write_server(kit.root, f"Bearer {support_kit.KEY}")
    before, kept = (kit.root / ".mcp.json").read_bytes(), {}

    async def save_key(found):
        kept[found.name] = found.value

    async def read_key(name):
        return kept.get(name, "")

    fixes = await take_keys_out(kit.home(), parts_of(kit.home()), save_key)
    assert kept == {"HELPDESK_KEY": support_kit.KEY}
    assert "Bearer ${HELPDESK_KEY}" in (kit.root / ".mcp.json").read_text()
    fixes.append(write_readme(kit.home(), parts_of(kit.home())))
    assert support_kit.KEY not in str(fixes)
    assert "The skills our support team works with." in (kit.root / "README.md").read_text()

    left = await undo(kit.home(), fixes[0], fixes, read_key)
    assert ((kit.root / ".mcp.json").read_bytes(), left) == (before, fixes[1:])
    (kit.root / "README.md").write_text("edited since")
    with pytest.raises(FixRefused):
        await undo(kit.home(), left[0], left, read_key)


@pytest.mark.long  # 1.2s, real git
async def test_a_branch_that_is_not_the_default_says_what_to_merge(kit):
    _readme(kit)
    git_cmd(kit.root, "checkout", "-qb", "work")
    out = await kit.go(kit.fresh("1.0.0"))
    place = out.places[0]
    assert (place.state, place.code, place.facts["branch"], place.facts["default"]) == ("needs_you", "merge_install_files", "work", "main")


def test_a_tag_of_the_project_itself_is_not_a_release(kit):
    git_cmd(kit.root, "tag", "-am", "ours", "v9.0.0")
    assert history.releases(kit.home()) == []
    assert subprocess.run(["git", "status", "--porcelain"], cwd=kit.root, capture_output=True, text=True).stdout == ""
