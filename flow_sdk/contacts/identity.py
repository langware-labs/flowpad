"""Who an address is. Two people are one person when they share a key (``person_key``): this module asks that one
rule with each channel's own ``address_kind``, for every shape a person arrives in — a message's sender, a
participant, an account on a card. No caller compares addresses itself.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Optional

from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind, ContactProfile, person_key
from flow_sdk.schema.data_spec.message_sender_spec import MessageSender, SenderKind


def key_of(channel: str, address: Optional[str]) -> str:
    """Who ``address`` on ``channel`` is."""
    from flow_sdk.builtin.conversation_channel import address_kind_of  # noqa: PLC0415

    return person_key(address_kind_of(channel), channel, address)


def email_key(email: Optional[str]) -> str:
    return person_key(AddressKind.EMAIL, "email", email)


def user_key(user_id: Optional[str]) -> str:
    """A Flowpad user, by their hub id (or the id of their row here); an email names whoever has it."""
    return person_key(AddressKind.FLOWPAD, "flowpad", user_id)


def sender_key(sender: Optional[MessageSender]) -> str:
    """Who wrote a message; ``""`` for an agent and for a notice nobody wrote."""
    if sender is None or sender.kind is SenderKind.AGENT:
        return ""
    return user_key(sender.id) if sender.kind is SenderKind.USER else key_of(sender.channel, sender.address)


def is_phone(key: str) -> bool:
    """Whether ``key`` is a phone number: one person's everywhere, and the one key somebody else can speak from
    (a WhatsApp number is proven, the same number on a call is only what the caller said)."""
    return key.startswith("phone:")


def keys_of(accounts: Iterable[ContactProfile]) -> set[str]:
    """Whose ``accounts`` these are."""
    return {key_of(a.channel, a.address) for a in accounts} - {""}


def participant_keys(person: Mapping[str, Any]) -> set[str]:
    """Every key a participant (a roster's row, a picked person) is known by."""
    def text(name: str) -> str:
        value = person.get(name)
        return value if isinstance(value, str) else ""

    keys = {user_key(text("user_id")), email_key(text("email") or text("user_email"))}
    return (keys | {key_of(text("channel"), text("address")) if text("channel") else ""}) - {""}


async def shown_name(sender: Optional[MessageSender], given: str = "") -> str:
    """What to call whoever wrote a message: the name the user knows them by, else ``given`` (the channel's name for
    them). Asked when it is shown, never written into a message that can leave this computer."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    person = await User.find_for_sender(sender)
    return (person.name if person is not None else None) or given


def like_patterns(keys: Iterable[str]) -> list[str]:
    """What a stored address of one of ``keys`` looks like to SQL, in a JSON column: a net whose catch the caller
    still judges by key. A number may be stored with separators between any two digits; a letter outside ASCII is
    stored escaped, and is left open when it has a capital (the key is folded, the stored address is not)."""
    def stored(ch: str) -> str:
        if ch in '"\\%' or not (ch.isascii() or ch.lower() == ch.upper()):
            return "%"
        return ch if ch.isascii() else json.dumps(ch)[1:-1]

    split = (key.partition(":") for key in sorted(keys))
    return ["%".join(value) if kind == "phone" else "".join(map(stored, value)) for kind, _, value in split]


__all__ = ["email_key", "is_phone", "key_of", "keys_of", "like_patterns", "participant_keys", "sender_key", "shown_name",
           "user_key"]
