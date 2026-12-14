"""Writing a task's recap: the task and the end of its conversation, read by the ``task_recap`` agent.

The digest, the prompt and the parse are plain functions of plain values, so the same code reads a
task from this machine's rows (``write_task_recap``) or from anywhere else. The run itself is the
session recap's (``run_recap_agent``): one reply on the harness's own sign-in, then forgotten.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Iterable, Sequence

from flow_sdk.core.compute.declared_value import value_from_reply
from flow_sdk.schema.data_spec.recap_spec import MAX_SUGGESTIONS
from flow_sdk.schema.data_spec.task_recap_spec import TaskRecapAction, TaskRecapSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.task import Task

TASK_RECAP_AGENT = "task_recap"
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


def task_digest(
    *,
    title: str,
    status: str,
    description: str = "",
    opened_by: str = "",
    owner: str = "",
    created: datetime | None = None,
    messages: Sequence[tuple[datetime | None, str, str]] = (),
    now: datetime | None = None,
) -> str:
    """What a task recap needs: the task, then the last messages of its conversation, oldest first.
    ``messages`` are ``(when, who, text)``."""
    now = now or datetime.now(timezone.utc)
    lines = [
        f"title: {title}",
        f"status: {status}",
        f"opened by: {opened_by or 'unknown'}",
        f"owner: {owner or 'nobody'}",
        f"age: {_age(created, now)}",
    ]
    if description.strip():
        lines += ["description:", description.strip()[:MAX_DESCRIPTION_CHARS]]
    if messages:
        lines.append(f"last {min(len(messages), MAX_MESSAGES)} messages of its conversation, oldest first:")
        for when, who, text in list(messages)[-MAX_MESSAGES:]:
            said = " ".join(text.split())[:MAX_MESSAGE_CHARS]
            lines.append(f"- [{_age(when, now)} ago] {who or 'someone'}: {said}")
    else:
        lines.append("it has no conversation messages")
    return "\n".join(lines)


def task_recap_prompt(digest: str, people: Iterable[str], *, me: str = "") -> str:
    """The one prompt the agent gets. ``people`` are the only assignees it may name; ``me`` is the
    person reading the recap."""
    who = "\n".join(f"- {p}" for p in people) or "- (nobody but the reader)"
    reader = f"<reader>{me}</reader>\n" if me else ""
    shape = '{"summary": "...", "actions": [{"label": "...", "message": "...", "assignee": "...", "status": "..."}]}'
    return (
        "Write the recap of the task whose digest follows.\n\n"
        f"{reader}<people>\n{who}\n</people>\n<digest>\n{digest}\n</digest>\n\n"
        f"Answer with the JSON object only: {shape}"
    )


def task_recap_from_reply(reply: str, people: Iterable[str], *, has_conversation: bool = True) -> TaskRecapSpec:
    """The recap in the agent's reply; ``ValueError`` when it has no summary.

    An assignee who is not one of ``people`` is dropped from its action, and so is a status the list
    does not offer: the rest of the action stays when anything is left, else the action goes. An
    action with a message on a task with no conversation goes whole — its point was the message.
    """
    value = value_from_reply(reply)
    if not isinstance(value, dict):
        raise ValueError("the reply is not a recap")
    known = {p.strip().lower(): p.strip() for p in people if p and p.strip()}
    actions: list[TaskRecapAction] = []
    for raw in value.get("actions") or []:
        if not isinstance(raw, dict):
            continue
        fields = {k: raw.get(k) for k in ("label", "message", "assignee", "status")}
        assignee = fields.get("assignee")
        fields["assignee"] = known.get(str(assignee).strip().lower()) if assignee else None
        if not has_conversation and fields.get("message"):
            continue  # its point was the message, and there is nowhere to say it
        try:
            actions.append(TaskRecapAction.model_validate(fields))
        except ValueError:
            try:  # a bad status alone does not cost the message and the assignee
                actions.append(TaskRecapAction.model_validate({**fields, "status": None}))
            except ValueError:
                continue
    return TaskRecapSpec(summary=value.get("summary") or "", actions=actions[:MAX_SUGGESTIONS])


def _person(email: str | None, name: str | None) -> str:
    return (email or name or "").strip()


async def _messages(conversation_id: str | None) -> list[tuple[datetime | None, str, str]]:
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    if not conversation_id:
        return []
    rows = await FlowMessage.sent_in(conversation_id)
    rows.sort(key=lambda m: m.sent_at or m.created_date or datetime.min.replace(tzinfo=timezone.utc))
    return [(m.sent_at or m.created_date, m.sender_name or "", m.text or "") for m in rows[-MAX_MESSAGES:]]


async def task_people(task: "Task", me: str = "") -> list[str]:
    """Who the task may go to: the reader, who opened it, who holds it, and its conversation's members."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    people = [me, _person(task.reporter, task.sender_name), _person(task.assignee, None)]
    if task.conversation_id:
        conversation = await Conversation.get(task.conversation_id)
        for member in (conversation.members if conversation else None) or []:
            people.append(_person(member.get("email"), member.get("name")))
    seen: dict[str, str] = {}
    for p in people:
        if p and p.lower() not in seen:
            seen[p.lower()] = p
    return list(seen.values())


async def write_task_recap(task: "Task", *, me: str = "") -> TaskRecapSpec:
    """The recap of *task* as it stands now. Raises ``NoRecap`` when none could be written."""
    from flow_sdk.builtin.agentic_process.recap_run import NoRecap, run_recap_agent  # noqa: PLC0415

    messages, people = await asyncio.gather(_messages(task.conversation_id), task_people(task, me))
    digest = task_digest(
        title=task.title or "",
        status=str(task.status),
        description=task.description or "",
        opened_by=_person(task.reporter, task.sender_name),
        owner=_person(task.assignee, None),
        created=task.created_date,
        messages=messages,
    )
    reply = await run_recap_agent(TASK_RECAP_AGENT, task_recap_prompt(digest, people, me=me), name="Task recap")
    try:
        return task_recap_from_reply(reply, people, has_conversation=bool(task.conversation_id))
    except ValueError as error:
        raise NoRecap(f"The task recap agent's answer is not a recap: {error}") from error
