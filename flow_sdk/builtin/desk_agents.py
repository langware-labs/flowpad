"""A help desk's optional agents: the support agent (customer side) and the internal agent (team side).

A desk agent is an ordinary agent that owns a source on the desk: the support agent a source of the driver that serves
tickets, the internal agent one of the driver that serves the desk's team conversations. Each driver declares its side
(``MessageSource.desk_agent_side``); nothing here names one. The agent's ``reply_mode`` says whether its words are sent
while a person attends the ticket. Each one is the main agent of a project of its own -- a project has one local
deployment with one main agent, so a desk's two agents could not both answer from one project. Both run on the
owner's computer unless the support agent is placed in the cloud (``SUPPORT_AGENT_PROVIDER``). Either way the
support agent speaks to the hub under its own Identity: its machine signs in as it, or this computer names it on each
request (``flow_sdk/ingest/acting_agent.py``).

Setting one up asks the hub first and spends last: the hub is asked whether the caller may name the desk's agents
before anything is made; the agent is made on this machine, published and named the desk's agent on the hub, and only
then started. A step that fails leaves what came before it standing, and setting the same side up again picks up from
there -- never a second agent for the side.
"""

from __future__ import annotations

from typing import Any, Optional

from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.schema.data_spec.agent_spec import AgentReplyMode
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgent, HelpdeskAgentSide
from flow_sdk.sources.families import channel_class

#: The hub's names for the desk's two agents in ``project/<desk>/helpdesk_agents``.
HUB_FIELD_OF_SIDE = {HelpdeskAgentSide.CUSTOMER: "support_agent", HelpdeskAgentSide.TEAM: "internal_agent"}

#: What each side's agent does when the owner writes nothing of their own.
DEFAULT_INSTRUCTIONS = {
    HelpdeskAgentSide.CUSTOMER: (
        "You answer customers of this help desk, and only customers: you cannot read the team's conversation. Send the "
        'team every request and its files with `flow conversation guest <ticket id> "<what the customer needs>"`, the '
        "only way you write to the team. Only your answer to a ticket's first message reaches the customer by itself: "
        'send the request to the team, then answer "Thank you, we are on it.". On every later message from the customer, '
        "relay it to the team as a guest message and do not write to the customer. The team's internal agent reaches you "
        "with steer messages: answer one with what it asks, in your own words -- that answer is the message the customer "
        "gets -- and send the customer's answers back as guest messages. Beyond that first thank-you, write to the customer only to ask what the team needs, to give "
        "the response the team hands you, and to close the ticket. When the customer has plainly confirmed it works, "
        "first write them a short, polite closing message as your turn's text (glad it is sorted, you are closing the "
        'ticket, they can write here if anything comes back, e.g. "Glad it is sorted — I am closing this ticket. Write '
        'here if anything comes back."), then close it with `flow conversation close <ticket id>`. '
        "When it looks solved but they have not confirmed, say so with "
        "`flow conversation solved <ticket id>`: the desk closes it by itself after its number of days unless the "
        "customer writes again. Never promise a fix."
    ),
    HelpdeskAgentSide.TEAM: (
        "You are this help desk's internal agent, and you never write to the customer. Each screened request from the "
        "support agent, or a teammate tagging you, is yours to work: run /rca. When there is no code to investigate, or "
        "the request is not technical, do not run /rca. Whenever something is missing, with or without /rca, ask the "
        'customer through the support agent: `flow agent steer "<support agent>" <conversation id> "<what to ask>"`, '
        "where <support agent> is the name of the sender of its guest message and <conversation id> is the flowpad "
        "conversation named above the message you were given. Work its answer when it comes back, until the case is "
        "clear. Then report it to the team in this conversation: the likely cause, the evidence, the suggested fix, or "
        "what is known and still missing. When a teammate asks for details, give them here. To send the customer the "
        "response, steer the support agent with it. A steer answers `sending`, not that the customer was asked: say you "
        "passed the request on, never that you asked the customer. Once a teammate handles the ticket the support agent "
        "does not write to the customer: its reply comes to this conversation as a draft for that teammate to send."
    ),
}

NAMES = {HelpdeskAgentSide.CUSTOMER: "customer agent", HelpdeskAgentSide.TEAM: "team agent"}

#: What each side's agent does with a turn's closing text: the customer's answers while it is alone with the ticket
#: and goes quiet once a person picks it up; the team's writes notes for the team, whoever attends.
REPLY_MODES = {HelpdeskAgentSide.CUSTOMER: AgentReplyMode.AUTO, HelpdeskAgentSide.TEAM: AgentReplyMode.ALWAYS}

#: Where a desk's support agent runs when it is set up: this computer (``"local"``), or a cloud provider's machine
#: (``"gcp_vm"``), which stays up to answer while this computer is off.
SUPPORT_AGENT_PROVIDER = "local"

#: All the support agent may do (``permission_mode`` ``dontAsk``): pass a request to the team and end its ticket. Its
#: answer reaches the customer as its turn's text, so it has no send; reading a ticket's files is granted per turn. It
#: reads strangers' words, so what it can do must not depend on what it is told.
SUPPORT_AGENT_TOOLS = tuple(f"Bash(flow conversation {verb}:*)" for verb in ("guest", "close", "solved"))

