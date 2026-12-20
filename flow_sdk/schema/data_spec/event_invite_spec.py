"""An invitation to a Flowpad event that travels on a message, and its answer.

The organizer's message carries an ``event_invite-<event id>`` TYPE_ID attachment whose
``prompt_preview`` holds an ``EventInvite``; an invited person answers with a message carrying an
``event_answer-<event id>`` attachment holding an ``EventAnswer`` — ordinary messages through the
standard ``add_message`` door, as a form and its answers are (``message_form_spec``). The latest
answer of a person is their answer. Neither is an entity: the event itself is an entry of each
person's own calendar (``flow_sdk.stream_inbox.event_invites`` puts it there).
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import AwareDatetime

from flow_sdk.schema.data_spec.spec import DataSpec

EVENT_INVITE_TYPE = "event_invite"
EVENT_ANSWER_TYPE = "event_answer"


class InvitedPerson(DataSpec):
    """Someone on an event: their name, and how Flowpad knows them — an email, else their hub user id."""

    name: str = ""
    address: str = ""


class EventInvite(DataSpec):
    """The event a message invites its readers to."""

    spec_kind: ClassVar[str] = "message.event_invite"

    #: The event's id (an iCalendar UID): the same on every invited person's calendar.
    event_id: str
    title: str
    start: AwareDatetime
    end: AwareDatetime
    all_day: bool = False
    location: str = ""
    text: str = ""
    organizer: InvitedPerson
    attendees: list[InvitedPerson] = []


class EventAnswer(DataSpec):
    """What one invited person answered."""

    spec_kind: ClassVar[str] = "message.event_answer"

    event_id: str
    #: The person, as the invitation names them (``InvitedPerson.address``).
    attendee: str
    answer: Literal["accepted", "maybe", "declined"]


def _attachment(kind: str, event_id: str, payload: dict) -> dict:
    from flow_sdk.builtin.flow_message import value_attachment  # noqa: PLC0415 — builtin imports data_spec

    return value_attachment(kind, event_id, payload)


def invite_attachment(invite: EventInvite) -> dict:
    return _attachment(EVENT_INVITE_TYPE, invite.event_id, invite.model_dump(mode="json", exclude_defaults=True))


def answer_attachment(answer: EventAnswer) -> dict:
    return _attachment(EVENT_ANSWER_TYPE, answer.event_id, answer.model_dump(mode="json"))


__all__ = [
    "EVENT_ANSWER_TYPE",
    "EVENT_INVITE_TYPE",
    "EventAnswer",
    "EventInvite",
    "InvitedPerson",
    "answer_attachment",
    "invite_attachment",
]
