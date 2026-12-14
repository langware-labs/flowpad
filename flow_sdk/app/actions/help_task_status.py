"""A person's task follows whose turn it is in its conversation (its context edge to it).

Every person task (a help request or a plain one; never a delegated ledger task) moves on the LATEST message
of its conversation:

* a form says it outright — the helper's check form (field ``help_result``) or question form
  (``help_answer``) → ``waiting_reply``; the answer: Works → ``done``, Still happening or an answer → ``to_do``;
* else whose message it is: the assignee's → ``waiting_reply`` (the other side's turn); anyone else's clears
  ``waiting_reply`` back to ``to_do`` (the assignee's turn) and leaves ``in_progress`` as it is.

The sender's machine moves it and pushes a hub task (``act_on_sent``); the receiving machine moves its own
copy (``act_on_arrived``), which is what moves a task that lives on this machine only. An older message (a
catch-up, a copy of the data) never moves it. Close is ``set_status(done)``. Finished tasks never move.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User, normalize_email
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


async def _person_tasks(conversation_id: str) -> list:
    """The conversation's open person tasks: a delegated task (``owner``) has the ledger's lifecycle."""
    return [
        t
        for t in await Task.of_conversation(conversation_id)
        if not t.owner and TaskStatus(t.status or TaskStatus.TO_DO.value) not in TERMINAL_STATUSES
    ]


async def _adopt_hub_row(task):
    """The hub's row of a task this machine holds only as a message's attachment (its create event was
    lost, e.g. across a restart): materialized as the ``remote`` copy, so changes flow both ways again.
    Keeps the local status just set. Returns ``task`` unchanged when the hub has no such task."""
    from flow_sdk.app.actions.task_receive import hub_task_row, materialize_remote_task  # noqa: PLC0415

    row = await hub_task_row(task.id)
    if row is None:  # not on the hub (or offline): a local task stays local
        return task
    status, completed_at = task.status, task.completed_at
    adopted = await materialize_remote_task(row, None, notify=False) or task
    # The local copy can be the newer one (it was just written), and then nothing is merged: the facts
    # that make it the hub's row are set here.
    adopted.remote = True
    adopted.reporter = adopted.reporter or row.get("reporter")
    adopted.reporter_id = adopted.reporter_id or row.get("reporter_id")
    adopted.status, adopted.completed_at = status, completed_at
    return adopted


async def _save_and_push(task, fields: list[str], mine: set[str]) -> None:
    """Save; on a hub task the other side sees the change too (assignee and reporter may both move it).

    A task with someone else on it is a hub task even when this copy is not marked ``remote``: one that
    arrived with its message before (or without) the hub's own create event. Skipping the push there left
    the other side on the old status until some later write (stress run, 2026-12-03: 8 minutes)."""
    if not task.remote:
        task = await _adopt_hub_row(task)
    await task.save()
    emails = {normalize_email(task.reporter), normalize_email(task.assignee)}
    people = (emails | {(i or "").lower() for i in (task.reporter_id, task.assignee_id)}) - {None, ""}
    if task.remote or people - mine:
        from flow_sdk.app.actions.task_assign_action import push_hub_fields  # noqa: PLC0415 — heavy module

        await push_hub_fields(task, fields)


CHECK_FIELD = "help_result"
INFO_FIELD = "help_answer"
WORKS = "Works"


def status_for(*, form: Optional[dict] = None, answers: Optional[dict] = None) -> Optional[str]:
    """The status a message's action moves its help task to, or None when it carries no action."""
    if form:
        fields = {f.get("id") for f in form.get("fields") or [] if isinstance(f, dict)}
        if fields & {CHECK_FIELD, INFO_FIELD}:
            return TaskStatus.WAITING_REPLY.value
    values = (answers or {}).get("values") or {}
    if CHECK_FIELD in values:
        return TaskStatus.DONE.value if values[CHECK_FIELD] == WORKS else TaskStatus.TO_DO.value
    if INFO_FIELD in values:
        return TaskStatus.TO_DO.value
    return None


