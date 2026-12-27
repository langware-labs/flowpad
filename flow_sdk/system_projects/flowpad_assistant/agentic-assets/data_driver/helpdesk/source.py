"""``HelpdeskSource`` — a hub desk's tickets as a message source.

A ticket is a hub conversation (``kind=helpdesk``): a guest opens it against a desk project, staff
*pick it up* to join, and every reply is an ordinary hub message the hub masks to the desk's
brand. The source is ONE desk-wide stream: the pool says which tickets moved, a ticket's messages
are the records, a reply is ``send``.

**Both writers, one row.** A ticket's messages also reach this machine through the hub mirror
once the owner is a participant, so every record carries the hub's own ids
(``hub_conversation_id`` / ``hub_message_id``): the application adopts the mirrored rows instead
of minting twins.

**The hub is Flowpad's own backend, reached through a transport.** Its auth, token refresh and
local-privacy gate belong to whoever holds the login, so the source takes a ``HubTransport``
rather than a credential: the application passes the one it already has; a source host hands over
its backend's. Without one, every call is ``SourceUnavailable``.

**One cursor for the desk.** Each pool row carries a change token (``message_count:updated_at:status``);
the cursor remembers, per ticket, the token it was last read at and its own message resume point,
plus the pool's watermark. A pass reads messages only of tickets whose token moved, and of tickets
it has never seen — so an idle ticket costs no fetch.

**No ``since`` on the hub's messages.** A ticket's resume point is a watermark on ``updated_date``
plus the ids seen AT it (a burst can share a second); an edited message re-arrives because its
stamp moved.
"""

from __future__ import annotations

from typing import Annotated, Any, ClassVar, Mapping, Union

from pydantic import StringConstraints

from flow_sdk.schema.data_spec.agent_spec import AgentReplyMode
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgentSide
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.capabilities import Arrival, Calls, ChannelCapabilitiesSpec, History, Link, People, Seen, Threads
from flow_sdk.sources.config import ChoiceEntry, SourceConfig, choice_id
from flow_sdk.sources.errors import Rejected
from flow_sdk.sources.files import FileSupport
from flow_sdk.sources.hub_conversations import (
    HubConversationSource,
    HubMessageData,
    HubTransport,
    PoolEntry,
    change_token,
    newest_first,
    rows_of,
    try_read_agent_login,
)
from flow_sdk.sources.values.items import MessageItem
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.stream_inbox.stream_inbox_on_tag import CONVERSATION_MESSAGE_TAG as ARRIVED_TAG

#: The channel a ticket is: half the thread key, so it names what a ticket IS.
CHANNEL = "helpdesk"


class HelpdeskMessageData(HubMessageData):
    spec_kind: ClassVar[str] = "ingest.message.helpdesk"

    #: Someone other than the ticket's requester wrote it: a person of the desk (or another of its agents).
    from_team: bool = False
    #: A ``ticket_event`` line the hub writes (a pickup, a return, a close): the ticket's log, not a call to act.
    quiet: bool = False


#: A desk this login holds no role on: a source reading it would see no tickets and raise no error.
NOT_ON_DESK = "you are not on this desk's team, so its tickets will not show"


class HelpdeskConfig(SourceConfig):
    """What a helpdesk source is configured with: its desk. Whether an owning agent's answer is SENT while a person
    attends the ticket is the agent's ``reply_mode`` (this driver's default: ``auto``), not a setting of the source."""

    desk_project_id: Union[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)], ChoiceEntry]


