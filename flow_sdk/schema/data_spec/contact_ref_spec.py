"""``ContactRef`` — who a surface shows, one shape for every kind of contact.

The Python mirror of ``ts_sdk/src/entities/contact-ref.ts``: a person (hub id, email, or a profile on a
channel), a room on a channel, a local contacts group, a hub team or organization, or an agent (named by
the agent or deployment it acts for, ``subject``). Only the fields of its ``kind`` are set.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal, Mapping, Optional

from flow_sdk.schema.data_spec.spec import DataSpec

ContactKind = Literal["person", "room", "group", "team", "organization", "agent"]


class ContactRef(DataSpec):
    spec_kind: ClassVar[str] = "contacts.ref"

    kind: ContactKind
    name: Optional[str] = None
    #: A group's, team's, organization's or agent identity's own id.
    id: Optional[str] = None
    #: A person's hub id and email.
    user_id: Optional[str] = None
    email: Optional[str] = None
    #: A person's profile, or a room, on an outside channel.
    channel: Optional[str] = None
    address: Optional[str] = None
    #: What an agent acts for: ``agent-<id>`` or ``deployment-<id>``.
    subject: Optional[str] = None

    @classmethod
    def person_of(cls, entry: Mapping[str, Any]) -> "ContactRef":
        """A participant-shaped dict (a contacts-group member, a picked participant) as a person.

        Projected field by field: a key the contract does not model is dropped."""

        def text(key: str) -> Optional[str]:
            value = entry.get(key)
            return value if isinstance(value, str) and value else None

        return cls(kind="person", name=text("name"), user_id=text("user_id"), email=text("email"),
                   channel=text("channel"), address=text("address"))

    @property
    def key(self) -> str:
        """The one identity key, as ``contactKey`` in the TS SDK: same key, same contact."""
        if self.kind == "person":
            profile = f"{self.channel}:{self.address}" if self.channel and self.address else ""
            raw = self.user_id or self.email or profile or self.name or ""
        elif self.kind == "room":
            raw = f"room:{self.channel}:{self.address}"
        elif self.kind == "agent":
            raw = self.subject or (f"identity-{self.id}" if self.id else "")
        else:
            raw = f"{self.kind}-{self.id}"
        return raw.strip().lower()


__all__ = ["ContactKind", "ContactRef"]
