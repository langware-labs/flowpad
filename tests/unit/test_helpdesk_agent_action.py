"""A desk's optional agent, made from the desk's page: the agent, its source on the desk saying the side and when
it replies, and where it runs -- both here, unless the support agent is placed in the cloud; one per
side, and the hub told which one it is."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from flow_sdk.builtin import desk_agents as desk_agents_module
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_run import create_agentic_process_from_agent
from flow_sdk.builtin.agent_serve import read_rules
from flow_sdk.builtin.agentic_process.assistant_view import skill_catalog
from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.desk_agents import (
    DEFAULT_INSTRUCTIONS,
    DeskAgentExists,
    DeskEmailNotSet,
    desk_agents,
    is_placed,
    make_desk_agent,
    place_desk_agent,
    set_desk_email,
    set_up_desk_agent,
    wire_desk_agent,
)
from flow_sdk.builtin.project import Project
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgent, HelpdeskAgentPermissions, HelpdeskAgentSide
from flow_sdk.server.middleware.acting_agent_middleware import _on_another_ticket

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

DESK = "9d3b6f0a-2c71-4e58-9a0d-6b1f4c7e2a15"
#: A desk of its own per test below: the rows a test makes stay for the next.
OTHER_DESK = "5a0a2e2f-49c7-4d6e-8f31-dc5d6c1a9e42"
OWNER = "user-11111111-1111-4111-8111-111111111111"


@pytest.fixture
def deployed(monkeypatch):
    """Where each agent was started: ``("local", agent id)`` on this computer, ``(provider, agent id)`` in the cloud."""
    calls = []

    async def run_locally(self, **_kw):
        calls.append(("local", str(self.id)))

    async def deploy(self, actor, *, provider=None, main_agent=None, **_kw):
        owned = [s for s in await DataSource.find_owned(main_agent.typeid) if s.provider == "helpdesk"]
        assert owned, "its source is saved before the deploy publishes the project"
        calls.append((provider, str(main_agent.id), str(actor)))
        return {}

    monkeypatch.setattr(Agent, "run_locally", run_locally)
    monkeypatch.setattr(Project, "deploy", deploy)
    return calls


async def create_desk_agent(spec: HelpdeskAgent, desk_name: str, someone=None) -> HelpdeskAgent:
    """Made and started, the hub left out (its own tests below)."""
    made = await make_desk_agent(spec, desk_name, someone)
    await place_desk_agent(made, someone)
    return made


async def test_the_internal_agent_owns_a_source_over_the_desks_team_conversations(deployed):
    made = await create_desk_agent(
        HelpdeskAgent(desk_project_id=DESK, side=HelpdeskAgentSide.TEAM),
        "Acme Support",
    )

    agent = await Agent.get_by_id(made.agent_id)
    assert agent.name == "Acme Support team agent"
    assert agent.system_prompt == DEFAULT_INSTRUCTIONS[HelpdeskAgentSide.TEAM]
    assert agent.reply_mode == "always", "the team's notes go out whoever attends the ticket"
    (source,) = [
        s for s in await DataSource.get_all({"provider": "flow_conversation"}) if str(s.owner) == str(agent.typeid)
    ]
    assert source.config["desk_project_id"] == DESK
    assert not [s for s in await DataSource.get_all({"provider": "helpdesk"}) if str(s.owner) == str(agent.typeid)], (
        "it reads no ticket"
    )
    assert agent.load_flowpad_assistant and agent.assistant_skills == ["rca"], "its instructions run /rca"
    assert "rca" in [skill["name"] for skill in skill_catalog()], "shipped with the assistant"
    assert source.answer_place, "the desk is named for this deployment alone"
    assert deployed == [("local", made.agent_id)], "it runs on this computer"


async def test_the_support_agent_runs_here_and_is_read_only_once_started(deployed):
    spec = HelpdeskAgent(desk_project_id=str(uuid.uuid4()), side=HelpdeskAgentSide.CUSTOMER)
    made = await make_desk_agent(spec, "Here", OWNER)

    async def source():
        agent = await Agent.get_by_id(made.agent_id)
        (own,) = [s for s in await DataSource.find_owned(agent.typeid) if s.provider == "helpdesk"]
        return own

    assert not (await source()).enabled, "not read before the desk names the agent: that would ask as the person"
    await place_desk_agent(made, OWNER)
    assert deployed == [("local", made.agent_id)]
    assert (await source()).enabled and (await source()).answer_place


@pytest.mark.parametrize("permissions", list(HelpdeskAgentPermissions))
async def test_the_permissions_chosen_at_setup_are_what_the_agent_launches_with(deployed, permissions):
    made = await make_desk_agent(
        HelpdeskAgent(desk_project_id=DESK, side=HelpdeskAgentSide.TEAM, permissions=permissions), permissions.name
    )

    process = await create_agentic_process_from_agent(await Agent.get_by_id(made.agent_id), "hi")
    flags = ClaudeAgentOptions.from_json(process.cli_config)._emit_flags()
    skips = permissions is HelpdeskAgentPermissions.SKIP
    assert ("--dangerously-skip-permissions" in flags) is skips
    assert ("auto" in flags) is not skips


async def test_the_support_agent_may_only_pass_requests_on_and_end_its_ticket(deployed):
    made = await make_desk_agent(
        HelpdeskAgent(desk_project_id=OTHER_DESK, side=HelpdeskAgentSide.CUSTOMER), "Held", OWNER
    )

    process = await create_agentic_process_from_agent(await Agent.get_by_id(made.agent_id), "hi")
    flags = ClaudeAgentOptions.from_json(process.cli_config)._emit_flags()
    assert flags[flags.index("--permission-mode") + 1] == "dontAsk" and "--dangerously-skip-permissions" not in flags
    assert flags[flags.index("--allowedTools") + 1] == (
        "Bash(flow conversation guest:*),Bash(flow conversation close:*),Bash(flow conversation solved:*)"
    )
    assert read_rules(["/data/files/a log.txt", "/data/x),Bash(*).txt", "C:/data/a.png"]) == [
        "Read(//data/files/a log.txt)",
        "Read(//c/data/a.png)",
    ]
    process.target_typeid_str = f"conversation-{DESK}"
    await process.save()
    act = "/api/v1/graph/conversation/{}/close"
    assert await _on_another_ticket(str(process.id), act.format(OTHER_DESK))
    assert not await _on_another_ticket(str(process.id), act.format(DESK))
    assert not await _on_another_ticket(str(process.id), f"/api/v1/graph/conversation/{OTHER_DESK}/messages")


async def test_a_local_agent_that_is_not_running_is_started_again_not_refused(deployed):
    made = await make_desk_agent(HelpdeskAgent(desk_project_id=DESK, side=HelpdeskAgentSide.TEAM), "Paused")

    assert await (await Agent.get_by_id(made.agent_id)).deployments(), "it has its deployment here, not yet serving"
    assert await is_placed(made) is False


async def test_a_support_agent_placed_in_the_cloud_runs_there(deployed, monkeypatch):
    monkeypatch.setattr(desk_agents_module, "SUPPORT_AGENT_PROVIDER", "gcp_vm")
    made = await create_desk_agent(
        HelpdeskAgent(desk_project_id=OTHER_DESK, side=HelpdeskAgentSide.CUSTOMER), "Cloud", OWNER
    )

    assert deployed == [("gcp_vm", made.agent_id, OWNER)], "deployed to a machine of its own, never run here"
    (source,) = [s for s in await DataSource.get_all({"provider": "helpdesk"}) if s.name == made.agent_name]
    assert not source.answer_place, "the machine is the one place answering: the driver's single_place"
    agent = await Agent.get_by_id(made.agent_id)
    mount = Path((await Project.get_by_id(agent.project_id)).fs_storage_mount_path).resolve()
    assert Path(agent.asset_ref).resolve().is_relative_to(mount), "a deploy publishes only what is in the project"
    assert agent.model == "md", "the smallest model does not follow the support agent's instructions"
    with pytest.raises(ValueError):
        await create_desk_agent(HelpdeskAgent(desk_project_id=OTHER_DESK, side=HelpdeskAgentSide.CUSTOMER), "Other")


@pytest.mark.parametrize("written", ["Answer in French.", "  \n"], ids=["written", "left empty"])
@pytest.mark.parametrize("side", list(HelpdeskAgentSide))
async def test_what_the_owner_writes_replaces_the_default_in_what_the_agent_is_told(deployed, side, written):
    desk = str(uuid.uuid4())
    made = await create_desk_agent(
        HelpdeskAgent(desk_project_id=desk, side=side, instructions=written), f"Words {desk[:8]}", OWNER
    )

    process = await create_agentic_process_from_agent(await Agent.get_by_id(made.agent_id))

    assert process.context_data["instructions"] == (written.strip() or DEFAULT_INSTRUCTIONS[side])
    # Its owner's own CLAUDE.md and rules are left out of what it runs with: they would reach what it says to others.
    argv = ClaudeAgentOptions.from_json(process.cli_config)._emit_flags()
    excluded = json.loads(argv[argv.index("--settings") + 1])["claudeMdExcludes"]
    home = get_instance_settings().claude_home
    assert excluded == [(home / "CLAUDE.md").as_posix(), (home / "rules" / "**").as_posix()]


async def test_the_desk_lists_its_agents_by_side(deployed):
    await create_desk_agent(
        HelpdeskAgent(desk_project_id=DESK, side=HelpdeskAgentSide.CUSTOMER, instructions="Be brief."), "Acme", OWNER
    )

    await create_desk_agent(HelpdeskAgent(desk_project_id=DESK, side=HelpdeskAgentSide.TEAM), "Acme")

    assert {a.side for a in await desk_agents(DESK)} == {HelpdeskAgentSide.CUSTOMER, HelpdeskAgentSide.TEAM}
    (listed,) = [a for a in await desk_agents(DESK) if a.side is HelpdeskAgentSide.CUSTOMER]
    assert listed.agent_name == "Acme customer agent"
    assert (await Agent.get_by_id(listed.agent_id)).reply_mode == "auto", (
        "the customer's agent goes quiet once a person attends"
    )
    assert (await Agent.get_by_id(listed.agent_id)).system_prompt == "Be brief."
    assert await desk_agents("another-desk") == []


async def test_the_hub_is_told_which_agent_was_made_and_keeps_the_other(deployed, monkeypatch):
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    calls, published, held = [], [], {}

    async def call(cls, method, entity_type, entity_id, action=None, **kw):
        if method == "GET":
            return {"helpdesk": dict(held)}
        calls.append((method, str(entity_type), entity_id, action, kw["payload"]))
        held.update(kw["payload"])
        return {}

    async def ensure_on_hub(self, actor, **_kw):
        published.append(str(self.id))

    monkeypatch.setattr(HubProxy, "call", classmethod(call))
    monkeypatch.setattr(Agent, "ensure_on_hub", ensure_on_hub)
    support = await create_desk_agent(
        HelpdeskAgent(desk_project_id=OTHER_DESK, side=HelpdeskAgentSide.CUSTOMER), "Wired", OWNER
    )
    internal = await create_desk_agent(HelpdeskAgent(desk_project_id=OTHER_DESK, side=HelpdeskAgentSide.TEAM), "Wired")

    await wire_desk_agent(support, OWNER)
    await wire_desk_agent(internal, OWNER)

    assert calls == [
        ("POST", "project", OTHER_DESK, "helpdesk_agents", {"support_agent": support.agent_id, "internal_agent": None}),
        (
            "POST",
            "project",
            OTHER_DESK,
            "helpdesk_agents",
            {"support_agent": support.agent_id, "internal_agent": internal.agent_id},
        ),
    ], "the hub takes both: the other side as the desk holds it"
    assert published == [support.agent_id, internal.agent_id], "each is published before the hub is told of it"


async def test_the_hub_is_asked_first_and_a_failed_start_is_picked_up_again_not_refused(deployed, monkeypatch):
    """Nothing is made, published or started for a caller the hub refuses; a start that fails leaves the agent made
    and named, and setting the side up again starts THAT agent instead of answering "already has one"."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    desk, refuse, posts, refused = str(uuid.uuid4()), [True], [], set()

    async def call(cls, method, entity_type, entity_id, action=None, **kw):
        if method == "GET":
            return {"helpdesk": {}}
        if refuse[0] or action in refused:
            raise HubError(403, "only the desk's owner may name its agents")
        posts.append(kw["payload"])
        return {}

    async def ensure_on_hub(self, actor, **_kw):
        return True

    monkeypatch.setattr(HubProxy, "call", classmethod(call))
    monkeypatch.setattr(Agent, "ensure_on_hub", ensure_on_hub)
    monkeypatch.setattr(desk_agents_module, "SUPPORT_AGENT_PROVIDER", "gcp_vm")
    spec = HelpdeskAgent(desk_project_id=desk, side=HelpdeskAgentSide.CUSTOMER)
    with pytest.raises(HubError):
        await set_up_desk_agent(spec, "Refused", OWNER)
    assert await desk_agents(desk) == [] and deployed == [], "refused before anything was made"

    refuse[0] = False

    async def broken_deploy(self, actor, **_kw):
        raise RuntimeError("the machine did not come up")

    monkeypatch.setattr(Project, "deploy", broken_deploy)
    with pytest.raises(RuntimeError):
        await set_up_desk_agent(spec, "Retried", OWNER)
    (first,) = await desk_agents(desk)

    async def deploy(self, actor, *, provider=None, main_agent=None, **_kw):
        deployed.append((provider, str(main_agent.id), str(actor)))
        return {}

    monkeypatch.setattr(Project, "deploy", deploy)
    again = await set_up_desk_agent(spec, "Retried", OWNER)
    assert again.agent_id == first.agent_id and deployed == [("gcp_vm", first.agent_id, OWNER)]
    assert await desk_agents(desk) == [first], "never a second agent for the side"

    async def placed(made):
        return True

    monkeypatch.setattr(desk_agents_module, "is_placed", placed)
    with pytest.raises(DeskAgentExists):
        await set_up_desk_agent(spec, "Retried", OWNER)

    # The email comes last: a refused one leaves the agent running, and setting up again with email retries only it.
    refused.add("helpdesk_email")
    with_email = spec.model_copy(update={"email": True})
    with pytest.raises(DeskEmailNotSet):
        await set_up_desk_agent(with_email, "Retried", OWNER)
    refused.clear()
    assert (await set_up_desk_agent(with_email, "Retried", OWNER)).agent_id == first.agent_id
    assert posts[-1] == {"customers": True, "team_email": None} and len(deployed) == 1, "started once, never again"


