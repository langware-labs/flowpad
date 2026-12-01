"""A help-desk ticket the hub opened for this person (their welcome) is a ticket here, not a bare chat.

The person never created it on this machine, so its first local row comes from one of its hub messages, which
says nothing of the conversation's kind. The materialize takes the hub's own row once; only the hub HTTP
boundary (``HubProxy.try_call``) is replaced.
"""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
from flow_sdk.builtin.conversation import Conversation, ConversationKind
from flow_sdk.cloud_client.hub_proxy import HubProxy


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_ticket_met_through_its_message_is_a_ticket(monkeypatch):
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType

    conv_id, opener = str(uuid.uuid4()), str(uuid.uuid4())
    asked: list = []

    async def _hub(_method, entity_type, *args, **_kw):
        asked.append(entity_type)
        if entity_type == BuiltinEntityType.CONVERSATION:
            return {"id": conv_id, "kind": "helpdesk", "status": "open", "initiated_by": opener, "title": "Welcome"}
        return None

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub))
    message = {"id": str(uuid.uuid4()), "conversation_id": conv_id, "text": "Hi, I'm Eran", "sender_id": "eran"}
    await materialize_flow_message(message, conversation_id=conv_id, someone_typeid=None, remote=True)

    conv = await Conversation.get_one({"id": conv_id})
    assert (conv.kind, conv.initiated_by) == (ConversationKind.HELPDESK, opener)
    asked.clear()
    second = {**message, "id": str(uuid.uuid4()), "text": "Got it"}
    await materialize_flow_message(second, conversation_id=conv_id, someone_typeid=None, remote=True)
    assert BuiltinEntityType.CONVERSATION not in asked, "a synced row does not ask the hub again"
