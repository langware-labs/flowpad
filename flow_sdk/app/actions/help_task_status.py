"""A person's task moves only when somebody says so.

A person task (a help request or a plain one; never a delegated ledger task) changes status by an OUTCOME
word (``TASK_OUTCOMES``), named for that one task by its id:

* with a message — ``flow conversation send --task-id <id> --outcome <word>``: the message carries a
  ``task_outcome`` value (``task_outcome_spec``). The machine that sends it moves the task and pushes a hub
  task, whose row every other machine takes from the hub; a copy the hub does not hold is moved by the
  message itself when it arrives (``act_on``);
* without one — ``flow task status <word> <id>`` (``set_status``).

A message that carries no outcome changes no task, whoever wrote it. A finished task is not moved by a
message, and an outcome older than one already carried for the same task moves nothing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from flow_sdk.builtin import task_changes
from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User, normalize_email, person_name, recipient_user_id
from flow_sdk.schema.data_spec.task_outcome_spec import outcome_in
from flow_sdk.schema.data_spec.task_spec import TASK_OUTCOMES, TERMINAL_STATUSES, TaskStatus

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


async def _save_and_push(task) -> None:
    """Save; on a hub task the other side sees the change too (assignee and reporter may both move it).

    A task with someone else on it is a hub task even when this copy is not marked ``remote``: one that
    arrived with its message before (or without) the hub's own create event. Skipping the push there left
    the other side on the old status until some later write (stress run, 2026-12-03: 8 minutes)."""
    if not task.remote:
        task = await _adopt_hub_row(task)
    await task.save()
    await _push(task, ["status", "completed_at"])


async def _push(task, fields: list[str]) -> None:
    """Push ``fields`` of a saved task to the hub when the hub holds it (see ``_save_and_push``)."""
    emails = {normalize_email(task.reporter), normalize_email(task.assignee)}
    people = (emails | {(i or "").lower() for i in (task.reporter_id, task.assignee_id)}) - {None, ""}
    if task.remote or people - await _my_identities():
        from flow_sdk.app.actions.task_assign_action import push_hub_fields  # noqa: PLC0415 — heavy module

        await push_hub_fields(task, fields)


class HelpTaskStatusError(ValueError):
    """An outcome that cannot be applied, with the reason to show."""


def acts_next(task) -> tuple[Optional[str], Optional[str]]:
    """``(user id, email)`` of who acts on ``task`` now: nobody once it is finished, the person who asked
    while it waits for a reply, else the person responsible. Derived, never stored."""
    status = TaskStatus(task.status or TaskStatus.TO_DO.value)
    if status in TERMINAL_STATUSES:
        return None, None
    if status == TaskStatus.WAITING_REPLY:
        return task.reporter_id, task.reporter
    return task.assignee_id, task.assignee


async def _who(user_id: Optional[str], email: Optional[str], known: dict) -> Optional[str]:
    """A person as an answer names them (``person_name``, the one naming rule). ``known`` keeps each person
    looked up once per answer: the same two people are on every task of a conversation."""
    if not (user_id or email):
        return None
    key = (user_id, email)
    if key not in known:
        row = await User.get_by_identity(user_id=user_id, email=email)
        known[key] = person_name(row.name if row else None, email or (row.email if row else None), user_id)
    return known[key]


async def summary(task, known: Optional[dict] = None) -> dict:
    """A task as every answer about it shows it: what it is now, whose it is and who acts next."""
    known = {} if known is None else known
    return {
        "id": task.id,
        "title": task.title,
        "status": str(task.status or TaskStatus.TO_DO.value),
        "assignee": await _who(task.assignee_id, task.assignee, known),
        "reporter": await _who(task.reporter_id, task.reporter, known),
        "acts_next": await _who(*acts_next(task), known),
        "conversation_id": task.conversation_id,
    }


def transition(task, outcome: str, *, by_message: bool = False) -> str:
    """The status ``outcome`` gives ``task``, or the refusal. Changes nothing. ``by_message``: said on a
    message, which never moves a finished task (reopening one is done by hand, ``flow task status``)."""
    if outcome not in TASK_OUTCOMES:
        raise HelpTaskStatusError(f"no status {outcome!r} (one of {', '.join(TASK_OUTCOMES)})")
    if getattr(task, "owner", None):
        raise HelpTaskStatusError(f"task {task.id} is a delegated task: use flow task done / fail / cancel / ask")
    if by_message and TaskStatus(task.status or TaskStatus.TO_DO.value) in TERMINAL_STATUSES:
        raise HelpTaskStatusError(
            f"nothing sent: task {task.id} is already {task.status}. Reopen it first: flow task status open {task.id}"
        )
    status = TASK_OUTCOMES[outcome][0]
    if status == TaskStatus.WAITING_REPLY and (not (task.reporter_id or task.reporter) or task.self_assigned):
        raise HelpTaskStatusError(
            f"nothing changed: nobody else is on task {task.id}, so it cannot wait for a reply. "
            "Hand it to the person (--hand-to) or finish it (done)"
        )
    return status.value


async def _apply(task, status: str, *, push: bool) -> None:
    if task.status == status:
        return
    task.status = status
    task.completed_at = datetime.now(timezone.utc) if status == TaskStatus.DONE.value else None
    if push:
        await _save_and_push(task)
    else:
        await task.save()


async def _task_of(task_id: str, conversation_id: str = ""):
    """The task ``task_id``, or the refusal; with ``conversation_id``, it must be that conversation's."""
    task = await Task.get_by_id(task_id) if task_id else None
    if task is None:
        raise HelpTaskStatusError(f"no task {task_id or '(no id)'}")
    if conversation_id and task.conversation_id != conversation_id:
        raise HelpTaskStatusError(f"nothing sent: task {task.id} is not a task of conversation {conversation_id}")
    return task


