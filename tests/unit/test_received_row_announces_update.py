"""A row received from the hub announces its later saves as ``update``, not ``create``.

The hub's copy is stored under ``remote_reflection`` with no creator stamp, and ``exist_in_db`` is "has a
creator stamp" — so every later save of a received task was written as an UPDATE but announced as a CREATE.
A create goes to every connection, and a live list already holding the row skipped it: the "Asked of you"
badge kept a task closed here until a reload. Observed through ``on_tag`` (the product's bus); nothing mocked.
"""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.builtin.task import Task
from flow_sdk.core.entity.entity_model import remote_reflection
from flow_sdk.tags import on_tag


@pytest.fixture()
def storage(tmp_path):
    """Blob-storage fallback so a Task (blob fields) saves outside a service context."""
    from flow_sdk.config import default_service_config
    from flow_sdk.request_context import methods as _ctx
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver

    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    try:
        yield
    finally:
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev


def _ops(task_id: str) -> tuple[list[str], callable]:
    seen: list[str] = []

    def record(event) -> None:
        if task_id in str(event.target):
            seen.append(event.tag)

    return seen, on_tag("entity.*", record)


@pytest.mark.asyncio
async def test_saving_a_received_task_announces_update(tmp_records_root, storage):
    task_id = str(uuid.uuid4())
    with remote_reflection():  # how the bridge stores the hub's copy: no creator stamp
        await Task(id=task_id, title=f"received {task_id}", assignee="me@example.com", reporter="ami@example.com").save()

    task = await Task.get_by_id(task_id)
    assert task.created_by is None  # the shape that fooled exist_in_db
    seen, unsubscribe = _ops(task_id)
    try:
        task.status = "done"
        await task.save()
    finally:
        unsubscribe()
    assert "entity.updated" in seen and "entity.created" not in seen, seen


@pytest.mark.asyncio
async def test_a_new_task_still_announces_create(tmp_records_root, storage):
    task_id = str(uuid.uuid4())
    seen, unsubscribe = _ops(task_id)
    try:
        await Task(id=task_id, title=f"new {task_id}").save()
    finally:
        unsubscribe()
    assert "entity.created" in seen, seen


@pytest.mark.asyncio
async def test_saving_a_received_task_keeps_its_description(tmp_records_root, storage):
    """No creator stamp made every save of a received task a create, and a create fills empty fields from
    the type's template: a status flip from a row read without its body rewrote the ask as "Goal: <…>"."""
    task_id = str(uuid.uuid4())
    with remote_reflection():
        await Task(id=task_id, title=f"received {task_id}", description="the ask", assignee="me@example.com").save()

    task = await Task.get_by_id(task_id)  # read without its body, as a status change reads it
    task.status = "done"
    await task.save()

    task = await Task.get_by_id(task_id)
    await task.expand_blobs()
    assert task.description == "the ask"
