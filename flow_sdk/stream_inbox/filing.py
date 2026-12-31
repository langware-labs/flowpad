"""Filing a newly arrived message: its project, and the earlier conversation on the same matter.

A message that links to one repository that is a project here is about that project: ``file_by_link``
says so with no model. Everything else is three plain steps around one small-model call
(``filing_trigger`` makes the call): build what the ``message-filing`` agent reads — the message, the
person's conversations of the last week, their current projects — read its answer, and apply it. Only
a ``high`` confidence answer changes anything, a project a conversation already has is never
replaced, and a conversation is filed once.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, NamedTuple, Optional
from urllib.parse import urlsplit

from flow_sdk.llm_index.sizes import clip_line
from flow_sdk.schema.data_spec.message_filing_spec import MessageFilingSpec
from flow_sdk.utils.loop_locks import SharedReads, keyed_loop_lock, new_registry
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
_LINK = re.compile(r"https?://[^\s<>\"'()\[\]]+")
_linking = new_registry()
_reading = SharedReads()


async def project_of(conversation_id: str) -> str:
    """The project a conversation is filed under, its own or that of the one it is grouped under; "" for none."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    conversation = await Conversation.get_by_id(conversation_id) if conversation_id else None
    if conversation is not None and not conversation.project_id and conversation.parent_conversation_id:
        conversation = await Conversation.get_by_id(conversation.parent_conversation_id)
    return str(getattr(conversation, "project_id", None) or "")


async def in_own_stream_inbox(conversation: Optional["Conversation"], owner) -> bool:
    """Whether the conversation is in the person's own Stream Inbox: an agent's is its own."""
    from flow_sdk.stream_inbox.projection import owner_of  # noqa: PLC0415

    return (conversation is not None and owner is not None and not conversation.system
            and await owner_of(conversation, local_owner=owner) == owner)


def _page(url: str) -> str:
    """A web address as compared: host and path, with no credentials, query or ``.git``."""
    parts = urlsplit(url)
    return f"{parts.netloc.rpartition('@')[2]}{parts.path}".casefold().rstrip("/").removesuffix(".git")


def _repository_page(remote: str) -> str:
    """The web page of a repository, from the address its checkout was cloned from; "" when it has none."""
    from flow_sdk.utils.git_identity import git_origin_clone_url, parse_git_origin_url  # noqa: PLC0415

    if remote.startswith(("https://", "http://")):
        return _page(remote)
    parsed = parse_git_origin_url(remote)
    return _page(git_origin_clone_url(*parsed)) if parsed and parsed[0] != "file" else ""


async def _checkouts() -> list[tuple[str, str]]:
    """Each project here that is a checkout, as its repository's page and its id, the one used last first."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.config import is_hidden_project  # noqa: PLC0415
    from flow_sdk.utils.git import checkout_origin  # noqa: PLC0415

    rows = await Project.get_all_rows(["fs_storage_mount_path", "last_active_at", "scratch", "system"])
    rows.sort(key=lambda row: row["last_active_at"] or 0, reverse=True)

    def read() -> list[tuple[str, str]]:
        return [
            (page, str(row["id"])) for row in rows
            if not row["scratch"] and (page := _repository_page(checkout_origin(row["fs_storage_mount_path"] or "")))
            and not is_hidden_project(row["fs_storage_mount_path"], bool(row["system"]))
        ]

    return await asyncio.to_thread(read)


async def _links_here(text: str) -> list[tuple[str, str, str]]:
    """The web pages a text links to in a repository that is a project here, as compared (``_page``) and in its
    order: each with that repository and that project."""
    pages = (_page(link.rstrip(".,;:!?")) for link in _LINK.findall(text))
    pages = list(dict.fromkeys(page for page in pages if page.count("/") > 1))   # a repository is at least host/owner/name
    here = await _reading.get("checkouts", _checkouts) if pages else []
    return [(page, repository, project) for page in pages for repository, project in here
            if f"{page}/".startswith(f"{repository}/")]


async def linked_here(text: str) -> list[str]:
    """The pages a text links to that belong to a repository that is a project here: host and path, once each."""
    return list(dict.fromkeys(page for page, _, _ in await _links_here(text)))


async def linked_project(message: "FlowMessage") -> str:
    """The one project here whose repository the message links to, by its own address or in its text; "" when
    it links to none, or to several. Of two checkouts of one repository, the one used last."""
    found: dict[str, str] = {}
    for _, repository, project in await _links_here(f"{message.origin_url} {message.text or ''}"):
        found.setdefault(repository, project)
    return next(iter(found.values())) if len(found) == 1 else ""


async def file_by_link(message: "FlowMessage") -> str:
    """Put the message's conversation in the project it links to, when it has none. Returns the project it is
    in now, "" for none. The earlier conversation it belongs under stays the filing agent's question."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import default_owner  # noqa: PLC0415

    conversation_id = str(message.conversation_id or "")
    async with keyed_loop_lock(_linking, conversation_id):   # its messages arrive together: one looks, the rest read
        if project := await project_of(conversation_id):
            return project
        if not (project := await linked_project(message)):
            return ""
        owner = await default_owner()
        async with Conversation.held(conversation_id) as stored:
            if not await in_own_stream_inbox(stored, owner):
                return ""
            if not stored.project_id:
                stored.project_id = project
                await stored.save(str(owner))
            return str(stored.project_id)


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
    newest first: the ones that Stream Inbox itself lists, and never a child (a group has one level)."""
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


def _approved(members: list) -> list[dict]:
    return [m for m in members if isinstance(m, dict) and m.get("status") in (None, "approved")]


async def _current_projects(used: set[str], now: datetime) -> list:
    """The projects a message can be about: worked in during the last month, shared, or already
    holding one of the week's conversations. Never a scratch or hidden project."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    since = (now - PROJECT_ACTIVE).timestamp() * 1000
    ids = [
        str(row["id"]) for row in await Project.get_all_rows(["last_active_at", "members", "scratch"])
        if not row["scratch"]
        and ((row["last_active_at"] or 0) >= since or len(_approved(_listed(row["members"]))) > 1 or str(row["id"]) in used)
    ]
    if not ids:
        return []
    projects = await Project.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", ids])))
    # Last: whether a project is hidden asks the disk.
    return sorted((p for p in projects if not p.hidden), key=lambda p: p.last_active_at or 0, reverse=True)


def _project_line(short: str, project, git: str) -> str:
    names = ", ".join(
        f"{m.get('name') or ''} <{m['email']}>".strip() if m.get("email") else str(m.get("name") or "")
        for m in _approved(project.members or [])
    )
    return f"{short} | {project.name or ''} | git: {git or '-'} | members: {names or '-'}"


async def build_context(message: "FlowMessage", conversation: "Conversation", owner: str) -> FilingContext:
    """Everything the agent reads, in one prompt: there is nothing for it to open."""
    from flow_sdk.stream_inbox.message_tags import message_context  # noqa: PLC0415
    from flow_sdk.utils.git import checkout_origin  # noqa: PLC0415

    now = datetime.now(timezone.utc)
    rows = await _earlier_conversations(owner, conversation, now)
    projects = await _current_projects({str(r["project_id"]) for r in rows if r.get("project_id")}, now)
    gits = await asyncio.to_thread(lambda: [checkout_origin(p.fs_storage_mount_path or "") for p in projects])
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
        f"channel: {state.channel}\nlink: {message.origin_url or '-'}\nfrom: {state.sender}\n"
        f"subject: {state.subject or conversation.title or ''}\n"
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
