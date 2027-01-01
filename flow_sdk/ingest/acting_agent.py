"""Which agent a source's hub requests are made as, on a computer signed in as a person.

A driver that declares ``speaks_as_agent`` reads a channel where the hub tells its agent from a person by who is
asking. On the agent's own machine the login IS the agent; here it is the person, so the source names the agent when
the desk names it as that agent.
"""

from __future__ import annotations

from typing import Any, Optional

from flow_sdk.sources.binding import ActingAgent
from flow_sdk.sources.families import channel_class

#: Resolved names, for this process: an agent's identity and a desk's naming of it change only by setting up again,
#: and a name the hub no longer honours is refused there.
_RESOLVED: dict[tuple[str, str, str], ActingAgent] = {}


async def acting_agent_for(row: Any, driver_cls: Any) -> Optional[ActingAgent]:
    """The agent *row*'s requests are made as, or ``None``: the driver speaks as the login, the machine is signed in
    as the agent itself, the source is a person's, or the desk does not name its owner. Raises the source contract's
    error when the hub cannot say -- never a silent fall back to the person."""
    owner = await _agent_owner(row, driver_cls)
    if owner is None:
        return None
    from flow_sdk.builtin.desk_agents import HUB_FIELD_OF_SIDE  # noqa: PLC0415
    from flow_sdk.cli.app_config import get_principal  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415
    from flow_sdk.sources.hub_conversations import hub_refusal  # noqa: PLC0415

    principal = get_principal() or {}
    entry = (getattr(row, "config", None) or {}).get(driver_cls.identity_config_key)
    desk = str((entry.get("id") if isinstance(entry, dict) else entry) or "")
    key = (str(principal.get("id") or ""), str(owner.id), desk)
    if key in _RESOLVED:
        return _RESOLVED[key]
    try:
        project = await HubProxy.call("GET", EntityType.PROJECT.value, desk, strict=True)
        named = HUB_FIELD_OF_SIDE.get(driver_cls.desk_agent_side)
        if ((project or {}).get("helpdesk") or {}).get(named) != str(owner.id):
            return None
        agent = await HubProxy.call("GET", EntityType.AGENT.value, str(owner.id), strict=True)
    except HubError as exc:
        raise hub_refusal(exc, signed_in=True, what="desk") from exc
    identity = str((agent or {}).get("identity_typeid") or "")
    if not identity:
        return None
    _RESOLVED[key] = ActingAgent(agent_id=str(owner.id), identity_id=str(TypeId(identity).id))
    return _RESOLVED[key]


async def speaks_as_agent_later(row: Any, driver_cls: Any) -> bool:
    """*row* is an agent's source that will speak as its agent, but reads as the signed-in person for now: the desk
    does not name the agent yet. Who it reads as then is not the account it reads."""
    return await _agent_owner(row, driver_cls) is not None and await acting_agent_for(row, driver_cls) is None


async def _agent_owner(row: Any, driver_cls: Any) -> Any:
    """The agent owning *row*, when its driver speaks as the agent and this machine is signed in as a person."""
    channel = channel_class(driver_cls)
    if channel is None or not channel.speaks_as_agent:
        return None
    from flow_sdk.cli.app_config import get_user  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import is_agent_owner, owner_of  # noqa: PLC0415

    if get_user() is None:
        return None
    owner = await owner_of(row)
    return owner if is_agent_owner(owner) else None


async def acting_agent_of_process(process_id: str) -> str:
    """The agent the requests of agentic process *process_id* are made as, or ``""``: the process of a deployed agent
    whose source speaks as it."""
    from flow_sdk.builtin.agent_serve import deployed_agent_of  # noqa: PLC0415
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.builtin.source_requirements import driver_of  # noqa: PLC0415

    agent = await deployed_agent_of(process_id)
    if agent is None:
        return ""
    for row in await DataSource.find_owned(agent.typeid):
        driver = await driver_of(str(row.provider or ""))
        acting = await acting_agent_for(row, driver.cls) if driver is not None else None
        if acting is not None:
            return acting.agent_id
    return ""
