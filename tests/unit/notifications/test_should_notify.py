"""A message's arrival raises the new-message notification only when a person wrote it: prompt, CLI and live-session
traffic never does (``should_notify``, asked once inside ``notify_message_arrival``)."""

from __future__ import annotations

import json

import pytest

from flow_sdk.automations.lifecycle import end
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage, FlowMessageKind
from flow_sdk.notifications import desktop
from flow_sdk.notifications.should_notify import should_notify
from flow_sdk.server.routes.bootstrap import get_or_create_local_user
from tests.pytest_plugin import async_context
from tests.unit.automations.test_reply_callback import _arrive, _message, _setup

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


def _carrier(marker: dict) -> dict:
    return {"attachment_type": "type_id", "data": "remote_worker_session-s-1", "prompt_preview": json.dumps(marker)}


async def _in(channel: str | None = None, **fields) -> FlowMessage:
    conv = Conversation(title="Pricing")
    conv.channel = channel
    conv = await conv.save(None)
    fm = FlowMessage(conversation_id=conv.id, text="hi", **fields)
    await fm.save()
    return fm


async def _automation_note(rule) -> FlowMessage:
    note = await Conversation.get_one({"channel": "automations", "channel_source_id": f"trigger-{rule.id}"})
    [said] = await FlowMessage.sent_in(note.id)
    return said


@pytest.mark.parametrize(
    "fields, channel, notify",
    [
        ({"sender_id": "u-dana"}, None, True),  # a person's message
        (
            {"sender_id": "u-dana", "kind": FlowMessageKind.SESSION_EVENT},
            None,
            False,
        ),  # "Dana approved the live session"
        ({"sender_id": "u-dana", "remote_worker_session_id": "s-1"}, None, False),  # a turn's answer ("exit 0 …")
        ({"sender_id": "u-dana", "it_reply": {"node": "m-1"}}, None, False),  # a machine's IT reply
        (
            {"sender_id": "a-1", "it_reply": {"op_id": "upgrade-6f37c40b-483f-485f-ba76-220f117a40d0"}},
            None,
            True,
        ),  # how an upgrade ended
        ({"sender_id": "a-1", "it_reply": {"op_id": "upgrade-all-tools"}}, None, False),  # an owner's own operation
        (
            {
                "sender_id": "u-dana",
                "kind": FlowMessageKind.TICKET_EVENT,  # "Dana viewed this ticket."
                "ticket_event": {"event": "viewed"},
            },
            None,
            False,
        ),
        ({"sender_id": "u-dana"}, "remote_control", False),  # the assistant answering a remote prompt
        (
            {
                "sender_id": "u-dana",
                "kind": FlowMessageKind.SESSION_EVENT,  # a request for a live session: the
                "attachment": [_carrier({"session_start": {}, "live_session_event": "requested"})],
            },
            None,
            True,
        ),  # host approves it
        (
            {
                "sender_id": "u-dana",
                "kind": FlowMessageKind.SESSION_EVENT,  # "Dana approved the live session"
                "attachment": [_carrier({"live_session_event": "approved"})],
            },
            None,
            False,
        ),
    ],
)
@async_context
async def test_only_a_persons_message_notifies(fields, channel, notify):
    assert await should_notify(await _in(channel, **fields)) is notify


@async_context
async def test_my_own_message_does_not_notify():
    me = await get_or_create_local_user()
    assert await should_notify(await _in(sender_id=me.id)) is False


@async_context
async def test_an_answered_reply_wait_does_not_notify_but_a_cancelled_one_does():
    _, conv, _, answered = await _setup()
    await _arrive(answered, await _message(conv.id, "exit 0"))
    assert await should_notify(await _automation_note(answered)) is False

    _, _, _, cancelled = await _setup()
    await end(cancelled, "cancelled")
    assert await should_notify(await _automation_note(cancelled)) is True


@async_context
async def test_the_arrival_is_raised_only_when_it_should(monkeypatch):
    raised = []

    async def shown(_type, **payload):
        raised.append(payload["title"])

    monkeypatch.setattr(desktop, "notify_desktop", shown)
    person = await _in(sender_id="u-dana")
    turn = await _in(sender_id="u-dana", remote_worker_session_id="s-1")
    await desktop.notify_message_arrival(person.conversation_id, person.id, sender_name="Dana", text="hi")
    await desktop.notify_message_arrival(turn.conversation_id, turn.id, sender_name="Dana", text="exit 0")

    assert raised == ["Dana"]
