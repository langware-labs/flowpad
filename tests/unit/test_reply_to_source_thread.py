"""A reply quoting a message a data source threaded (a help-desk ticket's) stays in that thread: it never roots
a native thread of its own, which split a ticket into two threads."""

from __future__ import annotations

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.stream_inbox.native_threads import NATIVE_CHANNEL, thread_root_for_reply
from flow_sdk.stream_inbox.projection import default_owner, resolve_thread

pytestmark = [pytest.mark.timeout(30), pytest.mark.usefixtures("fresh_user_scope")]  # do not increase timeout without approval


async def _parent_in(channel: str) -> tuple[Conversation, FlowMessage]:
    conv = Conversation(title="Duplicate projects")
    await conv.save()
    thread = await resolve_thread(
        channel, f"key-{channel}", await default_owner(), data_source_id="", title="t", conversation_id=conv.id
    )
    parent = FlowMessage(conversation_id=conv.id, text="I see three new projects", thread_id=thread.id)
    await parent.save()
    return conv, parent


async def test_a_reply_to_a_source_threaded_message_roots_no_native_thread():
    conv, parent = await _parent_in("helpdesk")
    assert await thread_root_for_reply(conv.id, parent.id, open_new=False) is None


async def test_a_reply_to_a_native_thread_root_still_joins_it():
    conv, parent = await _parent_in(NATIVE_CHANNEL)
    assert await thread_root_for_reply(conv.id, parent.id, open_new=False) == parent.id
