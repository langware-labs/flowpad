"""The hold on a message from an untrusted sender, and its release.

A message whose sender the user has not trusted is stamped ``classification="blocked"`` on arrival
(``message_tags.enroll``): it is not classified, runs no automation (one its tags queue waits), and its
arrival is not announced to rules. Only the user lifts it — for one message (:func:`release`, "Run once") or by trusting the
contact (``User.set_trusted`` → :func:`release_contacts`, "Run always").

A BLOCKED CONTACT (``User.blocked``, "Block") is another thing than a held message: the user refused the
sender. Their messages stay held, and a conversation only blocked contacts wrote in is stamped
``Conversation.blocked`` (:func:`restamp`), which the stream inbox does not list.

Desktop only: a message on a channel an Agent answers is held only when the agent's own gate
(``agent_serve.admits``) refuses its sender.
"""
from __future__ import annotations

from flow_sdk.contacts.identity import like_patterns, sender_key
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile

BLOCKED = "blocked"


def held(message) -> bool:
    """Whether ``message`` waits for the user's approval of its sender."""
    state = getattr(message, "message_processing", None)
    return state is not None and state.classification == BLOCKED


async def admitted_by_agent(message) -> bool:
    """Whether the message arrived on a data source an Agent owns, from a sender that source admits.

    Asked on arrival, the way the serve loop asks (the lists re-read first): the loop itself asks only
    when it answers, after the classifier and the tag automations."""
    source_id = str(getattr(message.origin_local, "data_source_id", "") or "") if message.origin_local else ""
    if not source_id:
        return False
    from flow_sdk.builtin.agent_mailbox import refresh_policy_for  # noqa: PLC0415
    from flow_sdk.builtin.agent_serve import admits  # noqa: PLC0415
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import is_agent_owner, owner_of  # noqa: PLC0415

    source = await DataSource.get_by_id(source_id)
    if source is None or not is_agent_owner(await owner_of(source)):
        return False
    await refresh_policy_for(source)
    return admits(source, message.sender.address if message.sender else "")


async def _messages_where(field: str, op: str, *values: str) -> list:
    """The messages whose ``field`` answers ``op`` for any of ``values``, in one read."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    clauses = [ExpressionNode(op=QueryOp(op), operands=[field, value]) for value in values]
    match = clauses[0] if len(clauses) == 1 else ExpressionNode(op=QueryOp.OR, operands=clauses)
    return await FlowMessage.get_all(QueryFilter(match=match), hydrate=False) or []


async def _blocked_keys(messages: list) -> set[str]:
    """The ``sender_key`` of every sender of ``messages`` who is a contact the user blocked."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    senders = {sender_key(m.sender): m.sender for m in messages}
    return {key for key, sender in senders.items() if await User.sender_blocked(sender)}


def _stamp_of(conversation) -> tuple:
    return int(conversation.untrusted_count or 0), bool(conversation.blocked), conversation.sender_contact


