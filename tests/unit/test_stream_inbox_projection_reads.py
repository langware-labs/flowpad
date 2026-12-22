"""The projection's bookkeeping reads build no message, however long the thread.

On the Q box, recounting a thread and sweeping a source for unplaced items each built
every FlowMessage involved just to count ids or read ``source_item_id``: 147 s of
event-loop stalls in five days (FLOWPAD-2438). Both questions are answered from stored
fields now. Wall time is flaky on a loaded machine, so these pin the count of messages
built: the same for a thread of 2 as for a thread of 20.
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.asyncio

TIMEOUT_SECONDS = 60  # do not increase timeout without approval
SHORT = 2
LONG = 20


async def _thread_of(size: int):
    """A source with ``size`` placed messages in one thread: (source, thread_id)."""
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.builtin.source_item import SourceItem
    from flow_sdk.stream_inbox.projection import project_source_item

    source = DataSource(
        name=f"reads {uuid.uuid4().hex}",
        provider="telegram",
        channel="telegram",
        account_key=f"@bot-{uuid.uuid4().hex}",
    )
    await source.save()
    thread_id = None
    for i in range(size):
        item = SourceItem(
            kind="content.message.chat",
            provider="telegram",
            data_source_id=str(source.id),
            external_id=f"1/{uuid.uuid4().hex}",
            thread_key="1",
            name=f"m{i}",
            body=f"hello {i}",
            author_external_id="7",
            author_display="Someone",
            occurred_at=f"2026-12-21T10:{i:02d}:00+00:00",
        )
        await item.save()
        placed = await project_source_item(item, source=source, notify=False, recount=False, announce=False)
        assert placed is not None
        thread_id = thread_id or await _thread_id_of(placed[0])
    return source, thread_id


async def _thread_id_of(message_id: str) -> str:
    from flow_sdk.builtin.flow_message import FlowMessage

    message = await FlowMessage.get_by_id(message_id)
    assert message is not None and message.thread_id
    return str(message.thread_id)


def _count_messages_built(monkeypatch) -> dict:
    """Count every FlowMessage the driver builds from a stored row."""
    from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver

    seen = {"n": 0}
    build = SQLiteDBDriver._schema_to_entity

    def counting(self, schema):
        if schema.type == "flow_message":
            seen["n"] += 1
        return build(self, schema)

    monkeypatch.setattr(SQLiteDBDriver, "_schema_to_entity", counting)
    return seen


async def _recount_builds(monkeypatch, size: int) -> int:
    from flow_sdk.builtin.message_thread import MessageThread
    from flow_sdk.stream_inbox.projection import recompute_thread_projection

    _, thread_id = await _thread_of(size)
    seen = _count_messages_built(monkeypatch)
    await recompute_thread_projection(thread_id, notify=False)
    monkeypatch.undo()
    thread = await MessageThread.get_one({"id": thread_id})
    assert thread is not None and thread.message_count == size  # the recount really ran
    return seen["n"]


async def _sweep_builds(monkeypatch, size: int) -> int:
    from flow_sdk.stream_inbox.projection import reconcile_source

    source, _ = await _thread_of(size)
    seen = _count_messages_built(monkeypatch)
    projected = await reconcile_source(str(source.id))
    monkeypatch.undo()
    assert projected == 0  # every item is placed: nothing to project
    return seen["n"]


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_entity_builds.rules: FAILING? read this tag's rules first;
#       count a thread with field_values, build no message
# flowpad:endcapsule tag
@pytest.mark.long  # 28s on a busy machine: places 22 messages one by one
@pytest.mark.timeout(TIMEOUT_SECONDS)
async def test_a_thread_recount_builds_no_message_however_long_the_thread(monkeypatch):
    short = await _recount_builds(monkeypatch, SHORT)
    long = await _recount_builds(monkeypatch, LONG)
    assert long == short == 0


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_entity_builds.rules: FAILING? read this tag's rules first;
#       read placed ids with field_values, build no message
# flowpad:endcapsule tag
@pytest.mark.long  # 22s on a busy machine: places 22 messages one by one
@pytest.mark.timeout(TIMEOUT_SECONDS)
async def test_a_source_sweep_builds_no_message_however_many_are_placed(monkeypatch):
    short = await _sweep_builds(monkeypatch, SHORT)
    long = await _sweep_builds(monkeypatch, LONG)
    assert long == short == 0
