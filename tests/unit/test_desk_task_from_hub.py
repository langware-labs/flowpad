"""A help-desk ticket is a task on the hub; it lands here as one: the desk it was asked of, linked to the ticket's
conversation, and kept out of every project's git tree. Real saves, no stand-ins."""

from __future__ import annotations

from datetime import timedelta

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.task import Task

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


@pytest.fixture(autouse=True)
def blob_storage(tmp_path):
    """A task's body is a blob: a storage fallback outside a service context."""
    from flow_sdk.config import default_service_config  # noqa: PLC0415
    from flow_sdk.request_context import methods as _ctx  # noqa: PLC0415
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver  # noqa: PLC0415

    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    try:
        yield
    finally:
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev


async def test_a_hub_ticket_task_lands_as_a_desk_task_of_its_conversation():
    from flow_sdk.app.actions.task_receive import materialize_remote_task  # noqa: PLC0415

    task_id, ticket_id, desk_id = mint_uuid(), mint_uuid(), mint_uuid()
    row = {
        "id": task_id,
        "title": "Login fails",
        "status": "to_do",
        "desk_id": desk_id,
        "reporter_id": "u-guest",
        "shared_context_entities": [f"conversation-{ticket_id}"],
    }

    await materialize_remote_task(row, someone_typeid=None)

    task = await Task.get_one({"id": task_id})
    assert (task.desk_id, task.remote, task.placement) == (desk_id, True, "instance")
    assert not task.is_file_backed()
    assert str(task.first_context_of_type("conversation").id) == ticket_id


async def test_a_copy_from_before_desk_id_takes_the_completed_row():
    """The hub completes an older ticket's task once; a machine already holding a copy gets its desk, holder and turn."""
    from flow_sdk.app.actions.task_receive import materialize_remote_task  # noqa: PLC0415

    row = {"id": mint_uuid(), "title": "Welcome", "status": "to_do", "reporter_id": "u-guest",
           "shared_context_entities": [f"conversation-{mint_uuid()}"], "updated_date": "2026-12-21T21:22:25Z"}
    held = await materialize_remote_task(row, someone_typeid=None)
    newer = (held.updated_date + timedelta(seconds=1)).isoformat()
    completed = {"desk_id": mint_uuid(), "assignee_id": "u-staff", "status": "waiting_reply"}

    await materialize_remote_task({**row, **completed, "updated_date": newer}, someone_typeid=None)

    task = await Task.get_one({"id": row["id"]})
    assert {k: getattr(task, k) for k in completed} == completed
