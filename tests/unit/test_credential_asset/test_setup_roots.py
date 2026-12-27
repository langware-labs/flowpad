"""A project's needs come from what is INSTALLED in it, never from the catalog.

Roots are the installed assets — a data source, an agent, a dependency, a credential the project authored
itself. A driver or a shipped template is the catalog: it says how to ask, never that something is needed.
A need is derived from its roots on every read, so it never outlives them, and "Skip → Always" uninstalls
the roots (staged in git), taking the credentials they installed along.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from flow_sdk.builtin import project_setup
from flow_sdk.builtin.credential_service import declare_credential, save_credential

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

GITHUB_PAT = {"name": "github-pat", "setup": "Make a token.", "vars": {"GITHUB_TOKEN": {}}}


def _commit_all(root: Path) -> None:
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init",
                    "--allow-empty"], check=True)


def _staged(root: Path) -> str:
    return subprocess.run(["git", "-C", str(root), "diff", "--cached", "--name-status"], capture_output=True,
                          text=True, check=True).stdout


async def _gmail_source(project):
    """An installed Gmail source in the project's folder, the way flowpad-oss has one."""
    from flow_sdk.builtin.data_source import DataSource

    source = DataSource(name="Gmail", provider="gmail", project_id=str(project.id), config={})
    await source.save()
    folder = Path(project.fs_storage_mount_path) / "agentic-assets" / "data_source" / "gmail"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "data_source.json").write_text('{"name": "gmail", "data_driver_name": "gmail"}')
    source.asset_ref = str(folder)
    await source.save()
    return source


def _only(monkeypatch, *sources):
    async def of_project(_project):
        return list(sources)

    monkeypatch.setattr(project_setup, "project_sources", of_project)


def _no_running(monkeypatch):
    async def nothing(_project, *_a, **_k):
        return []

    monkeypatch.setattr(project_setup, "_running_here", nothing)


async def _snapshot(project) -> tuple[list[str], int]:
    from flow_sdk.builtin.credential import Credential

    root = Path(project.fs_storage_mount_path)
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if ".git" not in p.parts), len(await Credential.get_all())


async def test_a_source_using_a_template_is_its_need_and_always_uninstalls_it(project, templates, monkeypatch):
    import shutil

    from flow_sdk.builtin import data_source
    from flow_sdk.builtin.data_source import DataSource

    source = await _gmail_source(project)
    _only(monkeypatch, source)
    _no_running(monkeypatch)
    _commit_all(Path(project.fs_storage_mount_path))
    # This test's tmp folder sits under the instance's own home, which the deleter protects; a real project does not.
    monkeypatch.setattr(data_source, "remove_source_folder", lambda ref: shutil.rmtree(ref))

    (gmail,) = [r for r in await project_setup.collect_requirements(project) if r.name == "gmail"]
    assert not gmail.declared and [(r.kind, r.name) for r in gmail.roots] == [("data_source", "Gmail")]
    assert gmail.can_skip_always, gmail.why_not_always

    await project_setup.skip_requirement(project, gmail.typeid, scope="always")

    assert await DataSource.get_by_id(str(source.id)) is None
    assert not (Path(source.asset_ref) / "data_source.json").exists()
    staged = _staged(Path(project.fs_storage_mount_path))
    assert "D\tagentic-assets/data_source/gmail/data_source.json" in staged, staged
    _only(monkeypatch)  # the index no longer has it
    assert "gmail" not in [r.name for r in (await project_setup.readiness_of(project)).to_do]


async def test_a_driver_or_template_alone_needs_nothing(project, templates, monkeypatch):
    _only(monkeypatch)
    assert await project_setup.collect_requirements(project) == []


async def test_a_connection_stops_being_needed_with_its_source(project, monkeypatch):
    from flow_sdk.builtin.data_source import DataSource

    source = DataSource(name="drive", provider="gdrive", project_id=str(project.id), read_only=True, config={})
    await source.save()  # declares no Credential: the need is derived from the source each time

    _only(monkeypatch, source)
    assert "google" in [r.name for r in await project_setup.collect_requirements(project)]
    await DataSource.delete_by_id(str(source.id))
    _only(monkeypatch)
    assert "google" not in [r.name for r in await project_setup.collect_requirements(project)]