async def hand_task_over(task, hand_to: dict, someone_typeid) -> None:
    """Make the person ``hand_to`` names (``user_id`` / ``email`` / ``name``) the task's assignee, on the hub
    first: its refusal (``HubError``) leaves the task as it was."""
    from flow_sdk.app.actions.task_assign_action import hand_over  # noqa: PLC0415 — heavy module

    with task_changes.said_by_message():  # the hand-over message says it
        await hand_over(
            task,
            user_id=recipient_user_id(hand_to.get("user_id")),
            email=normalize_email(hand_to.get("email")),
            name=str(hand_to.get("name") or "").strip(),
            someone_typeid=someone_typeid,
        )


async def carried_outcome(conversation_id: str, task_id: str, outcome: str, hand_to: bool) -> tuple:
    """``(task, attachment)`` for a send that names what it does to a task, or the refusal. Changes nothing:
    the sender's door calls it before the message is written."""
    from flow_sdk.schema.data_spec.task_outcome_spec import TaskOutcome, outcome_attachment  # noqa: PLC0415

    if not task_id:
        raise HelpTaskStatusError(f"nothing sent: {await _name_the_task(conversation_id)}")
    task = await _task_of(task_id, conversation_id)
    if hand_to:
        if outcome not in ("", "open"):
            raise HelpTaskStatusError(f"nothing sent: a task handed over starts open for that person, not {outcome}")
        outcome = "open"
    if not outcome:
        raise HelpTaskStatusError(f"nothing sent: say what the message does to task {task.id} (outcome)")
    transition(task, outcome, by_message=True)
    return task, outcome_attachment(TaskOutcome(task_id=str(task.id), outcome=outcome))


