"""``contact.match_digest`` and ``contact.match`` — a trusted sender as the matcher reads it, and its answer.

The digest is the ``contact-match`` agent block's input: the sender's profile, the last things they wrote,
and the Flowpad users in the address book. The answer names which of those people the sender is
(``candidate``, a ``people`` id) or nobody, with up to three short reasons the row shows on hover.
"""

from typing import ClassVar

from pydantic import Field, field_validator

from flow_sdk.schema.data_spec.spec import DataSpec

MAX_REASONS = 3


class ContactMatchPerson(DataSpec):
    """A Flowpad user in the address book. Not ``name``: a list element's ``name`` is its folder's name."""

    spec_kind: ClassVar[str] = "contact.match_person"

    id: str
    display_name: str = ""
    email: str = ""
    #: The other ways they are reached, as ``channel:address``.
    profiles: list[str] = Field(default_factory=list)


class ContactMatchDigestSpec(DataSpec):
    spec_kind: ClassVar[str] = "contact.match_digest"

    channel: str
    address: str
    display_name: str = ""
    #: The last things the sender wrote, newest last.
    messages: list[str] = Field(default_factory=list)
    people: list[ContactMatchPerson] = Field(default_factory=list)


class ContactMatchSpec(DataSpec):
    spec_kind: ClassVar[str] = "contact.match"

    #: The ``id`` of one of the digest's ``people``, or None when nobody fits.
    candidate: str | None = None
    reasons: list[str] = Field(default_factory=list)

    @field_validator("candidate", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("reasons")
    @classmethod
    def _few(cls, value: list[str]) -> list[str]:
        return [r.strip() for r in value if r.strip()][:MAX_REASONS]


class SenderCandidate(DataSpec):
    spec_kind: ClassVar[str] = "contact.sender_candidate"

    id: str
    display_name: str = ""
    email: str = ""
    reasons: list[str] = Field(default_factory=list)


class SenderContactSpec(DataSpec):
    """Who wrote a conversation, as its stream-inbox row shows them: the contact, the matcher at work on
    them, and the Flowpad user they may be."""

    spec_kind: ClassVar[str] = "contact.sender"

    id: str
    display_name: str = ""
    matching: bool = False
    #: The Flowpad user they may be: one, or none. A list, not an optional: a live update leaves out a None
    #: and the row would keep showing the last question; an empty list is sent.
    candidates: list[SenderCandidate] = Field(default_factory=list)
