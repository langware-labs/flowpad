"""``ContactProfile`` — one way a contact is reached on a channel.

A contact (a ``User`` row in the address book) holds a list of these. ``channel`` and ``address`` are
the same pair a channel message's ``MessageSender.external`` carries, so the sender of a message is
matched to a contact by value. Local only: a profile never leaves this machine.
"""
from __future__ import annotations

from typing import ClassVar, Optional

from flow_sdk.schema.data_spec.spec import DataSpec


def fold_address(address: Optional[str]) -> str:
    """Compare-form of an address or handle: trimmed, lower-case — the rule ``normalize_email`` applies to
    an email, for any handle. The one fold: the projection recognises our own addresses with it too."""
    return (address or "").strip().lower()


class ContactProfile(DataSpec):
    spec_kind: ClassVar[str] = "contacts.profile"

    #: The conversation channel the address belongs to (``Conversation.channel``).
    channel: str
    #: The person as the channel addresses them: an email address, a phone number, a handle.
    address: str
    #: What the channel called them, when it said.
    name: Optional[str] = None

    def is_same(self, channel: str, address: str) -> bool:
        return self.channel == channel and fold_address(self.address) == fold_address(address)


__all__ = ["ContactProfile", "fold_address"]