async def test_a_credential_the_project_authored_is_its_own_root(project, templates, monkeypatch):
    from flow_sdk.builtin.credential import Credential

    _only(monkeypatch)
    _no_running(monkeypatch)
    spec = await save_credential(manifest=GITHUB_PAT, scope="project", project_id=project.id)
    _commit_all(Path(project.fs_storage_mount_path))

    (pat,) = await project_setup.collect_requirements(project)
    assert [(r.kind, r.name) for r in pat.roots] == [("credential", "github-pat")] and pat.can_skip_always

    await project_setup.skip_requirement(project, pat.typeid, scope="always")
    assert await Credential.get_by_id(str(spec.id)) is None
    assert "credential.json" in _staged(Path(project.fs_storage_mount_path))


async def test_always_takes_the_credentials_a_root_installed(project, catalogue, monkeypatch):
    from flow_sdk.builtin.credential import Credential

    catalogue("gmail")
    source = await _gmail_source(project)
    # The Credential the source needs, installed for it: derived, so it goes with its root.
    spec = await declare_credential(
        {"name": "gmail", "vars": {"GMAIL_APP_PASSWORD": {}}, "derived": True},
        project_id=str(project.id), require_setup=False,
    )
    _only(monkeypatch, source)
    _no_running(monkeypatch)
    _commit_all(Path(project.fs_storage_mount_path))

    gmail_only = await Credential.get_by_id(str(spec.id))
    assert gmail_only.derived
    await project_setup._uninstall(project, [project_setup._root(source, project_setup.ROOT_SOURCE)])
    _only(monkeypatch)
    await project_setup._drop_orphans(project)
    assert await Credential.get_by_id(str(spec.id)) is None, "derived, and no root needs it now: gone"


async def test_a_root_outside_the_project_is_refused_with_a_reason(project, templates, monkeypatch, tmp_path):
    from flow_sdk.builtin.data_source import DataSource

    elsewhere = tmp_path / "elsewhere" / "gmail"
    elsewhere.mkdir(parents=True)
    source = DataSource(name="Gmail", provider="gmail", config={}, asset_ref=str(elsewhere))
    _only(monkeypatch, source)
    _no_running(monkeypatch)

    (gmail,) = [r for r in await project_setup.collect_requirements(project) if r.name == "gmail"]
    assert not gmail.can_skip_always and "outside the project folder" in gmail.why_not_always
    with pytest.raises(project_setup.SkipRefused, match="outside the project folder"):
        await project_setup.skip_requirement(project, gmail.typeid, scope="always")
    assert elsewhere.exists()


async def test_collecting_writes_nothing(project, catalogue, monkeypatch):
    from flow_sdk.builtin.data_source import DataSource

    catalogue("gmail")
    _only(monkeypatch, DataSource(name="drive", provider="gdrive", read_only=True, config={}),
          DataSource(name="Gmail", provider="gmail", config={}))
    before = await _snapshot(project)
    reqs = await project_setup.collect_requirements(project)
    assert {r.name for r in reqs} >= {"google", "gmail"}
    assert await _snapshot(project) == before


async def test_readiness_lists_what_is_set_up_and_each_step_names_its_node(project, templates, monkeypatch):
    """The setup page lists Ready steps (``set_up``) beside what is left, and runs one step by its ``node``."""
    from flow_sdk.schema.data_spec.project_setup_spec import REQUIREMENT_WEBAPP, SetupRequirementSpec

    _only(monkeypatch)
    await save_credential(manifest=GITHUB_PAT, scope="project", project_id=project.id)
    app = SetupRequirementSpec(kind=REQUIREMENT_WEBAPP, name="Demo App", satisfied=True, used_by=["project"],
                               typeid="micro_app-11111111-1111-4111-8111-111111111111")
    asked = {}

    async def running(_project, *_a, include_ready=False):
        asked["include_ready"] = include_ready
        return [app]

    monkeypatch.setattr(project_setup, "_running_here", running)
    readiness = await project_setup.readiness_of(project, include_ready=True)

    assert asked == {"include_ready": True}
    assert [r.name for r in readiness.set_up] == ["Demo App"]
    assert readiness.set_up[0].node == app.typeid  # a web app's node is its own typeid
    assert all(r.node for r in readiness.to_do)
    # The footer's poll asks for neither.
    plain = await project_setup.readiness_of(project)
    assert asked == {"include_ready": False} and plain.set_up == [] and not any(r.node for r in plain.to_do)


