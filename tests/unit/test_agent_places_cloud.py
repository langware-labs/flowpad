"""A cloud place, seen from both ends of the wire.

On the cloud machine: the hub hands the box its deployment record (``deployment/<id>/adopt``) so the
box's local deployment of the project carries the hub's id and main agent.

On this computer: a cloud card's verbs (resume, update, its runs) are relayed to
the hub, which alone can reach the box; and the card says how many published
commits the box is behind. The hub is faked at ``hub_http``. No network.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_places import PlaceError, _agent_repo, adopt_deployment, behind_count, list_places
from flow_sdk.builtin.deployment import Deployment, DeploymentActionError
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind
from tests.unit.agent._seed import seed_agent, seed_project

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

HUB_ID = "7b0f6c1e-3d2a-4f5b-9c8d-1e2f3a4b5c6d"


async def _agent(tmp_path: Path, name: str, **fields) -> Agent:
    project = await seed_project(tmp_path / f"{name}-project")
    return await seed_agent(Path(project.fs_storage_mount_path), name, project_id=project.id, **fields)


async def _cloud_place(agent: Agent, **fields) -> Deployment:
    deployment = Deployment(
        name=f"{agent.name} (e2b)",
        parent_type_id=f"project-{agent.project_id}",
        main_agent_id=str(agent.typeid),
        target={"provider": "e2b", "scope": "machine", "location": "sandbox"},
        origin={"kind": "e2b", "provider": "e2b", "external_id": "compute_node-11111111-2222-4333-8444-555555555555"},
        **fields,
    )
    await deployment.save()
    return deployment


async def adopt_placement(agent: Agent, deployment_id: str, environment: str | None = None) -> Deployment:
    """What the hub sends a box: its deployment record, the agent as main."""
    record = {"id": deployment_id, "parent_type_id": f"project-{agent.project_id}", "main_agent_id": str(agent.typeid)}
    return await adopt_deployment({**record, **({"environment": environment} if environment else {})})


@pytest.mark.asyncio
async def test_adopt_placement_stamps_the_environment_and_makes_it_this_machines_default(tmp_path):
    from unittest.mock import patch

    from flow_sdk.instance_settings import environment as environment_settings

    agent = await _agent(tmp_path, "adopt-env")
    hub_id = "3c9a1f2e-5b6d-4e7f-8a9b-0c1d2e3f4a5b"
    environment_settings.reset_cache()
    with patch.object(environment_settings.app_config, "set_config") as stored:
        adopted = await adopt_placement(agent, hub_id, "production")

    assert adopted.environment == "production"
    assert (await Deployment.get_by_id(hub_id)).environment == "production"
    stored.assert_called_once_with("default_environment", "production")
    environment_settings.reset_cache()


@pytest.mark.asyncio
async def test_adopt_placement_refuses_an_invalid_environment(tmp_path):
    agent = await _agent(tmp_path, "adopt-bad-env")

    with pytest.raises(PlaceError, match="valid environment"):
        await adopt_placement(agent, HUB_ID, "Prod Env")


@pytest.mark.asyncio
async def test_one_placement_per_environment_on_a_provider(tmp_path):
    agent = await _agent(tmp_path, "env-places")
    staging = await _cloud_place(agent, environment="staging")
    production = await _cloud_place(agent, environment="production")

    project = f"project-{agent.project_id}"
    assert (await Deployment.find_existing(project, "e2b", environment="staging")).id == staging.id
    assert (await Deployment.find_existing(project, "e2b", environment="production")).id == production.id
    assert await Deployment.find_existing(project, "e2b", environment="qa") is None


class _Hub:
    def __init__(self, configured: bool = True):
        self.calls: list[tuple] = []
        self.configured = configured

    async def call(self, method, etype, eid=None, action=None, sub=None, *, payload=None, **kw):
        if not self.configured:
            self.calls.append((method, etype, eid, action) + ((kw.get("params"),) if method == "GET" else ()))
            raise HubError(0, "no hub configured", kind=HubFailureKind.NOT_CONFIGURED)
        if method == "GET":
            return await self.get(etype, eid, action, **kw)
        return await self.post(etype, payload, eid, action)

    async def try_call(self, method, etype, eid=None, action=None, sub=None, **kw):
        try:
            return await self.call(method, etype, eid, action, sub, **kw)
        except HubError:
            return None

    async def post(self, etype, payload, eid=None, action=None, **_):
        self.calls.append(("POST", etype, eid, action))
        if action in ("pause", "resume"):
            # A lifecycle verb answers with the placement as the hub now holds it.
            from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415

            row = await Deployment.get_by_id(eid)
            return row.model_dump(mode="json") if row else {"id": eid}
        return {"deployment_id": eid, "source_revision": "abc"}

    async def get(self, etype, eid=None, action=None, **kw):
        self.calls.append(("GET", etype, eid, action, kw.get("params")))
        # What the hub's runs action answers: runs only (it drops anything else).
        return {"runs": [{"id": "r1", "badge": "done"}]} if self.configured else None


@pytest.fixture
def hub(monkeypatch):
    fake = _Hub()
    monkeypatch.setattr(HubProxy, "call", staticmethod(fake.call))
    monkeypatch.setattr(HubProxy, "try_call", staticmethod(fake.try_call))
    return fake


# ── on the cloud machine ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_adopt_placement_rekeys_this_machines_placement_to_the_hub_id(tmp_path):
    agent = await _agent(tmp_path, "adopt-rekey")
    minted = await agent.local_deployment()
    assert minted.id != HUB_ID

    adopted = await adopt_placement(agent, HUB_ID)

    assert adopted.id == HUB_ID and adopted.is_local
    assert (adopted.main_agent_id, adopted.serving) == (str(agent.typeid), True), "a box with a main agent serves it"
    assert await Deployment.get_by_id(minted.id) is None, "one placement, one id — the minted row is gone"
    # Every later lookup converges on the adopted row, so the place entries keyed
    # by the hub id are the ones this machine applies.
    assert (await agent.local_deployment()).id == HUB_ID
    again = await adopt_placement(agent, HUB_ID)
    assert again.id == HUB_ID
    assert [d.id for d in await agent.deployments()] == [HUB_ID]


@pytest.mark.asyncio
async def test_adopt_placement_refuses_a_bad_or_foreign_id(tmp_path):
    agent = await _agent(tmp_path, "adopt-owner")
    other = await _agent(tmp_path, "adopt-other")
    foreign = await other.deploy("local")
    cloud = await _cloud_place(agent)

    with pytest.raises(PlaceError):
        await adopt_placement(agent, "not-a-uuid")
    with pytest.raises(PlaceError) as elsewhere:
        await adopt_placement(agent, foreign.id)
    assert elsewhere.value.status_code == 409
    with pytest.raises(PlaceError) as not_here:
        await adopt_placement(agent, cloud.id)
    assert not_here.value.status_code == 409


@pytest.mark.asyncio
async def test_a_redeploy_is_adopted_after_the_hubs_row_was_mirrored_onto_this_machine(tmp_path):
    agent = await _agent(tmp_path, "adopt-again")
    own_id = "2c9e7b41-0a5d-4c3f-9b6e-8d1f2a3c4e5b"  # no other test's row
    hub_project = "project-9a1b2c3d-4e5f-4a6b-8c7d-0e1f2a3b4c5d"  # the hub's id; the machine has its own
    record = {"id": own_id, "parent_type_id": hub_project, "project_id": agent.project_id}
    record["main_agent_id"] = str(agent.typeid)
    adopted = await adopt_deployment(record)

    hub_row = {**record, "name": "x", "target": {"provider": "user_machine", "scope": hub_project}}
    hub_row["updated_date"] = "2099-01-01T00:00:00+00:00"
    assert await Deployment.mirror_hub_row(hub_row)

    assert (await Deployment.get_by_id(own_id)).parent_type_id == adopted.parent_type_id
    assert (await adopt_deployment(record)).parent_type_id == f"project-{agent.project_id}"


@pytest.mark.asyncio
@pytest.mark.parametrize("ran_on", [None, "compute_node-11111111-2222-4333-8444-555555555555"])
async def test_a_machine_that_shows_the_hubs_copy_of_a_deployment_still_adopts_it(tmp_path, monkeypatch, ran_on):
    """Flowpad already ran here as the person who publishes: the plan's row (or, on a move, the row of the
    machine it ran on) reached it before the adopt did."""
    agent = await _agent(tmp_path, "adopt-shown")
    minted = await agent.local_deployment()
    own_id = str(uuid.uuid4())
    record = {
        "id": own_id,
        "parent_type_id": "project-5b1d7c3e-8a4f-4e2b-9c60-3f7a1d9e8b25",  # the hub's id for the project
        "project_id": agent.project_id,
        "main_agent_id": str(agent.typeid),
    }
    origin = {"kind": "user_machine", "provider": "user_machine", "external_id": ran_on} if ran_on else None
    target = {"provider": "user_machine", "scope": record["parent_type_id"]}
    shown = {**record, "name": "x", "target": target, "origin": origin}
    assert await Deployment.mirror_hub_row(shown)
    assert not (await Deployment.get_by_id(own_id)).is_local
    asked: list = []
    monkeypatch.setattr(HubProxy, "call", AsyncMock(side_effect=lambda *a, **_: asked.append(a)))

    adopted = await adopt_deployment(record)

    assert (adopted.id, adopted.is_local, adopted.serving) == (own_id, True, True)
    assert [d.id for d in await agent.deployments()] == [own_id]
    assert await Deployment.get_by_id(minted.id) is None
    assert asked == [], "the hub's own row is never deleted from here"


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.redeploy_same_placement.rules: FAILING? a redeploy must continue
#       its agent's own placement - read this tag's rules before touching _continuable
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_a_redeploy_continues_its_agents_placement_behind_one_with_no_agent(tmp_path):
    from flow_sdk.builtin.agent_cloud_deploy import DeployContext, _unplaced
    from flow_sdk.builtin.project import Project

    agent = await _agent(tmp_path, "redeploy")
    project = await Project.get_by_id(agent.project_id)
    bare = await _cloud_place(agent, environment="production")
    bare.main_agent_id = None
    await bare.save()
    live = await _cloud_place(agent, environment="production")

    ctx = DeployContext(project, agent, None, "production", "e2b", None)
    assert await _unplaced(ctx) == str(live.id)


@pytest.mark.asyncio
async def test_publishing_shared_leaves_the_private_deployment_as_it_is(tmp_path):
    from flow_sdk.builtin.agent_cloud_deploy import DeployContext, _unplaced
    from flow_sdk.builtin.project import Project

    agent = await _agent(tmp_path, "both-ways")
    project = await Project.get_by_id(agent.project_id)
    private = await _cloud_place(agent, environment="production")
    private.agent_mode = "private"
    await private.save()

    async def continued(**mode_fields):
        return await _unplaced(DeployContext(project, agent, None, "production", "e2b", None, mode_fields=mode_fields))

    assert await continued(agent_mode="shared") is None
    assert await continued(agent_mode="private") == str(private.id)
    assert await continued() == str(private.id), "a deploy that does not say continues what there is"


@pytest.mark.asyncio
async def test_a_deploy_that_could_mean_two_placements_is_refused_unless_it_names_one(tmp_path):
    from flow_sdk.builtin.agent_cloud_deploy import DeployContext, SeveralPlacements, _refuse_several
    from flow_sdk.builtin.project import Project

    agent = await _agent(tmp_path, "two-places")
    project = await Project.get_by_id(agent.project_id)
    first = await _cloud_place(agent, environment="production")
    second = await _cloud_place(agent, environment="production")
    await _cloud_place(agent, environment="staging")

    ctx = DeployContext(project, agent, None, "production", "e2b", None)
    with pytest.raises(SeveralPlacements) as refused:
        await _refuse_several(ctx)
    assert {d["id"] for d in refused.value.deployments} == {str(first.id), str(second.id)}

    ctx.deployment_id = str(second.id)
    await _refuse_several(ctx)


@pytest.mark.asyncio
async def test_an_own_machine_deploy_continues_only_the_placement_on_that_machine(tmp_path):
    from flow_sdk.builtin.agent_cloud_deploy import DeployContext, _unplaced

    agent = await _agent(tmp_path, "own-machine")
    cloud = await _cloud_place(agent, environment="production")
    mine = Deployment(
        name="mine",
        parent_type_id=f"project-{agent.project_id}",
        main_agent_id=str(agent.typeid),
        environment="production",
        target={"provider": "user_machine", "scope": "machine"},
        origin={"kind": "user_machine", "provider": "user_machine", "external_id": f"compute_node-{HUB_ID}"},
    )
    await mine.save()
    project = SimpleNamespace(typeid=f"project-{agent.project_id}")

    async def continued(**mode_fields):
        return await _unplaced(DeployContext(project, agent, None, None, None, None, mode_fields=mode_fields))

    assert await continued() == str(cloud.id)
    assert await continued(node_id=HUB_ID) == str(mine.id)
    assert await continued(node_id="22222222-3333-4444-8555-666666666666") is None


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.own_machine_continue.rules: FAILING? a retried own-machine deploy
#       must continue its planned row - read this tag's rules before touching _continuable
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_an_own_machine_deploy_continues_the_row_it_planned_before_a_machine(tmp_path):
    """A refused or taken-back deploy leaves its planned row on no machine: the retry continues it, not a new one."""
    from flow_sdk.builtin.agent_cloud_deploy import DeployContext, _unplaced

    agent = await _agent(tmp_path, "own-machine-planned")
    planned = Deployment(
        name="planned",
        parent_type_id=f"project-{agent.project_id}",
        main_agent_id=str(agent.typeid),
        environment="production",
        target={"provider": "user_machine", "scope": "machine"},
    )
    await planned.save()
    project = SimpleNamespace(typeid=f"project-{agent.project_id}")
    ctx = DeployContext(project, agent, None, None, None, None, mode_fields={"node_id": HUB_ID})

    assert await _unplaced(ctx) == str(planned.id)
    on_it = Deployment(
        name="on-it",
        parent_type_id=f"project-{agent.project_id}",
        main_agent_id=str(agent.typeid),
        environment="production",
        target={"provider": "user_machine", "scope": "machine"},
        origin={"kind": "user_machine", "provider": "user_machine", "external_id": f"compute_node-{HUB_ID}"},
    )
    await on_it.save()
    assert await _unplaced(ctx) == str(on_it.id), "the row already on that machine wins over one on none"


@pytest.mark.asyncio
async def test_a_deploy_to_another_machine_is_refused_until_the_move_is_confirmed(tmp_path, monkeypatch):
    from flow_sdk.builtin import agent_cloud_deploy
    from flow_sdk.builtin.agent_cloud_deploy import AlreadyPlaced, DeployContext, _placed_elsewhere

    agent = await _agent(tmp_path, "move")
    mine = Deployment(
        name="mine",
        parent_type_id=f"project-{agent.project_id}",
        main_agent_id=str(agent.typeid),
        environment="production",
        target={"provider": "user_machine", "scope": "machine"},
        origin={"kind": "user_machine", "provider": "user_machine", "external_id": f"compute_node-{HUB_ID}"},
    )
    await mine.save()
    project = SimpleNamespace(typeid=f"project-{agent.project_id}", name="p", id=agent.project_id)

    async def elsewhere(provider=None, deployment_id=None, **mode_fields):
        ctx = DeployContext(
            project, agent, None, None, provider, None, deployment_id=deployment_id, mode_fields=mode_fields
        )
        found = await _placed_elsewhere(ctx)
        return str(found.id) if found else None

    assert await elsewhere() == str(mine.id), "a cloud deploy moves it off the person's own machine"
    assert await elsewhere(node_id=HUB_ID) is None, "the same machine is a redeploy"
    assert await elsewhere(node_id="22222222-3333-4444-8555-666666666666") == str(mine.id)
    assert await elsewhere(deployment_id=str(mine.id)) is None, "naming it alone redeploys it where it is"

    async def named(_row):
        return "box-x"

    monkeypatch.setattr(agent_cloud_deploy, "_machine_name", named)
    with pytest.raises(AlreadyPlaced, match="move already runs on box-x"):
        await agent_cloud_deploy.run_deployment_steps(project, None, agent, provider="e2b")


@pytest.mark.asyncio
async def test_an_own_machine_refuses_a_deployment_whose_worker_cannot_run_there(tmp_path, monkeypatch):
    from flow_sdk.builtin.agentic_process.cli_drivers import cli_worker_base_driver

    agent = await _agent(tmp_path, "adopt-no-cli", worker_type="claude")
    minted = await agent.local_deployment()
    monkeypatch.setattr(cli_worker_base_driver, "worker_is_installed", lambda _worker: False)
    record = {"id": "5d1f9c2a-7b3e-4a8d-9c6f-1e2a3b4c5d6e", "parent_type_id": f"project-{agent.project_id}"}
    record.update(main_agent_id=str(agent.typeid), target={"provider": "user_machine"})

    with pytest.raises(PlaceError, match="not installed .*llm-setup-claude-code"):
        await adopt_deployment(record)

    assert (await Deployment.get_by_id(minted.id)) is not None, "nothing was re-keyed"
    # A machine the hub made carries its worker: it is not asked.
    assert (await adopt_deployment({**record, "target": {"provider": "e2b"}})).id == record["id"]


@pytest.mark.asyncio
async def test_a_signed_out_worker_is_named_with_how_to_sign_in(monkeypatch):
    from types import SimpleNamespace

    from flow_sdk.builtin import readiness
    from flow_sdk.builtin.agentic_process.cli_drivers import cli_worker_base_driver, hub_endpoint_binding
    from flow_sdk.builtin.capability import Capability

    async def _no_row(_kind):
        return None

    async def _unfunded(**_kwargs):
        return SimpleNamespace(resolved={"harness.claude.cli": None}, blocked={"harness.claude.cli": "signed out"})

    monkeypatch.setattr(cli_worker_base_driver, "worker_is_installed", lambda _worker: True)
    monkeypatch.setattr(Capability, "get_by_kind", _no_row)
    monkeypatch.setattr(hub_endpoint_binding, "funding_status", _unfunded)

    why = await readiness.worker_blocker("claude", None)

    assert "signed out" in why and "`claude auth login`" in why
    assert await readiness.worker_blocker("claude", None, hub_funds=True) == ""


# ── on this computer: behind ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_behind_counts_published_commits_the_machine_lacks(tmp_path):
    agent = await _agent(tmp_path, "behind-count")
    folder = Path(agent.asset_ref)
    root = folder.parents[2]

    def git(*args) -> str:
        out = subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
        return out.stdout.strip()

    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "first")
    deployed = git("rev-parse", "HEAD")
    (folder / "system_prompt.md").write_text((folder / "system_prompt.md").read_text() + "\nSecond.\n")
    git("commit", "-q", "-am", "second")
    (root / "unrelated.txt").write_text("x")
    git("add", "-A")
    git("commit", "-q", "-m", "outside the agent")
    published = git("rev-parse", "HEAD")

    repo = _agent_repo(agent)
    assert behind_count(deployed, published, repo) == 1, "only commits touching the agent's folder count"
    assert behind_count(published, published, repo) == 0
    assert behind_count(None, published, repo) is None
    assert behind_count(deployed, "", repo) is None
    assert behind_count(deployed, published, None) is None, "not in a checkout here: unknown"

    cloud = await _cloud_place(agent, source_revision=deployed)
    local = await agent.deploy("local")
    object.__setattr__(agent, "origin", SimpleNamespace(kind="git", head_commit=published))
    rows = {row["deployment"].id: row for row in await list_places(agent)}
    assert rows[cloud.id]["behind"] == 1
    assert rows[local.id]["behind"] is None


# ── on this computer: relayed verbs ───────────────────────────────────────


@pytest.mark.asyncio
async def test_a_cloud_machines_verbs_go_through_the_hub(tmp_path, hub):
    agent = await _agent(tmp_path, "relay-verbs")
    cloud = await _cloud_place(agent)
    cloud.remote = True

    assert await cloud.update() == {"deployment_id": cloud.id, "source_revision": "abc"}
    assert await cloud.resume() is True
    runs = await cloud.remote_runs(limit=5)

    assert runs == [{"id": "r1", "badge": "done"}]
    assert hub.calls == [
        ("POST", "deployment", cloud.id, "update"),
        ("POST", "deployment", cloud.id, "resume"),
        ("GET", "deployment", cloud.id, "runs", {"limit": "5"}),
    ]


@pytest.mark.asyncio
async def test_this_computer_has_no_update_or_remote_runs(tmp_path, hub):
    agent = await _agent(tmp_path, "relay-local")
    local = await agent.local_deployment()

    with pytest.raises(DeploymentActionError) as update:
        await local.update()
    assert update.value.status_code == 409
    with pytest.raises(DeploymentActionError):
        await local.remote_runs(8)
    assert hub.calls == []


@pytest.mark.asyncio
async def test_a_relay_without_a_hub_says_to_log_in(tmp_path, hub):
    hub.configured = False
    agent = await _agent(tmp_path, "relay-offline")
    cloud = await _cloud_place(agent)

    with pytest.raises(DeploymentActionError) as update:
        await cloud.update()
    assert update.value.status_code == 401
    with pytest.raises(DeploymentActionError) as runs:
        await cloud.remote_runs(8)
    assert runs.value.status_code == 502


@pytest.mark.asyncio
async def test_unadopt_stops_that_deployment_and_leaves_the_machines_others(tmp_path, monkeypatch):
    from flow_sdk.builtin import deployment_process
    from flow_sdk.builtin.deployment import unadopt_deployment_action
    from flow_sdk.request_context import methods
    from flow_sdk.request_context.request_info import RequestInfo

    gone = await adopt_placement(await _agent(tmp_path, "unadopt-gone"), "3e8a1d52-6b4f-4c9a-8e2d-7f1a5c3b9d04")
    kept = await adopt_placement(await _agent(tmp_path, "unadopt-kept"), "a4c2e7f9-1b6d-4a3e-9f58-2d7c4b8e6a13")
    stopped: list[str] = []
    monkeypatch.setattr(deployment_process, "alive", lambda row: row.id not in stopped)
    monkeypatch.setattr(deployment_process, "stop", lambda row: stopped.append(row.id) or True)
    info = RequestInfo()
    info.target_entity_typeid = gone.typeid
    monkeypatch.setattr(methods, "get_current_request_info", lambda: info)

    for _ in range(2):  # the hub may ask again: an id this machine no longer holds is done
        assert (await unadopt_deployment_action()).status == "SUCCESS"

    assert stopped == [gone.id]
    assert await Deployment.get_by_id(gone.id) is None
    assert (await Deployment.get_by_id(kept.id)).serving


@pytest.mark.asyncio
async def test_unadopt_removes_the_sources_this_machine_made_and_no_others(tmp_path):
    from flow_sdk.builtin.agent_serve import deployment_chat_driver, ensure_chat_channel
    from flow_sdk.builtin.data_source import DataSource

    agent = await _agent(tmp_path, "unadopt-sources")
    place = await adopt_placement(agent, "c91f4a26-5d38-4b7e-a0c4-6e2b8d1f7a59")
    chat = (await ensure_chat_channel(agent, place)).backend.data_source_id
    driver = deployment_chat_driver()
    mine = await driver.create_source(
        driver.create_config(**{driver.cls.identity_config_key: "a-persons-own"}),
        name="mine",
        owner=agent.typeid,
        answer_place=place.id,
    ).save()
    # Made for the agent, as its conversations are: no other deployment here runs it, so it goes too.
    for_the_agent = await driver.create_source(
        driver.create_config(**{driver.cls.identity_config_key: "the-agents"}),
        name="for the agent",
        owner=agent.typeid,
        made_for=str(agent.typeid),
    ).save()

    await Deployment.mirror_hub_row({"id": place.id}, "delete")

    assert await DataSource.get_by_id(chat) is None
    assert await DataSource.get_by_id(for_the_agent.id) is None
    assert await DataSource.get_by_id(mine.id) is not None


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.cloud_override_on_hub.rules: FAILING? read this tag's rules before
#       writing an override to the local row
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_a_cloud_placements_override_is_the_hubs_and_this_copy_follows(tmp_path, monkeypatch):
    from flow_sdk.request_context import methods
    from flow_sdk.request_context.request_info import RequestInfo

    agent = await _agent(tmp_path, "cloud-override")
    cloud = await _cloud_place(agent, remote=True)
    asked: list = []
    refusal: list[HubError] = []

    async def hub(method, _type, entity_id, verb, *, payload=None, **_):
        asked.append((method, entity_id, verb, payload))
        if refusal:
            raise refusal[0]
        row = await Deployment.get_by_id(cloud.id)
        return {**row.model_dump(mode="json"), "main_agent_overrides": {payload["field"]: payload["value"]}}

    asked_for = {"field": "model", "value": "sonnet"}

    async def body():
        return dict(asked_for)

    info = RequestInfo()
    monkeypatch.setattr(RequestInfo, "get_post_data", lambda _self: body())
    monkeypatch.setattr(HubProxy, "call", staticmethod(hub))
    monkeypatch.setattr(methods, "get_current_request_info", lambda: info)

    answer = await cloud.set_main_agent_override_action()
    assert asked == [("POST", cloud.id, "set_main_agent_override", {"field": "model", "value": "sonnet"})]
    assert answer.data["main_agent_overrides"] == {"model": "sonnet"}

    refusal.append(HubError(409, "an update is running now"))
    asked_for["value"] = "haiku"
    assert (await cloud.set_main_agent_override_action()).status == "FAIL"
    assert (await Deployment.get_by_id(cloud.id)).main_agent_overrides == {"model": "sonnet"}, "refused: unchanged"
