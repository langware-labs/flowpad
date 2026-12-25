"""The hub's own frames through the bridge's real entrance onto a real source: nothing is doubled.

RCA 2026-12-25: the support agent is no trusted contact, so its message is held here, and the frame that passed it
woke nobody -- the desk's agent stayed silent until an unrelated message arrived.
"""

import uuid

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.cloud_client.hub_bridge import HubWsBridge
from flow_sdk.ingest.testing import make_data_source
from flow_sdk.stream_inbox.stream_inbox_on_tag import CONVERSATION_MESSAGE_TAG
from flow_sdk.stream_inbox.trust import held
from flow_sdk.tags import on_tag
from tests.unit._detached_tasks import drain_detached


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_passed_guest_message_reaches_the_agent_though_its_sender_is_not_trusted():
    desk, team, message, support_agent = (str(uuid.uuid4()) for _ in range(4))
    await Conversation(id=team, title="[ticket] Export", kind="helpdesk_team", remote_project_id=desk).save(notify=False)
    source = make_data_source("flow_conversation", account_key=desk, config={"desk_project_id": desk}, status="active")
    await source.save()
    bridge, automations_heard = HubWsBridge(), []
    unsubscribe = on_tag(CONVERSATION_MESSAGE_TAG, automations_heard.append)

    async def hub_says(op: str, status: str, text: str = "") -> list[str]:
        """The hub's frame, and what the agent's channel holds once everything it started has ended."""
        await bridge._on_data_op({
            "message_type": "data_op_msg", "op": op,
            "from_entity": f"conversation-{team}", "to_entity": f"flow_message-{message}",
            "data": {
                "type": "flow_message", "id": message, "conversation_id": team, "kind": "guest_message", "text": text,
                "sender_id": support_agent, "sender_name": "Acme's assistant", "delivery_status": "sent", "body_status": "na",
                "metadata": {"guest_message": {"id": "b29ae5b5-9db5-48e1-b447-90b02fe6235c", "status": status}},
            },
        })
        if persisting := bridge._inbound_persists.get(message):
            await persisting
        await drain_detached()
        return [item.external_id for item in await SourceItem.get_all({"data_source_id": source.id})]

    assert await hub_says("create", "pending") == [], "nothing to read before the filter's verdict"
    assert held(await FlowMessage.get_by_id(message)), "nobody marked the support agent trusted"

    assert await hub_says("update", "passed", "My export button does nothing.") == [f"{message}:passed"]
    unsubscribe()
    assert automations_heard == [], "a held message sets off no automation before its release"
