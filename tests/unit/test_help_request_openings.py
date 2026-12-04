"""The help-requests list finds every conversation's opening message in ONE query, and finds the same message the
per-conversation read does (built one conversation at a time, every message of each, it froze prod for 2.5 s)."""

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions import ask_for_help_action as afh
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import DeliveryStatus, FlowMessage


async def _conv(*messages: dict) -> Conversation:
    conv = await Conversation(id=mint_uuid(), title="ask").save()
    for i, fields in enumerate(messages):
        await FlowMessage(id=mint_uuid(), conversation_id=conv.id, text=f"m{i}",
                          sent_at=f"2026-12-03T10:0{i}:00Z", **fields).save()
    return conv


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_one_query_finds_the_same_opening_message_as_the_per_conversation_read():
    replied = await _conv({}, {"outbound": True}, {"outbound": True})              # theirs first, then mine
    theirs_only = await _conv({}, {})                                              # not my request
    drafted = await _conv({"outbound": True, "delivery_status": DeliveryStatus.DRAFT.value},
                          {"delivery_status": DeliveryStatus.PENDING_SEND.value})  # a draft is not in it yet

    openings = await afh._opening_messages([replied.id, theirs_only.id, drafted.id])

    for conv in (replied, theirs_only, drafted):
        one = await afh._opening_message(conv)
        found = openings.get(conv.id)
        assert (found.id if found else None) == (one.id if one else None)
    assert openings[replied.id].text == "m1"
    assert theirs_only.id not in openings
    assert openings[drafted.id].text == "m1"
