"""A help task moves only when a person acts on it — never because a message was said.

A person's help task (``kind=vibe``) lives in its conversation (``origin_conversation``). Whose turn it is
moves on a message that carries an action, and only on the machine that SENDS it (``handle_add_message``),
so a catch-up pull, a live arrival or a copy of the data never moves it again:

* the helper's check form (field ``help_result``: "✓ Fixed — check it", Works / Still happening) or question
  form (field ``help_answer``) → ``waiting_reply``, the asker's turn;
* the asker's answer: ``help_result`` Works → ``done``, Still happening → ``to_do`` (the helper's turn);
  ``help_answer`` → ``to_do``.

A form id is a UUID like any other (it rides a ``message_form-<id>`` type-id); the field says it is a help action.

Plain chat moves nothing. Close is ``set_status(done)``. Finished tasks are never moved by a form.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User, normalize_email
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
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


async def _help_tasks(conversation_id: str) -> list:
    """The conversation's help tasks: by their link, or by their parent for a task received before the
    link travelled. Such a task is handed out linked, so the save that moves it writes the link."""
    in_conversation = ExpressionNode(
        op=QueryOp.OR,
        operands=[
            ExpressionNode(operands=["origin_conversation", conversation_id]),
            ExpressionNode(operands=["parent_type_id", f"conversation-{conversation_id}"]),
        ],
    )
    match = ExpressionNode(
        op=QueryOp.AND, operands=[ExpressionNode(operands=["kind", TaskKind.VIBE.value]), in_conversation]
    )
    tasks = await Task.get_all(QueryFilter(match=match))
    for task in tasks:
        task.origin_conversation = task.origin_conversation or conversation_id
    return tasks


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
    people = {normalize_email(task.reporter), normalize_email(task.assignee)} - {None, ""}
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


async def act_on_sent(fm) -> None:
    """Move the help task of ``fm``'s conversation by the action ``fm`` carries. Sender's machine only.
    Never raises: a message is sent whatever happens to its task."""
    from flow_sdk.builtin.flow_message import carried_value  # noqa: PLC0415
    from flow_sdk.schema.data_spec.message_form_spec import FORM_ANSWERS_TYPE, MESSAGE_FORM_TYPE  # noqa: PLC0415

    try:
        form = carried_value(fm.attachment, MESSAGE_FORM_TYPE)
        answers = carried_value(fm.attachment, FORM_ANSWERS_TYPE)
        status = status_for(form=form[1] if form else None, answers=answers[1] if answers else None)
        conv_id = (getattr(fm, "conversation_id", None) or "").strip()
        if status is None or not conv_id:
            return
        mine = await _my_identities()
        for task in await _help_tasks(conv_id):
            if TaskStatus(task.status or TaskStatus.TO_DO.value) in TERMINAL_STATUSES or task.status == status:
                continue
            task.status = status
            task.completed_at = datetime.now(timezone.utc) if status == TaskStatus.DONE.value else None
            await _save_and_push(task, ["status", "completed_at"], mine)
            logger.info("[help-task] %s → %s (action in message %s)", task.id, status, getattr(fm, "id", "?"))
    except Exception as e:  # noqa: BLE001
        logger.warning("[help-task] action of message %s not applied: %s", getattr(fm, "id", "?"), e)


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
