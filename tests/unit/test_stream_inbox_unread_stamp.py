"""The backend stamps each conversation's ``is_unread`` — the one answer rows render.

A projected message arrives unread → its conversation reads unread; reading it clears the
flag. An Agent's unread mail is flagged in the Agent's stream inbox but never lands on the
local user's badge.
"""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from flow_sdk.app.actions.flow_message_action import (
    _drain_conversation_message_fetches,
    handle_conversation_delete,
    handle_remove_message,
)
from flow_sdk.app.actions.notification_action import handle_add_message
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.builtin.stream_inbox_manager import StreamInboxManager
from flow_sdk.builtin.user import User
from flow_sdk.cloud_client.hub_bridge import hub_ws_bridge
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.types import EntityType
from flow_sdk.server.routes.bootstrap import get_or_create_local_user
from flow_sdk.stream_inbox import recompute_unread
from flow_sdk.stream_inbox.projection import project_source_item
from tests.unit._detached_tasks import drain_detached

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


@pytest.fixture(autouse=True)
def _records_root(tmp_path, monkeypatch):
    monkeypatch.setattr("flow_sdk.fs_store.record_paths.get_default_records_data_root", lambda: tmp_path)


async def _received(owner=None, sender="stranger@vendor.test") -> tuple[str, str]:
    """One received, unread message projected into ``owner``'s stream inbox → (fm id, conversation id)."""
    source = DataSource(
        provider="agent", channel="gmail", name=f"mail {uuid.uuid4().hex[:8]}", owner=owner,
        account_key=f"{uuid.uuid4().hex[:8]}@x.test", config={"connector": "gmail", "harness": "claude"},
    )
    await source.save()
    item = SourceItem(
        id=str(uuid.uuid4()), data_source_id=source.id, provider="agent", kind="content.message.email",
        external_id=f"<{uuid.uuid4().hex[:8]}@x>", name=f"hello {uuid.uuid4().hex[:6]}",
        body="hi", author_external_id=sender, occurred_at="2026-09-17T10:00:00+00:00",
    )
    await item.save(notify=False)
    fm_id, thread_id = await project_source_item(item, source=source, notify=False, announce=False)
    return fm_id, (await FlowMessage.get_by_id(fm_id)).conversation_id


@pytest.mark.asyncio
async def test_received_mail_reads_unread_until_it_is_read():
    before = (await recompute_unread("test")).unread
    fm_id, conv_id = await _received()

    manager = await recompute_unread("test")
    conv = await Conversation.get_by_id(conv_id)
    assert (conv.is_unread, conv.unread_count) == (True, 1), "the count is stamped beside the flag"
    assert manager.unread == before + 1

    fm = await FlowMessage.get_by_id(fm_id)
    fm.is_read = True
    await fm.save(notify=False)
    manager = await recompute_unread("test")
    conv = await Conversation.get_by_id(conv_id)
    assert (conv.is_unread, conv.unread_count) == (False, 0)
    assert manager.unread == before


@pytest.mark.asyncio
async def test_an_agents_unread_mail_stays_off_the_users_badge():
    agent = Agent(name=f"mailer-{uuid.uuid4().hex[:6]}")
    await agent.save()
    before = (await recompute_unread("test")).unread

    _, conv_id = await _received(owner=TypeId(type=EntityType.AGENT.value, id=agent.id))
    manager = await recompute_unread("test")

    assert (await Conversation.get_by_id(conv_id)).is_unread is True, "flagged where the agent's stream inbox renders it"
    assert manager.unread == before, "an agent's mail is its own stream inbox, not the user's badge"


@pytest.mark.asyncio
async def test_mark_all_read_in_the_users_stream_inbox_leaves_an_agents_mail_unread():
    """A bulk verb is bounded by the stream inbox it was clicked in, not by the machine."""
    from flow_sdk.app.actions.flow_message_action import _bulk_stream_inbox_scope, handle_stream_inbox_bulk_update

    agent = Agent(name=f"mailer-{uuid.uuid4().hex[:6]}")
    await agent.save()
    mine, _ = await _received()
    theirs, _ = await _received(owner=TypeId(type=EntityType.AGENT.value, id=agent.id))

    scope = await _bulk_stream_inbox_scope(None)
    await handle_stream_inbox_bulk_update({"is_read": True}, None, allowed_flow_message_ids=scope.flow_message_ids)

    assert (await FlowMessage.get_by_id(mine)).is_read is True
    assert (await FlowMessage.get_by_id(theirs)).is_read is False, "the user's 'mark all read' must not read an agent's mail"


