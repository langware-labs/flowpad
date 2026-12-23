"""The people of a conversation, changed from here: add a person, take one off.

A channel says whether it can (``ChannelSpec.people``), never its name: on ``recipients`` (email) the people
are whoever a message is addressed to, so adding one puts them among the conversation's people and the next
reply copies them (``copied``) -- nothing is sent by adding. On ``none`` it is refused, saying where instead.
"""

from __future__ import annotations

from typing import Any, Iterable

from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile, fold_address
from flow_sdk.sources.capabilities import People
from flow_sdk.sources.families import channel_class


def _profiles(conversation, people: Iterable) -> list[ContactProfile]:
    """``people`` (addresses, or dicts with ``address`` and ``name``) as profiles on the conversation's
    channel, each address once."""
    out: dict[str, ContactProfile] = {}
    for person in people:
        person = {"address": person} if isinstance(person, str) else person
        address, name = str(person.get("address") or "").strip(), str(person.get("name") or "").strip()
        if address:
            out.setdefault(fold_address(address), ContactProfile(channel=conversation.channel, address=address, name=name or None))
    if not out:
        raise ValueError("name at least one person to add")
    return list(out.values())


async def add_people(conversation, people: Iterable) -> list[ContactProfile]:
    """Add ``people`` to ``conversation``; answers the ones that were new."""
    spec = conversation.channel_spec
    if spec.people != "recipients":
        raise ValueError(f"people are added in {spec.title}, not here")
    profiles = _profiles(conversation, people)
    known = {fold_address(a) for a in conversation.address or []}
    new = [p for p in profiles if fold_address(p.address) not in known]
    if new:
        drawn = {fold_address(p.address) for p in conversation.participants}
        conversation.address = [*(conversation.address or []), *(p.address for p in new)]
        conversation.participants = [*conversation.participants, *(p for p in new if fold_address(p.address) not in drawn)]
        await conversation.save()
    return new


async def remove_people(conversation, addresses: Iterable[str]) -> None:
    """Take ``addresses`` off a conversation whose people are its recipients: the next reply no longer
    copies them. Somebody who writes there again is one of its people again. The one the next reply is
    addressed to is refused (it would still go to them), and the last one stays -- a conversation is with
    somebody."""
    spec = conversation.channel_spec
    if spec.people != "recipients":
        raise ValueError(f"people are removed in {spec.title}, not here")
    gone = {fold_address(a) for a in addresses if fold_address(a)}
    kept = [a for a in conversation.address or [] if fold_address(a) not in gone]
    if not kept:
        raise ValueError("a conversation is with somebody: the last person stays")
    answered = (await reply_people(conversation))["to"]  # empty: no reply can go out, so none can reach them
    if fold_address(answered) in gone:
        raise ValueError(f"the next reply goes to {answered}: they cannot be removed")
    conversation.address = kept
    conversation.participants = [p for p in conversation.participants if fold_address(p.address) not in gone]
    await conversation.save()


def copies_people(driver: Any) -> bool:
    """Whether ``driver``'s channel copies a conversation's other people on a reply."""
    channel = channel_class(getattr(driver, "cls", None))
    return channel is not None and channel.capabilities.people is People.RECIPIENTS


def _others(conversation, to: str) -> list[str]:
    """The conversation's people but the one a reply is written ``to``."""
    return [a for a in (conversation.address if conversation else None) or [] if fold_address(a) != fold_address(to)]


async def copied(driver: Any, conversation_id: str | None, to: str) -> list[str]:
    """Who a reply to ``to`` copies: the conversation's other people. Nobody -- and nothing is read -- on a
    channel whose people are not its recipients."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    if not conversation_id or not copies_people(driver):
        return []
    return _others(await Conversation.get_one({"id": conversation_id}), to)


async def reply_people(conversation, reply_to: str | None = None) -> dict[str, Any]:
    """Who a reply sent from here now goes to: ``{to, cc}``, asked of the send's own resolution.
    ``reply_to`` is the message being answered (its id), else the reply answers the newest. ``to`` is empty
    where no reply can go out."""
    from flow_sdk.stream_inbox.outbound import ChannelSendUnavailable, quoting, resolve_reply_target  # noqa: PLC0415

    try:
        target = await resolve_reply_target(str(conversation.id))
        if reply_to:
            target = await quoting(target, reply_to)
    except ChannelSendUnavailable:
        return {"to": "", "cc": []}
    return {"to": target.to, "cc": _others(conversation, target.to) if copies_people(target.driver) else []}


__all__ = ["add_people", "copied", "copies_people", "remove_people", "reply_people"]
