"""Shipped block: a task's digest. The implementation is the SDK's (flow_sdk/tasks/recap.py)."""

from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue


async def call(input, *, context) -> ReturnedValue:
    from flow_sdk.builtin.task import Task
    from flow_sdk.tasks.identity import local_email, local_user_id
    from flow_sdk.tasks.recap import task_digest

    task_id = str(getattr(input, "task", "") or "")
    task = await Task.get_by_id(task_id) if task_id else None
    if task is None:
        return ReturnedValue.not_found(f"no task {task_id!r}")
    await task.expand_blobs()  # the description
    return ReturnedValue.satisfied(value=await task_digest(task, me=local_email(), me_id=local_user_id()), ran=False)
