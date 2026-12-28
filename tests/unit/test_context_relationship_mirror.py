"""An entity's context is mirrored as ``context`` relationship rows at save.

The lists and the process target stay the source of truth; the rows are what lets the
OTHER side list who holds it, and give an entry a time. Every writer reaches the driver's
save, so that is the one place the rows are kept in step.
"""
from __future__ import annotations

import uuid

import pytest

from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.graph_context import GraphContext
from flow_sdk.builtin.task import Task
from flow_sdk.db.drivers.db_base_record import TypeId
from flow_sdk.db.drivers.query import QueryFilter
from flow_sdk.db.relationship_model import ContextRelationship
from tests.pytest_plugin import async_context

CONTEXT = QueryFilter.parse({"type": "context"})


def _tid(type_: str) -> TypeId:
    return TypeId(type=type_, id=str(uuid.uuid4()))


async def _out(entity) -> dict[tuple[str, str], ContextRelationship]:
    return {(str(r.to_typeid), r.kind): r for r in await entity.get_outgoing_relationships(CONTEXT)}


@async_context
async def test_lists_and_roles_are_mirrored_and_follow_the_list():
    conv = await Conversation(title="c").save()
    proc, plan = _tid("agentic_process"), _tid("spec")
    conv.add_shared_context_entities(proc, data={"role": "session"})
    conv.add_private_context_entities(plan)
    await conv.save()

    rows = await _out(conv)
    assert set(rows) == {(str(proc), "shared"), (str(plan), "private")}
    assert rows[(str(proc), "shared")].role == "session"
    assert isinstance(rows[(str(proc), "shared")], ContextRelationship)
    born = rows[(str(plan), "private")].created_date

    # A new role re-roles the row; an untouched entry keeps its time; a removed one loses its row.
    conv.add_shared_context_entities(proc, data={"role": "plan"})
    await conv.save()
    conv.remove_shared_context_entities(proc)
    conv.title = "renamed"
    await conv.save()
    rows = await _out(conv)
    assert set(rows) == {(str(plan), "private")}
    assert rows[(str(plan), "private")].created_date == born


@async_context
async def test_a_list_assigned_directly_is_mirrored_too():
    conv = await Conversation(title="c").save()
    a, b = _tid("spec"), _tid("spec")
    conv.shared_context_entities = [a, b]
    await conv.save()
    conv.shared_context_entities = [b]
    await conv.save()
    assert set(await _out(conv)) == {(str(b), "shared")}


@async_context
async def test_the_target_lists_its_session_and_a_non_entity_target_gets_no_row():
    conv = await Conversation(title="c").save()
    proc = await AgenticProcess(name="p", visible=False, target_typeid_str=str(conv.typeid)).save()
    incoming = await conv.get_incoming_relationships(CONTEXT)
    assert [(str(r.from_typeid), r.kind) for r in incoming] == [(str(proc.typeid), "target")]

    keyed = await AgenticProcess(name="k", visible=False, target_typeid_str="claude_session/abc").save()
    assert await _out(keyed) == {}


@async_context
async def test_a_task_is_in_one_conversation_and_the_conversation_lists_it_by_the_edge(tmp_path):
    from flow_sdk.config import default_service_config
    from flow_sdk.request_context import methods as ctx
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver

    default_service_config.development = True
    ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path)))  # a task's body is a blob
    try:
        first, second = await Conversation(title="a").save(), await Conversation(title="b").save()
        task = Task(placement="instance", title="t")
        task.link_conversation(first.id)
        task.link_conversation(second.id)  # moving it leaves the first
        task = await task.save()
        await Task(placement="instance", title="no conversation").save()

        assert task.conversation_id == second.id
        assert [t.id for t in await Task.of_conversation(second.id)] == [task.id]
        assert await Task.of_conversation(first.id) == []
        task.link_conversation(None)
        await task.save()
        assert await Task.of_conversation(second.id) == []
    finally:
        ctx.set_default_test_storage_fallback(None)


@async_context
async def test_detaching_a_child_keeps_the_context_row_and_delete_drops_it():
    conv = await Conversation(title="c").save()
    proc = await AgenticProcess(name="p", visible=False).save()
    await conv.attach_child(proc, notify=False)
    conv.add_shared_context_entities(proc.typeid)
    await conv.save()

    await conv.detach_child(proc)
    assert set(await _out(conv)) == {(str(proc.typeid), "shared")}

    await proc.delete()
    assert await _out(conv) == {}


