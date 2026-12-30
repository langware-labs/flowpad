"""Filing a newly arrived message: its project, and the earlier conversation on the same matter.

Three plain steps around one small-model call (``filing_trigger`` makes the call): build what the
``message-filing`` agent reads — the message, the person's conversations of the last week, their
current projects — read its answer, and apply it. Only a ``high`` confidence answer changes
anything, a project a conversation already has is never replaced, and a conversation is filed once.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, NamedTuple, Optional

from flow_sdk.llm_index.sizes import clip_line
from flow_sdk.schema.data_spec.message_filing_spec import MessageFilingSpec
from flow_sdk.utils.serialization import iso_to_utc

if TYPE_CHECKING:
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage

#: The agent that files a message (``agentic-assets/agent/message-filing``): the small model, one reply.
FILING_AGENT = "message-filing"
WEEK = timedelta(days=7)
PROJECT_ACTIVE = timedelta(days=30)
#: The newest conversations of the week the agent is shown; the rest of a very busy week is left out.
MAX_CONVERSATIONS = 150
_SNIPPET = 90
_MESSAGE_CHARS = 2000


class FilingContext(NamedTuple):
    """The prompt, and the short ids it uses (``P1``, ``C1``…) mapped back to real ids."""

    prompt: str
    projects: dict[str, str]
    conversations: dict[str, str]


def _line(text: object, limit: int) -> str:
    return clip_line(str(text or ""), limit)


def _listed(value: object) -> list:
    """A stored list field, which the bulk row read hands over as JSON text."""
    from flow_sdk.stream_inbox._rows import _json  # noqa: PLC0415

    value = _json(value)
    return value if isinstance(value, list) else []


async def _earlier_conversations(owner: str, conversation: "Conversation", now: datetime) -> list[dict]:
    """The personal Stream Inbox's conversations of the last week that began before ``conversation``,
    newest first: the ones the inbox itself lists, and never a child (a group has one level)."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.stream_inbox._rows import ConversationRow  # noqa: PLC0415
    from flow_sdk.stream_inbox.groups import StreamInboxQuery  # noqa: PLC0415

    ids = await StreamInboxQuery(since=now - WEEK).root_ids(owner, exclude=str(conversation.id), limit=MAX_CONVERSATIONS)
    if not ids:
        return []
    fields = ["title", "channel", "participants", "address", "started_at", "created_date", "project_id",
              "message_ids", "archived_at"]
    rows = {r["id"]: r for r in await Conversation.get_all_rows(fields, ids)}
    began = iso_to_utc(conversation.started_at or conversation.created_date)
    kept = []
    for key in ids:
        row = rows.get(key)
        if row is None:
            continue
        row_began = iso_to_utc(row.get("started_at") or row.get("created_date"))
        if began and row_began and row_began >= began:
            continue
        row["began"] = row_began.date().isoformat() if row_began else ""
        newest = ConversationRow(row).latest_message_ref()   # the one reader of ``message_ids``
        row["newest"] = str(newest.id) if newest is not None else ""
        kept.append(row)
    newest = [r["newest"] for r in kept if r["newest"]]
    messages = {r["id"]: r for r in await FlowMessage.get_all_rows(["text", "tags"], newest)} if newest else {}
    for row in kept:
        message = messages.get(row["newest"]) or {}
        row["text"], row["tags"] = message.get("text") or "", _listed(message.get("tags"))
    return kept


def _conversation_line(short: str, row: dict) -> str:
    people = [p.get("name") or p.get("address") or "" for p in _listed(row.get("participants")) if isinstance(p, dict)]
    who = ", ".join(p for p in people if p) or ", ".join(str(a) for a in _listed(row.get("address"))[:4])
    tags = ",".join(str(t).rsplit(".", 1)[-1] for t in row.get("tags") or [])
    return (f"{short} | {row['began']} | {row.get('channel') or ''} | {_line(who, 40)} | "
            f"{_line(row.get('title'), 70)} | {tags} | {_line(row.get('text'), _SNIPPET)}")


def _approved_members(project) -> list[dict]:
    return [m for m in project.members or [] if isinstance(m, dict) and m.get("status") in (None, "approved")]


