"""A save takes the SQLite writer lock once, and announces what it wrote after it commits.

While an index runs, every ``BEGIN IMMEDIATE`` waits for the record the indexer
holds (``yield_to_waiting_writers``): a save that opened one transaction for its
row and another for its FTS entry waited two records — a cold-boot first prompt
waited seconds. And an announcement sent from inside the transaction lets a
listener read the row before it is there.
"""
from __future__ import annotations

import asyncio
import contextvars
from typing import AsyncIterator

import pytest

from flow_sdk.db.drivers.sqlite import connection as conn_mod
from tests.pytest_plugin import async_context


@async_context
async def test_a_save_is_one_writer_acquisition(monkeypatch):
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

    taken: list[int] = []
    real = conn_mod._begin_immediate
    monkeypatch.setattr(conn_mod, "_begin_immediate", lambda conn: (taken.append(1), real(conn))[1])

    process = AgenticProcess(name="one-write", visible=False)
    await process.save()
    assert len(taken) == 1, f"a create took the writer lock {len(taken)} times"

    taken.clear()
    process.name = "renamed"
    await process.update()
    assert len(taken) == 1, f"an update took the writer lock {len(taken)} times"


@async_context
async def test_a_schedule_tick_and_an_opening_leave_no_write_transaction_open(monkeypatch):
    """Each writes in one statement. With a transaction, an event loop that froze between its statements
    kept the lock for the whole freeze, and the other writes failed "database is locked" (2026-12-26)."""
    from flow_sdk.builtin import trigger_callbacks
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.trigger import Trigger, _fire_schedule_job
    from flow_sdk.schema.data_spec.trigger_action import ActionType, TriggerAction
    from flow_sdk.schema.data_spec.trigger_types import TriggerType

    ran: list[int] = []
    monkeypatch.setattr(trigger_callbacks, "_handlers", {})
    trigger_callbacks.register("tick")(lambda _trigger, _changes: ran.append(1))
    action = TriggerAction(action_type=ActionType.CALLBACK, callback_name="tick")
    rule = await Trigger(name="tick", trigger_type=TriggerType.SCHEDULE, expr="* * * * *", actions=[action]).save()
    process = await AgenticProcess(name="opened", visible=False).save()
    taken: list[int] = []
    real = conn_mod._begin_immediate
    monkeypatch.setattr(conn_mod, "_begin_immediate", lambda conn: (taken.append(1), real(conn))[1])

    await _fire_schedule_job(rule.id)
    assert taken == []
    opened, stamped = await process._db.stamp_last_active_at(process.id, 7)
    assert taken == []

    fired = await Trigger.get_by_id(rule.id)
    assert (fired.counter, stamped, opened.last_active_at) == (1, True, 7)
    record = await fired.get_record()
    assert fired.last_run and record.counter == 1  # an index rebuild reads it there

    # The row counted the run: a record that cannot be written must not keep it from running.
    (record.shadow_dir / "metadata.json").write_text("{damaged")
    await _fire_schedule_job(rule.id)
    assert ((await Trigger.get_by_id(rule.id)).counter, len(ran)) == (2, 2)