class HelpdeskSource(HubConversationSource):
    Config = HelpdeskConfig
    provider = "helpdesk"
    origin_kind = CHANNEL
    cursor_prefix = "desk:"
    label = "help-desk"
    noun = "ticket"
    data_cls = HelpdeskMessageData
    #: Strangers are the point: an empty allowlist admits every requester.
    open_inbound = True
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL, Arrival.BUS}),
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
        edits=Seen.POLL,
        deletes=Seen.NEVER,
        echoes_sends=True,
        permalink=Link.NONE,
        verify=False,
        picker=True,
        calls=Calls.NONE,
        account_key="desk_project_id",
    )
    #: Every thread here is a help-desk ticket.
    conversation_kind = "helpdesk"
    #: A desk's agent answers while it is alone with the ticket; once a person picks it up it goes quiet.
    default_reply_mode = AgentReplyMode.AUTO
    tracks_attendance = True
    single_place = True
    #: The customer is thanked once; later messages are relayed to the team without an answer.
    answers_once = True
    #: The desk's support agent answers its tickets, the customer's side.
    desk_agent_side = HelpdeskAgentSide.CUSTOMER
    #: A Flowpad conversation message arriving here (the hub sends a ticket's to the desk's staff and agents) says
    #: "pull now".
    bus_topics: ClassVar[tuple[str, ...]] = (ARRIVED_TAG,)
    #: The hub lets only the desk's support agent send a guest message, and an agent's pickup is no person attending.
    speaks_as_agent = True
    #: Who opened each ticket (``initiated_by``), as the last read of the desk's queue said.
    _requesters: Mapping[str, str] = {}

    @property
    def desk(self) -> str:
        entry = self.config.get("desk_project_id") or ""
        return str((entry.get("id") if isinstance(entry, dict) else entry) or "").strip()

    @property
    def root(self) -> str:
        return self.desk or CHANNEL

    def ticket_origin(self, ticket: str) -> CloudOrigin:
        return self.conversation_origin(ticket)

    # ── what the application asks ───────────────────────────────────────────
    @classmethod
    def build(cls, binding: SourceBinding) -> "HelpdeskSource":
        from .transport import AppHub  # noqa: PLC0415

        return cls(binding, hub=AppHub(binding.acting_as))

    @classmethod
    async def choices_for(cls, row: Any, field: str) -> list:
        """The desks known here: the deployment's default desk and every desk adopted into a local
        project. Application state, not the hub's — so it is read from the application. A desk this login
        is not on is still offered, with a warning: its tickets stay hidden from a source that reads it.
        Typing an id still works."""
        from flow_sdk.app.actions.flow_message_action import resolve_helpdesk  # noqa: PLC0415
        from flow_sdk.builtin.helpdesk import Helpdesk  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.schema.data_spec.choice_spec import Choice  # noqa: PLC0415

        if field != "desk_project_id":
            return []
        known: list[tuple[str, str, str]] = []
        default = await resolve_helpdesk()
        if default is not None:
            known.append((default.project_id, "Flowpad Support", "the deployment's default desk"))
        try:
            desks = await Helpdesk.get_all({})
        except Exception:  # noqa: BLE001 — no adopted desks is not a failure
            desks = []
        for desk in desks or []:
            queue = str(getattr(desk, "desk_project_id", "") or "").strip()
            if queue and all(k[0] != queue for k in known):
                known.append((queue, str(getattr(desk, "display_name", "") or queue), "adopted desk"))
        if not known:
            return []
        walk = await HubProxy.walk("project")
        reachable = {str(p.get("id") or "") for p in walk.rows if (p.get("helpdesk") or {}).get("enabled")}
        return [
            Choice(id=key, name=name, detail=detail if not walk.complete or key in reachable else NOT_ON_DESK)
            for key, name, detail in known
        ]

    @classmethod
    async def ensure_sources(cls) -> int:
        """One help-desk source per desk this login staffs: a hub project it holds a role on whose help
        desk is on. A ticket reaches its staff only through such a source (they are not in it), so a
        staffer never has to connect their own desk by hand. Returns how many were made."""
        from flow_sdk.assets.creation import AssetPathCollisionError  # noqa: PLC0415
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.stream_inbox.projection import default_owner  # noqa: PLC0415

        if try_read_agent_login():
            # An agent's own box: the agent's source on its desk came with its deploy. The box is no staffer, and a
            # source of its own here would read the same desk twice.
            await cls._retry_refused()
            return 0
        walk = await HubProxy.walk("project")
        driver = DataDriver.loaded(cls.provider)
        if not walk.complete or driver is None:
            return 0
        await cls._retry_refused({str(p.get("id") or "") for p in walk.rows if (p.get("helpdesk") or {}).get("enabled")})
        made = 0
        for project in walk.rows:
            desk = project.get("helpdesk") or {}
            desk_id = str(project.get("id") or "").strip()
            if not desk.get("enabled") or not desk_id:
                continue
            # The staffer's own source: a desk agent's source on the same desk is the agent's, not theirs.
            owner = await default_owner()
            held = await DataSource.find_for_account(cls.provider, cls.identity_config_key, desk_id, owner=owner)
            if held is not None:
                continue
            name = str(desk.get("display_name") or project.get("name") or desk_id)
            config = driver.create_config(**{cls.identity_config_key: desk_id})
            try:
                await driver.create_source(config, name=name, owner=owner).save()
            except AssetPathCollisionError:
                # Two desks may share a name (a source's folder is named by it): the second is told apart by
                # its id, or its staff would never receive its tickets.
                await driver.create_source(config, name=f"{name} ({desk_id[:8]})", owner=owner).save()
            made += 1
        return made

    @classmethod
    async def _retry_refused(cls, desks: set[str] | None = None) -> None:
        """Wake the sources a 401 parked (the hub restarted, the login lapsed, a read before the sign-in was
        complete): the sign-in that just succeeded is the news they waited for. Whoever owns them: a desk agent
        served on its staffer's machine reads with the same login. *desks* narrows it to those the login staffs."""
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.ingest.health import ACCESS_DENIED, SourceHealth  # noqa: PLC0415

        for source in await DataSource.get_all({"match": {"provider": cls.provider}}):
            refused = source.error_code == ACCESS_DENIED and source.health == SourceHealth.CONFIG_ERROR
            if refused and (desks is None or choice_id(source.config.get(cls.identity_config_key)) in desks):
                await source.poll_now()

    # ── read: the desk ──────────────────────────────────────────────────────
    def require_ready(self) -> None:
        if not self.desk:
            raise Rejected("This help-desk source needs its desk (config.desk_project_id).")

    async def _read_pool(self) -> list[PoolEntry]:
        """Every ticket in the pool, picked up or not, newest activity first."""
        self.require_ready()
        rows = rows_of(
            await self.hub.get("project", self.desk, "helpdesk_conversations", params={"include_closed": "true"})
        )
        self._requesters = {
            str(row.get("conversation_id") or "").strip(): str(row.get("initiated_by") or "") for row in rows
        }
        pool = []
        for row in rows:
            ticket = str(row.get("conversation_id") or "").strip()
            if ticket:
                updated_at = str(row.get("updated_at") or "")
                pool.append(
                    PoolEntry(ticket, change_token(row.get("message_count"), updated_at, row.get("status")), updated_at)
                )
        return newest_first(pool)

    def _item_of(self, conversation: str, fm: dict) -> MessageItem:
        from flow_sdk.builtin.flow_message import FlowMessageKind  # noqa: PLC0415

        item = super()._item_of(conversation, fm)
        if fm.get("kind") == FlowMessageKind.TICKET_EVENT.value:
            # The desk's own pickup line answered as a message ran a second turn on the session still in use.
            return MessageItem(origin=item.origin, data=item.data.model_copy(update={"quiet": True}))
        requester, sender = self._requesters.get(conversation), str(fm.get("sender_id") or "").strip()
        # An unknown requester leaves the author the customer: the less trusted of the two.
        if not requester or not sender or sender == requester:
            return item
        return MessageItem(origin=item.origin, data=item.data.model_copy(update={"from_team": True}))

    @classmethod
    def wants(cls, tag: str, data: dict) -> bool:
        return tag == ARRIVED_TAG

    @classmethod
    def team_author(cls, data: Any) -> bool:
        return bool(getattr(data, "from_team", False))

    # ── is a person on it ────────────────────────────────────────────────────
    async def _ticket_row(self, conversation: str) -> dict:
        """The ticket as the desk's queue shows it now: a live read, so a pickup made while a turn ran is seen."""
        ticket = str(conversation or "").strip()
        if not ticket:
            return {}
        self.require_ready()
        rows = rows_of(
            await self.hub.get("project", self.desk, "helpdesk_conversations", params={"include_closed": "true"})
        )
        return next((row for row in rows if str(row.get("conversation_id") or "").strip() == ticket), {})

    async def attended(self, conversation: str) -> bool:
        """Whether the ticket is out of the agent's hands now: its assistant is disabled -- a person picked it up, or
        switched it off -- and no one enabled it again (the hub's ``assistant_enabled``; on a hub without it, anyone in
        ``picked_up_by``, which lists people only). A closed ticket counts as handled: a turn that closed it (its last
        act) sends nothing after the close."""
        from flow_sdk.builtin.conversation import ConversationStatus  # noqa: PLC0415

        row = await self._ticket_row(conversation)
        enabled = row.get("assistant_enabled")
        handled = bool(row.get("picked_up_by")) if enabled is None else not enabled
        return handled or row.get("status") == ConversationStatus.CLOSED

    async def silenced(self, conversation: str) -> bool:
        """The hub says the ticket's assistant is disabled (a hub without that field never says so)."""
        return (await self._ticket_row(conversation)).get("assistant_enabled") is False

    # ── steers, pulled from the hub ─────────────────────────────────────────
    async def queued_steers(self) -> list[dict]:
        """The steers the hub holds for the agent this source asks as: its own login on its machine, or the agent this
        computer names (``binding.acting_as``). A source asking as a person has none."""
        agent = await self.hub.agent()
        return rows_of(await self.hub.get("agent", agent, "steers")) if agent else []

    async def report_steer(self, message_id: str, status: str) -> None:
        agent = await self.hub.agent()
        if not agent:
            raise Rejected("only an agent's own source reports its steers")
        await self.hub.post("agent", {"status": status}, agent, "steers", sub_path=message_id)

    async def hand_to_team(self, conversation: str, text: str) -> None:
        """The reply goes to the ticket's team conversation as a draft guest message: screened like any, read only by
        the team."""
        await self.hub.post("conversation", {"text": text, "draft": True}, conversation, "guest_message")

    # ── send: pick up, then answer ──────────────────────────────────────────
    async def prepare_answer(self, conversation: str) -> None:
        """Pick the ticket up before the post. The hub fans a ticket out to participants only, so pickup
        is what makes the answer (and the guest's next word) reach this machine; the hub makes a second
        pickup a no-op, so it is always sent rather than paid for with a read first."""
        await self.hub.post("conversation", {}, conversation, "pickup")


__all__ = ["CHANNEL", "HelpdeskMessageData", "HelpdeskSource", "HubTransport"]
