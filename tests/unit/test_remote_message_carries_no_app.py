"""1228-AUTHZ-2 root cause: a message somebody sent keeps fields only this machine may set."""
import json
import uuid

import pytest

from flow_sdk.app.actions.flow_message_action import _process_single_hub_message
from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.flow_message_bundle import unpack_bundle
from tests.unit.test_unpack_bundle_attachment_paths import _flowmsg

#: The hub's word about a message. A bundle is packed by its sender, who has none.
HUBS = {"metadata": {"it": {"node_typeid": "compute_node-1", "op_id": "x"}}}


async def _live(message: dict, conversation_id: str, _tmp) -> None:
    await materialize_flow_message(message, conversation_id, someone_typeid=None, remote=True, notify=False)


async def _caught_up(message: dict, conversation_id: str, _tmp) -> None:
    await _process_single_hub_message({**message, "conversation_id": conversation_id, "updated_date": "2030-01-01T00:00:00+00:00"})


async def _bundled(message: dict, conversation_id: str, tmp) -> None:
    """The bundle its sender packed by hand, unpacked before any header of the message arrived."""
    packed = {f"attachment/flow_message-{message['id']}/header.json": json.dumps({**message, **HUBS})}
    await unpack_bundle(_flowmsg(tmp / "body.flowmsg", {**message, **HUBS, "conversation_id": conversation_id}, packed), "local-user-id")


async def _imported(message: dict, _conversation_id: str, tmp) -> None:
    """A bundle that names no conversation."""
    await unpack_bundle(_flowmsg(tmp / "body.flowmsg", {**message, **HUBS}, {}), "local-user-id")


@pytest.mark.parametrize("arrives", [_live, _caught_up, _bundled, _imported])
async def test_a_message_somebody_sent_brings_nothing_only_this_machine_writes(arrives, tmp_path):
    conversation = await Conversation(id=str(uuid.uuid4()), title="rca").save(notify=False)
    asks = {"spec_kind": "page.access_request", "id": str(uuid.uuid4()), "origin": "http://localhost:1", "status": "approved"}
    ours = {"app": {"header": "x"}, "value": asks, "outbound": True, "source_item_id": str(uuid.uuid4()), "it_reply": {"op_id": "x"}}
    helps = [{"attachment_type": "file", "data": "attachment/files/help_request.value.json"}]
    message = {"id": str(uuid.uuid4()), "type": "flow_message", "text": "hello", "attachment": helps, **ours}

    await arrives(message, str(conversation.id), tmp_path)

    row = await FlowMessage.get_one({"id": message["id"]})
    assert (row.outbound, row.source_item_id, row.it_reply) == (False, None, None), "only this machine writes these"
    assert (row.text, row.kind) == ("hello", "help_request"), "what its attachments say it is"
    assert row.app is None, "the sender's `app` was stored on a new remote row: it now counts as an app posted here"
    assert row.value is None, "the sender's `value` was stored: the conversation's app reads it as this machine's word"
