"""The stream inbox as a decision subject: a projected message is what a stream inbox rule decides about.

Answers for events whose target is a ``source_item`` — the ``stream_inbox.<provider>.message.projected``
family — with a ``MessageState`` built from the message's hydrated row; ``ConversationMessageSubject``
answers the same family for a Flowpad conversation message (target ``flow_message``). Our own and our
agents' messages are never caught: that is the subject's rule, not a setting. A teammate writing in a
Flowpad conversation is a person too — only OUR user ids are "own".
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, ClassVar, Optional

from flow_sdk.automations.decision_subjects import NotCaught
from flow_sdk.schema.data_spec.compute_op_spec import LaunchContext
from flow_sdk.schema.data_spec.decision_spec import YesNoQuestion
from flow_sdk.schema.data_spec.message_state_spec import MessageState, message_head
from flow_sdk.tags.envelope import parse_target

logger = logging.getLogger(__name__)

#: The handling notices in flight (a task must be held to run to its end).
_NOTICES: set = set()

#: Every tag whose events name a projected message.
MESSAGE_PROJECTED = "stream_inbox.*.message.projected"


class MessageSubject:
    scope_key: ClassVar[str] = "MESSAGE"
    kind: ClassVar[str] = MessageState.spec_kind
    target_type: ClassVar[str] = "source_item"
    tag_patterns: ClassVar[tuple[str, ...]] = (MESSAGE_PROJECTED,)
    when_text: ClassVar[str] = "When a message arrives"

    async def of(self, target: str) -> MessageState:
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

        _, item_id = parse_target(str(target))
        fm = await FlowMessage.get_one({"source_item_id": item_id}) if item_id else None
        if fm is None:
            raise NotCaught("the message is not in the stream inbox")
        return state_of(fm, await _self_ids())

    def from_text(self, text: str) -> MessageState:
        return MessageState.from_text(text)

    def question_for(self, sentence: str) -> YesNoQuestion:
        return YesNoQuestion(
            instructions=f"Is this true of the message (`text`, `subject`, `files`, from `sender`): {sentence.strip().rstrip('.?')}?"
        )

    def launch_context(self, state: MessageState) -> LaunchContext:
        chips = [f"flow_message-{state.message_id}"] if state.message_id else []
        return LaunchContext(
            shared_context_entities=chips,
            target_typeid_str=f"conversation-{state.conversation_id}" if state.conversation_id else "",
        )

    async def workdir(self, state: MessageState) -> Optional[Path]:
        """The project folder the message's conversation is filed under, when it has one here."""
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
        from flow_sdk.builtin.remote_worker_session import project_folder  # noqa: PLC0415

        conversation = await Conversation.get_by_id(state.conversation_id) if state.conversation_id else None
        folder = await project_folder(getattr(conversation, "project_id", None))
        return Path(folder) if folder else None

    def brief(self, state: MessageState) -> str:
        """Which message started the run and how to read it, with the read commands a manual start from
        the message gives (`buildMessageStartPrompt` in the UI)."""
        if not state.message_id:
            return ""
        message = f"flow_message-{state.message_id}"
        said = (f"This run started because the message {message} arrived; that message is what it is about. "
                f"Read it in full with its attachments: `flow conversation message {message}`.")
        if state.conversation_id:
            said += (" For background only, read what led up to it with "
                     f"`flow conversation show conversation-{state.conversation_id} --last 30`.")
        return said

    async def recent(self, trigger: Any, limit: int) -> list[MessageState]:
        """Recent inbound messages on the rule's sources (every source when it names none)."""
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
        from flow_sdk.stream_inbox.projection import is_message  # noqa: PLC0415

        scoped = (parse_target(s) for s in (getattr(trigger, "tag_scope", None) or []))
        sources = [sid for stype, sid in scoped if stype == "data_source" and sid]
        # Newest first from the database; a few more than asked, since own and outbound messages are
        # refused after the read. Then every message row in ONE query.
        items = (
            await SourceItem.get_all(
                QueryFilter(
                    match=ExpressionNode(op=QueryOp.IN, operands=["data_source_id", sources]) if sources else None,
                    order_by=[{"occurred_at": "desc"}, {"created_date": "desc"}],
                    limit=limit * 3,
                )
            )
            or []
        )
        items = [i for i in items if is_message(i)]
        if not items:
            return []
        messages = (
            await FlowMessage.get_all(
                QueryFilter(
                    match=ExpressionNode(op=QueryOp.IN, operands=["source_item_id", [str(i.id) for i in items]]),
                )
            )
            or []
        )
        by_item = {str(fm.source_item_id): fm for fm in messages}
        self_ids = await _self_ids()
        out: list[MessageState] = []
        for item in items:
            fm = by_item.get(str(item.id))
            if fm is None:
                continue
            try:
                out.append(state_of(fm, self_ids))
            except NotCaught:
                continue
            if len(out) >= limit:
                break
        return out

    def subject_id(self, state: MessageState) -> str:
        return state.message_id

    async def by_id(self, subject_id: str) -> MessageState:
        return state_of(await _message(subject_id), await _self_ids())

    async def test_event(self, subject_id: str) -> dict[str, Any]:
        """The projected envelope the message arrived on, minus its tag (the caller's own sample)."""
        from flow_sdk.stream_inbox.stream_inbox_on_tag import projected_envelope  # noqa: PLC0415

        fm = await _message(subject_id)
        if not fm.source_item_id:
            raise LookupError("that message did not come in on a channel")
        origin = getattr(fm, "origin_local", None)
        envelope = projected_envelope("", str(fm.source_item_id), str(getattr(origin, "data_source_id", "") or ""))
        return {key: envelope[key] for key in ("target", "data", "scope") if key in envelope}

    def on_fired(self, state: MessageState, event: Any) -> None:
        """The existing handling notice, on the cause's own provider segment."""
        from flow_sdk.stream_inbox.stream_inbox_on_tag import emit_message_status  # noqa: PLC0415

        try:
            segment = str(getattr(event, "tag", "") or "").split(".")[1]
            source_id = str((getattr(event, "data", None) or {}).get("source_id") or "")
            if source_id:
                emit_message_status(_Source(source_id, segment), state.origin_key or state.message_id)
        except Exception:  # noqa: BLE001 — a notice, never the fire
            logger.debug("handling notice failed", exc_info=True)


