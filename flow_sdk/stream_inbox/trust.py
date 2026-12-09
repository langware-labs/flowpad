"""The hold on a message from an untrusted sender, and its release.

A message whose sender the user has not trusted is stamped ``classification="blocked"`` on arrival
(``message_tags.enroll``): it is not classified, queues no automation, and its arrival is not announced
to rules. Only the user lifts it — for one message (:func:`release`, "Run once") or by trusting the
contact (``User.set_trusted`` → :func:`release_contacts`, "Run always").

Desktop only: a message on a channel an Agent answers is never held; the agent's own gate decides.
"""
from __future__ import annotations

BLOCKED = "blocked"


def held(message) -> bool:
    """Whether ``message`` waits for the user's approval of its sender."""
    state = getattr(message, "message_processing", None)
    return state is not None and state.classification == BLOCKED


async def answered_by_agent(message) -> bool:
    """Whether the message arrived on a data source an Agent owns."""
    source_id = str(getattr(message.origin_local, "data_source_id", "") or "") if message.origin_local else ""
    if not source_id:
        return False
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import _agent_sender_for  # noqa: PLC0415

    source = await DataSource.get_by_id(source_id)
    return source is not None and await _agent_sender_for(source) is not None


async def _blocked_messages(conversation_id: str | None = None) -> list:
    """The held messages — of one conversation, or all of them."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    match = ExpressionNode(op=QueryOp.LIKE, operands=["message_processing", f"%{BLOCKED}%"])
    if conversation_id:
        match = ExpressionNode(op=QueryOp.AND, operands=[
            ExpressionNode(op=QueryOp.EQ, operands=["conversation_id", conversation_id]), match])
    return [m for m in await FlowMessage.get_all(QueryFilter(match=match), hydrate=False) or [] if held(m)]


def _sender_key(message) -> str:
    """Who wrote a message, as one key: what makes two held messages the same sender."""
    return message.sender.wire_id if message.sender is not None else str(message.sender_id or "")


async def recount_untrusted(conversation_id: str) -> None:
    """Stamp ``Conversation.untrusted_count``: how many :func:`held_senders` it has."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL  # noqa: PLC0415

    if not conversation_id:
        return
    senders = await held_senders(str(conversation_id))
    conversation = await Conversation.get_by_id(str(conversation_id))
    if conversation is not None and int(conversation.untrusted_count or 0) != len(senders):
        conversation._set_projection("untrusted_count", len(senders), PROJECTION_SENTINEL)
        await conversation.save(None, notify=True)


async def release(message_id: str, *, recount: bool = True):
    """The user lets one held message run: it is classified now and its arrival is announced to rules.
    The sender stays untrusted. Answers the message, or None when it was not held."""
    from flow_sdk.stream_inbox import message_tags  # noqa: PLC0415
    from flow_sdk.tags import publish_tag  # noqa: PLC0415

    rule = await message_tags.classifier()
    released = False

    def lift(m, s):
        nonlocal released
        if s.classification == BLOCKED:
            s.classification, s.classification_runs, released = "pending", True, True
            s.queue[:0] = message_tags._classifier_entry(rule)
        return m.tags

    message = await message_tags._update_message_processing(message_id, lift, wake_worker=True)
    if message is None or not released:
        return None
    publish_tag(await message_tags.message_event(message))
    if recount:
        await recount_untrusted(str(message.conversation_id or ""))
    return message


async def release_contacts(contacts: list) -> None:
    """Release every held message these contacts wrote: one read of the held messages for all of them."""
    conversations = set()
    for message in await _blocked_messages():
        if any(c.is_sender(message.sender) for c in contacts) and await release(str(message.id), recount=False) is not None:
            conversations.add(str(message.conversation_id or ""))
    for conversation_id in conversations:
        await recount_untrusted(conversation_id)


async def held_senders(conversation_id: str) -> list[tuple]:
    """Everyone a message of this conversation is held from, once each: (sender, the name they wrote under).
    A held message that names nobody (a channel's own notice) has no sender to trust; "Run once" releases it."""
    senders = {}
    for message in await _blocked_messages(str(conversation_id)):
        if message.sender is not None and message.sender.names_someone:
            senders.setdefault(_sender_key(message), (message.sender, message.sender_name))
    return list(senders.values())


__all__ = ["BLOCKED", "answered_by_agent", "held", "held_senders", "recount_untrusted", "release", "release_contacts"]
