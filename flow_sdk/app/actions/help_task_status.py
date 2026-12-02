"""A help task follows its conversation: whoever spoke last decides who it waits on.

A person's help task (``kind=vibe``) lives in the conversation it was asked in (``origin_conversation``).
When its assignee — this machine's user — sends a message there, the ball is in the other court: the task
becomes ``waiting_reply`` and leaves the "Asked of you" count. The other side's next message there brings
it back to ``to_do``. Finished tasks (done / failed / canceled) are never touched.

Called for NEW messages only, from every path one is created by: a send here (``handle_add_message``), a
live or bundled arrival (``materialize_flow_message``) and a catch-up pull (``_process_single_hub_message``).
Never raises: a message is saved whatever happens to its task.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User
from flow_sdk.db.drivers.query import QueryFilter
from flow_sdk.schema.data_spec.task_spec import TERMINAL_STATUSES, TaskKind, TaskStatus

logger = logging.getLogger(__name__)


async def _my_identities() -> set[str]:
    """Every id and email this machine's user may appear under, lower-cased."""
    from flow_sdk.app.actions.ask_for_help_action import _my_email  # noqa: PLC0415 — heavy module

    ids = {i.lower() for i in await User.self_ids() if i}
    local = await User.get_local()
    try:
        signed_in = await _my_email()
    except Exception:  # noqa: BLE001 — not signed in: the local identities are all there is
        signed_in = None
    for email in (getattr(local, "email", None), signed_in):
        if email:
            ids.add(email.lower())
    return ids


def _authored_here(fm, mine: set[str]) -> bool:
    sender = getattr(fm, "sender", None)
    if sender is not None and hasattr(sender, "authored_by") and sender.authored_by(mine):
        return True
    return (getattr(fm, "sender_id", None) or "").lower() in mine


def _is_mine(task, mine: set[str]) -> bool:
    return (getattr(task, "assignee", None) or "").lower() in mine


async def _help_tasks(conversation_id: str) -> list:
    return await Task.get_all(QueryFilter(match={"origin_conversation": conversation_id, "kind": TaskKind.VIBE.value}))


async def _save_and_push(task, fields: list[str], mine: set[str]) -> None:
    """Save; when I am the assignee of a hub task, the asker sees the change too."""
    await task.save()
    if _is_mine(task, mine) and getattr(task, "remote", False):
        from flow_sdk.app.actions.task_assign_action import push_hub_fields  # noqa: PLC0415 — heavy module

        await push_hub_fields(task, fields)


def next_status(current: Optional[str], *, from_me: bool, i_am_assignee: bool) -> Optional[str]:
    """The status a help task moves to on a new message in its conversation, or None to stay."""
    try:
        status = TaskStatus(str(current or TaskStatus.TO_DO.value))
    except ValueError:
        status = TaskStatus.TO_DO
    if status in TERMINAL_STATUSES:
        return None
    if from_me and i_am_assignee and status is not TaskStatus.WAITING_REPLY:
        return TaskStatus.WAITING_REPLY.value
    if not from_me and status is TaskStatus.WAITING_REPLY:
        return TaskStatus.TO_DO.value
    return None


async def follow_message(fm) -> None:
    """Move the help task of ``fm``'s conversation to whom it now waits on. Never raises."""
    try:
        conv_id = (getattr(fm, "conversation_id", None) or "").strip()
        tasks = await _help_tasks(conv_id) if conv_id else []
        if not tasks:
            return
        mine = await _my_identities()
        from_me = _authored_here(fm, mine)
        for task in tasks:
            status = next_status(getattr(task, "status", None), from_me=from_me, i_am_assignee=_is_mine(task, mine))
            if status is None:
                continue
            task.status = status
            await _save_and_push(task, ["status"], mine)
            logger.info("[help-task] %s → %s (message %s)", task.id, status, getattr(fm, "id", "?"))
    except Exception as e:  # noqa: BLE001
        logger.warning("[help-task] status follow-up for message %s failed: %s", getattr(fm, "id", "?"), e)


#: What a person (or their agent) may set by hand with ``flow task status`` → the stored status.
SETTABLE = {
    "waiting": TaskStatus.WAITING_REPLY.value,
    "open": TaskStatus.TO_DO.value,
    "in_progress": TaskStatus.IN_PROGRESS.value,
    "done": TaskStatus.DONE.value,
    "canceled": TaskStatus.CANCELED.value,
}


class HelpTaskStatusError(ValueError):
    """A ``flow task status`` request that cannot be applied, with the reason to show."""


async def set_status(*, status: str, task_id: str = "", conversation_id: str = ""):
    """Set a person task's status by hand (``flow task status``): by id, or the help task of a conversation.

    A delegated task (the ledger's: it has an ``owner``) is refused — its lifecycle is the ledger's verbs.
    The change is pushed to the hub when this machine's user is the assignee, like the automatic one.
    """
    value = SETTABLE.get(status)
    if value is None:
        raise HelpTaskStatusError(f"no status {status!r} (one of {', '.join(SETTABLE)})")
    if task_id:
        task = await Task.get_by_id(task_id)
    elif conversation_id:
        task = next(iter(await _help_tasks(conversation_id)), None)
    else:
        raise HelpTaskStatusError("name the task (task id) or its conversation (--conversation)")
    if task is None:
        raise HelpTaskStatusError(f"no task for {task_id or 'conversation ' + conversation_id}")
    if getattr(task, "owner", None):
        raise HelpTaskStatusError(f"task {task.id} is a delegated task: use flow task done / fail / cancel / ask")
    task.status = value
    task.completed_at = datetime.now(timezone.utc) if value == TaskStatus.DONE.value else None
    await _save_and_push(task, ["status", "completed_at"], await _my_identities())
    return task