class _Source:
    """What ``emit_message_status`` reads off a source — the id and the provider the cause tag names —
    so the notice is the ONE emitter's, without loading the row on the fire path."""

    __slots__ = ("id", "provider")

    def __init__(self, source_id: str, provider: str) -> None:
        self.id = source_id
        self.provider = provider


class ConversationMessageSubject(MessageSubject):
    """A Flowpad conversation message from the hub — same state, same family, its own target."""

    target_type: ClassVar[str] = "flow_message"

    async def of(self, target: str) -> MessageState:
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

        _, message_id = parse_target(str(target))
        try:
            fm = await _message(message_id)
        except LookupError:
            raise NotCaught("no such message") from None
        state = state_of(fm, await _self_ids())
        # A conversation message has no subject line of its own: the conversation's title stands for it,
        # so a rule can tell which conversation the message is in.
        conversation = await Conversation.get_by_id(state.conversation_id) if state.conversation_id else None
        title = str(getattr(conversation, "title", "") or "")
        return state.model_copy(update={"subject": title}) if title else state

    def on_fired(self, state: MessageState, event: Any) -> None:
        """A hub conversation message woke a rule: tell the hub we are working on it ("working..." for the sender)."""
        super().on_fired(state, event)
        import asyncio  # noqa: PLC0415

        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

        if not (state.conversation_id and state.message_id):
            return

        async def _tell() -> None:
            try:
                # Over HTTP, as every action an agent calls: the hub refuses an agent's write on the WS.
                await HubProxy.call(
                    "POST",
                    BuiltinEntityType.CONVERSATION,
                    str(state.conversation_id),
                    "mark_handling",
                    payload={"flow_message_ids": [str(state.message_id)]},
                )
            except Exception:  # noqa: BLE001 — a notice, never the fire
                logger.info("handling notice to the hub failed", exc_info=True)

        try:
            task = asyncio.get_running_loop().create_task(_tell())
            _NOTICES.add(task)  # a task nobody holds can be collected mid-run
            task.add_done_callback(_NOTICES.discard)
        except RuntimeError:
            logger.debug("no loop for the handling notice")

    async def test_event(self, subject_id: str) -> dict[str, Any]:
        from flow_sdk.stream_inbox.stream_inbox_on_tag import conversation_message_envelope  # noqa: PLC0415

        fm = await _message(subject_id)
        envelope = conversation_message_envelope(str(fm.id), str(fm.conversation_id or ""))
        return {key: envelope[key] for key in ("target", "data", "scope")}