#: The support agent's model size. The harness's own default is the smallest one, which thanked the customer and
#: never passed the request to the team.
SUPPORT_AGENT_MODEL = "md"


SIGN_IN_FIRST = "sign in first: the support agent speaks to the help desk under its own identity"


class DeskAgentExists(Exception):
    """The desk already has a running agent on that side."""


class DeskEmailNotSet(Exception):
    """The desk's agent runs, but the hub refused its email channel."""


def driver_of(side: HelpdeskAgentSide):
    """The loaded driver whose channel a desk agent of *side* serves (it declares ``desk_agent_side``), or ``None``."""
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415

    return next((d for _key, d in DRIVERS.items() if (c := channel_class(d.cls)) is not None and c.desk_agent_side == side), None)


async def desk_agents(desk_project_id: str) -> list[HelpdeskAgent]:
    """The agents that own a source on this desk, one per side at most (the first found wins)."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import owner_of  # noqa: PLC0415

    found: dict[HelpdeskAgentSide, HelpdeskAgent] = {}
    for side in HelpdeskAgentSide:
        driver = driver_of(side)
        if driver is None:
            continue
        key = driver.cls.identity_config_key
        for source in await DataSource.get_all({"provider": driver.name}):
            desk = (source.config or {}).get(key)
            if side in found or (desk.get("id") if isinstance(desk, dict) else desk) != desk_project_id:
                continue
            owner = await owner_of(source)
            agent = (
                await Agent.get_by_id(owner.id) if owner is not None and owner.type == EntityType.AGENT.value else None
            )
            if agent is not None:
                found[side] = HelpdeskAgent(
                    desk_project_id=desk_project_id, side=side, agent_id=str(agent.id), agent_name=agent.name
                )
    return list(found.values())


async def may_name_agents(desk_project_id: str) -> None:
    """Raises ``HubError`` unless the caller may name the desk's agents. The hub checks that before it compares the
    pair, so handing it back the pair it holds asks the question and changes nothing."""
    await _post_pair(desk_project_id, await _held_pair(desk_project_id))


async def make_desk_agent(spec: HelpdeskAgent, desk_name: str, someone=None) -> HelpdeskAgent:
    """Its project, the agent and its source on the desk (saying the side and when it replies) -- on this machine
    only: nothing is published, deployed or started."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    driver = driver_of(spec.side)
    if driver is None:
        raise LookupError(f"no installed driver serves a desk's {spec.side.value} side")
    if spec.side is HelpdeskAgentSide.CUSTOMER and someone is None:
        raise ValueError(SIGN_IN_FIRST)
    name = f"{desk_name or 'Help desk'} {NAMES[spec.side]}"
    # Validated before anything is written: a refused config leaves no agent or project behind.
    config = driver.create_config(**{driver.cls.identity_config_key: spec.desk_project_id})
    project = await Project.in_workspace_folder("Help desk agents", name, someone)
    agent = await Agent(
        name=name,
        system_prompt=spec.instructions.strip() or DEFAULT_INSTRUCTIONS[spec.side],
        project_id=str(project.id),
        reply_mode=REPLY_MODES[spec.side],
        # The support agent is held to its list whatever was chosen, on the one harness that enforces one.
        permission_mode="dontAsk" if spec.side is HelpdeskAgentSide.CUSTOMER else spec.permissions.value,
        allowed_tools=list(SUPPORT_AGENT_TOOLS) if spec.side is HelpdeskAgentSide.CUSTOMER else None,
        worker_type="claude" if spec.side is HelpdeskAgentSide.CUSTOMER else None,
        model=SUPPORT_AGENT_MODEL if spec.side is HelpdeskAgentSide.CUSTOMER else None,
        # A desk agent speaks to others: its owner's private instructions must not shape or reach what it says.
        ignore_user_instructions=True,
        # The internal agent's default instructions run /rca, which the Flowpad Assistant ships.
        load_flowpad_assistant=spec.side is HelpdeskAgentSide.TEAM,
        assistant_skills=["rca"] if spec.side is HelpdeskAgentSide.TEAM else None,
    ).save()
    if _runs_here(spec.side):
        # The desk is answered from this deployment alone: named before the agent serves, so no second deployment of
        # the agent (another machine's copy of the project) answers it too.
        deployment = await agent.deploy("local")
        source = await driver.create_source(config, name=name, owner=agent, answer_place=str(deployment.id)).save()
        if driver.cls.speaks_as_agent:
            # Off until the desk names the agent: read before that, the hub would be asked as the person.
            await source.set_enabled(False)
    else:
        # The source is a file of the agent's project, which the deploy publishes and the machine clones, and the plan
        # names its desk (``Agent.hub_desks``) so the hub makes the agent's Identity the desk's staff. No
        # ``answer_place``: the machine is the one place answering (the driver's ``single_place``).
        await driver.create_source(config, name=name, owner=agent).save()
    return spec.model_copy(update={"agent_id": str(agent.id), "agent_name": agent.name})


