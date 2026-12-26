"""``ConversationsSource`` — the hub conversations an agent's Identity was invited to, as a message source.

Every deployed agent has this source: the machine signed in as the agent makes it (``ensure_sources``), so
nobody adds it by hand. A person adds the agent's deployment to an ordinary hub conversation, and the hub grants
the roles on it to the Identity of the agent running on the answering machine. That machine is signed in as that
Identity, so it reads and writes the conversation through the regular conversation API (``conversation``,
``conversation/<id>/messages``, ``conversation/<id>/add_message``), as itself: what it posts is the Identity's
(``sender_id`` is the Identity's id). The source is ONE stream over every conversation the Identity holds a role
on: the list says which moved, a conversation's messages are the records, a reply is ``add_message``. The
deployment's serve loop answers it like any other channel.

**Only as an agent.** A person's login reads the person's own conversations, which are never an
agent's to answer: signed out, or signed in as a person, the source reads nothing and sends nothing.

**Only plain conversations.** A help-desk ticket, an IT message and a monitoring channel are each
another kind of conversation with a source or a writer of its own; they are skipped.

**Every member may write.** The hub admitted each member of a conversation, so the source admits
any sender (``open_inbound``); the agent's own messages are told apart by its Identity's id (``whoami``).
"""

from __future__ import annotations

from typing import Optional

from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.capabilities import Arrival, Calls, ChannelCapabilitiesSpec, History, Link, People, Seen, Threads
from flow_sdk.sources.errors import Rejected
from flow_sdk.sources.files import FileSupport
from flow_sdk.sources.hub_conversations import (
    AppHub,
    HubConversationSource,
    PoolEntry,
    change_token,
    newest_first,
    rows_of,
    try_resolve_login_agent,
)
from flow_sdk.sources.values.origin import CloudOrigin

#: The channel these conversations are: half the thread key.
CHANNEL = "conversations"
#: The hub's kind for an ordinary 1:1 or group conversation, and what a row that names no kind is.
DIRECT = "direct"
#: The code ``ingest.health.classify`` gives the ``Rejected`` of ``require_ready``: the machine did not read as an
#: agent (signed out, or signed in as a person), so the source was parked until it does (``ensure_sources``).
REJECTED = "rejected"


class ConversationsSource(HubConversationSource):
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL}),
        history=History.BOTH,
        threads=Threads.CONVERSATION,
        thread_read=False,
        send_new=False,
        reply=True,
        send_into_thread=True,
        recipients_max=1,
        people=People.NONE,
        files_in=False,
        files_out=FileSupport(),
        reactions_in=False,
        reactions_out=False,
        reactions_per_actor=0,
        read_marking=False,
        edits=Seen.NEVER,
        deletes=Seen.NEVER,
        echoes_sends=True,
        permalink=Link.NONE,
        verify=False,
        picker=False,
        calls=Calls.NONE,
        account_key="",
    )
    provider = "conversations"
    origin_kind = CHANNEL
    cursor_prefix = "conversations:"
    #: The hub admitted every member of a conversation: an empty allowlist admits each of them.
    open_inbound = True
    #: The agent Identity's channel on the machine signed in as it: never a file in the project's checkout.
    principal_channel = True
    #: The people of the conversation see that the agent works on their message, and at what.
    shows_work = True
    #: The Agent this machine answers as, read when a session opens (``HubTransport.agent``); "" for none.
    _agent_id: str = ""

    @classmethod
    def build(cls, binding: SourceBinding) -> "ConversationsSource":
        return cls(binding, hub=AppHub())

    @classmethod
    async def ensure_sources(cls) -> int:
        """Gives the agent this machine is signed in as its conversations source, and wakes the ones parked by a
        login that could not read: signed out or signed in as a person (``require_ready``), or refused by the hub (a
        401) -- without this a source parked once never answers again, though a box signs in afresh on every resume.
        Runs on sign-in, start and a deployment's start (``ensure_driver_sources``). Returns how many were made."""
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.ingest.health import ACCESS_DENIED, SourceHealth  # noqa: PLC0415

        agent = await try_resolve_login_agent()
        if agent is None:
            return 0
        if await HubProxy.try_call("GET", "conversation", strict=True) is None:
            return 0
        for held in await DataSource.get_all({"provider": cls.provider}) or []:
            # The hub just listed the Identity's conversations, so a source parked because the login could not
            # read is no longer a configuration error.
            if held.health == SourceHealth.CONFIG_ERROR.value and held.error_code in (ACCESS_DENIED, REJECTED):
                await held.poll_now()
        return await cls._ensure_agent_source(agent)

    @classmethod
    async def _ensure_agent_source(cls, agent_id: str) -> int:
        """Make the agent's one source, unless it has one already (its own, or one that came with the project)."""
        from flow_sdk.assets.creation import AssetPathCollisionError  # noqa: PLC0415
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

        agent = await Agent.get_by_id(agent_id)
        driver = DataDriver.loaded(cls.provider)
        if agent is None or driver is None:
            return 0
        if any(held.provider == cls.provider for held in await DataSource.find_owned(agent.typeid)):
            return 0
        # The id: these folders share the user scope, where two agents may have one name.
        name = f"{agent.name or 'agent'} conversations {str(agent.id)[:8]}"
        source = driver.create_source({}, name=name, owner=agent.typeid, made_for=str(agent.typeid))
        try:
            await source.save()
        except AssetPathCollisionError:
            return 0  # another process made it a moment ago
        return 1

    async def _open(self) -> None:
        # Without a transport every call is ``SourceUnavailable``; opening is not one of them.
        self._agent_id = await self._hub.agent() if self._hub is not None else ""

    def signed_in_as(self) -> str:
        # The agent's Identity; a person's login is no one here.
        return self.hub.me() if self._agent_id else ""

    def require_ready(self) -> None:
        if not self._agent_id:
            raise Rejected(
                "This source reads conversations only as an agent: sign this machine in to Flowpad Cloud "
                "as the agent's Identity."
            )

    async def prepare_answer(self, conversation: str) -> None:
        self.require_ready()

    async def show_work(self, origin: CloudOrigin, doing: Optional[str], detail: str = "") -> None:
        place = self._place_of(origin)
        if place.message is None:
            return
        said = {"handling": False} if doing is None else {"state": "working", "doing": doing, "detail": detail}
        await self.hub.post(
            "conversation", {"flow_message_ids": [place.message], **said}, place.conversation, "mark_handling"
        )

    async def _read_pool(self) -> list[PoolEntry]:
        """Every plain conversation the signed-in Identity holds a role on, newest activity first."""
        self.require_ready()
        pool = []
        for row in rows_of(await self.hub.get("conversation", "", "")):
            conversation = str(row.get("id") or "").strip()
            if not conversation or row.get("deleted_at") or str(row.get("kind") or DIRECT) != DIRECT:
                continue
            updated_at = str(row.get("updated_date") or "")
            pool.append(
                PoolEntry(
                    conversation, change_token(row.get("message_count"), updated_at, row.get("status")), updated_at
                )
            )
        return newest_first(pool)


__all__ = ["CHANNEL", "ConversationsSource"]
