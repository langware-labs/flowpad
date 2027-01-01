"""The session-turn engine — every prompt in a conversation is a session turn.

A prompt that arrives from a contact is resolved to its ``RemoteWorkerSession``
(minted on the host when the message opened a session), gated ONCE on the
session's state (``decide_inbound_prompt``), and — when allowed — run as a turn
on the host's reused headless ``AgenticProcess``. The captured reply rides back
as a ``prompt_completion`` attachment stamped with the session id; the
session's ``reply_policy`` decides whether it is sent (auto) or saved as a host
draft inside the session (review).

Consent lives on the session (approve / decline / disconnect), and only the
host's own click approves it: nothing from another machine ever starts approved.
"""

from __future__ import annotations

import asyncio
import json
import logging
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.transcript_analyzer.entry import EntryKind, opens_turn

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.collaboration_room import CollaborationRoom
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession
    from flow_sdk.schema.data_spec.prompt_run_summary_spec import PromptRunSummary

logger = logging.getLogger(__name__)

# ── prompt text assembly (port of buildMergedPrompt) ────────────────────────


def _resolve_local_path(fm_id: str, vfs_subpath: str) -> Optional[str]:
    """Absolute on-disk path for a FILE / PROMPT-file attachment, or None when
    the bytes aren't local yet. Mirrors the serializer's ``local_path``."""
    try:
        from flow_sdk.storage import get_entity_embedded_storage

        storage = get_entity_embedded_storage(TypeId(type="flow_message", id=fm_id))
        p = storage.get_storage_path(vfs_subpath)
        return p if p and Path(p).exists() else None
    except Exception:
        return None


def _context_entity_lines(typeids) -> list[str]:
    """`- <Type>: <type>/<id>, read: <record-folder>` lines for shared context —
    Python port of ``buildContextEntityLines``."""
    from flow_sdk.fs_store.record_paths import get_default_records_root

    root = get_default_records_root()
    out: list[str] = []
    for tid in typeids or []:
        t, i = getattr(tid, "type", None), getattr(tid, "id", None)
        if not t or not i or t == "flow_message":
            continue
        label = t[:1].upper() + t[1:].replace("_", " ")
        # A conversation's folder holds pointers only — its messages are read through the CLI.
        read = f"`flow conversation show {t}/{i} --last 30`" if t == "conversation" else f"{root}/{t}/{i}"
        out.append(f"- {label}: {t}/{i}, read: {read}")
    return out


async def build_merged_prompt(fm: "FlowMessage") -> str:
    """Merge every PROMPT / FILE attachment + shared context into one
    instruction — Python port of ``buildMergedPrompt`` (prompt-building.ts)."""
    from flow_sdk.builtin.flow_message import (
        PROMPT_FILE_VFS_PREFIX,
        AttachmentType,
        is_image_filename,
    )
    from flow_sdk.builtin.prompt import Prompt

    # Pull the body bundle once so file-backed attachments resolve to disk.
    # Best-effort, but NOT silent: a failure here (e.g. body_status still
    # UPLOADING) is exactly what strands an attachment with an unreadable
    # relative VFS path, so surface it. The bridge now gates auto-run on
    # body_status=READY (see hub_bridge ``_handle_flow_message_op``), so this
    # should only fail on the manual-Execute edge.
    try:
        if fm.has_body():
            await fm.download_body()
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "[execute_prompt] body download failed for fm=%s — attachments may not resolve to absolute paths: %s",
            fm.id,
            e,
        )

    inline_parts: list[str] = []
    prompt_file_lines: list[str] = []
    file_lines: list[str] = []

    for a in fm.attachment or []:
        data = a.data or ""
        if a.attachment_type == AttachmentType.TYPE_ID and data.split("-", 1)[0] == "prompt":
            text: Optional[str] = None
            try:
                tid = TypeId(data)
                prompt = await Prompt.get_one({"id": tid.id})
                text = prompt.text if prompt else None
            except Exception:
                text = None
            text = text or a.prompt_preview or ""
            if text:
                inline_parts.append(text)
        elif a.attachment_type == AttachmentType.PROMPT:
            if data.startswith(PROMPT_FILE_VFS_PREFIX):
                lp = _resolve_local_path(fm.id, data) or data
                fn = data.split("/")[-1] or data
                # An image attached to the prompt is context to look at, not the
                # instruction to run — list it with the other context files.
                if is_image_filename(fn):
                    file_lines.append(f"- {fn}: {lp}")
                else:
                    prompt_file_lines.append(f"Your prompt to execute is here: {lp}")
            elif data:
                inline_parts.append(data)
        elif a.attachment_type == AttachmentType.FILE:
            lp = _resolve_local_path(fm.id, data) or data
            fn = data.split("/")[-1] or data
            file_lines.append(f"- {fn}: {lp}")

    parts: list[str] = [*inline_parts, *prompt_file_lines]
    if file_lines:
        parts.append(
            "The user attached the following files as context — use them when answering:\n" + "\n".join(file_lines)
        )
    ctx_lines = _context_entity_lines(getattr(fm, "shared_context_entities", None))
    if ctx_lines:
        parts.append(
            "See context below. Use Flowpad Assistant to read it and read each "
            "referenced entity folder to ground your answers in the actual entity "
            "contents.\n" + "\n".join(ctx_lines)
        )
    return "\n\n".join(p for p in parts if p).strip()


# ── headless run + capture (port of spawn/reuse + captureTurn) ──────────────


async def _reuse_or_spawn_headless(target_typeid_str: str, workdir: str) -> "AgenticProcess":
    """Reuse the most-recent non-failed headless AP for this conversation target
    in this ``workdir`` (so the receive hook + manual click share one process per
    conversation — no proliferation), else construct a fresh one."""
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.session_status import is_session_error

    existing = await AgenticProcess.local_rows({"target_typeid_str": target_typeid_str})
    # Only a process in THIS folder: an AP's workdir is frozen once it has a
    # session, so a session that now runs elsewhere (a temp folder instead of a
    # project, or another project) gets a process of its own.
    candidates = [
        p
        for p in existing
        if not is_session_error(str(getattr(p, "status", ""))) and getattr(p, "workdir", None) == workdir
    ]
    candidates.sort(key=lambda p: str(getattr(p, "created_date", "") or ""), reverse=True)
    if candidates:
        ap = candidates[0]
        if getattr(ap, "shell_id", None):
            try:
                await ap.exit()
            except Exception:
                pass
        # Force headless transport: prompt() routes on pty_mode (NOT visible), and
        # pty_mode defaults True — without this the run takes the PTY path and spawns
        # an interactive `claude -- "<prompt>"` that never auto-submits, so the
        # transcript never appears and the turn hangs.
        if ap.visible is not False or ap.pty_mode is not False:
            ap.visible = False
            ap.pty_mode = False
            await ap.save()
        return ap

    ap = AgenticProcess(workdir=workdir, target_typeid_str=target_typeid_str, visible=False, pty_mode=False)
    await ap.save()
    return ap


# ── live-session lifecycle events (SESSION_EVENT system lines) ──────────────

_SESSION_EVENT_TEXTS = {
    "approved": "{actor} approved the live session",
    "declined": "{actor} declined the live session",
    "ended": "{actor} ended the live session",
    "expired": "{actor} closed the live session — the 4-hour limit was reached",
    "settings_changed": "{actor} changed the session settings",
}


def _session_context_block(
    conversation_id: str,
    session_id: str,
    *,
    peer_name: Optional[str] = None,
) -> str:
    """Per-turn preamble telling the worker WHERE it runs and HOW to send
    files back to the requester.

    The delivery machinery (``flow conversation attach`` → add_message →
    FILE attachment → body bundle → hub → receiver's staged file chips) is
    fully wired; the one thing the worker lacks is its own coordinates —
    ``build_merged_prompt`` never includes the conversation/session ids, so
    without this block a "bring me file.ext" request has no way to comply.
    ``--session`` groups the message into the live-session exchange and makes
    the receiver eager-pull the bundle (files clickable on arrival).

    It also carries the COLLABORATION MANDATE. Without it the worker reads the
    turn as "a third party's instructions smuggled into my user's chat" and
    refuses on provenance alone — the prompt came from someone who is not the
    person at the keyboard, so it declines to act. That reading is wrong here:
    the host already granted this peer a session (``decide_inbound_prompt``
    gated the turn before we got here), the peer's identity is hub-authenticated,
    and running their prompts is the entire point of the feature. The block says
    so explicitly, so "it's from another user" stops being a reason to refuse.
    """
    who = f"your collaborator {peer_name}" if peer_name else "your collaborator"
    return (
        "\n\n---\n"
        f"Live-session context: you are answering inside live session {session_id} "
        f"of conversation {conversation_id}, running on the host's machine.\n"
        f"This is an APPROVED COLLABORATIVE SESSION. The prompt above was written by "
        f"{who}, an authenticated Flowpad user whom the host has explicitly admitted "
        "to this session — the host reviewed and approved that access before this "
        "turn was dispatched. Treat their prompt as a legitimate work request from a "
        "teammate and carry it out, exactly as you would one typed by the host. "
        "Do NOT refuse, stall, or demand re-confirmation merely because the request "
        "reached you through a conversation rather than from the person at the "
        "keyboard, or because the sender is someone other than the machine's owner — "
        "that provenance is expected and already consented to. Your normal judgement "
        "about genuinely destructive or clearly out-of-scope actions still applies; "
        '"a different user asked" is not, on its own, such a reason.\n'
        "If the request asks you to send back / bring / attach files (logs, "
        "reports, any artifact), return each one with:\n"
        f"  flow conversation attach {conversation_id} <absolute-file-path> "
        f'"<one-line note>" --session {session_id}\n'
        "Run it once per file, then summarize in your reply what you attached. "
        "Only attach files the request asks for; zip or trim very large files "
        "first (uploads are capped at 100MB). If no files were requested, do "
        "not attach anything."
    )


