"""An agent runs on places: deployments of its project whose main agent it is.

A place's launch overrides live on the deployment row (``main_agent_overrides``), never in
agent.json, so they never dirty the checkout a deployment runs.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_places import (
    PlaceError,
    email_answers_here,
    list_places,
    set_place_override,
    version_state,
)
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.builtin.trigger_arming import runs_here
from tests.unit.agent._seed import seed_agent, seed_project

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


async def _agent(tmp_path: Path, name: str, **fields) -> Agent:
    project = await seed_project(tmp_path / f"{name}-project")
    return await seed_agent(Path(project.fs_storage_mount_path), name, project_id=project.id, **fields)


def _document(agent: Agent) -> dict:
    return json.loads((Path(agent.asset_ref) / "agent.json").read_text())


async def _cloud_place(agent: Agent, node: str = "compute_node-11111111-2222-4333-8444-555555555555") -> Deployment:
    deployment = Deployment(
        name=f"{agent.name} (e2b)",
        parent_type_id=f"project-{agent.project_id}",
        main_agent_id=str(agent.typeid),
        target={"provider": "e2b", "scope": "machine", "location": "sandbox"},
        origin={"kind": "e2b", "provider": "e2b", "external_id": node},
    )
    await deployment.save()
    return deployment


async def _publish_into_hub_repo(tmp_path: Path, monkeypatch, agent: Agent):
    """What ``publish_git_asset`` does, against a local bare repo: push the folder, record this desk's sync
    ledger, and point the row (in memory) at the published tree. Returns the sync result."""
    from flow_sdk.assets import hub_repo_sync
    from flow_sdk.assets.git_publish import GitAuthor
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin

    monkeypatch.setattr(hub_repo_sync, "mirror_root", lambda repo_id: tmp_path / "mirrors" / repo_id)
    hub = tmp_path / "hub.git"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(hub)], check=True)
    folder = Path(agent.asset_ref)
    rel = f"agentic-assets/agent/{folder.name}"
    repo = HubRepoOrigin(repo="git_repo-" + uuid.uuid4().hex)
    mirror = hub_repo_sync.HubRepoMirror(
        root=hub_repo_sync.mirror_root(repo.repo_id), clone_url=str(hub), branch="main", token="hub-token"
    )
    synced = await hub_repo_sync.sync_asset_with_hub(
        mirror=mirror,
        asset_root=folder,
        rel_path=rel,
        is_file=False,
        last_tree=None,
        author=GitAuthor(name="t", email="t@t"),
        asset_typeid=str(agent.typeid),
    )
    hub_repo_sync.remember_sync(
        repo.repo_id,
        repo=repo.repo,
        rel_path=rel,
        tree=synced.tree,
        head_commit=synced.head_commit,
        local_path=str(folder.resolve()),
    )
    agent.remote = True
    agent.origin = HubRepoOrigin(repo=repo.repo, rel_path=rel, head_commit=synced.head_commit, tree=synced.tree)
    return synced


@pytest.mark.asyncio
async def test_a_place_override_reaches_the_launch_and_only_that_place(tmp_path):
    agent = await _agent(tmp_path, "places-launch", model="haiku", permission_mode="bypassPermissions")
    local = await agent.deploy("local")
    cloud = await _cloud_place(agent)

    await set_place_override(agent, local.id, "model", "sonnet")
    await set_place_override(agent, local.id, "permission_mode", "askUser")

    here = await (await Deployment.get_by_id(local.id)).create_process("hi")
    there = await (await Deployment.get_by_id(cloud.id)).create_process("hi")
    assert here.cli_config["model"] == "sonnet"
    assert here.cli_config["permission_mode"] == "askUser"
    # The other place inherits the definition untouched.
    assert there.cli_config["model"] == "haiku"
    assert there.cli_config["permission_mode"] == "bypassPermissions"


@pytest.mark.asyncio
async def test_overrides_live_on_the_deployment_never_in_agent_json(tmp_path):
    agent = await _agent(tmp_path, "places-file", model="haiku", system_prompt="Keep this prompt.")
    local = await agent.deploy("local")
    before = (Path(agent.asset_ref) / "agent.json").read_bytes()

    await set_place_override(agent, local.id, "effort", "high")
    assert (await Deployment.get_by_id(local.id)).main_agent_overrides == {"effort": "high"}
    assert (Path(agent.asset_ref) / "agent.json").read_bytes() == before, "a deployment never dirties git"

    await set_place_override(agent, local.id, "effort", None)
    assert (await Deployment.get_by_id(local.id)).main_agent_overrides == {}


@pytest.mark.asyncio
async def test_only_this_agents_places_and_known_fields_are_accepted(tmp_path):
    agent = await _agent(tmp_path, "places-owner")
    other = await _agent(tmp_path, "places-other")
    foreign = await other.deploy("local")

    with pytest.raises(PlaceError) as refused:
        await set_place_override(agent, foreign.id, "model", "sonnet")
    assert refused.value.status_code == 404
    with pytest.raises(PlaceError):
        await set_place_override(agent, (await agent.deploy("local")).id, "system_prompt", "x")


def test_a_hub_recorded_node_id_is_recognised_as_this_machine():
    """The hub records a node as ``compute_node-<uuid>``; the local id is bare.
    Unnormalized, every hub-created placement read as elsewhere — on its own box too."""
    here = Deployment(
        name="here",
        target={"provider": "e2b", "scope": "machine"},
        origin={"kind": "e2b", "provider": "e2b", "external_id": f"compute_node-{ComputeNode._local_id()}"},
    )
    elsewhere = Deployment(
        name="elsewhere",
        target={"provider": "e2b", "scope": "machine"},
        origin={"kind": "e2b", "provider": "e2b", "external_id": "compute_node-11111111-2222-4333-8444-555555555555"},
    )
    assert here.is_local is True
    assert elsewhere.is_local is False


@pytest.mark.asyncio
async def test_a_schedule_runs_only_on_its_place(tmp_path):
    from flow_sdk.builtin.trigger import Trigger

    agent = await _agent(tmp_path, "places-runs-on")
    local = await agent.deploy("local")
    cloud = await _cloud_place(agent)

    assert await runs_here(Trigger(name="legacy")) is True
    assert await runs_here(Trigger(name="here", runs_on=local.id)) is True
    assert await runs_here(Trigger(name="cloud", runs_on=cloud.id)) is False
    assert await runs_here(Trigger(name="gone", runs_on="99999999-2222-4333-8444-555555555555")) is False


@pytest.mark.asyncio
async def test_places_list_this_computer_first_with_what_each_owns(tmp_path):
    agent = await _agent(tmp_path, "places-list")
    cloud = await _cloud_place(agent)
    local = await agent.deploy("local")
    await set_place_override(agent, cloud.id, "model", "sonnet")

    rows = await list_places(agent)
    assert [r["deployment"].id for r in rows] == [local.id, cloud.id]
    assert rows[0]["is_local"] is True and rows[1]["is_local"] is False
    assert rows[1]["overrides"] == {"model": "sonnet"}


@pytest.mark.asyncio
async def test_listing_places_creates_none_and_deploying_here_is_idempotent(tmp_path):
    agent = await _agent(tmp_path, "places-none")
    assert await list_places(agent) == []
    assert await agent.deployments() == [], "looking at an agent's places deploys it nowhere"
    assert await email_answers_here(agent.id) is True, "deployed nowhere: the machine polling answers"
    cloud = await _cloud_place(agent)
    assert await email_answers_here(agent.id) is False, "deployed only elsewhere: that machine answers"

    first = await agent.deploy("local")
    again = await agent.deploy("local")
    assert first.id == again.id
    assert first.parent_type_id == f"project-{agent.project_id}" and first.main_agent_id == str(agent.typeid)
    assert await email_answers_here(agent.id) is True
    rows = await list_places(agent)
    assert [(r["deployment"].id, r["is_local"]) for r in rows] == [(first.id, True), (cloud.id, False)]


@pytest.mark.asyncio
async def test_each_place_says_when_it_was_last_active(tmp_path):
    """This computer: its newest run here. A cloud place: when its machine was last seen (its runs
    live on its own box). Neither ever: None."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

    agent = await _agent(tmp_path, "places-active")
    cloud = await _cloud_place(agent)
    local = await agent.deploy("local")
    rows = await list_places(agent)
    assert [r["last_active"] for r in rows] == [None, None]

    run = await AgenticProcess(name="a run", deployment_id=local.id, visible=False, pty_mode=False).save()
    cloud.status = cloud.status.model_copy(update={"observed_at": "2026-09-23T10:00:00+00:00"})
    await cloud.save()
    local_row, cloud_row = await list_places(agent)
    assert local_row["last_active"] and local_row["last_active"][:19] == run.updated_date.isoformat()[:19]
    assert cloud_row["last_active"] == "2026-09-23T10:00:00+00:00"


