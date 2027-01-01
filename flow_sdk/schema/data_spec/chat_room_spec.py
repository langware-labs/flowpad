"""``ChatRoom`` — a place on a channel where several people write: a Slack channel, a WhatsApp group.

The same shape as a :class:`ContactProfile`, for a room instead of a person. ``Stakeholders`` is what a
project keeps of both. Local only: neither leaves this machine.
"""
from __future__ import annotations

from typing import ClassVar, Optional

from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile
from flow_sdk.schema.data_spec.spec import DataSpec


class ChatRoom(DataSpec):
    spec_kind: ClassVar[str] = "contacts.room"

    #: The conversation channel the room is on (``Conversation.channel``).
    channel: str
    #: The room as the channel addresses it: a channel id, a group id.
    address: str
    #: What the channel calls it, when it said.
    name: Optional[str] = None

    is_same = ContactProfile.is_same  # one rule for "the same address on a channel"


class Stakeholders(DataSpec):
    """The rooms and people attached to a project without being its members."""

    spec_kind: ClassVar[str] = "project.stakeholders"

    rooms: tuple[ChatRoom, ...] = ()
    profiles: tuple[ContactProfile, ...] = ()

    def has(self, kind: str, channel: str, address: str) -> bool:
        return any(e.is_same(channel, address) for e in (self.rooms if kind == "room" else self.profiles))


__all__ = ["ChatRoom", "Stakeholders"]