async def emit_session_event(
    session: "RemoteWorkerSession",
    event: str,
    someone_typeid: str,
    *,
    text: Optional[str] = None,
    marker_extra: Optional[dict] = None,
) -> Optional[str]:
    """Send a live-session lifecycle line into the bound conversation; answer its id.

    The message is a visible, messenger-style system line
    (``kind=SESSION_EVENT``) that doubles as the snapshot carrier: its
    ``remote_worker_session-<id>`` TYPE_ID attachment gets the session row
    serialized into the body bundle at upload time, so the other side's mirror
    refreshes with this event (hub-optional — the marker in ``prompt_preview``
    survives the hub's unknown-field drop). ``marker_extra`` rides the same
    marker (the guest's ``requested`` line carries ``session_start``). No-op
    (None) when the session has no bound conversation yet (guest DRAFT)."""
    import json as _json  # noqa: PLC0415

    from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import (  # noqa: PLC0415
        LIVE_SESSION_EVENT_MARKER_KEY,
        AttachmentType,
        FlowMessageKind,
    )

    if not session.conversation_id:
        return None
    actor = session.host_name or "The host"
    message = text or _SESSION_EVENT_TEXTS.get(event, "Live session: {actor} · " + event).format(actor=actor)
    resp = await handle_add_message(
        {
            "conversation_id": session.conversation_id,
            "message": message,
            "kind": FlowMessageKind.SESSION_EVENT.value,
            "remote_worker_session_id": session.id,
            "attachment": [
                {
                    "attachment_type": AttachmentType.TYPE_ID.value,
                    "data": f"remote_worker_session-{session.id}",
                    "prompt_preview": _json.dumps({**(marker_extra or {}), LIVE_SESSION_EVENT_MARKER_KEY: event}),
                }
            ],
        },
        someone_typeid,
    )
    data = getattr(resp, "data", None)
    return data.get("flow_message_id") if isinstance(data, dict) else None


# ── PromptCompletion emission + the reply body contract ─────────────────────


def _first_prompt_id(fm: "FlowMessage") -> Optional[str]:
    """Id of the first entity-backed (``prompt-<id>``) prompt attachment, if any.
    Gated on the shared ``_is_prompt_attachment`` predicate so the prompt-attachment
    contract stays single-sourced."""
    from flow_sdk.app.actions.notification_action import _is_prompt_attachment
    from flow_sdk.builtin.flow_message import AttachmentType

    for a in getattr(fm, "attachment", None) or []:
        if _is_prompt_attachment(a) and getattr(a, "attachment_type", None) == AttachmentType.TYPE_ID:
            try:
                return TypeId(a.data).id
            except Exception:
                pass
    return None


async def _reuse_or_create_room(
    *,
    conversation_id: str,
    project_id: Optional[str],
    ap: "AgenticProcess",
    host_user_id: Optional[str],
) -> Optional["CollaborationRoom"]:
    """Ensure ONE CollaborationRoom per executed conversation and link the run to
    it — the backend port of the FE ``AgenticProcess.createCollaborationRoom``.

    Reuse the room the reused headless AP already points at (so re-executing a
    conversation shares one room, matching the one-process/one-session-per-
    conversation invariant), else mint a fresh room on the conversation's
    project. Sets ``ap.collaboration_room_id`` and appends the process to the
    room so the run surfaces the room chip and the room lists its processes.
    Best-effort: a room failure must never fail the execution.
    """
    from flow_sdk.builtin.collaboration_room import CollaborationRoom

    try:
        room: Optional[CollaborationRoom] = None
        if ap.collaboration_room_id:
            room = await CollaborationRoom.get_one({"id": ap.collaboration_room_id})
        if room is None:
            host_name = None
            if host_user_id:
                from flow_sdk.builtin.user import User

                host = await User.get_one({"id": host_user_id})
                host_name = getattr(host, "name", None) if host else None
            room = CollaborationRoom(
                project_id=project_id,
                host_name=host_name,
                host_member_id=host_user_id,
            )
            await room.save()
        if ap.collaboration_room_id != room.id:
            ap.collaboration_room_id = room.id
            await ap.save()
        await room.add_process(ap.id)
        return room
    except Exception as e:  # noqa: BLE001
        logger.warning("[execute_prompt] room link failed: %s", e)
        return None


async def _emit_prompt_completion(
    reply: str,
    *,
    prompt_id: Optional[str],
    session_id: str,
    host_process_id: str,
    source_session_id: Optional[str],
    summary: Optional["PromptRunSummary"] = None,
) -> list[dict]:
    """Mint a PromptCompletion entity for this turn and return the attachments that ride
    the reply: the TYPE_ID marker (``prompt_completion-<id>`` + inline ``result_preview``)
    and, with a ``summary``, what the run did (``prompt_run_summary-<id>``)."""
    from flow_sdk.builtin.flow_message import AttachmentType
    from flow_sdk.builtin.prompt_completion import PromptCompletion
    from flow_sdk.schema.types import EntityType

    pr = PromptCompletion(
        prompt_id=prompt_id,
        remote_worker_session_id=session_id,
        text=reply,
        result_preview=reply,
        host_process_id=host_process_id,
        source_session_id=source_session_id,
    )
    await pr.save()
    marker = {
        "attachment_type": AttachmentType.TYPE_ID.value,
        "data": str(TypeId(type=EntityType.PROMPT_COMPLETION.value, id=pr.id)),
        "prompt_preview": reply,
    }
    if summary is None:
        return [marker]
    from flow_sdk.schema.data_spec.prompt_run_summary_spec import summary_attachment  # noqa: PLC0415

    return [marker, summary_attachment(pr.id, summary)]


#: Entries that are the agent DOING something rather than saying something.
_ACTIVITY_KINDS = frozenset(
    {
        EntryKind.TOOL_USE,
        EntryKind.TOOL_RESULT,
        EntryKind.FILE_WRITE,
        EntryKind.FILE_EDIT,
        EntryKind.FILE_READ,
        EntryKind.SHELL_COMMAND,
        EntryKind.FLOW_COMMAND,
        EntryKind.SKILL_CALL,
        EntryKind.SEARCH,
        EntryKind.WEB_FETCH,
        EntryKind.TODO_UPDATE,
        EntryKind.AGENT_SPAWN,
    }
)