@pytest.mark.asyncio
async def test_archive_is_stamped_and_a_newer_message_revives_it():
    """`archived` is `is_archived()` stored, so a paged stream inbox filters its views in the query."""
    from datetime import UTC, datetime, timedelta

    _, conv_id = await _received()
    conv = await Conversation.get_by_id(conv_id)
    await conv.set_archived(datetime.now(UTC))
    await recompute_unread("test")
    assert (await Conversation.get_by_id(conv_id)).archived is True

    conv = await Conversation.get_by_id(conv_id)
    await conv.set_archived(datetime(2026, 9, 17, 9, 0, tzinfo=UTC) - timedelta(days=1))  # older than its message
    await recompute_unread("test")
    assert (await Conversation.get_by_id(conv_id)).archived is False, "activity newer than the archive revives it"


@pytest.mark.asyncio
async def test_an_archive_survives_the_save_of_a_copy_read_before_it():
    """A slower writer (the projector, a hub frame) saves the whole row it read: the archive made meanwhile stays."""
    from datetime import UTC, datetime

    _, conv_id = await _received()
    older = await Conversation.get_by_id(conv_id)
    await (await Conversation.get_by_id(conv_id)).set_archived(datetime.now(UTC))

    older.title = "renamed"
    await older.save(notify=False)

    conv = await Conversation.get_by_id(conv_id)
    assert conv.title == "renamed" and conv.is_archived()


@pytest.mark.asyncio
async def test_a_recount_builds_no_entity_for_a_row_it_does_not_stamp(monkeypatch):
    """One changed message must not cost an entity per conversation and message, all built on the event loop."""
    for _ in range(3):
        _, noted = await _received()
    before = (await FlowMessage.private_unread()).get(noted, 0)
    await FlowMessage(text="note to me", conversation_id=noted, delivery_status="draft", draft_options={"private": True}).save()
    assert (await FlowMessage.private_unread())[noted] == before + 1
    await recompute_unread("test")
    built: list[str] = []
    build = SQLiteDBDriver._schema_to_entity
    counted = lambda self, row: built.append(row.type) or build(self, row)  # noqa: E731
    monkeypatch.setattr(SQLiteDBDriver, "_schema_to_entity", counted)

    fm_id, conv_id = await _received()
    built.clear()
    await recompute_unread("test")

    assert (await Conversation.get_by_id(conv_id)).is_unread is True
    assert built.count("conversation") <= 3, "the one it stamps: read, saved, read back here"
    assert "flow_message" not in built


async def _answer(conv_id, fm_id):
    me = (await get_or_create_local_user()).typeid
    assert (await handle_add_message({"conversation_id": conv_id, "message": "answered"}, me)).data["id"]


async def _block_the_sender(conv_id, fm_id):
    assert await User.block_senders([((await FlowMessage.get_by_id(fm_id)).sender, None)])


async def _remove_the_message(conv_id, fm_id):
    await handle_remove_message(fm_id)


async def _delete_the_conversation(conv_id, fm_id):
    await handle_conversation_delete(conv_id, "local", "user-x")


async def _hub_deletes_the_message(conv_id, fm_id):
    await hub_ws_bridge._handle_flow_message_op("delete", fm_id, {}, conv_id)


async def _hub_deletes_the_conversation(conv_id, fm_id):
    await Conversation.drop_hub_deleted(conv_id)


async def _hub_no_longer_lists_the_message(conv_id, fm_id):
    fm = await FlowMessage.get_by_id(fm_id)
    fm.remote, fm.delivery_status = True, "sent"
    await fm.save(notify=False)
    with patch.object(HubProxy, "call", new=AsyncMock(return_value=[])):
        await _drain_conversation_message_fetches({conv_id: None}, "user-x")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [
    _answer, _block_the_sender, _remove_the_message, _delete_the_conversation,
    _hub_deletes_the_message, _hub_deletes_the_conversation, _hub_no_longer_lists_the_message,
], ids=lambda change: change.__name__.strip("_"))
async def test_a_change_of_what_the_rule_reads_is_counted_at_once(change):
    """Each asks for its own recount: nothing repairs the count later."""
    fm_id, conv_id = await _received(sender=f"{uuid.uuid4().hex}@vendor.test")
    counted = (await recompute_unread("test")).unread

    await change(conv_id, fm_id)
    await drain_detached()
    assert (await StreamInboxManager.get_local()).unread == counted - 1
