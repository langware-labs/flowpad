"""The ``flow_calendar`` source: a person's own Flowpad events.

The entries are the record, so these run against the test DB through the application's own doors: the
calendar is made by itself, an event made on it is listed again by the next pull — with what its invited
people answered in the invitation's conversation — and an invitation that arrives lands as an entry to answer.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.builtin.flow_message import FlowMessage, value_attachment
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.schema.data_spec.event_invite_spec import (
    EVENT_ANSWER_TYPE,
    EVENT_INVITE_TYPE,
    EventAnswer,
    EventInvite,
    InvitedPerson,
)
from flow_sdk.stream_inbox import event_invites
from tests.pytest_plugin import async_context

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

START = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)  # ahead: a pass asks about what is to come
NOA = InvitedPerson(name="Noa Bar", address="noa@acme.test")
MAYA = InvitedPerson(name="Maya Cohen", address="maya@acme.test")


async def _arrives(value: EventInvite | EventAnswer) -> str:
    kind = EVENT_INVITE_TYPE if isinstance(value, EventInvite) else EVENT_ANSWER_TYPE
    carried = value_attachment(kind, value.event_id, value.model_dump(mode="json"))
    message = await FlowMessage(conversation_id="c1", text="Pricing review", attachment=[carried]).save()
    return str(message.id)


async def _entry(item_id: str):
    return (await SourceItem.get_one({"id": item_id})).data


@async_context
async def test_an_event_made_here_is_kept_and_takes_an_answer_that_arrives():
    calendar = await event_invites.ensure_user_calendar()
    assert (await event_invites.ensure_user_calendar()).id == calendar.id  # one per person, made once

    made = await calendar.create_item({
        "title": "Pricing review", "start": START.isoformat(), "end": (START + timedelta(minutes=30)).isoformat(),
        "organizer": {**NOA.model_dump(), "me": True}, "attendees": [MAYA.model_dump()], "conversation_id": "c1",
    })
    kept = await SourceItem.get_one({"id": made["item_id"]})
    assert kept.kind == "content.calendar.entry" and kept.data.uid.endswith("@flowpad")
    assert kept.data.my_answer is None  # their own event: nothing to answer

    async def pulled():
        async with await calendar.open() as live:
            return [(item.data.title, item.data.attendees[0].answer) async for item in live.source.iterate()]

    # A pull lists what is kept, so the event stays as it is — until an invited person answers.
    assert await pulled() == [("Pricing review", "none")]
    await _arrives(EventAnswer(event_id="another@flowpad", attendee=MAYA.address, answer="declined"))
    await _arrives(EventAnswer(event_id=kept.data.uid, attendee=MAYA.address, answer="accepted"))
    assert await pulled() == [("Pricing review", "accepted")]
    await calendar.delete()  # a person has one: a later test's invitations would land on this one


@async_context
async def test_an_invitation_that_arrives_is_an_entry_to_answer(monkeypatch):
    monkeypatch.setattr("flow_sdk.tasks.identity.local_email", lambda: NOA.address)
    calendar = await event_invites.ensure_user_calendar()
    invite = EventInvite(event_id="e1@flowpad", title="Roadmap sync", start=START, end=START + timedelta(hours=1),
                         organizer=MAYA, attendees=[NOA])
    message_id = await _arrives(invite)
    assert await event_invites.take(message_id) is True
    assert await event_invites.take(message_id) is False  # already on the calendar

    kept = await SourceItem.get_one({"data_source_id": str(calendar.id), "item_key": invite.event_id})
    assert (kept.data.my_answer, kept.data.conversation_id, kept.data.message_id) == ("none", "c1", message_id)
    await calendar.answer_item(str(kept.id), "accepted")
    entry = await _entry(str(kept.id))
    assert entry.my_answer == "accepted" and entry.attendees[0].answer == "accepted"

    # The invitation again, at another time: the entry moves, and the answer given stays.
    later = invite.model_copy(update={"start": START + timedelta(hours=3), "end": START + timedelta(hours=4)})
    assert await event_invites.take(await _arrives(later)) is True
    entry = await _entry(str(kept.id))
    assert (entry.start, entry.my_answer) == (later.start, "accepted")
    assert await event_invites.take(message_id) is False  # the first invitation, late: the later time stays

    # An invitation that does not name this person is not theirs.
    other = invite.model_copy(update={"event_id": "e2@flowpad", "attendees": [MAYA]})
    assert await event_invites.take(await _arrives(other)) is False
    await calendar.delete()