async def restamp(conversation_ids) -> None:
    """Stamp what the senders' verdicts make of these conversations, from one read of their messages:
    ``untrusted_count``, the senders a message is held from, and ``blocked``, whether everything received
    came from contacts the user blocked."""
    from flow_sdk import stream_inbox  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    received: dict[str, list] = {str(i): [] for i in conversation_ids if i}
    if not received:
        return
    self_ids = await User.self_ids()
    for message in await _messages_where("conversation_id", "$EQ", *received):
        sender = message.sender
        if not message.outbound and sender is not None and sender.names_someone and not sender.authored_by(self_ids):
            received[str(message.conversation_id)].append(message)
    refused = await _blocked_keys([m for messages in received.values() for m in messages])
    contacts: dict[str, object] = {}
    moved = False
    stamped = {str(c.id): _stamp_of(c) for c in await Conversation.get_all(
        QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", list(received)]))) or []}
    for conversation_id, messages in received.items():
        wrote = {sender_key(m.sender) for m in messages}
        untrusted = {sender_key(m.sender) for m in messages if held(m)} - refused
        stamp = (len(untrusted), bool(wrote) and wrote <= refused, await _sender_contact(messages, contacts))
        if stamped.get(conversation_id, stamp) == stamp:
            continue
        # Held: another message may be adding its sender to the row right now, and this save writes the whole row.
        async with Conversation.held(conversation_id) as conversation:
            if conversation is None or _stamp_of(conversation) == stamp:
                continue
            moved = moved or bool(conversation.blocked) != stamp[1]
            conversation._set_projection("untrusted_count", stamp[0], PROJECTION_SENTINEL)
            conversation._set_projection("blocked", stamp[1], PROJECTION_SENTINEL)
            conversation._set_projection("sender_contact", stamp[2], PROJECTION_SENTINEL)
            await conversation.save(None, notify=True)
    if moved:
        stream_inbox.touch("senders-judged")


async def _sender_contact(messages: list, contacts: dict):
    """Who wrote these messages from another channel, as the row shows them: their contact, the matcher's
    state on them, and the Flowpad user they may be. None when no such sender has a contact."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.schema.data_spec.contact_match_spec import SenderCandidate, SenderContactSpec  # noqa: PLC0415
    from flow_sdk.schema.data_spec.message_sender_spec import SenderKind  # noqa: PLC0415

    sender = next((m.sender for m in messages if m.sender.kind is SenderKind.EXTERNAL), None)
    if sender is None:
        return None
    key = sender.wire_id
    if key not in contacts:
        contacts[key] = await User.find_for_sender(sender)
    contact = contacts[key]
    if contact is None:
        return None
    ckey = f"candidate:{contact.match_candidate}"
    if contact.match_candidate and ckey not in contacts:
        contacts[ckey] = await User.get_by_id(contact.match_candidate)
    candidate = contacts.get(ckey) if contact.match_candidate else None
    return SenderContactSpec(
        id=str(contact.id), display_name=contact.name or "", matching=bool(contact.match_call),
        candidates=[SenderCandidate(id=str(candidate.id), display_name=candidate.name or "", email=candidate.email or "",
                                    reasons=list(contact.match_reasons))] if candidate is not None else [])


async def restamp_people(keys: set[str]) -> None:
    """:func:`restamp` every conversation somebody known by one of ``keys`` (``contacts.identity``) wrote in."""
    if not keys:
        return
    wrote = await _messages_where("sender", "$LIKE", *like_patterns(keys))
    await restamp({m.conversation_id for m in wrote if sender_key(m.sender) in keys})


async def release(message_id: str, *, recount: bool = True):
    """The user lets one held message run: it is classified now, its arrival is announced to rules, and an asset it
    gives is installed when they had asked for it. The sender stays untrusted. Answers the message, or None when it was
    not held."""
    from flow_sdk.asset_exchange import share_arrived  # noqa: PLC0415
    from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415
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
    from flow_sdk.builtin import reply_callbacks  # noqa: PLC0415

    await reply_callbacks.released(message)
    create_detached_task(share_arrived(message_id), name=f"asset-share-released:{message_id}")
    if recount:
        await restamp([message.conversation_id])
    return message


async def release_contacts(contacts: list) -> None:
    """Release every held message these contacts wrote from an account trusted now (``User.trusts``): one read of the
    held messages for all of them, and none when nobody among them is trusted."""
    known = {key: c for c in contacts if c.trusted or c.is_local for key in c.person_keys}
    if not known:
        return
    conversations = set()
    for message in await _messages_where("message_processing", "$LIKE", f"%{BLOCKED}%"):
        contact = known.get(sender_key(message.sender))
        if contact is None or not held(message) or not contact.trusts(message.sender):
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
        if (key := sender_key(message.sender)) not in refused:
            senders.setdefault(key, (message.sender, message.sender_name))
    return list(senders.values())


async def held_profiles(conversation_id: str) -> list[ContactProfile]:
    """:func:`held_senders`, an account each (a Flowpad user's email, when known), under the name the user knows them
    by, else the one they wrote under."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    profiles = []
    for sender, given in await held_senders(conversation_id):
        contact = await User.find_for_sender(sender)
        channel, address = sender.channel, sender.address
        if not channel:
            email = contact.email if contact is not None else None
            channel, address = ("email", email) if email else ("flowpad", sender.id)
        name = (contact.name if contact is not None else None) or given or None
        profiles.append(ContactProfile(channel=channel, address=address, name=name))
    return profiles


__all__ = ["BLOCKED", "admitted_by_agent", "held", "held_profiles", "held_senders", "release", "restamp", "restamp_people",
           "release_contacts"]