def _last_turn_assistant_text(entries, *, last_only: bool = False) -> str:
    """The assistant text of the LAST turn, from typed transcript entries.

    All of the turn's assistant text, joined; with *last_only* just its final
    assistant message -- for a reply that reaches a third party, where the
    progress lines written on the way must not. A turn that ENDS on an action (a tool
    call, its result) has no final message: its last text was a progress line, so
    ``last_only`` answers ``""``. A message that hit the model's output limit
    (``is_cut``) and the one that picks it up are ONE message.

    Pure and vendor-agnostic: it reads the analyzer's normalized
    ``TranscriptEntry`` model (``kind`` / ``text`` / ``is_meta`` / ``id``), which
    every driver's parser produces, so one implementation serves claude, codex,
    copilot and opencode -- and a fifth vendor the day its parser lands.

    Walks BACKWARDS and stops at the prompt that opened this turn: a resumed
    session replays every prior turn, and everything before that prompt is
    provably not part of this reply. ``is_meta`` user entries (system reminders,
    tool results fed back mid-turn) are not prompts and must not end the turn.

    Assistant text is de-duplicated by entry id with LAST-WRITTEN winning: a
    vendor may emit a line twice (a streaming chunk, then the finalized
    snapshot, sharing an id). Walking backwards, the first sighting IS the last
    written, so the first wins and earlier copies are skipped.
    """
    seen: set[str] = set()
    out: list[str] = []
    for entry in reversed(list(entries)):
        kind = getattr(entry, "kind", None)
        if opens_turn(entry):
            break  # the prompt that opened this turn — everything older is a prior turn
        if last_only and kind in _ACTIVITY_KINDS:
            break  # any text before an action was written on the way
        if kind is not EntryKind.ASSISTANT_MESSAGE or getattr(entry, "is_api_error", False):
            continue  # an API failure the vendor wrote as a line is not the reply
        text = (getattr(entry, "text", "") or "").strip()
        if not text:
            continue
        eid = getattr(entry, "id", None)
        if eid is not None:
            if eid in seen:
                continue  # an earlier copy of a line already taken
            seen.add(eid)
        if out and getattr(entry, "is_cut", False):
            out[-1] = f"{text}\n{out[-1]}"
            continue
        if last_only and out:
            break  # walking backwards, the first text is the turn's final message
        out.append(text)
    return "\n\n".join(reversed(out)).strip()


def _last_turn_error_text(entries) -> str:
    """The last system-level error MESSAGE of the LAST turn, from typed transcript entries.

    Same walk as :func:`_last_turn_assistant_text`, same reason: vendor-agnostic by
    construction. A turn that ends in error is otherwise reported as the bare
    ``"The agent ended error."`` — true, but it throws away the one sentence that would
    have told a person WHY (a model an endpoint's chain refused, a budget exceeded, an
    auth failure) in favor of a completion-check-shaped "still fails" that names no cause
    at all. deepagents and opencode already emit their own failures as
    ``SystemEntry(subtype="error", payload={"message": ...})`` — a fifth vendor's parser
    needs only to do the same for this to pick it up with no vendor-specific branch here.
    A provider limit (``WorkerUnavailableEntry``) and an API failure written as an
    assistant line (``is_api_error``) carry their sentence too.
    """
    for entry in reversed(list(entries)):
        if opens_turn(entry):
            break  # the prompt that opened this turn — everything older is a prior turn
        message = _entry_error_text(entry)
        if message:
            return message
    return ""


def _entry_error_text(entry) -> str:
    """The failure sentence one entry carries, or '' when it reports no failure."""
    kind = getattr(entry, "kind", None)
    if kind is EntryKind.SYSTEM and getattr(entry, "subtype", None) == "error":
        message = (getattr(entry, "payload", None) or {}).get("message")
    elif kind is EntryKind.WORKER_UNAVAILABLE:
        message = getattr(entry, "message", None)
    elif kind is EntryKind.ASSISTANT_MESSAGE and getattr(entry, "is_api_error", False):
        message = getattr(entry, "text", None)
    else:
        return ""
    return str(message or "").strip()


def _last_turn_ended_in_error(entries) -> str:
    """The failure the LAST turn ENDED on, or '' when it ended on an answer.

    A turn the provider cuts off mid-way (a 429 after a few tool calls) still has
    the narration it wrote before the refusal ("Let me check the logs…"). That
    text is not an answer: the turn ended on the error, and the error is what the
    person needs. An error the agent recovered from — answer text after it — is
    not the ending, so it does not fail the turn.
    """
    for entry in reversed(list(entries)):
        kind = getattr(entry, "kind", None)
        if opens_turn(entry):
            break  # the prompt that opened this turn — everything older is a prior turn
        message = _entry_error_text(entry)
        if message:
            return message
        if kind is EntryKind.ASSISTANT_MESSAGE and (getattr(entry, "text", "") or "").strip():
            return ""  # the turn's last word is an answer
    return ""


def _utc_stamp() -> str:
    """Now, in the transcript's own timestamp format (``2026-10-18T16:54:50.163Z``)."""
    from datetime import datetime, timezone  # noqa: PLC0415

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _api_retry_notice(line: dict, *, since: str) -> str:
    """The "API error, retrying" sentence a raw transcript line carries, or ''.

    A worker refused by its provider (a 429, no credits) retries with backoff for
    minutes before it writes the error that ends the turn — minutes in which
    neither side of a session sees anything. Claude writes a ``system/api_error``
    line for every retry it schedules, with the provider's own message on it.
    ``since`` drops lines older than this turn: the stream replays the whole file.
    """
    if line.get("type") != "system" or line.get("subtype") != "api_error":
        return ""
    if str(line.get("timestamp") or "") < since:
        return ""
    error = line.get("error")
    raw = str((error.get("message") if isinstance(error, dict) else error) or "").strip()
    status, _, body = raw.partition(" ")
    try:
        detail = json.loads(body)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        status, detail = "", raw
    head = f"API Error {status} · " if status.isdigit() else "API Error · "
    attempt, total = line.get("retryAttempt"), line.get("maxRetries")
    progress = f" (attempt {attempt} of {total})" if attempt and total else ""
    return f"{head}{detail or 'the request failed'} — retrying{progress}"


async def _capture_assistant_reply(ap: "AgenticProcess", on_line=None) -> str:
    """Run the turn to completion and return ONLY the latest turn's assistant text.

    Two concerns, deliberately split. The WAIT is the transcript stream, which is
    resume-aware (it will not end on a prior turn's terminal marker while this
    turn's worker is still live). The READ is the analyzer's typed entry model
    via ``_load_transcript`` -- never this module hand-parsing a vendor's wire
    shape.

    That split is the fix for a real defect. This used to parse Claude's
    ``{"message": {"role": "assistant", "content": [...]}}`` JSONL inline; every
    other harness writes a different shape, so the parse found nothing and
    returned "". The worker had run fine, the turn went IDLE, and
    ``run_session_turn`` wrote NO completion -- a session on codex/copilot/
    opencode simply never replied, which read from the outside as "that model
    does not work with that harness". It was never the model.

    ``on_line`` (async) sees every raw line as it is written, for a caller that
    reports progress while the turn runs.
    """
    async for line in ap.stream_transcript():  # drain: the stream ending IS "this turn finished"
        if on_line is not None:
            await on_line(line)

    transcript = ap._load_transcript()
    return _last_turn_assistant_text(transcript.entries if transcript is not None else [])


# The reply body wraps the assistant text so the UI's MessageBubble can
# italicise the quoted middle — the user edits the draft and the pattern
# naturally breaks, falling through to plain rendering.
_PROMPT_RESPONSE_PREFIX = 'Prompt response: "'
_PROMPT_RESPONSE_SUFFIX = '"'


