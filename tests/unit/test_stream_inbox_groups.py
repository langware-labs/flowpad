"""The local Stream Inbox groups filtered hits, then pages groups in event order."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, insert

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions import stream_inbox_action as action
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.db import session
from flow_sdk.db.drivers.sqlite.connection import EntitySchema
from flow_sdk.stream_inbox.groups import StreamInboxQuery

OWNER = f"user-{mint_uuid()}"
NOW = datetime.now(timezone.utc)


@pytest.fixture
async def seed():
    rows = []

    def add(at=NOW, **fields):
        key = mint_uuid()
        rows.append(dict(id=key, type=Conversation.get_type(), updated_date=at, data=json.dumps(fields)))
        return key

    async def save():
        async with session() as db:
            await db.execute(insert(EntitySchema), rows)

    yield add, save
    async with session() as db:
        await db.execute(delete(EntitySchema).where(EntitySchema.id.in_([r["id"] for r in rows])))


async def test_group_pages_do_not_split_ties_or_put_a_matching_child_on_a_separate_page(seed):
    add, save = seed
    roots = sorted(add() for _ in range(201))
    parent = add(NOW - timedelta(days=1))
    child = add(NOW + timedelta(seconds=1), parent_conversation_id=parent)
    await save()
    query = StreamInboxQuery(among=[*roots, child])
    first = await query.page(OWNER)
    assert first.has_older and first.source_before == NOW
    group = first.groups[0]
    assert (group.id, group.matches, group.count, group.children) == (parent, False, 1, [])
    second = await query.model_copy(update={"before": first.older}).page(OWNER)
    third = await query.model_copy(update={"before": second.older}).page(OWNER)
    assert [g.id for page in (first, second, third) for g in page.groups] == [parent, *roots]
    assert third.newer == first.older and not third.has_older and second.newer is None


async def test_stream_inbox_action_uses_local_scope_and_counts_only_matching_children(seed, monkeypatch):
    add, save = seed
    parent = add(owner=OWNER)
    source = mint_uuid()
    live = add(parent_conversation_id=parent, is_unread=True, channel_source_id=source)
    archived = add(parent_conversation_id=parent, archived=True, channel_source_id=source)
    add(parent_conversation_id=parent, owner=f"agent-{mint_uuid()}", is_unread=True, channel_source_id=source)
    gone = add(deleted_at=NOW.isoformat())
    orphan = add(parent_conversation_id=gone, is_unread=True, channel_source_id=source)
    await save()
    body = {"view": "unread", "expanded": [parent], "since": NOW.isoformat(), "source_ids": [source]}
    info = SimpleNamespace(someone_typeid=OWNER, get_post_data=AsyncMock(return_value=body))
    monkeypatch.setattr(action, "get_current_request_info", lambda: info)
    monkeypatch.setattr(action, "default_owner", AsyncMock(return_value=OWNER))
    groups = {g["id"]: g for g in (await action.stream_inbox_groups()).data["groups"]}
    assert set(groups) == {parent, orphan}
    assert not groups[parent]["matches"] and groups[parent]["children"] == [live]
    assert groups[parent]["count"] == 1 and groups[orphan]["count"] == 0
    assert groups[parent]["unread"] and not groups[orphan]["unread"]   # a child's unread shows on its parent
    body["view"] = "archived"
    assert (await action.stream_inbox_groups()).data["groups"][0]["children"] == [archived]
    body["before"] = "invalid"
    assert (await action.stream_inbox_groups()).status_code == 400
    info.someone_typeid = f"agent-{mint_uuid()}"
    assert (await action.stream_inbox_groups()).status_code == 403