async def wire_desk_agent(made: HelpdeskAgent, someone) -> Any:
    """Publish *made* and tell the hub it is the desk's support or internal agent. The hub takes the desk's whole pair
    on every call, so the other side is named as the desk holds it now. Answers the desk's helpdesk config as the hub
    holds it; raises ``HubError``."""
    agent = await _agent(made)
    await agent.ensure_on_hub(someone)
    pair = await _held_pair(made.desk_project_id)
    pair[HUB_FIELD_OF_SIDE[made.side]] = str(made.agent_id)
    return await _post_pair(made.desk_project_id, pair)


async def place_desk_agent(made: HelpdeskAgent, someone) -> None:
    """Start *made* where it runs: here, or -- a support agent placed in the cloud -- on a machine of its own, which
    signs in as the agent's own hub Identity (``Project.deploy``, the path of ``flow agent deploy``)."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    agent = await _agent(made)
    if _runs_here(made.side):
        for source in await DataSource.find_owned(agent.typeid):
            if not source.enabled:
                await source.set_enabled(True)
        await agent.run_locally()
    else:
        project = await Project.get_by_id(str(agent.project_id))
        await project.deploy(someone, provider=SUPPORT_AGENT_PROVIDER, main_agent=agent)


async def is_placed(made: HelpdeskAgent) -> bool:
    """*made* already runs: serving here, or placed on a machine elsewhere."""
    agent = await _agent(made)
    return any(d.serving or not d.is_local for d in await agent.deployments())


async def set_up_desk_agent(spec: HelpdeskAgent, desk_name: str, someone=None) -> HelpdeskAgent:
    """The desk's agent on ``spec.side``, asked for, made, named on the hub, started and given its email channel --
    in that order: the email is an extra, so a refusal of it never keeps the agent from running, and setting the side
    up again with email retries only the email. Raises ``DeskAgentExists`` when that side already runs (and no email
    is asked for), ``HubError`` when the hub refuses, ``DeskEmailNotSet`` when only the email was refused."""
    if spec.side is HelpdeskAgentSide.CUSTOMER and someone is None:
        raise ValueError(SIGN_IN_FIRST)
    await may_name_agents(spec.desk_project_id)
    made = next((a for a in await desk_agents(spec.desk_project_id) if a.side == spec.side), None)
    if made is not None and await is_placed(made):
        if not spec.email:
            raise DeskAgentExists(f"this desk already has a {NAMES[spec.side]}")
    else:
        made = made or await make_desk_agent(spec, desk_name, someone)
        await wire_desk_agent(made, someone)
        await place_desk_agent(made, someone)
    try:
        await set_desk_email(spec)
    except HubError as refused:
        raise DeskEmailNotSet(
            f"The {NAMES[spec.side]} runs, but its email could not be set: {refused}. Set it up again to retry."
        ) from refused
    return made


async def set_desk_email(spec: HelpdeskAgent) -> Any:
    """Tell the hub the email channel chosen for *spec*'s side, keeping the other side's as the desk holds it: whether
    customers may write to the support agent's address, and where the internal agent's report is emailed. The hub
    reads the mail and sends it, so this holds wherever the agent runs. Raises ``HubError``."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

    held = await _held_helpdesk(spec.desk_project_id)
    customers, team_email = bool(held.get("email_address")), held.get("team_email")
    if spec.side is HelpdeskAgentSide.CUSTOMER:
        customers = spec.email
    else:
        team_email = ((spec.team_email or "").strip() or None) if spec.email else None
    if customers == bool(held.get("email_address")) and (team_email or "").lower() == (held.get("team_email") or ""):
        return held
    body = {"customers": customers, "team_email": team_email}
    return await HubProxy.call(
        "POST", BuiltinEntityType.PROJECT, spec.desk_project_id, "helpdesk_email", payload=body, strict=True
    )


def _runs_here(side: HelpdeskAgentSide) -> bool:
    return side is HelpdeskAgentSide.TEAM or SUPPORT_AGENT_PROVIDER == "local"


async def _agent(made: HelpdeskAgent):
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

    agent = await Agent.get_by_id(str(made.agent_id or ""))
    if agent is None:
        raise LookupError(f"no agent {made.agent_id}")
    return agent


async def _held_helpdesk(desk_project_id: str) -> dict[str, Any]:
    """The desk's helpdesk config as the hub holds it."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

    desk = await HubProxy.call("GET", BuiltinEntityType.PROJECT, desk_project_id, strict=True)
    return (desk or {}).get("helpdesk") or {}


async def _held_pair(desk_project_id: str) -> dict[str, Optional[str]]:
    held = await _held_helpdesk(desk_project_id)
    return {field: held.get(field) for field in HUB_FIELD_OF_SIDE.values()}


async def _post_pair(desk_project_id: str, pair: dict[str, Optional[str]]) -> Any:
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

    return await HubProxy.call(
        "POST", BuiltinEntityType.PROJECT, desk_project_id, "helpdesk_agents", payload=pair, strict=True
    )
