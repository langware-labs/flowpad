"""A live message the bridge could not store is read from the hub at once.

The hub announces a message once. One that was not stored is listed nowhere here, so an open conversation has nothing
to miss, and it would stay invisible until the next reconnect.
"""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.app.actions import flow_message_action
from flow_sdk.app.actions import materialize_flow_message as materializer
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.cloud_client.hub_bridge import HubWsBridge

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


async def test_a_message_that_could_not_be_stored_has_its_conversation_pulled(monkeypatch):
    conv = await Conversation(title="failed-save", remote=True).save()
    pulled: list[str] = []

    async def cannot_store(*_a, **_kw):
        raise OSError("disk is full")

    async def pull(conv_id, _someone_typeid):
        pulled.append(conv_id)
        return True

    monkeypatch.setattr(materializer, "materialize_flow_message", cannot_store)
    monkeypatch.setattr(flow_message_action, "_fetch_conversation_messages", pull)

    bridge, fm_id = HubWsBridge(), str(uuid.uuid4())
    await bridge._handle_flow_message_op("create", fm_id, {"id": fm_id, "text": "hi", "sender_id": "u-ann"}, conv.id)
    for persist in list(bridge._inbound_persists.values()):
        await persist
    assert pulled == [conv.id]