async def _current_projects(used: set[str], now: datetime) -> list:
    """The projects a message can be about: worked in during the last month, shared, or already
    holding one of the week's conversations. Never a scratch or hidden project."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    since = (now - PROJECT_ACTIVE).timestamp() * 1000
    kept = [
        project for project in await Project.get_all()
        if ((project.last_active_at or 0) >= since or len(_approved_members(project)) > 1 or str(project.id) in used)
        # Last: whether a project is hidden asks the disk.
        and not project.scratch and not project.hidden
    ]
    return sorted(kept, key=lambda p: p.last_active_at or 0, reverse=True)


def _project_line(short: str, project, git: str) -> str:
    names = ", ".join(
        f"{m.get('name') or ''} <{m['email']}>".strip() if m.get("email") else str(m.get("name") or "")
        for m in _approved_members(project)
    )
    return f"{short} | {project.name or ''} | git: {git or '-'} | members: {names or '-'}"


async def build_context(message: "FlowMessage", conversation: "Conversation", owner: str) -> FilingContext:
    """Everything the agent reads, in one prompt: there is nothing for it to open."""
    from flow_sdk.stream_inbox.message_tags import message_context  # noqa: PLC0415
    from flow_sdk.utils.git import git_remote_url  # noqa: PLC0415

    now = datetime.now(timezone.utc)
    rows = await _earlier_conversations(owner, conversation, now)
    projects = await _current_projects({str(r["project_id"]) for r in rows if r.get("project_id")}, now)
    gits = await asyncio.gather(*(asyncio.to_thread(git_remote_url, p.fs_storage_mount_path or "") for p in projects))
    state = (await message_context(message)).message
    project_ids = {f"P{i + 1}": str(p.id) for i, p in enumerate(projects)}
    conversation_ids = {f"C{i + 1}": str(r["id"]) for i, r in enumerate(rows)}
    prompt = (
        "File the message that follows.\n\n"
        "<projects>\nid | name | git | members\n"
        + "\n".join(_project_line(short, p, git) for short, p, git in zip(project_ids, projects, gits))
        + "\n</projects>\n\n<conversations>\nid | started | channel | people | title | tags | latest line\n"
        + "\n".join(_conversation_line(short, r) for short, r in zip(conversation_ids, rows))
        + "\n</conversations>\n\n<message>\n"
        f"channel: {state.channel}\nfrom: {state.sender}\nsubject: {state.subject or conversation.title or ''}\n"
        f"tags: {', '.join(message.tags or []) or '-'}\ntext:\n{_line(state.text, _MESSAGE_CHARS)}\n</message>\n\n"
        'Answer with the JSON object only: {"project": "P… or null", "duplicate_of": "C… or null", '
        '"confidence": "high|low", "reason": "..."}'
    )
    return FilingContext(prompt, project_ids, conversation_ids)


def filing_from_reply(reply: str, context: FilingContext) -> MessageFilingSpec:
    """The agent's answer with its short ids mapped back; ``ValueError`` when the reply is no answer.
    An id the prompt did not offer is dropped, never guessed."""
    from flow_sdk.core.compute.declared_value import value_from_reply  # noqa: PLC0415

    value = value_from_reply(reply)
    if not isinstance(value, dict):
        raise ValueError("the reply is not a filing")
    return MessageFilingSpec(
        project=context.projects.get(str(value.get("project") or "")),
        duplicate_of=context.conversations.get(str(value.get("duplicate_of") or "")),
        confidence=value.get("confidence"),
        reason=value.get("reason"),
    )


def fileable(conversation: Optional["Conversation"]) -> bool:
    """Whether the agent may still file this conversation: once, and never one a person placed."""
    return conversation is not None and conversation.filing is None and not conversation.parent_conversation_id


async def apply(conversation_id: str, filing: MessageFilingSpec, owner: str) -> MessageFilingSpec:
    """Make the answer real on the conversation as it stands NOW, and keep it there. Returns what was
    kept: an answer that changed nothing (low confidence, or the person got there first) keeps no ids."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    sure = filing.confidence == "high"
    async with Conversation.held(conversation_id) as stored:
        if not fileable(stored):
            return filing
        project = filing.project if sure and not stored.project_id else None
        kept = filing.model_copy(update={"project": project, "duplicate_of": None})
        if project:
            stored.project_id = project
        stored.filing = kept
        await stored.save(owner)
    if sure and filing.duplicate_of:
        grouped = kept.model_copy(update={"duplicate_of": filing.duplicate_of})
        try:
            await stored.set_stream_inbox_parent(filing.duplicate_of, owner, filing=grouped)
        except ValueError:   # the earlier conversation is gone, or this one got children meanwhile
            return kept
        return grouped
    return kept