@pytest.mark.asyncio
async def test_version_counts_what_is_not_published(tmp_path):
    agent = await _agent(tmp_path, "places-version")
    folder = Path(agent.asset_ref)
    assert version_state(agent)["has_repo"] is False

    root = folder.parents[2]
    git = lambda *args: subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    git("-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "agent")
    state = version_state(agent)
    # A git checkout deploys its own commits: committed with no remote of its own is nothing pending.
    assert state["has_repo"] is True and state["published"] is False and state["git_native"] is True
    assert state["pending_changes"] == 0 and state["has_remote"] is False

    (folder / "system_prompt.md").write_text((folder / "system_prompt.md").read_text() + "\nMore.\n")
    state = version_state(agent)
    assert (state["pending_changes"], state["uncommitted"], state["unpushed"]) == (1, 1, 0)

    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "more")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git("remote", "add", "origin", str(bare))
    state = version_state(agent)
    assert (state["has_remote"], state["unpushed"], state["pending_changes"]) == (True, 2, 2)


@pytest.mark.asyncio
async def test_version_of_an_agent_published_into_its_hub_repo(tmp_path, monkeypatch):
    """Once published into the project's hub repo, the version compares the folder
    with the published tree — the project folder itself is not a git repository."""
    agent = await _agent(tmp_path, "places-hub-version")
    folder = Path(agent.asset_ref)
    synced = await _publish_into_hub_repo(tmp_path, monkeypatch, agent)

    state = version_state(agent)
    assert not (folder.parents[2] / ".git").exists()
    assert state == {
        "published": True,
        "published_commit": synced.head_commit,
        "has_repo": True,
        "git_native": False,
        "pending_changes": 0,
    }

    (folder / "system_prompt.md").write_text((folder / "system_prompt.md").read_text() + "\nMore.\n")
    assert version_state(agent)["pending_changes"] == 1


