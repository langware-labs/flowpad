"""A released plugin used by another project, on the machine it is made on."""
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from flow_sdk.builtin import credential_resolver
from flow_sdk.builtin.credential_resolver import credentials_in_scope
from flow_sdk.builtin.credential_service import set_credential_values
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.project_manifest import PublishRefused, install_published
from flow_sdk.plugins import package, session
from flow_sdk.plugins.fixes import write_readme
from flow_sdk.plugins.parts import parts_of
from flow_sdk.schema.data_spec.agent_plugin_spec import PluginTarget
from tests.unit._project_names import unique_project_name
from tests.unit.conftest import git_cmd
from tests.utils import support_kit

REPO = "https://github.com/northwind/support-kit.git"
HOOK = {"mask-secrets"}


@pytest.fixture
async def dana(kit, tmp_path, monkeypatch):
    """The person who uses version 1.0.0; the maker's own checkout is beside theirs."""
    workspace = tmp_path / "workspace"
    monkeypatch.setattr("flow_sdk.fs_store.origin.git_origin._workspace", lambda: workspace)
    monkeypatch.setattr("flow_sdk.config.all_workspace_roots", lambda: [tmp_path])
    monkeypatch.setattr("flow_sdk.utils.git.find_local_repo_for_url", lambda url, within=None: str(kit.root))
    for name, value in {"COUNT": "1", "KEY_0": f"url.{kit.remote.as_uri()}.insteadOf", "VALUE_0": REPO}.items():
        monkeypatch.setenv(f"GIT_CONFIG_{name}", value)
    # A cloud deployment another test left in the database keeps no key of this project, and cannot be asked.
    here = await credential_resolver.known_placements()
    monkeypatch.setattr(credential_resolver, "known_placements", AsyncMock(return_value=here[:1]))
    counted = []

    async def count(_project, before, after):
        counted.append((list(before), list(after)))

    monkeypatch.setattr(package, "count_use", count)
    write_readme(kit.home(), parts_of(kit.home()))
    await kit.go(kit.fresh("1.0.0", "First one."))
    (tmp_path / "care").mkdir()
    project = Project(name=unique_project_name("customer-care"), fs_storage_mount_path=str(tmp_path / "care"))
    await project.save()
    project.__dict__["counted"] = counted
    return project


async def _add(project):
    return await project.add_dependency(f"git+{REPO}#release", name="support-kit")


async def _plugin(project):
    return next(s for s in await project.dependencies() if s.name == "support-kit").plugin


@pytest.mark.long
async def test_a_project_gets_the_release_and_nothing_of_the_makers_project(kit, dana, tmp_path):
    state = await _add(dana)
    folder = Path(state.local_path)
    assert folder != kit.root and not (folder / "agentic-assets").exists()
    assert (state.plugin.version, state.plugin.counts["skill"], state.plugin.newer) == ("1.0.0", 2, "")
    assert state.plugin.typeid == "agent_plugin" and dana.counted == [([], ["agent_plugin"])]
    # Its files are a plugin of the session, not one more folder to read, and not a plugin this project makes.
    assert package.folders_only(dana.include_dirs) == []
    # Another project of the same person uses the same copy, and is told of a new version too.
    (tmp_path / "sales").mkdir()
    sales = Project(name=unique_project_name("sales"), fs_storage_mount_path=str(tmp_path / "sales"))
    await sales.save()
    assert Path((await _add(sales)).local_path) == folder
    (kit.root / ".claude/skills/draft-reply/SKILL.md").open("a").write("\nBe brief.\n")
    git_cmd(kit.root, "commit", "-qam", "Shorter replies")
    await kit.go(kit.fresh("1.0.1", "Shorter replies."))
    assert [s.plugin.newer for s in await sales.check_dependency_updates()] == ["1.0.1"]
    # The maker's project, asked for as it is, is still the maker's checkout.
    source = await dana.add_dependency(f"git+{REPO}#main", name="kit-source")
    assert Path(source.local_path) == kit.root and source.plugin is None
    assert Path((await dana.dependencies())[0].local_path) == folder


