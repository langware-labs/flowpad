"""'Delete all archived' and 'Archive all' go by what the list of chats shows, so a chat that a newer message brought back counts as live."""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from flow_sdk.app.actions.flow_message_action import handle_conversation_archive_all, handle_conversation_delete_archived
from flow_sdk.builtin.conversation import Conversation

ARCHIVED = datetime(2026, 1, 1, tzinfo=timezone.utc)
USER = f"user-{uuid4()}"


async def _chat(last_message: timedelta) -> Conversation:
    ref = {"typeid": f"flow_message-{uuid4()}", "ts": (ARCHIVED + last_message).isoformat()}
    chat = Conversation(id=str(uuid4()), archived_at=ARCHIVED, message_ids=json.dumps([ref]))
    await chat.save()
    return chat


@pytest.mark.timeout(5)
async def test_a_chat_that_a_new_message_brought_back_is_not_deleted(initialize_test_db):
    back, archived = await _chat(timedelta(days=1)), await _chat(-timedelta(days=1))
    assert (back.is_listed(), archived.is_listed()) == (True, False)
    answer = await handle_conversation_delete_archived(USER)
    # The test DB is shared by the whole session: other tests' archived chats go too.
    assert archived.id in answer.data["deleted"] and back.id not in answer.data["deleted"]
    assert await Conversation.get_by_id(back.id) is not None


@pytest.mark.timeout(5)
async def test_archive_all_takes_a_chat_that_came_back(initialize_test_db):
    back = await _chat(timedelta(days=1))
    await handle_conversation_archive_all(USER)
    assert (await Conversation.get_by_id(back.id)).is_archived()
