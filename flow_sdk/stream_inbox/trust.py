"""The hold on a message from an untrusted sender, and its release.

A message whose sender the user has not trusted is stamped ``classification="blocked"`` on arrival
(``message_tags.enroll``): it is not classified, queues no automation, and its arrival is not announced
to rules. Only the user lifts it — for one message (:func:`release`, "Run once") or by trusting the
contact (``User.set_trusted`` → :func:`release_contacts`, "Run always").

A BLOCKED CONTACT (``User.blocked``, "Block") is another thing than a held message: the user refused the
sender. Their messages stay held, and a conversation only blocked contacts wrote in is stamped
``Conversation.blocked`` (:func:`restamp`), which the stream inbox does not list.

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


async def _messages_where(field: str, op: str, *values: str) -> list:
    """The messages whose ``field`` answers ``op`` for any of ``values``, in one read."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    clauses = [ExpressionNode(op=QueryOp(op), operands=[field, value]) for value in values]
    match = clauses[0] if len(clauses) == 1 else ExpressionNode(op=QueryOp.OR, operands=clauses)
    return await FlowMessage.get_all(QueryFilter(match=match), hydrate=False) or []


def _sender_key(message) -> str:
    """Who wrote a message, as one key: what makes two held messages the same sender."""
    return message.sender.wire_id if message.sender is not None else str(message.sender_id or "")


async def _blocked_keys(messages: list) -> set[str]:
    """The :func:`_sender_key` of every sender of ``messages`` who is a contact the user blocked."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    senders = {_sender_key(m): m.sender for m in messages}
    return {key for key, sender in senders.items() if await User.sender_blocked(sender)}


async def restamp(conversation_ids) -> None:
    """Stamp what the senders' verdicts make of these conversations, from one read of their messages:
    ``untrusted_count``, the senders a message is held from, and ``blocked``, whether everything received
    came from contacts the user blocked."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.core.entity.entity_model import suppress_store  # noqa: PLC0415
    from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL  # noqa: PLC0415

    received: dict[str, list] = {str(i): [] for i in conversation_ids if i}
    if not received:
        return
    self_ids = await User.self_ids()
    for message in await _messages_where("conversation_id", "$EQ", *received):
        sender = message.sender
        if not message.outbound and sender is not None and sender.names_someone and not sender.authored_by(self_ids):
            received[str(message.conversation_id)].append(message)
    refused = await _blocked_keys([m for messages in received.values() for m in messages])
    for conversation_id, messages in received.items():
        wrote = {_sender_key(m) for m in messages}
        untrusted = {_sender_key(m) for m in messages if held(m)} - refused
        stamp = (len(untrusted), bool(wrote) and wrote <= refused)
        conversation = await Conversation.get_by_id(conversation_id)
        if conversation is None or (int(conversation.untrusted_count or 0), bool(conversation.blocked)) == stamp:
            continue
        conversation._set_projection("untrusted_count", stamp[0], PROJECTION_SENTINEL)
        conversation._set_projection("blocked", stamp[1], PROJECTION_SENTINEL)
        with suppress_store():
            await conversation.save(None, notify=True)


async def _has_prior_held_from_sender(conversation_id: str, message) -> bool:
    """Whether ``conversation_id`` already holds an earlier held message from ``message``'s sender."""
    sender_id = message.sender_id
    if not sender_id:
        return False
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    key = _sender_key(message)
    prior = await FlowMessage.get_all(
        QueryFilter(
            match=ExpressionNode(
                op=QueryOp.AND,
                operands=[
                    ExpressionNode(op=QueryOp.EQ, operands=["conversation_id", str(conversation_id)]),
                    ExpressionNode(op=QueryOp.EQ, operands=["sender_id", sender_id]),
                    ExpressionNode(op=QueryOp.NE, operands=["id", str(message.id)]),
                    ExpressionNode(op=QueryOp.EQ, operands=["message_processing.classification", BLOCKED]),
                ],
            ),
            limit=1,
        ),
        hydrate=False,
    )
    return any(
        not m.outbound and m.sender is not None and m.sender.names_someone and _sender_key(m) == key
        for m in (prior or ())
    )


async def restamp_on_arrival(conversation, message) -> None:
    """Update ``conversation``'s trust stamp after ``message`` arrived, without scanning the whole
    thread when ``message`` cannot change ``(untrusted_count, blocked)``."""
    sender = message.sender
    if message.outbound or sender is None or not sender.names_someone:
        return
    if (
        not conversation.blocked
        and int(conversation.untrusted_count or 0) > 0
        and held(message)
        and await _has_prior_held_from_sender(conversation.id, message)
    ):
        return
    await restamp([conversation.id])


async def restamp_contacts(contacts: list) -> None:
    """:func:`restamp` every conversation these contacts wrote in."""
    names = {n for c in contacts for n in (*c.identity_tokens(), *(p.address for p in c.profiles)) if n}
    if not names:
        return
    # LIKE narrows the scan to messages naming one of them; ``is_sender`` decides.
    wrote = await _messages_where("sender", "$LIKE", *(f"%{name}%" for name in sorted(names)))
    await restamp({m.conversation_id for m in wrote if any(c.is_sender(m.sender) for c in contacts)})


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
        await restamp([message.conversation_id])
    return message


async def release_contacts(contacts: list) -> None:
    """Release every held message these contacts wrote: one read of the held messages for all of them."""
    conversations = set()
    for message in await _messages_where("message_processing", "$LIKE", f"%{BLOCKED}%"):
        if not held(message) or not any(c.is_sender(message.sender) for c in contacts):
            continue
        if await release(str(message.id), recount=False) is not None:
            conversations.add(message.conversation_id)
    await restamp(conversations)


async def held_senders(conversation_id: str) -> list[tuple]:
    """Everyone a message of this conversation is held from, once each: (sender, the name they wrote under).
    A held message that names nobody (a channel's own notice) has no sender to trust; "Run once" releases it.
    A blocked contact is not listed: the user already answered about them."""
    messages = [m for m in await _messages_where("conversation_id", "$EQ", str(conversation_id))
                if held(m) and m.sender is not None and m.sender.names_someone]
    refused = await _blocked_keys(messages)
    senders = {}
    for message in messages:
        if (key := _sender_key(message)) not in refused:
            senders.setdefault(key, (message.sender, message.sender_name))
    return list(senders.values())


__all__ = ["BLOCKED", "answered_by_agent", "held", "held_senders", "release", "restamp", "restamp_contacts",
           "release_contacts"]