@async_context
async def test_backfill_writes_only_missing_rows_and_runs_once():
    """Context stored before the mirror existed gets its rows — once, marked as an estimate."""
    from pathlib import Path

    from sqlalchemy import text

    from flow_sdk.db import session
    from flow_sdk.migrations import migration_2026_11_context_relationships as backfill

    conv = await Conversation(title="old").save()
    kept, lost = _tid("spec"), _tid("spec")
    conv.shared_context_entities = [kept, lost]
    await conv.save()
    async with session() as s:  # as if `lost` had been written before the mirror
        await s.execute(text("DELETE FROM relationships WHERE type='context' AND to_id=:id"), {"id": str(lost.id)})
        db = (await s.execute(text("PRAGMA database_list"))).fetchall()[0][2]

    marker = Path(db).parent / backfill.MARKER
    try:
        assert (await backfill.lift(dry_run=True, db_path=db)).moved
        first = await backfill.lift(dry_run=False, db_path=db)
        assert first.moved and not first.failed
        assert (await backfill.lift(dry_run=False, db_path=db)).moved == []  # the marker: no second scan
        # A context field declared since the last pass reopens it; one dropped since does not.
        marker.write_text("shared_context_entities")
        assert not any("row(s) for" in line for line in (await backfill.lift(dry_run=False, db_path=db)).moved)
        assert "private_context_entities_" in marker.read_text()
        marker.write_text(marker.read_text() + ",task.retired_field=origin")
        assert (await backfill.lift(dry_run=True, db_path=db)).moved == []
    finally:
        marker.unlink(missing_ok=True)

    rows = await _out(conv)
    assert {key: row.backfilled for key, row in rows.items()} == {(str(kept), "shared"): False, (str(lost), "shared"): True}
    assert rows[(str(lost), "shared")].created_date is not None


@async_context
async def test_a_frozen_context_lists_its_members():
    conv = await Conversation(title="member").save()
    frozen = await GraphContext(name="frozen", context_typeids=[str(conv.typeid), "not-an-entity"]).save()
    assert set(await _out(frozen)) == {(str(conv.typeid), "member")}


@async_context
async def test_each_entry_records_how_it_came_to_be():
    """static: structure; dynamic: linked by the system (a server-side add's default); user: a
    person's action. A later add with new data keeps the entry's recorded origin."""
    conv = await Conversation(title="via").save()
    shared, detected = _tid("spec"), _tid("markdown")
    conv.add_shared_context_entities(shared, via="user")
    conv.add_private_context_entities(detected, data={"path": "/x.md"})
    conv.add_shared_context_entities(shared, data={"role": "session"})
    await conv.save()
    proc = await AgenticProcess(name="p", visible=False, target_typeid_str=str(conv.typeid)).save()

    rows = await _out(conv)
    assert (rows[(str(shared), "shared")].via, rows[(str(detected), "private")].via) == ("user", "dynamic")
    # The origin is recorded in the sidecar; the entry's data, as callers read it, is only theirs.
    assert conv.private_context_entity_data[str(detected)]["context_via"] == "dynamic"
    assert conv.get_context_entry_data(detected) == {"path": "/x.md"}
    assert (await _out(proc))[(str(conv.typeid), "target")].via == "static"


def _edge(*operands, of: str = "conversation") -> QueryFilter:
    return QueryFilter.parse({"match": {"op": "$EDGE", "operands": list(operands)}}, of)


@async_context
async def test_a_list_asks_for_the_rows_that_have_an_edge_to_one_entity():
    task, other = _tid("task"), _tid("task")
    mine, theirs = Conversation(title="mine"), Conversation(title="theirs")
    mine.add_shared_context_entities(task)
    theirs.add_shared_context_entities(other)
    await mine.save()
    await theirs.save()
    await Conversation(title="unlinked").save()  # a row with no edge is skipped, never an error

    titles = lambda rows: [row.title for row in rows]  # noqa: E731
    assert titles(await Conversation.get_all(_edge("context", "shared", "out", str(task)))) == ["mine"]
    assert titles(await Conversation.get_all(_edge("context", "", "out", str(task)))) == ["mine"]
    assert await Conversation.get_all(_edge("context", "private", "out", str(task))) == []
    assert await Conversation.get_all(_edge("context", "shared", "in", str(task))) == []
    # Combined with a property test, both answered in SQL.
    edge = {"op": "$EDGE", "operands": ["context", "shared", "out", str(task)]}
    for title, found in (("mine", ["mine"]), ("nope", [])):
        both = QueryFilter.parse({"match": {"op": "$AND", "operands": [edge, {"title": title}]}}, "conversation")
        assert titles(await Conversation.get_all(both)) == found


@pytest.mark.parametrize(
    "operands",
    [
        ["context", "shared", "out"],
        ["context", "shared", "out", "conversation-" + "0" * 8, "x"],
        ["CONTEXT]->() DETACH DELETE n//", "shared", "out", f"conversation-{uuid.uuid4()}"],
        ["context", "x' OR 1=1 --", "out", f"conversation-{uuid.uuid4()}"],
        ["context", "shared", "both", f"conversation-{uuid.uuid4()}"],
        ["context", "shared", "out", str(uuid.uuid4()).join(["conversation-", "'})//"])],
        ["context", "shared", "out", {"op": "$EQ", "operands": ["a", "b"]}],
    ],
)
def test_a_malformed_edge_test_is_refused_before_any_query(operands):
    with pytest.raises(ValueError):
        _edge(*operands)


@async_context
async def test_a_link_added_or_removed_is_said_for_both_ends():
    from flow_sdk.tags import event_bus

    conv = await Conversation(title="c").save()
    peer = _tid("spec")
    ends = {f"conversation:{conv.id}", f"spec:{peer.id}"}
    heard: list[str] = []
    off = event_bus.on("context.changed", lambda event: heard.append(event.target))
    try:
        conv.add_shared_context_entities(peer)
        await conv.save()
        assert set(heard) == ends and len(heard) == 2
        conv.title = "renamed"
        await conv.save()
        assert len(heard) == 2
        conv.remove_shared_context_entities(peer)
        await conv.save()
        assert set(heard[2:]) == ends
    finally:
        off()