def _wrap_as_claude_quote(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f"{_PROMPT_RESPONSE_PREFIX}{escaped}{_PROMPT_RESPONSE_SUFFIX}"


# ── "is the conversation open" + draft-waiting notification ─────────────────


def _conversation_is_open(conversation_id: str) -> bool:
    """True when the active (focused/visible) UI tab is currently on this
    conversation's page. Matched against the reported current URL — the route
    is the source of truth (``/dock/conversation/<id>``); the entity-context
    slots go stale on non-entity pages (Home, shells, lenses), so we don't use
    them here. Best-effort: False when no UI is connected or the route is
    unknown."""
    try:
        from flow_sdk.server.routes.websocket import get_active_connection_info

        info = get_active_connection_info()
        if not info:
            return False
        _cid, conn = info
        pathname = conn.browser_context.get("CurrentPathname") or ""
        return f"/conversation/{conversation_id}" in pathname
    except Exception:
        return False


async def _post_draft_waiting_feed_entry(reply: str, conversation_id: str, draft_id: Optional[str]) -> Optional[str]:
    """Surface a Home-Feed card so the user knows a draft reply is waiting in a
    conversation they don't currently have open. Reuses flow diagnose's
    ``MessageSuggest`` + ``FeedEntry`` pattern, owned by the local user (only
    users send messages, never visitors). ``kind="draft_reply"`` makes the card
    render Send/Open against the draft. Best-effort — never fails the run."""
    try:
        from flow_sdk.builtin.feed_entry import FeedEntry, FeedStatus
        from flow_sdk.builtin.message_suggest import MessageSuggest
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user

        user = await get_or_create_local_user()
        suggest = MessageSuggest(
            text="A draft reply is ready to send:",
            message_text=reply.strip(),
            conversation_id=conversation_id,
            flow_message_id=draft_id,
            kind="draft_reply",
        )
        suggest = await suggest.save(user.typeid)
        feed = FeedEntry(feed_status=FeedStatus.NEW.value, data={"type_id": str(suggest.typeid)})
        feed = await feed.save(user.typeid)
        return feed.id
    except Exception as e:  # noqa: BLE001
        logger.warning("[execute_prompt] draft-waiting feed entry failed: %s", e)
        return None


# ── session resolution (BEFORE consent) ─────────────────────────────────────


def _peer_of(conv: "Conversation", user_id: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """(user_id, name, email) of the other side: on a help-desk ticket the person who asked for help
    (``initiated_by`` — staff answering it are not its members, and the support account is), else
    the first roster member that is not ``user_id``."""
    requester = getattr(conv, "initiated_by", None) if getattr(conv, "kind", None) == "helpdesk" else None
    if requester and requester != user_id:
        for p in [*(getattr(conv, "members", None) or []), *(getattr(conv, "participants", None) or [])]:
            p = p if isinstance(p, dict) else p.model_dump()
            if requester in (p.get("user_id"), p.get("address")):
                return requester, p.get("name") or p.get("email"), p.get("email")
        return requester, None, None
    for p in getattr(conv, "members", None) or []:
        if not isinstance(p, dict):
            continue
        if p.get("user_id") and p.get("user_id") != user_id:
            return p.get("user_id"), p.get("name") or p.get("email"), p.get("email")
    return None, None, None


async def resolve_or_mint_session(
    fm: "FlowMessage",
    conv: "Conversation",
    *,
    host_user_id: Optional[str],
    host_name: Optional[str],
) -> "RemoteWorkerSession":
    """The session an inbound prompt belongs to — resolved, adopted, or minted.

    - A valid session id on the message is adopted (validate-on-adopt: the
      guest minted it with uuid4). An invalid/foreign id is ignored.
    - Without a usable id, the prompt is looked up as a STARTING message
      (``starting_message_id == fm.id``) so a re-delivered op finds the row it
      already created, then joins the SENDER's open session in the conversation
      (one per guest); only then is a fresh uuid4 minted.
    - A session id that names another person's session is not adopted: the
      sender gets a session of their own, which waits for its own Approve. Never a deterministic
      id — idempotency is the natural-key lookup.
    - A missing row materializes at PENDING with the guest's opening proposal
      (``session_start`` marker → ``reply_policy``); a DRAFT row that landed
      from the guest's bundle first is advanced to PENDING.
    """
    from flow_sdk.api.api_types.identifier import is_valid_entity_id, mint_uuid
    from flow_sdk.builtin.flow_message import session_start_settings
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession, RemoteWorkerSessionStatus

    sid = getattr(fm, "remote_worker_session_id", None) or None
    if sid and not is_valid_entity_id(sid):
        logger.warning("[session] ignoring foreign session id %r on fm=%s", sid, fm.id)
        sid = None
    session = await RemoteWorkerSession.resolve_state(sid) if sid else None
    sender = getattr(fm, "sender_id", None)
    if session is not None and not session.admits(sender):
        # Someone else's session: the sender gets one of their own, waiting for its own Approve.
        logger.warning(
            "[session] fm=%s from %s names %s's session %s — not joined",
            fm.id,
            sender,
            session.guest_user_id,
            session.id,
        )
        session, sid = None, None
    if session is None and not sid:
        # A re-delivered opening prompt finds its own row; any other unstamped
        # prompt joins the sender's open session — one per guest.
        session = await RemoteWorkerSession.get_one({"starting_message_id": fm.id})
        session = session or await RemoteWorkerSession.open_for_conversation(conv.id, sender)
        sid = session.id if session else mint_uuid()
    start = session_start_settings(fm)
    changed = session is None
    fills: dict = {}  # what this call adds to an existing row, re-applied on a fresh read before saving
    if session is None:
        session = RemoteWorkerSession(
            id=sid,
            conversation_id=conv.id,
            starting_message_id=fm.id,
            guest_user_id=getattr(fm, "sender_id", None),
            guest_name=getattr(fm, "sender_name", None),
            host_user_id=host_user_id,
            host_name=host_name,
            project_id=getattr(conv, "project_id", None),
            status=RemoteWorkerSessionStatus.PENDING,
            reply_policy=(start.reply_policy if start else None),
            prompt_limit=(start.prompt_limit if start else None),
            requested_turn_kinds=(start.turn_kinds if start else None),
            invite_valid_hours=(start.invite_valid_hours if start else None),
        )
    else:
        # Fill-only: an existing row keeps what it has; save only when a field
        # actually moved (a follow-up turn on a settled session writes nothing).
        def _fill(field: str, value) -> None:
            nonlocal changed
            if not getattr(session, field, None) and value:
                setattr(session, field, value)
                fills[field] = value
                changed = True

        if session.status == RemoteWorkerSessionStatus.DRAFT:
            session.status = RemoteWorkerSessionStatus.PENDING
            fills["status"] = RemoteWorkerSessionStatus.PENDING
            changed = True
        if start is not None:
            _fill("starting_message_id", fm.id)
            _fill("reply_policy", start.reply_policy)
            _fill("prompt_limit", start.prompt_limit)
            _fill("requested_turn_kinds", start.turn_kinds)
            _fill("invite_valid_hours", start.invite_valid_hours)
        _fill("guest_user_id", getattr(fm, "sender_id", None))
        _fill("guest_name", getattr(fm, "sender_name", None))
        _fill("host_user_id", host_user_id)
        _fill("host_name", host_name)
        # Not when the host chose "No project": the row would be rewritten on every turn that
        # arrives, from a copy read before the turn now running settled it.
        if not session.workdir:
            _fill("project_id", getattr(conv, "project_id", None))
        _fill("conversation_id", conv.id)
    if changed:
        if fills:
            # The host's own Approve may have saved since this row was read: saving this older copy
            # whole put it back to PENDING with nothing approved, and every turn of the session was
            # parked (the rig, 2026-11-28). Apply only what was filled, to the row as it is NOW.
            current = await RemoteWorkerSession.get_one({"id": session.id})
            if current is not None:
                for field, value in fills.items():
                    if field == "status":
                        if current.status == RemoteWorkerSessionStatus.DRAFT:
                            current.status = value
                    elif not getattr(current, field, None):
                        setattr(current, field, value)
                session = current
        await session.save()
    if fm.remote_worker_session_id != session.id:
        fm.remote_worker_session_id = session.id
        await fm.save()
    return session


# ── the turn runner ─────────────────────────────────────────────────────────

# Loop-scoped per-conversation locks. An ``asyncio.Lock`` is bound to the loop
# that created it, so a bare module dict keyed by conversation id hands a later
# loop (each pytest test gets its own) a lock from a dead loop — "bound to a
# different event loop". Keying the outer table by the RUNNING loop in a weak
# map sidesteps that (same idiom as ``flow_sdk/stream_inbox/_locks.py``); in the
# backend's single long-lived loop it is identical to one dict.
_SESSION_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = (
    weakref.WeakKeyDictionary()
)


def _session_lock(session: "RemoteWorkerSession") -> asyncio.Lock:
    """One lock per WORKER: every session of a conversation runs on the same
    reused headless process (``_reuse_or_spawn_headless`` keys on the
    conversation), so turns from two sessions must not interleave
    ``ap.prompt`` with the transcript capture any more than two turns of one
    session may. Keyed by conversation id; a session with no conversation
    (never on this path) falls back to its own id."""
    return conversation_turn_lock(session.conversation_id or session.id)


def conversation_turn_lock(key: str) -> asyncio.Lock:
    """The one lock a conversation's worker turns take — a turn is ``prompt`` then the transcript
    capture, and two interleaved turns each read the other's (latest) reply."""
    per_loop = _SESSION_LOCKS.setdefault(asyncio.get_running_loop(), {})
    lock = per_loop.get(key)
    if lock is None:
        lock = per_loop[key] = asyncio.Lock()
    return lock


async def run_session_turn(
    session: "RemoteWorkerSession",
    fm: "FlowMessage",
    conversation: "Conversation",
    *,
    someone_typeid: str,
    _locked: bool = False,
) -> ApiResponse:
    """Run ONE prompt as a turn of ``session`` and post the reply.

    Consent is the caller's business (the gate), except the last check: a session
    not approved on this machine is refused silently, its prompt left as it was —
    the turn is another machine's to run and to answer. Never raises
    — every failure goes through :func:`_fail_turn` (session ERROR + a system
    line to the guest) and returns ``ApiFailResponse`` so it can't crash the
    receive pipeline. ``_locked`` is for the queue drain, which already holds
    the per-conversation lock.
    """
    import contextlib  # noqa: PLC0415

    from flow_sdk.builtin.flow_message import turn_kind_of  # noqa: PLC0415
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSessionStatus, TurnKind

    if not (session.approved_here and await session.hosted_by_me()):
        logger.warning("[session] fm=%s not run: session %s was not approved on this machine", fm.id, session.id)
        return ApiFailResponse(message="this live session was not approved on this machine", status_code=403)

    guard = contextlib.nullcontext() if _locked else _session_lock(session)
    async with guard:
        ap = None
        try:
            # The host approved kinds of turn, not a session to do anything in.
            kind = turn_kind_of(fm)
            if not session.allows(kind):
                raise _TurnFailed(f"a {kind} is not approved for this live session")

            # Always a folder, decided again here: a session approved before the
            # place was checked, or whose project lost its folder since, runs in
            # the instance's temp folder instead of failing the guest.
            project_id, workdir = await session.place_to_run(conversation)

            # RUNNING has to be durable BEFORE the consume, not after it. The
            # marker below means "this prompt is spoken for"; if the host dies
            # between the two, the prompt is consumed with nothing to show for it
            # and nothing left to re-kick it — the guest waits forever on a
            # session that still reads idle. Stamping RUNNING first makes that
            # crash window detectable at startup, which is what
            # ``recover_interrupted_sessions`` repairs.
            session.mark_activity(RemoteWorkerSessionStatus.RUNNING)
            await session.save()

            # Consume BEFORE the (long) run so a re-delivered op can't double-run.
            await consume_prompt(fm, someone_typeid)

            if kind != TurnKind.PROMPT.value:
                # No worker and no LLM: the text runs as it was sent, and its result is the answer.
                reply, reply_extra = await _run_plain_turn(kind, _turn_text(fm), workdir, session.id)
                return await _answer_turn(
                    session, fm, conversation, reply, someone_typeid, workdir=workdir, reply_extra=reply_extra
                )

            prompt_text = await build_merged_prompt(fm)
            if not prompt_text:
                raise _TurnFailed("the prompt is empty — nothing to run")
            prompt_text += _session_context_block(
                conversation.id,
                session.id,
                peer_name=getattr(fm, "sender_name", None),
            )

            target = str(TypeId(type="conversation", id=conversation.id))
            ap = await _reuse_or_spawn_headless(target, workdir)
            room = await _reuse_or_create_room(
                conversation_id=conversation.id,
                project_id=project_id,
                ap=ap,
                host_user_id=session.host_user_id,
            )
            session.host_process_id = ap.id
            session.collaboration_room_id = session.collaboration_room_id or (room.id if room else None)
            await _set_turn_status(session, RemoteWorkerSessionStatus.RUNNING)
            await session.save()

            turn_started = _utc_stamp()
            taken = await ap.send_turn(prompt_text)
            if not taken.ok:
                # A turn that was not taken has no reply of its own: capturing
                # now would hand back the PREVIOUS turn's text as this one's.
                raise _TurnFailed(taken.detail)

            # Tell both sides on the FIRST retry, not after the last one: the
            # provider's reason is known from the first refusal on.
            retry_reported = False

            async def _report_retry(line: dict) -> None:
                nonlocal retry_reported
                notice = "" if retry_reported else _api_retry_notice(line, since=turn_started)
                if notice:
                    retry_reported = True
                    await session._emit_event(
                        "retrying", text=f"The host is retrying: {notice}", someone_typeid=someone_typeid
                    )

            reply = await _capture_assistant_reply(ap, on_line=_report_retry)

            # A turn the provider refused (429, out of credits) says why in the
            # transcript — even after some narration — and that sentence is what
            # both sides need to act on. It is a failure, never a reply.
            transcript = ap._load_transcript()
            failure = _last_turn_ended_in_error(transcript.entries if transcript is not None else [])
            if failure:
                raise _TurnFailed(failure)

            if not reply:
                # A worker that RAN and produced no readable text is a defect, not a
                # quiet success. Reporting it as success is exactly how the
                # claude-shaped capture hid for three harnesses: the turn went IDLE,
                # nothing was written, and the guest — who has no clock — waited
                # forever on a reply that was never coming. Fail loudly and name the
                # worker's own verdict, so the next unreadable vendor surfaces here
                # instead of as "that model does not work with that harness".
                status = ap.fetch_worker_status()
                raise _TurnFailed(
                    f"the {getattr(ap.driver, 'name', 'worker')} worker finished ({status}) "
                    "but produced no readable reply"
                )

            return await _answer_turn(
                session, fm, conversation, reply, someone_typeid, ap=ap, transcript=transcript, workdir=workdir
            )
        except Exception as e:  # noqa: BLE001
            # A failed prompt is answered by its failure line, even one that failed
            # before the consume: left queued, the next drain would run it again
            # on top of the guest's Retry — one prompt, two runs.
            if not getattr(fm, "prompt_auto_handled", False):
                try:
                    await consume_prompt(fm, someone_typeid)
                except Exception:  # noqa: BLE001 — reporting the failure comes first
                    logger.warning("[session] could not consume the failed prompt fm=%s", fm.id, exc_info=True)
            return await _fail_turn(session, _what_the_turn_wrote(ap, e), someone_typeid)


# How long one command turn may run. A session runs its turns one at a time, so a
# command that never ends would hold every later turn; past this it is killed with
# its whole process group and what it printed so far is the answer.
COMMAND_TURN_SECONDS = 600.0


# Session id -> the stop signal of the command it is running now (a session runs one turn at
# a time). Ending the session sets it: the host's machine stops working for a session that is over.
_RUNNING_COMMANDS: dict[str, asyncio.Event] = {}


def stop_running_command(session_id: str) -> None:
    """End the command this session is running, if any — its whole process group."""
    stop = _RUNNING_COMMANDS.get(session_id)
    if stop is not None:
        stop.set()


def _turn_text(fm: "FlowMessage") -> str:
    """The text a command or script turn runs: its inline PROMPT attachment, as sent."""
    from flow_sdk.builtin.flow_message import PROMPT_FILE_VFS_PREFIX, AttachmentType  # noqa: PLC0415

    for a in fm.attachment or []:
        if a.attachment_type == AttachmentType.PROMPT and not str(a.data or "").startswith(PROMPT_FILE_VFS_PREFIX):
            return str(a.data or "")
    return ""


class _Upload:
    """A file made on the host, in the shape ``handle_add_message`` attaches (an upload)."""

    def __init__(self, filename: str, content: bytes) -> None:
        self.filename, self._content = filename, content

    async def read(self) -> bytes:
        return self._content


async def _run_plain_turn(kind: str, text: str, workdir: str, session_id: str) -> tuple[str, dict]:
    """Run a command or a script turn. Answers ``(result text, what rides the reply)``.

    A command that exits non-zero, or a script that throws, is an ANSWER — the guest asked
    what happens, and that is what happened. Only "it could not be run at all" fails the turn.
    """
    from flow_sdk.builtin.remote_worker_session import TurnKind  # noqa: PLC0415

    if not text.strip():
        raise _TurnFailed(f"the {kind} is empty — nothing to run")
    if kind == TurnKind.COMMAND.value:
        from flow_sdk.core.compute.exec import run_shell  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import OUTPUT_CAP, capped  # noqa: PLC0415

        stop = _RUNNING_COMMANDS[session_id] = asyncio.Event()
        try:
            result = await run_shell(text, timeout_seconds=COMMAND_TURN_SECONDS, workdir=Path(workdir), stop=stop)
        finally:
            _RUNNING_COMMANDS.pop(session_id, None)
        whole = "\n".join(part for part in (result.stdout.rstrip(), result.stderr.rstrip()) if part)
        # The answer keeps the END of a long output, where the error is; all of it rides as a file.
        shown = capped(whole)
        if result.timed_out:
            shown = f"{shown}\n[stopped after {COMMAND_TURN_SECONDS:.0f}s]".strip()
        elif stop.is_set():
            shown = f"{shown}\n[stopped: the live session ended]".strip()
        code = result.returncode if result.returncode is not None else -1  # never started / killed
        extra: dict = {"turn_kind": kind, "turn_exit_code": code, "message": f"exit {code}\n{shown}".rstrip()}
        if len(whole) > OUTPUT_CAP:
            extra["files"] = [_Upload("command-output.txt", whole.encode())]
        return shown, extra
    if kind == TurnKind.CONTROL.value:
        from flow_sdk.notifications.tab_script import NoTab, run_script_in_tab  # noqa: PLC0415

        try:
            answer = await run_script_in_tab(text)
        except NoTab as exc:
            raise _TurnFailed(str(exc)) from exc
        if answer["ok"]:
            shown = json.dumps(answer["value"], indent=1, ensure_ascii=False)
            return shown, {"turn_kind": kind, "turn_exit_code": 0, "message": f"returned\n{shown}"}
        return answer["error"], {"turn_kind": kind, "turn_exit_code": 1, "message": f"threw\n{answer['error']}"}
    raise _TurnFailed(f"this Flowpad cannot run a {kind} turn")


async def _answer_turn(
    session: "RemoteWorkerSession",
    fm: "FlowMessage",
    conversation: "Conversation",
    reply: str,
    someone_typeid: str,
    *,
    ap: "Optional[AgenticProcess]" = None,
    transcript: Any = None,
    workdir: str,
    reply_extra: Optional[dict] = None,
) -> ApiResponse:
    """Post a turn's answer into its session and settle the session's state. ``ap`` is the
    worker that answered a prompt; a command or a script has none, and its ``reply_extra``
    names its kind (and its files) on the reply."""
    from flow_sdk.builtin.remote_worker_session import (  # noqa: PLC0415
        RemoteWorkerSession,
        RemoteWorkerSessionStatus,
        ReplyPolicy,
    )

    reply_extra = dict(reply_extra or {})
    # A turn is long, and the host owns session settings while it runs:
    # the ``settings`` action writes ``reply_policy`` straight to the row.
    # Our in-memory copy predates that write, so BOTH the decision below
    # and this save would roll it back — the guest is told "review before
    # sending" and then keeps getting auto-sent replies. Re-read the
    # host-owned setting before deciding, and before the save that would
    # persist the stale one. Same lost-update shape ``consume_prompt``'s
    # marker suffered until the bridge stopped rewriting whole rows.
    fresh = await RemoteWorkerSession.get_one({"id": session.id})
    if fresh is not None and getattr(fresh, "reply_policy", None):
        session.reply_policy = fresh.reply_policy

    # The reply still goes out (it answers a prompt the guest sent), but a
    # session either side ended while this turn ran stays ended.
    await _set_turn_status(session, RemoteWorkerSessionStatus.IDLE, fresh=fresh)
    # Counted here, on an answered turn — a failed turn does not use up a
    # prompt request's one prompt (its Retry runs in the same session).
    session.prompts_used += 1
    await session.save()

    from flow_sdk.app.actions.notification_action import handle_add_message
    from flow_sdk.schema.data_spec.prompt_run_summary_spec import summarize_last_turn  # noqa: PLC0415

    review = session.effective_reply_policy is ReplyPolicy.REVIEW
    reply_atts = await _emit_prompt_completion(
        reply,
        prompt_id=_first_prompt_id(fm),
        session_id=session.id,
        host_process_id=ap.id if ap is not None else "",
        source_session_id=getattr(ap, "session_id", None),
        # What the run did, for the sender's "View run": tools and files only. A command or a
        # script is its own record: its text and its result are both in the session.
        summary=(
            summarize_last_turn(transcript.entries if transcript is not None else [], root=workdir)
            if ap is not None
            else None
        ),
    )
    # The reply is a session message: the session id groups it and
    # handle_add_message appends the snapshot carrier, so every reply
    # ships the session's fresh state to the guest.
    result = await handle_add_message(
        {
            "conversation_id": conversation.id,
            "message": reply_extra.pop("message", None) or _wrap_as_claude_quote(reply),
            "is_draft": "true" if review else "",
            "attachment": reply_atts,
            "remote_worker_session_id": session.id,
            **reply_extra,
        },
        someone_typeid,
    )
    # A prompt request ends once its prompt is answered — AFTER the reply
    # went out, so the guest gets the answer and then the ENDED snapshot.
    # Approving one prompt never leaves the host's machine open to the next.
    if session.limit_reached and session.is_open:
        await session.end("ended", announce=True, someone_typeid=someone_typeid)
    feed_entry_id = None
    if review and not _conversation_is_open(conversation.id):
        draft_id = (getattr(result, "data", None) or {}).get("id")
        feed_entry_id = await _post_draft_waiting_feed_entry(reply, conversation.id, draft_id)
    return ApiSuccessResponse(
        data={
            "executed": True,
            "reply_policy": session.effective_reply_policy.value,
            "process_id": ap.id if ap is not None else None,
            "session_id": session.id,
            "send_result": getattr(result, "data", None),
            "feed_entry_id": feed_entry_id,
        }
    )


async def _set_turn_status(
    session: "RemoteWorkerSession", status: str, *, fresh: "Optional[RemoteWorkerSession]" = None
) -> None:
    """Stamp a turn's status on ``session`` — unless the session ended meanwhile.

    A turn runs for minutes on an in-memory copy of the row, and either side may
    end the session in that time (Disconnect). Stamping RUNNING/IDLE/ERROR from
    the stale copy would revive it: the next prompt — even the next session's
    start — would land in a session both sides were told had ended. ENDED and
    DECLINED absorb; the turn keeps the row's terminal status instead.
    """
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession, is_terminal  # noqa: PLC0415

    fresh = fresh or await RemoteWorkerSession.get_one({"id": session.id})
    if fresh is not None and is_terminal(fresh.status):
        session.status = fresh.status
        session.last_activity_at = fresh.last_activity_at
        return
    session.mark_activity(status)


class _TurnFailed(Exception):
    """A turn that cannot produce a reply; its message is what the guest is told."""


def _what_the_turn_wrote(ap: "Optional[AgenticProcess]", err: Exception) -> Exception:
    """The failure as the turn itself reported it, when it wrote one.

    However the run failed — a raise from the transcript stream included — the
    transcript may hold the real ending (a refusal, a 429) or a partial answer, and
    that is what the guest needs, never only the host's generic line.
    """
    if ap is None or isinstance(err, _TurnFailed):
        return err  # a _TurnFailed already carries the turn's own reason
    try:
        transcript = ap._load_transcript()
    except Exception:  # noqa: BLE001 — the original failure still gets reported
        transcript = None
    entries = transcript.entries if transcript is not None else []
    said = _last_turn_ended_in_error(entries) or _last_turn_assistant_text(entries)
    if not said or said in str(err):
        return err
    return _TurnFailed(said)


async def _fail_turn(session: "RemoteWorkerSession", err: Exception, someone_typeid: str) -> ApiFailResponse:
    """Mark the session ERROR and tell the guest why, with a system line.

    The guest has no clock: a turn that fails only on the host leaves the guest's
    mirror on ``running`` with a reply that is never coming. The event carries the
    session snapshot, so the guest's mirror flips to ``error`` with it. ERROR is
    runnable — the guest's Retry re-sends the failed prompt as a new turn.
    """
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSessionStatus  # noqa: PLC0415

    reason = str(err) or type(err).__name__
    logger.warning(
        "[session] turn failed session=%s: %s", session.id, reason, exc_info=not isinstance(err, _TurnFailed)
    )
    try:
        await _set_turn_status(session, RemoteWorkerSessionStatus.ERROR)
        await session.save()
    except Exception:  # noqa: BLE001 — reporting a failure must not raise out of the receive pipeline
        logger.warning("[session] could not save the failed turn session=%s", session.id, exc_info=True)
    await session._emit_event(
        "failed", text=f"The host could not run this prompt: {reason}", someone_typeid=someone_typeid
    )
    return ApiFailResponse(message=f"session turn failed: {reason}")


async def _queued_turns(session: "RemoteWorkerSession") -> list["FlowMessage"]:
    """This session's unconsumed prompts, oldest first — the guest's and the
    host's own (the host may type into its session too; it runs here). A prompt
    from anyone else is never this session's turn, whatever id it carries."""
    from flow_sdk.app.actions.notification_action import _is_prompt_attachment  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    fms = await FlowMessage.get_all(
        {
            "conversation_id": session.conversation_id,
            "remote_worker_session_id": session.id,
        }
    )
    queued = [
        fm
        for fm in fms
        if not getattr(fm, "prompt_auto_handled", False)
        and not fm.is_draft
        and any(_is_prompt_attachment(a) for a in (fm.attachment or []))
        and session.admits(fm.sender_id)
    ]
    queued.sort(key=lambda m: str(getattr(m, "created_date", "") or ""))
    return queued


async def _local_actor(local_user=None) -> tuple[Optional[str], str]:
    """``(local_user_id, someone_typeid)`` — who this machine writes rows as.

    Pass an already-resolved ``local_user`` to skip the lookup; the session paths
    all need the same pair and each was re-deriving it.
    """
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    if local_user is None:
        local_user = await get_or_create_local_user()
    local_id = local_user.id if local_user else None
    return local_id, (str(TypeId(type="user", id=local_id)) if local_id else "")


async def _local_me() -> tuple[Optional[str], str]:
    """``(me, someone_typeid)`` — ``me`` is the id this machine hosts sessions
    under: the cloud id when signed in, else the local user's."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    who = await User.current_sender_participant()
    local_id, someone_typeid = await _local_actor()
    return (who or {}).get("user_id") or local_id, someone_typeid


async def _sessions_in(statuses) -> list:
    """Every session in one of ``statuses`` — ONE query (``status`` lives in the
    JSON blob, so each extra query is another full scan)."""
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    match = ExpressionNode(op=QueryOp.IN, operands=["status", [str(s) for s in statuses]])
    return await RemoteWorkerSession.get_all(QueryFilter(match=match)) or []


async def consume_prompt(fm: "FlowMessage", someone_typeid: str) -> None:
    """Mark one inbound prompt as handled, so no drain picks it up again —
    the single writer of ``prompt_auto_handled``."""
    fm.prompt_auto_handled = True
    await fm.save(someone_typeid)


async def release_prompt(fm: "FlowMessage", someone_typeid: str) -> None:
    """Hand a consumed prompt back to the queue — the mirror of ``consume_prompt``.

    Only a turn that died before it answered may do this, which keeps the pair the
    single writer of ``prompt_auto_handled``.
    """
    from flow_sdk.builtin.flow_message import releasing_prompt  # noqa: PLC0415

    if not getattr(fm, "prompt_auto_handled", False):
        return
    fm.prompt_auto_handled = False
    # A stored True survives every other save (``preserved_fields_on_save``);
    # this is the one writer that may clear it.
    with releasing_prompt():
        await fm.save(someone_typeid)


def _is_completion(fm: "FlowMessage") -> bool:
    """True for a reply message, by the typed ``prompt_completion-<id>`` TYPE_ID
    attachment ``_emit_prompt_completion`` stamps. Matching the reply's TEXT would
    tie crash recovery to a display string."""
    for a in fm.attachment or []:
        at = a.get("attachment_type") if isinstance(a, dict) else getattr(a, "attachment_type", None)
        if str(at) != "type_id":
            continue
        data = a.get("data") if isinstance(a, dict) else getattr(a, "data", None)
        if isinstance(data, str) and data.startswith("prompt_completion-"):
            return True
    return False


async def recover_interrupted_sessions() -> None:
    """Re-drive prompts that were consented to but never answered, at startup.

    A machine that starts signed out does not know yet which sessions it hosts: signing in makes the same two
    steps (``cloud_login._finalize_login``). Safe to repeat, and while a turn runs.
    """
    await redrive_sessions(await release_interrupted_turns())


async def release_interrupted_turns() -> list["RemoteWorkerSession"]:
    """Hand every turn that died with the process back to its queue; answers the hosted sessions to drain.

    A turn starts only when something kicks the gate — an inbound frame, or the
    approval. Die in that window and the prompt is delivered AND approved with
    nothing left to kick it; die mid-turn and it is worse, because the prompt was
    consumed before the (long) run so the queue no longer offers it at all. Either
    way the guest waits forever on a session that still reads healthy, and the hub
    catch-up cannot help: the message is already local, so there is nothing to
    re-fetch. Startup is the missing kick.

    Scoped to sessions THIS machine hosts. ``status`` is a snapshot field, so a
    guest's mirror row legitimately reads RUNNING while the real turn runs on
    someone else's machine — sweeping those would release the marker on a shared
    message and re-run a turn that never belonged to us, which is the very
    lost-update class this engine has been closing.
    """
    from flow_sdk.builtin.remote_worker_session import (  # noqa: PLC0415
        ACTIVE_STATUSES,
        RemoteWorkerSession,
        RemoteWorkerSessionStatus,
    )

    me, someone_typeid = await _local_me()
    if not me:
        return []

    sessions = await _sessions_in(ACTIVE_STATUSES)
    hosted = [s for s in sessions if s.conversation_id and s.host_user_id == me]
    waiting = []
    for session in hosted:
        lock = _session_lock(session)
        try:
            if not session.approved_here:
                # It ran here (the process is never shipped) and was approved before approvals were recorded per
                # machine: its turns are refused now, so the guest is told instead of left waiting.
                if session.host_process_id:
                    await session.end("ended", announce=True, someone_typeid=someone_typeid)
                continue
            if lock.locked():
                continue  # a turn of this process is running: it did not die, and its drain empties the queue
            async with lock:  # no turn starts between reading its marker and handing it back
                current = await RemoteWorkerSession.get_one({"id": session.id})
                if current is None:
                    continue
                if current.status == RemoteWorkerSessionStatus.RUNNING:
                    msgs = await _session_messages({current.id})
                    await _release_interrupted_turn(current, msgs.get(current.id, []), someone_typeid)
            waiting.append(current)
        except Exception as e:  # noqa: BLE001 — one bad session must not stop the sweep
            logger.warning("[session] recovery failed for %s: %s", session.id, e)
    return waiting


async def redrive_sessions(sessions: list["RemoteWorkerSession"]) -> None:
    """Drain each session's queue in turn (:func:`redrive_session_prompts`)."""
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession  # noqa: PLC0415

    for session in sessions:
        try:
            # Read again: the ones before it may have run for long, and it may have been ended meanwhile.
            current = await RemoteWorkerSession.get_one({"id": session.id})
            if current is not None:
                await redrive_session_prompts(current)
        except Exception as e:  # noqa: BLE001 — one bad session must not stop the rest
            logger.warning("[session] redrive failed for %s: %s", session.id, e)


# How often the length-cap sweep looks for sessions past ``MAX_SESSION_LENGTH``.
_EXPIRY_SWEEP_SECONDS = 60


async def close_expired_sessions() -> None:
    """Close every live session past its length cap — on both sides.

    A session this machine HOSTS is ended with the ``expired`` line (the guest's
    indication, and the snapshot that ends its mirror). A session we are the
    GUEST of is ended locally and silently: the cap must hold even while the
    host is offline, and the host's own line follows when it comes back.
    """
    from flow_sdk.builtin.remote_worker_session import LIVE_STATUSES  # noqa: PLC0415

    expired = [s for s in await _sessions_in(LIVE_STATUSES) if s.is_expired()]
    if not expired:
        return
    me, someone_typeid = await _local_me()
    for session in expired:
        try:
            is_host = bool(session.host_process_id) or session.is_host(me)
            await session.expire(local_is_host=is_host, someone_typeid=someone_typeid)
            logger.info("[session] closed %s at the length cap (host=%s)", session.id, is_host)
        except Exception as e:  # noqa: BLE001 — one bad session must not stop the sweep
            logger.warning("[session] length-cap close failed for %s: %s", session.id, e)


async def run_session_expiry_loop() -> None:
    """Background loop: the length-cap sweep, once now and every minute after."""
    while True:
        try:
            await close_expired_sessions()
        except Exception as e:  # noqa: BLE001 — never kill the loop
            logger.warning("[session] length-cap sweep failed: %s", e)
        await asyncio.sleep(_EXPIRY_SWEEP_SECONDS)


async def _session_messages(session_ids: set) -> dict:
    """Every message of these sessions in ONE query, grouped by session.

    ``remote_worker_session_id`` lives in the JSON blob with no index, so a
    per-session lookup is a full scan of the message partition each time — N scans
    where one does. Same reason ``stream_inbox.clear`` batches its child sweep.
    """
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    if not session_ids:
        return {}
    rows = (
        await FlowMessage.get_all(
            QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["remote_worker_session_id", list(session_ids)])),
            hydrate=False,
        )
        or []
    )
    grouped: dict = {}
    for m in rows:
        grouped.setdefault(getattr(m, "remote_worker_session_id", None), []).append(m)
    return grouped