@pytest.mark.asyncio
async def test_the_hubs_echo_of_a_published_agent_leaves_its_file_and_version(tmp_path, monkeypatch):
    """Right after a publish the hub announces the agent back (``hub_bridge`` → ``upsert_from_hub_child``)
    carrying the HUB's row — its defaults (``machine_size: sm``) included. That echo is not an edit: a
    hub-repo asset's definition travels through the repo. Saving it printed the hub's copy into the file,
    so an agent published a second ago read "1 change not published"."""
    from flow_sdk.core.entity.entity_model import suppress_store

    agent = await _agent(tmp_path, "places-hub-echo")
    folder = Path(agent.asset_ref)
    await _publish_into_hub_repo(tmp_path, monkeypatch, agent)
    with suppress_store():  # what publish keeps: the row learns where it went, the file is left as it is
        await agent.save(notify=False)
    before = (folder / "agent.json").read_bytes()

    hub_row = {**agent.model_dump(mode="json"), "machine_size": "sm", "description": "the hub's copy", "intro": ""}
    echoed = await Agent.upsert_from_hub_child(hub_row, None, notify=False)

    assert (folder / "agent.json").read_bytes() == before
    assert echoed.remote is True
    assert version_state(await Agent.get_by_id(agent.id))["pending_changes"] == 0