@pytest.mark.long
async def test_the_key_it_asks_for_is_the_projects_and_leaves_with_it(kit, dana):
    (ask,) = (await _add(dana)).plugin.asks
    assert (ask.name, ask.entered) == ("HELPDESK_KEY", False)
    await set_credential_values(ask.credential, {"HELPDESK_KEY": "the-key"})
    assert (await _plugin(dana)).asks[0].entered
    await dana.remove_dependency("support-kit")
    assert "helpdesk-key" not in {spec.name for spec, _scope in await credentials_in_scope(dana)}


@pytest.mark.long  # 2s
async def test_install_from_its_page_agrees_to_what_the_page_listed(kit, dana):
    request = {"typeid": "agent_plugin", "plugin": kit.published[-1].model_dump(mode="json")}
    done = await install_published(dana, request)
    assert (done["show"]["type"], done["installed"]) == ("project", None)
    await dana.resolve_dependencies()
    assert (await _plugin(dana)).runs_on
    with pytest.raises(PublishRefused) as again:
        await install_published(dana, request)
    assert again.value.code == "already_there"
    maker = Project(name=unique_project_name("support-kit"), fs_storage_mount_path=str(kit.root))
    await maker.save()
    with pytest.raises(PublishRefused) as own:
        await install_published(maker, request)
    assert own.value.code == "same_project"


@pytest.mark.long
async def test_what_starts_by_itself_waits_for_the_person_and_again_when_an_update_adds_to_it(kit, dana, tmp_path):
    async def hooks():
        folder, plugin = package.packages_of(dana)["support-kit"]
        tree = session._packages  # the same call a launch makes
        process = type("P", (), {"project_id": str(dana.id), "id": "p"})()
        (loaded,) = await tree(process, PluginTarget.CLAUDE, tmp_path / "session")
        return plugin.runs_on, (loaded.root / "hooks/hooks.json").is_file(), (loaded.root / "skills/draft-reply/SKILL.md").is_file()

    await _add(dana)
    assert await hooks() == (False, False, True)
    package.turn_on(str(dana.id), "support-kit", HOOK)
    assert await hooks() == (True, True, True)

    server = {"command": "python3", "args": ["-m", "local_server"]}
    text = (kit.root / ".mcp.json").read_text().replace('"mcpServers": {', '"mcpServers": {"local": ' + str(server).replace("'", '"') + ",")
    (kit.root / ".mcp.json").write_text(text)
    support_kit.write_plugin(kit.root, parts=[*support_kit.part_refs(), {"kind": "mcp", "path": ".mcp.json", "name": "local"}])
    git_cmd(kit.root, "commit", "-qam", "A local server")
    await kit.go(kit.fresh("1.1.0", "New server: local."))
    seen = next(s for s in await dana.check_dependency_updates() if s.name == "support-kit").plugin
    assert (seen.version, seen.newer, seen.newer_notes) == ("1.0.0", "1.1.0", "New server: local.")

    await dana.resolve_dependencies(update=True, only="something-else")
    assert (await _plugin(dana)).version == "1.0.0"
    await dana.resolve_dependencies(update=True, only="support-kit")
    after = await _plugin(dana)
    assert (after.version, after.newer, after.runs_on, set(after.runs)) == ("1.1.0", "", False, {"mask-secrets", "local"})


def test_only_a_plugins_release_and_its_source_never_stand_for_each_other(git_remote):
    plain = git_remote.make_checkout("plain")
    assert package.stands_for(plain, "release")
    support_kit.write_plugin(plain)
    assert not package.stands_for(plain, "release") and package.stands_for(plain, "develop")
    git_cmd(plain, "checkout", "-qb", "release")
    assert package.is_release(plain) and not package.stands_for(plain, "main") and not package.stands_for(plain, "release-other")