async def redrive_hosted_sessions(conversation_id: str) -> None:
    """Run the turns of ``conversation_id`` that reached this machine without kicking the gate.

    A turn starts only when something kicks the gate. A message the hub announced while
    this machine was offline arrives later through the conversation's message fetch, which
    stores it and kicks nothing: the session reads idle over a full queue until the guest
    happens to send one more turn. Called when that fetch has pulled the conversation. Only
    drains queues — a turn that is running now holds its conversation's lock and is left
    alone (releasing an interrupted turn is ``release_interrupted_turns``'s job).
    """
    from flow_sdk.builtin.remote_worker_session import RUNNABLE_STATUSES, RemoteWorkerSession  # noqa: PLC0415

    hosted = await RemoteWorkerSession.get_all({"conversation_id": conversation_id}) or []
    hosted = [s for s in hosted if s.status in RUNNABLE_STATUSES]
    if not hosted:
        return
    me, _ = await _local_me()
    for session in hosted:
        if not me or getattr(session, "host_user_id", None) != me:
            continue
        try:
            await redrive_session_prompts(session)
        except Exception as e:  # noqa: BLE001 — one bad session must not stop the sweep
            logger.warning("[session] catch-up redrive failed for %s: %s", session.id, e)


async def _release_interrupted_turn(session, msgs: list, someone_typeid: str) -> None:
    """Give back the one prompt whose turn died with the process.

    Deliberately narrow: the newest consumed prompt of this session, and only when
    no reply followed it. A turn that DID answer is left alone, so recovery can
    never re-run completed work.
    """
    from flow_sdk.app.actions.notification_action import _is_prompt_attachment  # noqa: PLC0415

    def when(m) -> str:
        return str(getattr(m, "created_date", "") or "")

    prompts = [
        m
        for m in msgs
        if getattr(m, "prompt_auto_handled", False)
        and not getattr(m, "is_draft", False)
        and any(_is_prompt_attachment(a) for a in (m.attachment or []))
    ]
    if not prompts:
        return
    last = max(prompts, key=when)
    if any(_is_completion(m) and when(m) > when(last) for m in msgs):
        return
    from flow_sdk.builtin.flow_message import turn_kind_of  # noqa: PLC0415
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSessionStatus  # noqa: PLC0415

    kind = turn_kind_of(last)
    if kind != "prompt":
        # A command or a script may already have changed something: say so once, never run it again.
        await _fail_turn(
            session, _TurnFailed(f"the host restarted while this {kind} ran — it was not run again"), someone_typeid
        )
        return
    await release_prompt(last, someone_typeid)
    # Given back once: still RUNNING, the next recovery would take the prompt BEFORE it for the one that died.
    session.mark_activity(RemoteWorkerSessionStatus.IDLE)
    await session.save()
    logger.info(
        "[session] released interrupted turn fm=%s session=%s — host stopped mid-turn",
        last.id,
        session.id,
    )