async def _superseded(fm, task_id: str) -> bool:
    """A newer message of the conversation already carried an outcome for this task: a catch-up of an
    older one moves nothing."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    mine = fm.occurred_at
    if mine is None:
        return False
    for other in await FlowMessage.sent_in(fm.conversation_id):
        carried = outcome_in(other.attachment)
        if carried and carried.task_id == task_id and (when := other.occurred_at) is not None and when > mine:
            return True
    return False


async def act_on(fm, *, sent_here: bool) -> None:
    """Move the task ``fm`` names, by the outcome it carries. ``sent_here``: this machine sent it, so a hub
    task is pushed; an arrival only moves this machine's copy (the sender pushed the hub's). A message
    with no outcome moves nothing. Never raises: a message stands whatever happens to its task (the
    sender's door refused a bad outcome before the message was written, ``carried_outcome``)."""
    try:
        carried = outcome_in(fm.attachment)
        if carried is None:
            return
        task = await _task_of(carried.task_id, (fm.conversation_id or "").strip())
        if not sent_here and task.remote:
            # A task the hub holds has one row: the sender pushed its change there, and the hub's row is
            # what this machine takes. Applying the message here too let two people who acted at the same
            # moment each end on the other's word, for good (two-instance run, 2026-12-21).
            return
        if await _superseded(fm, task.id):
            return
        with task_changes.said_by_message():  # the message that moved it is what the conversation reads
            await _apply(task, transition(task, carried.outcome, by_message=True), push=sent_here)
        logger.info("[task-outcome] %s → %s (message %s)", task.id, task.status, fm.id)
    except Exception as e:  # noqa: BLE001
        logger.warning("[task-outcome] message %s: its task not moved: %s", getattr(fm, "id", "?"), e)


async def open_tasks(conversation_id: str) -> list[dict]:
    """The conversation's open person tasks, as an answer lists them."""
    known: dict = {}
    return [await summary(t, known) for t in await _person_tasks(conversation_id)]


async def _name_the_task(conversation_id: str) -> str:
    """What a caller that named no task is told: a conversation can hold several, and one is never picked for it."""
    named = "; ".join(f"{t.id} {t.title!r} ({t.status})" for t in await _person_tasks(conversation_id))
    return f"name the task by its id. Open tasks of conversation {conversation_id}: {named or 'none'}"


async def set_status(*, status: str, task_id: str = "", conversation_id: str = ""):
    """Set a person task's status by hand (``flow task status``), by its id. A conversation alone names no
    task: the refusal lists that conversation's open ones.

    A delegated task (the ledger's: it has an ``owner``) is refused — its lifecycle is the ledger's verbs.
    The change is pushed to the hub, like an action's.
    """
    if not task_id:
        if not conversation_id:
            raise HelpTaskStatusError("name the task by its id")
        raise HelpTaskStatusError(f"nothing changed: {await _name_the_task(conversation_id)}")
    task = await _task_of(task_id)
    await _apply(task, transition(task, status), push=True)
    return task


async def edit(*, task_id: str, title: Optional[str] = None, description: Optional[str] = None):
    """Change a person task's title or description by hand (``flow task edit``), as its editor does: saved
    (its history, and a line in its conversation), then pushed to the hub so the other side has it. A
    delegated task (it has an ``owner``) is refused — its brief is the ledger's."""
    task = await _task_of(task_id)
    if task.owner:
        raise HelpTaskStatusError(f"task {task.id} is a delegated task: add to its brief with flow task reply")
    if not task.remote:
        task = await _adopt_hub_row(task)
    await task.expand_blobs()  # the description is a blob, read to compare it with the new one
    wanted = {"title": (title or "").strip() or None, "description": description}
    changed = [f for f, value in wanted.items() if value is not None and value != getattr(task, f)]
    if not changed:
        raise HelpTaskStatusError("nothing changed: give a new --title or --description")
    prior = task_changes.snapshot(task, read=True)
    for field in changed:
        setattr(task, field, wanted[field])
    with task_changes.measured_from(prior):  # the row was just read: the save need not read it again
        await task.save()
    await _push(task, changed)
    return task