def _attachment_names(fm: Any) -> list[str]:
    """What the message carried, by name: a file's name, a URL, ``prompt``, or an entity's type
    (``claude_session``) — so a message that is only an attachment still says what it is. The
    message's own conversation and itself (carried as references) are not things it carried."""
    from flow_sdk.builtin.flow_message import AttachmentType  # noqa: PLC0415

    own = {f"conversation-{getattr(fm, 'conversation_id', '')}", f"flow_message-{getattr(fm, 'id', '')}"}
    names: list[str] = []
    for a in getattr(fm, "attachment", None) or []:
        data = str(a.data or "")
        if a.attachment_type is AttachmentType.TYPE_ID:
            name = "" if data in own else data.rsplit("-", 5)[0]
        elif a.attachment_type is AttachmentType.FILE:
            name = data.rsplit("/", 1)[-1]
        elif a.attachment_type is AttachmentType.PROMPT:
            name = "prompt"
        else:
            name = data
        if name and name not in names:
            names.append(name)
    return names


async def _self_ids() -> set[str]:
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    return await User.self_ids()


async def _message(message_id: str) -> Any:
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    fm = await FlowMessage.get_by_id(message_id) if message_id else None
    if fm is None:
        raise LookupError("no such message")
    return fm


def state_of(fm: Any, self_ids: set[str], *, allow_foreign_agents: bool = False) -> MessageState:
    """A ``FlowMessage`` (hydrated) as the state. Our own and our agents' messages are refused; a
    person-sender is ours only when its id is one of ``self_ids`` (``User.self_ids()``)."""
    from flow_sdk.schema.data_spec.message_sender_spec import SenderKind  # noqa: PLC0415

    sender = getattr(fm, "sender", None)
    if (
        getattr(fm, "outbound", False)
        or (sender is not None and sender.kind is SenderKind.AGENT and not allow_foreign_agents)
        or (sender is not None and sender.kind is SenderKind.USER and str(sender.id or "") in self_ids)
    ):
        raise NotCaught("own message")
    return message_state(fm)


def message_state(fm: Any) -> MessageState:
    """The state of any ``FlowMessage``, with no refusal: for a person asking about one message by hand.
    What starts automations goes through ``state_of``."""
    from flow_sdk.schema.data_spec.message_sender_spec import SenderKind  # noqa: PLC0415

    sender = getattr(fm, "sender", None)
    envelope = getattr(fm, "envelope", None)
    who = ""
    if envelope is not None and envelope.sender is not None:
        name = str(getattr(envelope.sender, "name", "") or "")
        address = str(getattr(envelope.sender, "email", "") or getattr(envelope.sender, "address", "") or "")
        who = f"{name} <{address}>" if name and address else name or address
    if not who:
        who = str(getattr(fm, "sender_name", "") or "") or (
            f"{sender.channel}:{sender.address}" if sender is not None and sender.kind is SenderKind.EXTERNAL else ""
        )
    origin = getattr(fm, "origin", None)
    channel = str(getattr(origin, "channel", "") or getattr(origin, "provider", "") or "")
    text = str(getattr(fm, "text", "") or "")
    head, cut = message_head(text)
    received = getattr(fm, "received_at", None) or (envelope.sent_at if envelope is not None else None)
    return MessageState(
        channel=channel,
        sender=who,
        subject=str(getattr(envelope, "subject", "") or "") if envelope is not None else "",
        text=head,
        text_cut=cut,
        received_at=received.isoformat() if hasattr(received, "isoformat") else (str(received) if received else None),
        conversation_id=str(getattr(fm, "conversation_id", "") or ""),
        message_id=str(getattr(fm, "id", "") or ""),
        origin_key=str(getattr(origin, "key", "") or ""),
        files=_attachment_names(fm),
    )