def turn_for(task, *, by_assignee: bool, form_status: Optional[str]) -> Optional[str]:
    """The status a message moves ``task`` to, or None when it stays."""
    if form_status:
        return form_status
    if by_assignee and task.status in (TaskStatus.TO_DO.value, TaskStatus.IN_PROGRESS.value, None, ""):
        return TaskStatus.WAITING_REPLY.value
    if not by_assignee and task.status == TaskStatus.WAITING_REPLY.value:
        return TaskStatus.TO_DO.value
    return None


def _form_status(fm) -> Optional[str]:
    from flow_sdk.builtin.flow_message import carried_value  # noqa: PLC0415
    from flow_sdk.schema.data_spec.message_form_spec import FORM_ANSWERS_TYPE, MESSAGE_FORM_TYPE  # noqa: PLC0415

    form = carried_value(fm.attachment, MESSAGE_FORM_TYPE)
    answers = carried_value(fm.attachment, FORM_ANSWERS_TYPE)
    return status_for(form=form[1] if form else None, answers=answers[1] if answers else None)


def _when(fm):
    return fm.sent_at or fm.created_date


async def _is_latest(fm, conversation_id: str) -> bool:
    """No message of the conversation is newer than ``fm``: a catch-up of an older one moves nothing."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    mine = _when(fm)
    if mine is None:
        return True
    return not any(
        (w := _when(m)) is not None and w > mine and m.id != fm.id for m in await FlowMessage.sent_in(conversation_id)
    )


async def _move(fm, *, sent_here: bool) -> None:
    conv_id = (getattr(fm, "conversation_id", None) or "").strip()
    if not conv_id:
        return
    tasks = await _person_tasks(conv_id)
    if not tasks or not await _is_latest(fm, conv_id):
        return
    form_status = _form_status(fm)
    mine = await _my_identities()
    sender = (getattr(fm, "sender_id", None) or "").lower()
    by_me = sent_here or (bool(sender) and sender in mine)
    for task in tasks:
        assignee_is_me = any((i or "").lower() in mine for i in (task.assignee_id, task.assignee) if i)
        by_assignee = by_me if assignee_is_me else (not by_me and task.is_assignee(fm.sender_id, None))
        status = turn_for(task, by_assignee=by_assignee, form_status=form_status)
        if status is None or task.status == status:
            continue
        task.status = status
        task.completed_at = datetime.now(timezone.utc) if status == TaskStatus.DONE.value else None
        if sent_here:
            await _save_and_push(task, ["status", "completed_at"], mine)
        else:
            await task.save()
        logger.info("[task-turn] %s → %s (message %s)", task.id, status, getattr(fm, "id", "?"))


async def act_on_sent(fm) -> None:
    """Move the person tasks of ``fm``'s conversation; ``fm`` was sent from this machine. Never raises: a
    message is sent whatever happens to its task."""
    try:
        await _move(fm, sent_here=True)
    except Exception as e:  # noqa: BLE001
        logger.warning("[task-turn] message %s sent, its task not moved: %s", getattr(fm, "id", "?"), e)


async def act_on_arrived(fm) -> None:
    """Move this machine's copy of the tasks of ``fm``'s conversation; ``fm`` arrived from elsewhere. No
    push: the sender's machine pushed the hub's copy. Never raises."""
    try:
        await _move(fm, sent_here=False)
    except Exception as e:  # noqa: BLE001
        logger.warning("[task-turn] message %s arrived, its task not moved: %s", getattr(fm, "id", "?"), e)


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
    The change is pushed to the hub, like an action's.
    """
    value = SETTABLE.get(status)
    if value is None:
        raise HelpTaskStatusError(f"no status {status!r} (one of {', '.join(SETTABLE)})")
    if task_id:
        task = await Task.get_by_id(task_id)
    elif conversation_id:
        # Its help task first; else any task of it (`flow conversation send --task` opens a standard one).
        task = next(
            iter(
                await Task.of_conversation(conversation_id, kind=TaskKind.VIBE.value)
                or await Task.of_conversation(conversation_id)
            ),
            None,
        )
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
