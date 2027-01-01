"""A task's recap: its digest (the task and the end of its conversation), and the run that answers one.

The ``task-digest`` block (``agentic-assets/compute_op/task-digest``) answers the digest; ``start_recap``
hands it to the ``task-recap`` agent block, whose declared output is a ``task.recap``, and keeps that
answer on the task (``Task.recap``) with what the task was when it was read.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from flow_sdk.contacts.identity import shown_name
from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL
from flow_sdk.schema.data_spec.compute_call_spec import CallRecord, CallState
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode, ReturnedValue
from flow_sdk.schema.data_spec.task_recap_spec import TaskDigestMessage, TaskDigestSpec, TaskPerson, TaskSavedRecapSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.compute_op import ComputeOp
    from flow_sdk.builtin.task import Task

#: Recap agents at work at once on this machine: each is a small-model session.
_AT_ONCE = asyncio.Semaphore(3)
#: One start at a time, so two clicks on one task cannot both find it idle.
_STARTING = asyncio.Lock()

#: The last messages of the task's conversation the digest carries.
MAX_MESSAGES = 15
MAX_MESSAGE_CHARS = 600
MAX_DESCRIPTION_CHARS = 1500


def _age(when: datetime | None, now: datetime) -> str:
    if when is None:
        return "unknown"
    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    hours = int((now - when).total_seconds() // 3600)
    return f"{hours}h" if hours < 48 else f"{hours // 24}d"


def conversation_of(task: "Task") -> str | None:
    """The conversation a task is talked about in: its own, else the one it was made from ("Task it")."""
    return task.conversation_id or getattr(task, "origin_conversation", None) or None


async def _messages(conversation_id: str | None) -> list[Any]:
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    if not conversation_id:
        return []
    rows = await FlowMessage.sent_in(conversation_id)
    rows.sort(key=lambda m: m.sent_at or m.created_date or datetime.min.replace(tzinfo=timezone.utc))
    return rows[-MAX_MESSAGES:]


async def task_people(task: "Task", me: str = "", me_id: str = "") -> list[TaskPerson]:
    """Who the task may go to: the reader (``me``, also known by hub user id ``me_id``), who opened it,
    who holds it, and its conversation's members. Someone with neither an email nor a hub user id
    cannot be handed a task, so is left out."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    people = [(me, ""), (task.reporter or "", ""), (task.assignee or "", "")]
    if conversation_id := conversation_of(task):
        conversation = await Conversation.get_by_id(conversation_id)
        for member in (conversation.members if conversation else None) or []:
            uid = member.get("user_id") or ""
            who = me if me and uid and uid == me_id else member.get("email") or uid
            people.append((who or "", member.get("name") or ""))
    ids: dict[str, str] = {}
    names: dict[str, str] = {}
    for who, name in people:
        if who := who.strip():
            ids.setdefault(who.lower(), who)
            if name:
                names.setdefault(who.lower(), name)
    return [TaskPerson(id=who, display_name=names.get(key, "")) for key, who in ids.items()]


async def task_digest(task: "Task", *, me: str = "", me_id: str = "", now: datetime | None = None) -> TaskDigestSpec:
    """*task* as it stands now, with the last messages of its conversation, oldest first."""
    now = now or datetime.now(timezone.utc)
    conversation = conversation_of(task)
    rows, people = await asyncio.gather(_messages(conversation), task_people(task, me, me_id))
    names = {sender: await shown_name(sender) for sender in {m.sender for m in rows}}
    return TaskDigestSpec(
        task=str(task.id),
        title=task.title or "",
        status=str(task.status),
        description=(task.description or "").strip()[:MAX_DESCRIPTION_CHARS],
        opened_by=(task.reporter or task.sender_name or "").strip(),
        owner=(task.assignee or "").strip(),
        age=_age(task.created_date, now),
        people=people,
        conversation=conversation,
        messages=[
            TaskDigestMessage(who=names[m.sender] or m.sender_name or "someone", ago=_age(m.sent_at or m.created_date, now),
                              text=" ".join((m.text or "").split())[:MAX_MESSAGE_CHARS])
            for m in rows
        ],
    )


async def _recap_block() -> "ComputeOp":
    from flow_sdk.builtin.compute_op import ComputeOp  # noqa: PLC0415

    op = await ComputeOp.by_name("task-recap")
    if op is None or not op.is_system():
        raise LookupError("This Flowpad has no task-recap block")
    return op


async def _basis(task: "Task") -> dict[str, Any]:
    """What a recap of *task* rests on: when one of these moves, the recap is out of date."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    conversation_id = conversation_of(task)
    conversation = await Conversation.get_by_id(conversation_id) if conversation_id else None
    return {"at": datetime.now(timezone.utc), "title": task.title or "", "status": str(task.status or ""),
            "assignee": task.assignee, "assignee_id": task.assignee_id,
            "messages": conversation.message_count if conversation else None}


async def _write(task_id: str, **fields: Any) -> None:
    """Set the recap fields on the row as it is now; its other fields and its clock stay."""
    from flow_sdk.builtin.task import Task  # noqa: PLC0415

    task = await Task.get_by_id(task_id)
    if task is None:  # deleted while it was recapped
        return
    for name, value in fields.items():
        task._set_projection(name, value, PROJECTION_SENTINEL)
    await task.save()


async def recap_call(task: "Task") -> CallRecord | None:
    """The run *task* names: at work, or the last one that failed."""
    return await (await _recap_block()).get_call(task.recap_call) if task.recap_call else None


async def start_recap(task: "Task") -> CallRecord:
    """Recap *task* on this machine, in the background: the call at work, which a second start joins.

    A finished recap replaces the task's; a failed run leaves the last one, and ``recap_call`` names it.
    """
    from flow_sdk.builtin.task import Task  # noqa: PLC0415
    from flow_sdk.tasks.identity import local_email, local_user_id  # noqa: PLC0415

    task_id = str(task.id)
    async with _STARTING:
        task = await Task.get_by_id(task_id) or task
        op = await _recap_block()
        call = await op.get_call(task.recap_call) if task.recap_call else None
        if call is not None and call.state is CallState.RUNNING:
            return call
        # The basis first: what moves while the digest is read makes the recap out of date, not wrong.
        basis = await _basis(task)
        await task.expand_blobs()  # the description
        digest = await task_digest(task, me=local_email(), me_id=local_user_id())
        named = asyncio.Event()

        async def keep(run: Callable[[], Awaitable[ReturnedValue]]) -> ReturnedValue:
            await named.wait()  # the row names this call before its answer can land
            async with _AT_ONCE:
                answer = await run()
            if answer.exit_code is ExitCode.OK and answer.value is not None:
                await _write(task_id, recap=TaskSavedRecapSpec(recap=answer.value, **basis), recap_call=None)
            return answer

        call = await op.start(input=digest, around=keep)
        try:
            await _write(task_id, recap_call=call.call_id)
        finally:
            named.set()
        return call