@pytest.mark.parametrize("refusal", ["verdict", "raised"])
async def test_a_credential_the_setup_check_refused_is_asked_again(project, catalogue, monkeypatch, refusal):
    """The source's own check turned its token down: "Set up again" must ask for the token — it is present, so
    its presence check would otherwise skip the question and retry the same refused value. A check that fails
    for another reason (an invite owed) leaves the token alone, and so does one that passes."""
    from flow_sdk.builtin.credential_service import set_credential_by_name
    from flow_sdk.builtin.data_driver import DataDriver
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.ingest.health import ACCESS_DENIED, classify
    from flow_sdk.sources.errors import AccessDenied
    from flow_sdk.sources.protocols import Verdict

    catalogue("slack_channel")
    source = DataSource(name="Slack", provider="slack", project_id=str(project.id), config={})
    await source.save()

    async def of_project(_project):
        return [await DataSource.get_by_id(str(source.id))]

    monkeypatch.setattr(project_setup, "project_sources", of_project)

    async def after(answer):
        async def verify(self, _source):
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(DataDriver, "verify", verify)
        await (await DataSource.get_by_id(str(source.id))).verify()
        (slack,) = [r for r in await project_setup.collect_requirements(project) if r.name == "slack_channel"]
        return slack.satisfied, slack.rejected

    await set_credential_by_name("slack_channel", {"SLACK_USER_TOKEN": "xoxp-narrow"}, project_id=str(project.id))
    why = "Your Slack app is missing permissions."
    refused = Verdict(ready=False, detail=why, refused=True) if refusal == "verdict" else AccessDenied(why)
    assert classify(AccessDenied(why))[1] == ACCESS_DENIED  # a refused sync and a refused check stamp one code

    assert await after(refused) == (False, why)
    assert await after(Verdict(ready=False, detail="Invite the bot.")) == (True, "")
    assert await after(refused) == (False, why)
    assert await after(Verdict(ready=True)) == (True, "")


async def test_an_optional_scope_group_is_its_own_suggestion_never_counted(project, monkeypatch):
    from flow_sdk.builtin import source_requirements
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.schema.data_spec.requirement_spec import RequirementSpec

    source = DataSource(name="mail", provider="gmail", project_id=str(project.id), config={})
    _only(monkeypatch, source)

    async def needs(_source, *_a, **_k):
        return [
            RequirementSpec(kind="connection", name="google", scopes=["drive.readonly"]),
            RequirementSpec(kind="connection", name="google", group="gmail", scopes=["gmail.readonly"], optional=True),
        ]

    monkeypatch.setattr(source_requirements, "requirements_of_source", needs)
    rows = {r.requirement.group: r for r in await project_setup.collect_requirements(project) if r.requirement}
    assert rows[""].required and not rows["gmail"].required, "Gmail is its own row, suggested, beside Drive"
    assert rows["gmail"].requirement.scopes == ["gmail.readonly"]


async def test_two_credentials_with_one_variable_name_are_told_to_rename_one(project):
    def manifest(name: str) -> dict:
        return {"name": name, "vars": {"SHARED_TOKEN": {}}, "setup": "`flow credentials set --stdin`."}

    await save_credential(scope="user", manifest=manifest("mine-api"))
    await save_credential(scope="project", project_id=str(project.id), manifest=manifest("project-api"))

    (own,) = [r for r in await project_setup.collect_requirements(project) if r.name == "project-api"]
    assert "shares a variable name with mine-api" in own.note


async def test_a_connection_the_projects_flow_json_names_is_its_need_and_always_drops_the_entry(
    project, templates, monkeypatch
):
    """A project says what it needs itself in ``flow.json``, in the one dependency shape — no Credential stands
    in for a connection."""
    _only(monkeypatch)
    root = Path(project.fs_storage_mount_path)
    (root / "flow.json").write_text('{"dependencies": {"chat": {"connection": {"provider": "slack", "scopes": ["chat:write"]}}}}')
    _commit_all(root)

    (slack,) = [r for r in await project_setup.collect_requirements(project) if r.is_oauth]
    assert (slack.requirement.name, slack.requirement.scopes, slack.used_by) == ("slack", ["chat:write"], ["project"])
    assert slack.required and slack.can_skip_always, slack.why_not_always
    assert slack.help_url == "https://slack.com/apps/manage", "the provider's own manage-access page"

    await project_setup._uninstall(project, slack.roots)
    assert not [r for r in await project_setup.collect_requirements(project) if r.is_oauth]
    assert "flow.json" in _staged(root)


