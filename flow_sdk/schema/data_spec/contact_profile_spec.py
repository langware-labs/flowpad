"""``ContactProfile`` — one account of a person: a channel, and their address on it.

A person (a ``User`` row: a contact, or the local user) holds a list of these. ``channel`` and ``address``
are the same pair a channel message's ``MessageSender.external`` carries. Which two addresses are ONE person
is ``person_key``'s answer, never a comparison of its own. Local only: a profile never leaves this machine.
"""
from __future__ import annotations

import re
from typing import ClassVar, Optional

from flow_sdk._compat import StrEnum
from flow_sdk.schema.data_spec.spec import DataSpec


class AddressKind(StrEnum):
    """What a channel's addresses are — each channel class declares its own (``MessageChannel.address_kind``)."""

    #: A name that means something on this channel only: a Slack id, a GitHub login.
    HANDLE = "handle"
    EMAIL = "email"
    #: A phone number, written with or without ``+`` and separators.
    PHONE = "phone"
    #: A Flowpad user's hub id.
    FLOWPAD = "flowpad"


def fold_address(address: Optional[str]) -> str:
    """Compare-form of an address or handle: trimmed, lower-case — the rule ``normalize_email`` applies to
    an email, for any handle. The one fold: the projection recognises our own addresses with it too."""
    return (address or "").strip().lower()


def phone_digits(text: object) -> str:
    """The digits of a whole number however it is written (``+972 50-000-0000``); ``""`` when it is not one."""
    digits = re.sub(r"[\s\-().]", "", str(text or "")).removeprefix("+")
    return digits if digits.isascii() and digits.isdigit() else ""


def person_key(kind: AddressKind, channel: str, address: Optional[str]) -> str:
    """Who ``address`` on ``channel`` is: two addresses with one key are one person. An email is the same
    person on every channel, a phone number on every channel that uses numbers, a Flowpad user everywhere;
    any other handle names somebody on its own channel only. ``""`` names nobody.

    Computed from the address each time, never stored. ``personKey`` (ts_sdk) is its twin:
    ``tests/fixtures/person_keys.json`` holds the cases both are tested on."""
    folded = fold_address(address)
    if not folded:
        return ""
    if kind is AddressKind.PHONE:
        digits = phone_digits(folded)
        return f"phone:{digits}" if digits else f"{channel}:{folded}"
    if re.fullmatch(r"[^\s@]+@[^\s@]+", folded):
        return f"email:{folded}"
    return f"flowpad:{folded}" if kind is AddressKind.FLOWPAD else f"{channel}:{folded}"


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


__all__ = ["AddressKind", "ContactProfile", "fold_address", "person_key"]
