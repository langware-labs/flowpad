"""A task's digest: the task and the end of its conversation, as the ``task-recap`` agent block reads it.

The ``task-digest`` block (``agentic-assets/compute_op/task-digest``) answers it; the caller passes it
on to the ``task-recap`` block, whose declared output is a ``task.recap``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from flow_sdk.schema.data_spec.task_recap_spec import TaskDigestMessage, TaskDigestSpec, TaskPerson

if TYPE_CHECKING:
    from flow_sdk.builtin.task import Task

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
            TaskDigestMessage(who=m.sender_name or "someone", ago=_age(m.sent_at or m.created_date, now),
                              text=" ".join((m.text or "").split())[:MAX_MESSAGE_CHARS])
            for m in rows
        ],
    )
