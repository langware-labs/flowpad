"""A message this person wrote on another device reaches a conversation that is open here.

The hub gives the sender no CREATE: every connection of theirs, on any machine, gets the stored message as an
UPDATE. The machine it was sent from has the row; the others only learn of the message from that frame.
"""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.cli import app_config
from flow_sdk.cloud_client.hub_bridge import HubWsBridge

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

SENT_AT = "2026-12-01T10:00:00+00:00"


async def _stored(conversation_id: str) -> list[tuple[str, str]]:
    messages = await FlowMessage.get_all({"match": {"conversation_id": conversation_id}})
    return [(str(message.id), message.text) for message in messages]


async def test_my_message_from_another_device_is_stored_and_listed_and_another_persons_status_is_not(monkeypatch):
    me = str(uuid.uuid4())
    monkeypatch.setattr(app_config, "get_principal", lambda: {"type": "user", "id": me})
    conv = await Conversation(title="open here", remote=True).save()
    message = {
        "id": str(uuid.uuid4()),
        "sender_id": me,
        "text": "from the browser",
        "conversation_id": conv.id,
        "created_date": SENT_AT,
        "delivery_status": "sent",
    }
    bridge = HubWsBridge()

    async def update(data: dict) -> None:
        await bridge._handle_flow_message_op("update", message["id"], data, conv.id)

    await update({"id": message["id"], "delivery_status": "sent"})  # a bare status says nothing to store
    await update({**message, "sender_id": str(uuid.uuid4())})
    assert await _stored(conv.id) == []

    await update(message)
    await update({**message, "delivery_status": "delivered"})

    assert await _stored(conv.id) == [(message["id"], message["text"])]
    pointers = (await Conversation.get_one({"id": conv.id})).message_refs()
    assert [ref.id for ref in pointers] == [message["id"]]