async def test_the_email_chosen_for_a_side_is_told_to_the_hub_and_the_other_sides_is_kept(monkeypatch):
    """Customers by email is the support agent's choice and the team's address the team agent's; each launch says its
    own and hands back the other as the desk holds it. Nothing changed is nothing sent."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    held, posts = {"email_address": None, "team_email": "team@acme.test"}, []

    async def call(cls, method, entity_type, entity_id, action=None, **kw):
        if method == "GET":
            return {"helpdesk": dict(held)}
        posts.append((action, kw["payload"]))
        held.update(email_address="support@agents.test" if kw["payload"]["customers"] else None)
        held.update(team_email=kw["payload"]["team_email"])
        return {"email_address": held["email_address"]}

    monkeypatch.setattr(HubProxy, "call", classmethod(call))
    support = HelpdeskAgent(desk_project_id=OTHER_DESK, side=HelpdeskAgentSide.CUSTOMER, email=True)
    await set_desk_email(support)
    await set_desk_email(support)
    team = HelpdeskAgent(desk_project_id=OTHER_DESK, side=HelpdeskAgentSide.TEAM, email=False, team_email="x@acme.test")
    await set_desk_email(team)

    assert posts == [
        ("helpdesk_email", {"customers": True, "team_email": "team@acme.test"}),
        ("helpdesk_email", {"customers": True, "team_email": None}),
    ]