@async_context
async def test_the_announcement_comes_after_the_commit(monkeypatch):
    """A listener that reads the row when it hears of it finds it — from another
    connection, so it sees only what is committed."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.db import db_entity
    from flow_sdk.db import session

    seen: list[object] = []

    async def read(op_message):
        async with session(write=False):
            seen.append(await AgenticProcess.get_by_id(op_message.to_entity.id))

    async def listener(op_message):
        # An empty context: a listener elsewhere shares none of the saver's
        # session, so it sees only what has been committed.
        await asyncio.create_task(read(op_message), context=contextvars.Context())

    real = db_entity.DBEntity.add_entity_op_notification

    async def announce(op_message, notify_immediately=False):
        await listener(op_message)
        await real(op_message, notify_immediately)

    monkeypatch.setattr(db_entity.DBEntity, "add_entity_op_notification", staticmethod(announce))
    process = await AgenticProcess(name="announced", visible=False).save()

    assert seen and seen[0] is not None and seen[0].id == process.id, "the row was announced before it existed"


@pytest.mark.parametrize("by_id", [False, True])
@async_context
async def test_a_delete_is_announced_after_the_commit(monkeypatch, by_id):
    """A list that reads again on the announcement must not still find the row."""
    from flow_sdk.builtin.tag import Tag
    from flow_sdk.db import db_entity, session

    tag = await Tag(name="gone.soon").save()
    found: list[object] = []

    async def read():
        async with session(write=False):
            found.append(await Tag.get_by_id(tag.id))

    async def announce(op_message, notify_immediately=False):
        await asyncio.create_task(read(), context=contextvars.Context())  # it sees only what is committed

    monkeypatch.setattr(db_entity.DBEntity, "add_entity_op_notification", staticmethod(announce))
    await (Tag.delete_by_id(tag.id) if by_id else tag.delete())
    assert found == [None]


@async_context
async def test_seeding_the_capabilities_is_one_writer_acquisition(monkeypatch):
    """The first capability lookup on a fresh instance writes every row. It did
    so one save at a time, so the first request during a boot index waited a
    record per row (a task create: 20 acquisitions, 2.6s behind a slow index)."""
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.db import get_db_driver

    await get_db_driver().delete_entities_by_type(Capability.get_type())
    Capability._seeded_dbs.discard(Capability._db)
    taken: list[int] = []
    real = conn_mod._begin_immediate
    monkeypatch.setattr(conn_mod, "_begin_immediate", lambda conn: (taken.append(1), real(conn))[1])

    seeded = await Capability.ensure_seeded()

    assert len(seeded) > 1, "the sweep wrote nothing — the test proves nothing"
    assert len(taken) == 1, f"seeding {len(seeded)} rows took the writer lock {len(taken)} times"


@async_context
async def test_a_mirror_batch_is_one_writer_acquisition_for_all_its_rows(monkeypatch):
    """A first conversation sync mirrors thousands of hub rows. One transaction per row (plus a
    read-back of each row just found absent) cost ~8 ms a row; a batch commits them together."""
    import uuid

    from flow_sdk.builtin.conversation import Conversation

    rows = [{"id": str(uuid.uuid4()), "title": f"batched {n}"} for n in range(5)]
    taken: list[int] = []
    real = conn_mod._begin_immediate
    monkeypatch.setattr(conn_mod, "_begin_immediate", lambda conn: (taken.append(1), real(conn))[1])

    async with Conversation.mirror_batch([r["id"] for r in rows]) as found:
        assert found == {}
        for row in rows:
            await Conversation.mirror_from_hub(row, existing=None, notify=False)
    assert len(taken) == 1, f"a batch of {len(rows)} mirrors took the writer lock {len(taken)} times"
    for row in rows:
        stored = await Conversation.get_by_id(row["id"])
        assert stored is not None and stored.title == row["title"] and stored.remote is True


@async_context
async def test_a_save_of_a_row_in_a_mirror_batch_waits_for_its_turn_not_for_the_writer():
    """A save takes the row's turn, then the writer. A batch that took them the other way round deadlocked with it
    until one failed "database is locked", 15 s later (2027-01-01)."""
    from flow_sdk.builtin.conversation import Conversation

    held = await Conversation(title="held").save(notify=False)
    async with Conversation.mirror_batch([held.id]) as found:
        # An empty context: a save elsewhere shares none of the batch's transaction.
        other = asyncio.create_task(
            Conversation(id=held.id, title="saved elsewhere").save(notify=False), context=contextvars.Context()
        )
        await asyncio.wait({other}, timeout=0.2)
        assert not other.done()
        assert conn_mod.writers_waiting() == 0, "it holds the row's turn and waits for the writer the batch has"
        await Conversation.mirror_from_hub({"id": held.id, "title": "hub"}, existing=found[held.id], notify=False)
    await other
    assert (await Conversation.get_by_id(held.id)).title == "saved elsewhere"


@async_context
async def test_a_row_the_batch_proved_absent_is_created_without_reading_for_it():
    """Each statement is a round trip to the SQLite thread, and on a busy machine they ARE the cost
    of a first sync. A row the batch read as absent cannot be there: its create neither reads for the
    row nor deletes its FTS entry. A row the batch found still reads (and updates)."""
    import uuid

    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    from flow_sdk.builtin.conversation import Conversation

    held_id, new_id = str(uuid.uuid4()), str(uuid.uuid4())
    await Conversation(id=held_id, title="held").save(notify=False)
    statements: list[str] = []

    def record(conn, cursor, statement, params, context, executemany):
        statements.append(" ".join(statement.split()))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        async with Conversation.mirror_batch([held_id, new_id]):
            statements.clear()  # the batch's own read of its ids
            await Conversation.mirror_from_hub({"id": new_id, "title": "new"}, existing=None, notify=False)
            created = list(statements)
            statements.clear()
            await Conversation(id=held_id, title="held again").save(notify=False)
            saved_over = list(statements)
    finally:
        event.remove(Engine, "before_cursor_execute", record)

    assert not [s for s in created if s.startswith("SELECT") and "WHERE entities.id = ?" in s], created
    assert not [s for s in created if s.startswith("DELETE FROM entities_fts")], created
    assert [s for s in saved_over if s.startswith("SELECT") and "WHERE entities.id = ?" in s], saved_over
    assert (await Conversation.get_by_id(new_id)).title == "new"
    assert (await Conversation.get_by_id(held_id)).title == "held again"


@async_context
async def test_a_row_mirrored_in_a_batch_is_found_by_search_after_the_batch():
    """Inside a batch a new row's FTS entry is buffered, then written with the others in one insert when the
    batch exits. The test above can only show that no FTS delete ran; this one shows the entries landed."""
    import uuid

    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.db import get_db_driver

    word = f"zq{uuid.uuid4().hex[:12]}"  # a token no other row carries
    ids = [str(uuid.uuid4()) for _ in range(3)]
    async with Conversation.mirror_batch(ids) as found:
        assert found == {}
        for n, conv_id in enumerate(ids):
            await Conversation.mirror_from_hub({"id": conv_id, "title": f"{word} batched {n}"},
                                               existing=None, notify=False)

    hits = await get_db_driver().fts_search(word, limit=10)
    assert {str(hit.id) for hit in hits} == set(ids), f"search after the batch found {[str(h.id) for h in hits]}"


@async_context
async def test_a_mirror_batch_still_keeps_links_on_a_create_over_an_existing_row():
    """Only ids the batch itself read as absent skip the read-back. A fresh instance saved over a row
    the batch found — or a second fresh instance for an id it just created — still merges the stored
    context links instead of narrowing them."""
    import uuid

    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.db.drivers.db_base_record import TypeId

    held_id, new_id = str(uuid.uuid4()), str(uuid.uuid4())
    link = TypeId(type="project", id=str(uuid.uuid4()))
    held = Conversation(id=held_id, title="held")
    held.shared_context_entities = [link]
    await held.save(notify=False)

    async with Conversation.mirror_batch([held_id, new_id]) as found:
        assert set(found) == {held_id}
        await Conversation(id=held_id, title="re-created").save(notify=False)
        first = Conversation(id=new_id, title="new")
        first.shared_context_entities = [link]
        await first.save(notify=False)
        await Conversation(id=new_id, title="new again").save(notify=False)

    for conv_id in (held_id, new_id):
        stored = await Conversation.get_by_id(conv_id)
        assert [str(t) for t in stored.shared_context_entities or []] == [str(link)], conv_id


async def _stop_hook() -> AsyncIterator[None]:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

    process = await AgenticProcess(name="stop-hook", visible=False).save()
    yield
    await process._note_background_tasks({"background_tasks": [{"id": "a", "type": "subagent", "status": "running"}]})
    assert (await AgenticProcess.get_by_id(process.id)).background_tasks()


async def _question_hook() -> AsyncIterator[None]:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

    process = await AgenticProcess(name="question-hook", visible=False, pty_mode=True, status="running.working").save()
    yield
    await process._note_pending_user_input({"tool_name": "AskUserQuestion", "tool_use_id": "t1", "tool_input": {}})
    assert (await AgenticProcess.get_by_id(process.id)).status != "running.working"


async def _refresh() -> AsyncIterator[None]:
    import uuid

    from flow_sdk.builtin.data_source import DataSource

    source = DataSource(provider="rss", name=uuid.uuid4().hex, config={"feed_url": "http://127.0.0.1:1/feed"})
    source.schedule_next()
    await source.save()
    yield
    await source.request_poll_action()
    assert (await DataSource.get_by_id(str(source.id))).next_poll_at is None


@pytest.mark.parametrize("scenario", [_stop_hook, _question_hook, _refresh])
@async_context
async def test_a_small_write_never_holds_the_writer_while_it_waits_for_the_loop(scenario):
    """A transaction holds the writer until the loop has given each of its statements a turn: on a busy loop a
    ``Stop`` hook held it for 12 s to change one key, and a source's refresh failed with "database is locked"."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    held: list[str] = []

    def record(conn, cursor, statement, params, context, executemany):
        if conn.connection.driver_connection.in_transaction:
            held.append(" ".join(statement.split())[:60])

    steps = scenario()
    await anext(steps)
    event.listen(Engine, "after_cursor_execute", record)
    try:
        await anext(steps, None)
    finally:
        event.remove(Engine, "after_cursor_execute", record)
    assert not held, f"still in a transaction after: {held}"
