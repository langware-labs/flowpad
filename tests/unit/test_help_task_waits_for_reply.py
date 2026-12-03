"""A help task follows its conversation: my reply makes it wait on the other side, theirs brings it back.

On 2026-12-02 a help request answered from the assignee's side stayed "Asked of you" and in the badge:
nothing moved the task when a message was sent. These drive the real send handler and the real arrival
path (real entities, real persistence, no mocks).
"""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.app.actions.help_task_status import next_status
from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
from flow_sdk.app.actions.notification_action import handle_add_message
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User
from flow_sdk.fs_store.record_paths import (
    get_default_records_data_root,
    get_default_records_root,
    set_default_records_data_root,
    set_default_records_root,
)
from flow_sdk.schema.data_spec.task_spec import TaskKind, TaskStatus, status_family

pytestmark = [pytest.mark.timeout(30)]  # do not increase timeout without approval


@pytest.fixture
def records_root(tmp_path):
    """Records and blobs under tmp_path (a Task's body is a blob: a storage fallback outside a service)."""
    from flow_sdk.config import default_service_config  # noqa: PLC0415
    from flow_sdk.request_context import methods as _ctx  # noqa: PLC0415
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver  # noqa: PLC0415

    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    orig_root = get_default_records_root()
    orig_data = get_default_records_data_root()
    set_default_records_root(tmp_path)
    set_default_records_data_root(tmp_path)
    try:
        yield tmp_path
    finally:
        set_default_records_root(orig_root)
        set_default_records_data_root(orig_data)
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev


async def _help_task(*, assignee: str, status: str = TaskStatus.TO_DO.value) -> tuple[str, Task]:
    conv_id = str(uuid.uuid4())
    await Conversation.model_validate({"id": conv_id, "remote": False}).save(None)
    task = Task(
        placement="instance",
        title=f"help {conv_id[:6]}",
        kind=TaskKind.VIBE,
        assignee=assignee,
        origin_conversation=conv_id,
    )
    task.status = status
    return conv_id, await task.save()


async def _me() -> tuple[str, str]:
    """This machine's user — the desktop's local user row, as bootstrap makes it: (email, typeid).
    The email is the help task's assignee; the typeid is who sends."""
    local = await User.get_local()
    if local is None:
        local = await User(uname="local", name="Me", email=f"me-{uuid.uuid4().hex[:6]}@example.com").save()
    return local.email, f"user-{local.id}"


async def _status(task: Task) -> str:
    return str((await Task.get_one({"id": task.id})).status)


async def _their_message(conv_id: str) -> None:
    await materialize_flow_message(
        {"id": str(uuid.uuid4()), "conversation_id": conv_id, "text": "it happened again", "sender_id": "someone-else"},
        conv_id,
        someone_typeid=None,
        notify=False,
    )


def test_waiting_reply_is_still_open():
    assert status_family(TaskStatus.WAITING_REPLY.value) == TaskStatus.IN_PROGRESS.value


def test_next_status_rules():
    assert next_status("to_do", from_me=True, i_am_assignee=True) == "waiting_reply"
    assert next_status("in_progress", from_me=True, i_am_assignee=True) == "waiting_reply"
    assert next_status("to_do", from_me=True, i_am_assignee=False) is None  # the asker's reply: not their task to park
    assert next_status("waiting_reply", from_me=False, i_am_assignee=True) == "to_do"
    assert next_status("in_progress", from_me=False, i_am_assignee=True) is None
    for done in ("done", "failed", "canceled"):
        assert next_status(done, from_me=True, i_am_assignee=True) is None
        assert next_status(done, from_me=False, i_am_assignee=True) is None


@pytest.mark.asyncio
async def test_my_reply_parks_the_task_and_their_reply_brings_it_back(records_root):
    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me)

    await handle_add_message({"conversation_id": conv_id, "message": "fixed, tell me if it comes back"}, sender)
    assert await _status(task) == "waiting_reply"

    await _their_message(conv_id)
    assert await _status(task) == "to_do"


@pytest.mark.asyncio
async def test_a_finished_task_is_not_reopened(records_root):
    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me, status=TaskStatus.DONE.value)
    await handle_add_message({"conversation_id": conv_id, "message": "one more thing"}, sender)
    await _their_message(conv_id)
    assert await _status(task) == "done"


@pytest.mark.asyncio
async def test_someone_elses_task_is_not_parked_by_my_reply(records_root):
    _, sender = await _me()
    conv_id, task = await _help_task(assignee="someone-else@example.com")
    await handle_add_message({"conversation_id": conv_id, "message": "any news?"}, sender)
    assert await _status(task) == "to_do"


async def _post_status(payload: dict) -> dict:
    """The route ``flow task status`` calls, in-process (real router, no server)."""
    from fastapi import FastAPI  # noqa: PLC0415
    from httpx import ASGITransport, AsyncClient  # noqa: PLC0415

    from flow_sdk.server.routes.tasks import router  # noqa: PLC0415

    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        return (await client.post("/api/v1/task-status", json=payload)).json()


@pytest.mark.asyncio
async def test_status_by_hand_by_conversation_and_by_id(records_root):
    me, _ = await _me()
    conv_id, task = await _help_task(assignee=me)

    body = await _post_status({"status": "waiting", "conversation_id": conv_id})
    assert body["status"] == "SUCCESS", body
    assert await _status(task) == "waiting_reply"

    body = await _post_status({"status": "done", "task_id": task.id})
    assert body["data"]["status"] == "done"
    assert (await Task.get_one({"id": task.id})).completed_at is not None


@pytest.mark.asyncio
async def test_status_by_hand_refuses_a_delegated_task_and_an_unknown_status(records_root):
    conv_id, task = await _help_task(assignee="someone@example.com")
    assert "no status" in (await _post_status({"status": "later", "task_id": task.id}))["message"]

    delegated = Task(placement="instance", title="delegated", owner="subagent:general-worker")
    delegated = await delegated.save()
    body = await _post_status({"status": "done", "task_id": delegated.id})
    assert body["status"] != "SUCCESS" and "delegated" in body["message"]
