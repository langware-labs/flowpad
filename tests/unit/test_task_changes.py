"""A task's history: a LOCAL change of status or assignee is one comment on the task (``task_changes``).

The row keeps no history and its writer stamp never leaves this machine, so the comment is the record
both people read — written once per change, never for a hub echo of the other side's change, a
delegated task (the ledger logs those), a disk re-index, or the task's creation.
"""
from __future__ import annotations

import asyncio

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin import task_changes
from flow_sdk.builtin.comment import Comment
from flow_sdk.builtin.task import Task
from flow_sdk.core.entity.entity_model import remote_reflection, suppress_store

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

ME = "alice@example.test"
BOB = "bob@example.test"


@pytest.fixture(autouse=True)
def blob_storage(tmp_path, monkeypatch):
    """A Comment's body is a blob: a storage fallback outside a service context. And who "I" am."""
    import flow_sdk.cli.app_config as app_config  # noqa: PLC0415
    from flow_sdk.config import default_service_config  # noqa: PLC0415
    from flow_sdk.request_context import methods as _ctx  # noqa: PLC0415
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver  # noqa: PLC0415

    monkeypatch.setattr(app_config, "get_user", lambda: {"email": ME})
    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    try:
        yield
    finally:
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev


async def _task(**fields) -> Task:
    return await Task(placement="instance", **{"title": f"t {mint_uuid()[:8]}", "assignee": ME, "reporter": ME, **fields}).save()


async def _history(task: Task) -> list[dict]:
    rows = await Comment.get_all({"parent_type_id": str(task.typeid)})
    return [dict(c.data or {}) for c in sorted(rows, key=lambda c: str(c.created_date or ""))]


async def test_creating_a_task_writes_no_history():
    task = await _task(status="in_progress")
    assert await _history(task) == []


async def test_each_change_is_one_comment_credited_to_me():
    task = await _task()
    task.status = "in_progress"
    await task.save()
    task.status = "done"
    task.assignee = BOB
    await task.save()

    history = await _history(task)
    assert [(h["change"], h["from"], h["to"]) for h in history] == [
        ("status", "to_do", "in_progress"), ("status", "in_progress", "done"), ("assignee", ME, BOB)]
    assert {h["author"] for h in history} == {ME}
    assert [h["text"] for h in history] == ["Status: In progress", "Status: Done", f"Assigned to {BOB}"]


async def test_a_save_that_changes_nothing_tracked_writes_nothing():
    task = await _task()
    task.priority = "high"
    await task.save()
    await task.save()
    assert await _history(task) == []


async def test_a_rename_is_history_too():
    task = await _task(title="Old name")
    task.title = "New name"
    await task.save()
    assert [(h["change"], h["from"], h["to"], h["text"]) for h in await _history(task)] == [
        ("title", "Old name", "New name", "Renamed to New name")]


async def test_a_hub_echo_of_the_other_persons_change_writes_nothing():
    task = await _task(assignee=BOB)
    task.status = "in_progress"
    with remote_reflection():
        await task.save()
    assert await _history(task) == []


async def test_a_disk_reindex_writes_nothing():
    task = await _task()
    task.status = "done"
    with suppress_store():
        await task.save()
    assert await _history(task) == []


async def test_a_delegated_task_is_left_to_the_ledger():
    task = await _task(owner=f"agent:{mint_uuid()}", creator=f"agent:{mint_uuid()}")
    task.status = "working"
    await task.save()
    assert await _history(task) == []


@pytest.mark.parametrize(
    ("field", "old", "new", "author", "said"),
    [
        ("status", "to_do", "in_progress", ME, "Status: In progress"),
        ("assignee", ME, BOB, ME, f"Assigned to {BOB}"),
        ("assignee", None, BOB, ME, f"Assigned to {BOB}"),
        ("assignee", BOB, "carol@example.test", ME, "Reassigned to carol@example.test"),
        ("assignee", BOB, None, ME, "Unassigned"),
    ],
)
def test_how_the_thread_says_a_change(field, old, new, author, said):
    assert task_changes.sentence(field, old, new, author=author) == said


async def test_the_assignees_change_on_a_task_received_from_the_hub_is_history():
    """A task received from the hub is stored with no creator stamp (``exist_in_db`` reads False) — its
    assignee's own moves are still changes, not creates."""
    task = await _task(assignee=ME, reporter=BOB, remote=True)
    task.created_by = None
    task.status = "in_progress"
    await task.save()
    assert [(h["change"], h["to"], h["author"]) for h in await _history(task)] == [("status", "in_progress", ME)]


async def test_two_deliveries_of_one_new_task_take_turns_instead_of_colliding():
    """The hub's push and the Tasks channel's pull can both deliver a task this computer has never
    seen. Both find no folder yet; the second used to be refused "Asset destination is being
    created" and its update was dropped. Real saves, real folder — no stand-ins."""
    from flow_sdk.app.actions.task_receive import materialize_remote_task  # noqa: PLC0415

    task_id = mint_uuid()
    payload = {"id": task_id, "title": f"race {task_id[:8]}", "status": "to_do", "description": "first"}

    results = await asyncio.gather(
        materialize_remote_task(dict(payload), someone_typeid=None),
        materialize_remote_task({**payload, "status": "in_progress"}, someone_typeid=None),
        return_exceptions=True,
    )

    assert [r for r in results if isinstance(r, BaseException)] == []
    assert (await Task.get_one({"id": task_id})) is not None


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.task_receive_stamp_keeps_hand_over.rules: FAILING? read this tag's rules before editing -
#       the receipt is written with save_fields, never with a whole save of the task
# flowpad:endcapsule tag
async def test_marking_a_task_received_keeps_a_hand_over_saved_meanwhile(monkeypatch):
    from flow_sdk.app.actions import task_receive  # noqa: PLC0415

    task = await _task(assignee=ME, reporter=BOB, remote=True)
    handed_back = await Task.get_one({"id": task.id})
    handed_back.assignee = BOB
    read_task = Task.get_one

    async def no_history(task: Task, someone_typeid: None) -> None:
        return None

    with monkeypatch.context() as patched:

        async def read_then_hand_over(query: dict[str, str]) -> Task | None:
            patched.undo()  # only the receipt's own read is raced
            before_hand_over = await read_task(query)
            await handed_back.save()
            return before_hand_over

        patched.setattr(task_receive, "_pull_history", no_history)
        patched.setattr(Task, "get_one", staticmethod(read_then_hand_over))
        received = await task_receive._receive_thread(task, ME, None)

    stored = await Task.get_one({"id": task.id})
    assert (stored.assignee, stored.received_by) == (BOB, ME)
    assert stored.received_at is not None
    assert received.assignee == BOB, "the caller goes on with the row as it is"