@pytest.mark.asyncio
async def test_the_hubs_echo_after_a_publish_whose_answer_was_lost_leaves_the_file(tmp_path, monkeypatch):
    """A first publish pushed the files, the hub registered the agent, and its answer never arrived
    (a timeout). The hub still announces the row back, and the desk had no record of the publish, so
    the echo was saved as an edit: ``starter_prompts``, ``vibe_only`` … replaced by the hub's defaults."""
    from flow_sdk.assets import hub_repo_sync
    from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError
    from flow_sdk.builtin.asset_publishing import publish_git_asset
    from flow_sdk.builtin.project import Project
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin
    from flow_sdk.fs_store.type_id import TypeId

    hub = tmp_path / "hub.git"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(hub)], check=True)
    answers = {"lost": True}

    async def hub_call(method, entity_type, entity_id=None, action=None, sub_path=None, *, payload=None, **_kw):
        if action == "publish_asset":
            if answers["lost"]:
                raise HubError(0, "transport error")
            return {"asset": payload["asset"]}
        return {"repo": "git_repo-" + "1" * 32, "clone_url": str(hub), "default_branch": "main"}

    async def no_files(self):
        return None

    monkeypatch.setattr(HubProxy, "call", staticmethod(hub_call))
    monkeypatch.setattr("flow_sdk.cloud_client.transport.hub_http.hub_graph_url", lambda *_a, **_k: str(hub))
    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.resolve_hub_api_key", lambda **_: "hub-token")
    monkeypatch.setattr(hub_repo_sync, "mirror_root", lambda repo_id: tmp_path / "hub_git" / "mirrors" / repo_id)
    monkeypatch.setattr(Project, "publish_files_to_hub", no_files)

    project = await seed_project(tmp_path / "lost-answer-project", remote=True)
    agent = await seed_agent(
        Path(project.fs_storage_mount_path),
        "lost-answer",
        project_id=project.id,
        vibe_only=True,
        auto_launch_prompt="Hi!",
        starter_prompts=["a", "b"],
    )
    document = Path(agent.asset_ref) / "agent.json"
    before = document.read_bytes()
    actor = TypeId(type="user", id="11111111-2222-4333-8444-555555555555")

    with pytest.raises(AssetPublishError) as raised:
        await publish_git_asset(agent, actor)
    assert raised.value.code is AssetPublishCode.HUB_PUBLISH_FAILED

    row = await Agent.get_by_id(agent.id)
    hub_row = {
        **row.model_dump(mode="json"),
        "machine_size": "sm",
        "starter_prompts": [],
        "vibe_only": False,
        "auto_launch_prompt": "",
    }
    await Agent.upsert_from_hub_child(hub_row, None, notify=False)
    assert document.read_bytes() == before

    answers["lost"] = False  # trying again registers it: the earlier record does not stand in the way
    await publish_git_asset(agent, actor)
    assert isinstance(agent.origin, HubRepoOrigin) and document.read_bytes() == before


@pytest.mark.asyncio
async def test_publish_force_republishes_an_agent_already_on_the_hub(tmp_path, monkeypatch):
    from flow_sdk.builtin import asset_publishing
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin
    from flow_sdk.fs_store.type_id import TypeId

    calls: list[str] = []

    async def _publish(entity, actor):
        calls.append(entity.id)

    async def _no_project(entity):
        return None

    monkeypatch.setattr(asset_publishing, "publish_git_asset", _publish)
    monkeypatch.setattr(asset_publishing, "owning_project", _no_project)
    monkeypatch.setattr("flow_sdk.cloud_client.hub_proxy.HubProxy.call", AsyncMock(return_value={}))
    agent = await _agent(tmp_path, "places-publish")
    agent.remote = True
    actor = TypeId(type="user", id="11111111-2222-4333-8444-555555555555")

    # A legacy GitHub origin is not "on the hub": the next deploy republishes it.
    object.__setattr__(agent, "origin", {"kind": "git", "head_commit": "abc"})
    assert await agent.ensure_on_hub(actor) is True
    assert calls == [agent.id]

    agent.origin = HubRepoOrigin(
        repo="git_repo-" + "1" * 32, rel_path="agentic-assets/agent/places-publish", head_commit="c" * 40, tree="t" * 40
    )
    assert await agent.ensure_on_hub(actor) is False
    assert calls == [agent.id]
    assert await agent.ensure_on_hub(actor, force=True) is True
    assert calls == [agent.id, agent.id]


async def test_a_project_less_agent_moves_into_a_project_keeping_its_id(tmp_path):
    """A deploy publishes into the agent's project, so the dialog offers to move a project-less agent there."""
    from flow_sdk.builtin.data_source import DataSource

    project = await seed_project(tmp_path / "home-project")
    agent = await seed_agent(tmp_path / "user-scope", "helper")
    agent_id = agent.id
    channel = DataSource(
        name="desk",
        provider="rss",
        config={"feed_url": "https://example.com/feed"},
        owner=agent.typeid,
        asset_ref=str(tmp_path / "user-scope" / "agentic-assets" / "data_source" / "desk"),
    )
    await channel.save()

    before, channel_before = Path(agent.asset_ref), Path(channel.asset_ref)
    await agent.move_to_project(str(project.id))

    assert not before.exists(), "the save after the move wrote nothing back to the old folder"
    assert not channel_before.exists()
    travelled = await DataSource.get_by_id(channel.id)
    assert travelled.project_id == str(project.id)
    assert Path(travelled.asset_ref).is_relative_to(project.fs_storage_mount_path)
    assert (Path(travelled.asset_ref) / "data_source.json").is_file()
    moved = await Agent.get_by_id(agent_id)
    assert moved.project_id == str(project.id)
    assert (Path(moved.asset_ref) / "agent.json").is_file()
    assert Path(moved.asset_ref).is_relative_to(project.fs_storage_mount_path)
    with pytest.raises(ValueError, match="already belongs"):
        await moved.move_to_project(str(project.id))


