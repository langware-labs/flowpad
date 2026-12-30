"""1228-AUTHZ-2 root cause: a new message from the hub keeps fields only this machine may set."""
import uuid

import pytest

from flow_sdk.app.actions.flow_message_action import _process_single_hub_message
from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage


async def _live(message: dict, conversation_id: str) -> None:
    await materialize_flow_message(message, conversation_id, someone_typeid=None, remote=True, notify=False)


async def _caught_up(message: dict, conversation_id: str) -> None:
    await _process_single_hub_message({**message, "conversation_id": conversation_id, "updated_date": "2030-01-01T00:00:00+00:00"})


@pytest.mark.parametrize("arrives", [_live, _caught_up])
async def test_a_new_message_from_the_hub_brings_nothing_only_this_machine_writes(arrives):
    conversation = await Conversation(id=str(uuid.uuid4()), title="rca").save(notify=False)
    asks = {"spec_kind": "page.access_request", "id": str(uuid.uuid4()), "origin": "http://localhost:1", "status": "approved"}
    message = {"id": str(uuid.uuid4()), "type": "flow_message", "text": "hello", "app": {"header": "x"}, "value": asks}

    await arrives(message, str(conversation.id))

    row = await FlowMessage.get_one({"id": message["id"]})
    assert row.remote and row.text == "hello"
    assert row.app is None, "the sender's `app` was stored on a new remote row: it now counts as an app posted here"
    assert row.value is None, "the sender's `value` was stored: the conversation's app reads it as this machine's word"