@pytest.fixture
def google_manifest(project):
    manifest = Path(project.fs_storage_mount_path) / "flow.json"
    dependencies = {group: {"connection": {"provider": "google", "group": group}} for group in ("drive", "gmail")}
    manifest.write_text(json.dumps({"dependencies": dependencies}))
    return manifest


async def test_skip_always_on_gmail_keeps_drive(project, google_manifest):
    gmail = next(row for row in (await project_setup.readiness_of(project)).to_do if row.group == "gmail")

    await project.setup_skip_action(typeid=gmail.typeid, name=gmail.name, group=gmail.group, scope="always")

    assert set(json.loads(google_manifest.read_text())["dependencies"]) == {"drive"}


async def test_ambiguous_skip_always_leaves_both_groups_untouched(project, google_manifest):
    before = google_manifest.read_text()
    result = await project.setup_skip_action(typeid=str(project.typeid), name="google", scope="always")

    assert result.status_code == 409
    assert google_manifest.read_text() == before and not _staged(google_manifest.parent)


async def test_local_skip_and_undo_only_change_the_selected_connection(project, google_manifest):
    args = {"typeid": str(project.typeid), "name": "google"}
    skipped = await project.setup_skip_action(**args, group="gmail")
    assert [r["group"] for r in skipped.data["skipped"]] == ["gmail"]

    await project.setup_skip_action(**args, group="drive")
    undone = await project.setup_unskip_action(**args, group="gmail")
    assert [r["group"] for r in undone.data["skipped"]] == ["drive"]


async def test_each_connection_group_runs_its_own_setup_step(project, google_manifest):
    rows = (await project_setup.readiness_of(project, include_ready=True)).to_do
    wizard, ops = project_setup.compile_setup(project.id, rows)

    assert {row.node for row in rows} == {"connection:google:drive", "connection:google:gmail"}
    for row, step in zip(rows, wizard.steps, strict=True):
        assert f"--group {row.group}" in ops[step.ref].exe_data.command_for("linux")


async def test_a_credential_is_suggested_only_while_every_root_marks_it_optional(project, templates):
    from flow_sdk.core.setup.derive import ProjectTree

    path = Path(project.fs_storage_mount_path) / "flow.json"
    manifest = {"optionalDependencies": {"mail": {"credential": "gmail"}}}
    path.write_text(json.dumps(manifest))
    status = await project_setup.readiness_of(project, include_ready=True)
    assert status.ready and [r.name for r in status.optional] == ["gmail"]
    tree = await ProjectTree(project).load()
    node = status.optional[0].node
    assert node in tree.nodes and node not in tree.nodes[tree.root].children

    manifest["dependencies"] = {"inbox": {"credential": "gmail"}}
    path.write_text(json.dumps(manifest))
    (required,) = (await project_setup.readiness_of(project)).to_do
    assert required.name == "gmail"


async def test_inline_methods_work_before_and_after_an_explicit_setup(project):
    from flow_sdk.builtin.credential_service import set_credential_by_name

    spec = {
        "schema": 3, "name": "example", "vars": {"KEY": {}, "TOKEN": {}},
        "signin_methods": {"key": {"vars": ["KEY"]}, "token": {"vars": ["TOKEN"]}},
    }
    dep = {"credential": spec, "vars": {"api_key": "KEY", "token": "TOKEN"}}
    (Path(project.fs_storage_mount_path) / "flow.json").write_text(json.dumps({"optionalDependencies": {"api": dep}}))

    (before,) = await project_setup.collect_requirements(project)
    assert not before.declared and not before.required and set(before.ways) == {"key", "token"}
    await set_credential_by_name("example", {"TOKEN": "test"}, project_id=str(project.id))
    (after,) = await project_setup.collect_requirements(project)
    assert after.declared and not after.required and after.satisfied and after.signin.method == "token"