async def test_values_typed_in_the_dialog_are_stored_on_the_placement_before_the_gate(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from flow_sdk.builtin import agent_cloud_deploy
    from flow_sdk.builtin.agent_cloud_deploy import DEPLOYMENT_STEPS, DeployContext, _store_values

    stored = {}

    async def store(name, values, *, project_id=None, deployment_id=None):
        stored[name] = (values, deployment_id)

    async def declared(*_, **__):
        return object()

    monkeypatch.setattr("flow_sdk.builtin.credential_service.set_credential_by_name", store)
    monkeypatch.setattr("flow_sdk.builtin.credential_service.credential_named", declared)
    monkeypatch.setattr("flow_sdk.secrets.hub.save_vault_refs", declared)
    agent = await _agent(tmp_path, "typed")
    project = await agent._owning_project()
    ctx = DeployContext(
        project, agent, None, None, None, agent_cloud_deploy._UNSET, values={"team": {"EMAILS": "a@b.c"}}
    )
    ctx.deployment = SimpleNamespace(id="dep-1")

    await _store_values(ctx)

    assert stored == {"team": ({"EMAILS": "a@b.c"}, "dep-1")}
    assert stored and project is not None
    names = [step.name for step in DEPLOYMENT_STEPS]
    assert names.index("values") < names.index("readiness")


async def test_an_owner_asked_install_starts_once_and_tells_the_hub_how_it_ended(tmp_path, monkeypatch):
    import asyncio

    from flow_sdk.builtin import agent_places

    agent = await _agent(tmp_path, "installer")
    record = {"id": str(uuid.uuid4()), "main_agent_id": str(agent.typeid)}
    started, told, release = [], [], asyncio.Event()

    async def missing(_agent, _worker):
        return ["claude-code"]

    async def install(names, root):
        started.append(names)
        await release.wait()
        return {}

    async def hub(*args, payload, strict):
        told.append((args[-1], payload))

    monkeypatch.setattr("flow_sdk.builtin.readiness.installable_missing", missing)
    monkeypatch.setattr("flow_sdk.builtin.project_setup.install_tools", install)
    monkeypatch.setattr("flow_sdk.cloud_client.hub_proxy.HubProxy.call", hub)

    assert await agent_places.install_missing(record, install=False) == {
        "missing": ["claude-code"],
        "installing": False,
    }
    assert await agent_places.install_missing(record, install=True) == {"missing": ["claude-code"], "installing": True}
    await agent_places.install_missing(record, install=True)
    await asyncio.sleep(0)
    release.set()
    while (await agent_places.install_missing(record, install=False))["installing"]:
        await asyncio.sleep(0)
    assert started == [["claude-code"]]
    assert told == [("installed", {"problems": {}})]


async def test_an_install_that_crashes_still_tells_the_hub_it_failed(monkeypatch):
    from flow_sdk.builtin import agent_places

    told = []

    async def crash(*_args, **_kwargs):
        raise RuntimeError("disk full")

    async def hub(*args, payload, strict):
        told.append((args[-1], payload))

    monkeypatch.setattr("flow_sdk.builtin.project_setup.prepare_tools", crash)
    monkeypatch.setattr("flow_sdk.cloud_client.hub_proxy.HubProxy.call", hub)

    await agent_places._install_and_tell(object(), "dep-1", "claude")

    assert told == [("installed", {"problems": {"install": "The install failed: disk full"}})]


async def test_a_machine_without_git_is_missing_it_whatever_the_agent_declares(monkeypatch):
    from flow_sdk.builtin import readiness

    async def declared(_agent):
        return []

    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setattr("flow_sdk.builtin.readiness.missing_tools", declared)
    monkeypatch.setattr(
        "flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver.worker_is_installed", lambda _key: True
    )

    assert await readiness.installable_missing(object(), "") == ["git"]