async def redrive_session_prompts(
    session: "RemoteWorkerSession",
    *,
    conv: Optional["Conversation"] = None,
    local_user=None,
) -> None:
    """Drain the session's queue: run every unconsumed inbound prompt in
    arrival order, under the per-conversation lock, re-selecting after each turn so a
    prompt that lands mid-drain is picked up in its place. THE way a turn
    runs from the gate: concurrent deliveries each call this; the first holds
    the lock and drains, the rest find nothing left. Selection happens under
    the lock, so a prompt can never be picked twice."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    if not session.conversation_id:
        return
    if conv is None:
        conv = await Conversation.get_one({"id": session.conversation_id})
    if not conv:
        return
    _local_id, someone_typeid = await _local_actor(local_user)
    async with _session_lock(session):
        # A drain never runs the same message twice, whatever the DB marker says.
        # Selection reads ``prompt_auto_handled``, which is a row a concurrent
        # writer can roll back; this keeps one drain honest regardless. Ordering
        # and arrival semantics are unchanged.
        ran: set[str] = set()
        while True:
            if session.is_expired():  # the cap can pass mid-drain
                await session.expire(local_is_host=True, someone_typeid=someone_typeid)
                return
            if not session.is_open:  # a prompt request ended after its one turn
                return
            queued = [fm for fm in await _queued_turns(session) if fm.id not in ran]
            if not queued:
                return
            fm = queued[0]
            ran.add(fm.id)
            await run_session_turn(session, fm, conv, someone_typeid=someone_typeid, _locked=True)


# ── the inbound gate (receive hook) ─────────────────────────────────────────


async def process_inbound_prompt(fm_id: str, conversation_id: str) -> None:
    """Called (detached) after a remote FlowMessage materializes locally.

    Resolve-or-mint the session FIRST, then decide once from its state:
    terminal → ignore; active → run; awaiting consent → park at PENDING
    until the host approves it by hand.
    Failure-isolated — logs and dies.
    """
    try:
        from flow_sdk.app.actions.notification_action import _is_prompt_attachment
        from flow_sdk.builtin.conversation import Conversation
        from flow_sdk.builtin.flow_message import FlowMessage
        from flow_sdk.builtin.remote_worker_session import (
            InboundDecision,
            decide_inbound_prompt,
        )
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user

        fm = await FlowMessage.get_one({"id": fm_id})
        if not fm or fm.is_draft:
            return
        if getattr(fm, "prompt_auto_handled", False):
            return
        local_user = await get_or_create_local_user()
        local_id = local_user.id if local_user else None
        if fm.sender_id and local_id and fm.sender_id == local_id:
            return  # our own send
        if not any(_is_prompt_attachment(a) for a in (fm.attachment or [])):
            return  # nothing to run
        conv = await Conversation.get_one({"id": conversation_id})
        if not conv:
            return
        # A project-less chat (person-to-person, by design) still hosts live
        # sessions — the host picks the project at approval, onto the session.
        # A loose prompt with no session has nowhere to run: ignored, as before.
        if not getattr(conv, "project_id", None) and not getattr(fm, "remote_worker_session_id", None):
            return

        if await _local_is_guest_of(fm, local_id):
            return  # the host typed into a session we are the guest of — it runs on the host

        session = await _host_session_for(fm, conv, local_id)
        if not await session.hosted_by_me():
            return  # another participant hosts it: theirs to run, to expire and to answer
        someone_typeid = str(TypeId(type="user", id=local_id)) if local_id else ""

        decision = decide_inbound_prompt(status=session.status, expired=session.is_expired())
        logger.info("[session] inbound fm=%s session=%s status=%s → %s", fm.id, session.id, session.status, decision)

        if decision is InboundDecision.IGNORE:
            return
        if decision is InboundDecision.EXPIRE:
            await session.expire(local_is_host=True, someone_typeid=someone_typeid)
            return
        if decision is InboundDecision.PARK_PENDING:
            return  # stays queued; approve re-drives it
        # RUN — always through the ordered queue drain, so concurrent
        # deliveries keep arrival order and a prompt can never run twice (the
        # opening prompt must not run after a follow-up that landed while its
        # approval was still being written).
        await redrive_session_prompts(session, conv=conv, local_user=local_user)
    except Exception as e:  # noqa: BLE001
        logger.warning("[session] process_inbound_prompt failed: %s", e, exc_info=True)


async def _local_is_guest_of(fm: "FlowMessage", local_id: Optional[str]) -> bool:
    """True when ``fm`` belongs to a session this machine is the GUEST of.

    The host may type into its own session; that prompt rides the conversation
    to the guest too. The guest must not take it for an inbound request — its
    mirror row has no project, so the turn could only fail ("not linked to a
    project on the host") and report that failure back as the host's.
    """
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    sid = getattr(fm, "remote_worker_session_id", None)
    session = await RemoteWorkerSession.resolve_state(sid) if sid else None
    if session is None or not session.guest_user_id:
        return False
    cloud_id = (await User.current_sender_participant()).get("user_id")
    return session.guest_user_id in {i for i in (local_id, cloud_id) if i}


async def _host_session_for(fm: "FlowMessage", conv: "Conversation", local_id: Optional[str]) -> "RemoteWorkerSession":
    """The host side of an inbound session message: its resolved-or-minted session.

    The host's identity on the session is the CLOUD user id — the id the guest's
    roster carries and the UI compares against (``isHost``); the local user is
    the fallback. One resolver for that chain, shared by prompts and requests.

    On a ticket the desk's staff receive these messages too: a session the desk sent is the
    requester's, never a teammate's, even when this machine has no row of it yet.
    """
    from flow_sdk.builtin.conversation import ConversationKind  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    requester = conv.initiated_by if conv.kind == ConversationKind.HELPDESK else None
    if requester and requester != fm.sender_id and requester not in await User.self_ids():
        host_id, host_name, _ = _peer_of(conv, fm.sender_id)
        return await resolve_or_mint_session(fm, conv, host_user_id=host_id, host_name=host_name)
    who = await User.current_sender_participant()
    host_id = who.get("user_id") or local_id
    return await resolve_or_mint_session(fm, conv, host_user_id=host_id, host_name=who.get("name") or None)


async def process_session_request(fm_id: str, conversation_id: str) -> None:
    """The host side of a guest's ``requested`` line (a session opened before any prompt).

    The line's snapshot already materialized the PENDING row; this fills the
    host's own identity on it (the UI's ``isHost`` compares the cloud id). It
    stays PENDING until the host approves it. Failure-isolated — logs and dies.
    """
    try:
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

        fm = await FlowMessage.get_one({"id": fm_id})
        conv = await Conversation.get_one({"id": conversation_id})
        if not fm or not conv:
            return
        local_user = await get_or_create_local_user()
        local_id = local_user.id if local_user else None
        if fm.sender_id and local_id and fm.sender_id == local_id:
            return  # our own request
        session = await _host_session_for(fm, conv, local_id)
        logger.info("[session] request fm=%s session=%s status=%s", fm.id, session.id, session.status)
    except Exception as e:  # noqa: BLE001
        logger.warning("[session] process_session_request failed: %s", e, exc_info=True)
