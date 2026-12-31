"""Action handlers for conversation messaging and a few notification utilities.

The primary surface is ``handle_add_message`` — the single message-send handler
behind the ``conversation/<id>/add_message`` action (see ``share_action.py``).
It builds the FlowMessage, persists it locally, links it on the hub via
``Conversation.add_message`` (so delivery receipts work), and uploads any
attachment body in a background task.

The legacy ``share_task`` / ``conversation-start-bundle`` / hub
``flow_message/send`` family of actions used to live here; all three dialogs
that called them now go through the conversation transport (see
``ts_sdk/src/entities/notifications.ts#sendReply``), so the legacy code has
been removed.

Routes:
  POST /api/v1/graph/notification/{id}/refresh
  GET  /api/v1/graph/notification/{id}/open
"""

from __future__ import annotations

import json as _json
import logging
import time
import weakref
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk import stream_inbox, toplog
from flow_sdk.actions.action_registry import action
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.user import User

if TYPE_CHECKING:
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.schema.data_spec.message_app_spec import MessageAppSpec
    from flow_sdk.schema.data_spec.open_link_spec import OpenLinkSpec
from flow_sdk.cli.auth.hub_login import is_logged_in
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.core.entity.parent_share import collect_parent_share_typeids
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.hub_failure_spec import HubFailure, HubFailureKind
from flow_sdk.schema.data_spec.message_share_spec import MessageShareConfig
from flow_sdk.schema.types import MEMBERSHIP_CONTAINER_TYPES
from flow_sdk.utils.git import find_project_root

logger = logging.getLogger(__name__)


def _prompt_file_is_image_or_binary(filename: str, raw: bytes) -> bool:
    """True when an uploaded prompt 'file' must be kept as raw bytes rather than
    minted into a text ``Prompt`` entity — an image (by extension) or any binary
    blob (NUL bytes). Such files become prompt-file attachments the UI renders
    inline, never decoded as text."""
    from flow_sdk.builtin.flow_message import is_image_filename  # noqa: PLC0415
    from flow_sdk.llm_index.diff import is_binary_bytes  # noqa: PLC0415

    if is_image_filename(filename):
        return True
    return is_binary_bytes(bytes(raw))


async def _send_answer(data: dict, conv: "Conversation") -> dict:
    """What every sent (not drafted) message answers, whichever path sent it: the message's fields and the
    conversation's open tasks as they are NOW, read back, so a sender sees what its message left open."""
    from flow_sdk.app.actions.help_task_status import open_tasks  # noqa: PLC0415

    return {**data, "open_tasks": await open_tasks(str(conv.id))}


def _fm_response_fields(fm: "FlowMessage", conv: "Conversation") -> dict:
    """The add_message response payload for a FlowMessage.

    The SDK constructs a FlowMessage straight from this data, and the base
    entity MINTS A RANDOM id when none is present (APIEntity:
    ``this.id = entityJson.id || uuidv4()``) — silently detaching the client
    object from the real row. Always carry the FM's own fields; ``model_dump``
    handles enum/Attachment serialization uniformly.
    """
    dumped = fm.model_dump(mode="json")
    return {
        "id": fm.id,
        "body_status": dumped.get("body_status"),
        "delivery_status": dumped.get("delivery_status"),
        "sender_id": dumped.get("sender_id"),
        "sender_name": dumped.get("sender_name"),
        "attachment": dumped.get("attachment") or [],
        # Session fields ride the response too: the client renders the sent
        # message from THIS object, and a prompt's session card keys on them —
        # without them the card waited for the next entity refetch.
        "remote_worker_session_id": dumped.get("remote_worker_session_id"),
        "kind": dumped.get("kind"),
        # The quote + native thread ride the response too: the sender's bubble renders from it.
        "reply_to_id": dumped.get("reply_to_id"),
        "thread_root_id": dumped.get("thread_root_id"),
        "thread_id": dumped.get("thread_id"),
        "mentions": dumped.get("mentions") or [],
        "conversation_id": conv.id,
        "message_count": conv.message_count,
        "flow_message_id": fm.id,
    }


#: A message tags a handful of people (the hub's cap is the same).
_MAX_MENTIONS = 20


def _mentions_of(raw) -> list[str]:
    """The hub user ids a send tags -- a list, or the JSON string a multipart send carries -- once each."""
    if isinstance(raw, str):
        try:
            raw = _json.loads(raw)
        except ValueError:
            return []
    ids: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, str) and item.strip() and item.strip() not in ids:
            ids.append(item.strip())
    return ids[:_MAX_MENTIONS]


def _promote_draft(
    draft: "FlowMessage",
    *,
    message: str,
    sender_id: Optional[str],
    sender_name: str,
    shared_context_entities: Optional[list[str]],
    reply_to_id: Optional[str],
    thread_root_id: Optional[str],
    mentions: Optional[list[str]] = None,
) -> "FlowMessage":
    """A draft row as the message it is now sent as (not saved): the same id, files and attachments,
    stamped the way ``_build_reply_flow_message`` stamps a fresh one, at the time it is sent."""
    from datetime import datetime, timezone  # noqa: PLC0415

    from flow_sdk.builtin.flow_message import DeliveryStatus  # noqa: PLC0415

    draft.text = message
    draft.sender_id = sender_id
    draft.sender_name = sender_name
    draft.reply_to_id = reply_to_id
    draft.thread_root_id = thread_root_id
    draft.mentions = list(mentions or [])
    draft.delivery_status = DeliveryStatus.CREATED.value
    draft.outbound = True
    draft.is_read = True
    draft.draft_options = None
    draft.created_date = datetime.now(timezone.utc)
    draft.add_shared_context_entities(*_typeids(shared_context_entities))
    return draft


def _typeids(raws: Optional[list[str]]) -> list[TypeId]:
    """The typeids among ``raws``; a blank or unreadable one is skipped."""
    found = []
    for raw in raws or []:
        try:
            found.append(TypeId((raw or "").strip()))
        except ValueError:
            continue
    return found


def _as_list(value) -> list:
    """A body field that may arrive as one value or several."""
    return value if isinstance(value, list) else [value]


def _build_reply_flow_message(
    *,
    conv_id: str,
    message: str,
    sender_id: Optional[str],
    sender_name: str,
    is_draft: bool = False,
    shared_context_entities: Optional[list[str]] = None,
    remote_worker_session_id: Optional[str] = None,
    kind: Optional[str] = None,
    reply_to_id: Optional[str] = None,
    thread_root_id: Optional[str] = None,
    mentions: Optional[list[str]] = None,
) -> "FlowMessage":
    """Build (but do not save) the FlowMessage entity for a conversation reply.

    The caller is responsible for attaching any uploaded files and then saving.

    ``remote_worker_session_id`` / ``kind``: live-session grouping key and the
    SESSION_EVENT discriminator. Stamped on the header here; the authoritative
    wire carrier is the ``remote_worker_session-<id>`` TYPE_ID attachment the
    caller appends (the hub drops unknown header fields until its schema
    mirrors these).
    """
    from flow_sdk.builtin.flow_message import Attachment, AttachmentType, DeliveryStatus, FlowMessage

    context: list = [TypeId(type=BuiltinEntityType.CONVERSATION.value, id=conv_id)]
    if shared_context_entities:
        seen = {str(ce) for ce in context}
        for raw in shared_context_entities:
            s = (raw or "").strip()
            if not s or s in seen:
                continue
            try:
                context.append(TypeId(s))
                seen.add(s)
            except ValueError:
                continue

    reply_fm = FlowMessage.model_validate(
        {
            "text": message,
            "shared_context_entities": [str(c) if not isinstance(c, str) else c for c in context],
            "attachment": [],
            "sender_id": sender_id,
            "sender_name": sender_name,
            "conversation_id": conv_id,
            # A draft is not sent from here yet: it becomes the outbox's "mine" when it is sent.
            **({"delivery_status": DeliveryStatus.DRAFT.value} if is_draft else {"outbound": True}),
            **({"remote_worker_session_id": remote_worker_session_id} if remote_worker_session_id else {}),
            **({"kind": kind} if kind else {}),
            **({"reply_to_id": reply_to_id} if reply_to_id else {}),
            **({"thread_root_id": thread_root_id} if thread_root_id else {}),
            **({"mentions": mentions} if mentions else {}),
            # The sender authored this message → it is read from their side. Without
            # this the sender's own outgoing message persists is_read=False and the
            # stream inbox row's unread facet (``!latestMessage.is_read``, which does NOT
            # exclude own messages) shows the conversation as unread on send.
            "is_read": True,
        }
    )
    reply_fm.id = FlowMessage.allocate_id(reply_fm.model_dump())
    reply_fm.attachment = [
        Attachment(
            attachment_type=AttachmentType.TYPE_ID,
            data=str(TypeId(type=BuiltinEntityType.CONVERSATION.value, id=conv_id)),
        ),
        Attachment(
            attachment_type=AttachmentType.TYPE_ID,
            data=str(TypeId(type=BuiltinEntityType.FLOW_MESSAGE.value, id=reply_fm.id)),
        ),
    ]
    return reply_fm


async def _attach_prompt(reply_fm: "FlowMessage", prompt_text: str, prompt_files: list) -> None:
    """Attach what a person typed (or uploaded) as a session turn's prompt.

    The text rides ON THE MESSAGE, as an inline ``AttachmentType.PROMPT`` — never as a library
    ``Prompt`` entity. A typed turn is conversation content: minting an entity for it wrote every
    sentence of a live session into the project's ``agentic-assets/prompt/`` folder, one
    ``git add`` away from being pushed. Sharing a prompt that IS in the library is a different
    send (a ``TYPE_ID`` attachment the caller passes), untouched by this.

    A text prompt file's content rides the same way. Image / binary prompt files keep their raw
    bytes — stored under ``prompt/<name>`` and attached as ``AttachmentType.PROMPT`` files so the
    UI renders them inline as pictures rather than decoding the bytes into a garbage prompt.
    """
    from flow_sdk.builtin.flow_message import PROMPT_FILE_VFS_PREFIX, Attachment, AttachmentType
    from flow_sdk.storage import get_entity_embedded_storage

    new_atts: list = list(reply_fm.attachment or [])
    texts: list[str] = [prompt_text] if prompt_text else []

    storage = None
    for uf in prompt_files or []:
        if not hasattr(uf, "read"):
            continue
        filename = getattr(uf, "filename", None) or "prompt.txt"
        raw = await uf.read()
        raw_bytes = bytes(raw) if isinstance(raw, (bytes, bytearray)) else str(raw).encode("utf-8")
        if _prompt_file_is_image_or_binary(filename, raw_bytes):
            if storage is None:
                storage = get_entity_embedded_storage(reply_fm.typeid)
            vfs_subpath = f"{PROMPT_FILE_VFS_PREFIX}{filename}"
            local_path = Path(storage.get_storage_path(vfs_subpath))
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(raw_bytes)
            new_atts.append(
                Attachment(
                    attachment_type=AttachmentType.PROMPT,
                    data=vfs_subpath,
                )
            )
            continue
        content = raw_bytes.decode("utf-8", errors="replace")
        if content.strip():
            texts.append(content)

    # Inline text and a file with identical content are one prompt.
    new_atts.extend(Attachment(attachment_type=AttachmentType.PROMPT, data=text) for text in dict.fromkeys(texts))
    reply_fm.attachment = new_atts


async def _attach_uploaded_files(reply_fm: "FlowMessage", uploaded_files: list) -> None:
    """Save uploaded files into the FlowMessage entity's VFS storage and append FILE attachments.

    Files are stored at data/{filename} within the entity's embedded storage root so they can
    be served via GET /api/v1/graph/flow_message/{id}/fs/download/data/{filename}.
    """
    from flow_sdk.builtin.flow_message import FILE_VFS_PREFIX, Attachment, AttachmentType
    from flow_sdk.storage import get_entity_embedded_storage

    fm_typeid = reply_fm.typeid
    storage = get_entity_embedded_storage(fm_typeid)
    new_attachments: list = list(reply_fm.attachment or [])
    added_any = False
    for uf in uploaded_files:
        if not hasattr(uf, "read"):
            continue
        filename = getattr(uf, "filename", None) or "file"
        vfs_subpath = f"{FILE_VFS_PREFIX}{filename}"
        local_path = Path(storage.get_storage_path(vfs_subpath))
        local_path.parent.mkdir(parents=True, exist_ok=True)
        content = await uf.read()
        local_path.write_bytes(content)
        new_attachments.append(Attachment(attachment_type=AttachmentType.FILE, data=vfs_subpath))
        added_any = True
    if added_any:
        # Assign (not append) so __setattr__ runs and _dirty is set — required because
        # for the original-send path the entity has already been saved once and
        # in-place list mutation doesn't reach the entity's dirty flag.
        reply_fm.attachment = new_attachments


def _parse_asset_references(raw: Any) -> list:
    """Normalize ``asset_references`` body field into a list of typeid strings.

    Multipart bodies arrive as a JSON-encoded string (``sendReply`` does
    ``form.append('asset_references', JSON.stringify([...]))``); JSON bodies
    arrive as an already-decoded list. A scalar string is wrapped in a list.
    """
    import json

    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if isinstance(x, (str, bytes))]
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            parsed = json.loads(s)
        except json.JSONDecodeError:
            return [s]
        if isinstance(parsed, list):
            return [str(x) for x in parsed if isinstance(x, (str, bytes))]
        if isinstance(parsed, str):
            return [parsed]
        return []
    return []


def _json_field(raw: Any, default: Any) -> Any:
    """A body field as its value: a multipart send carries a list or dict as JSON text, a JSON body
    as the value itself. Unreadable text reads as ``default``."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if not isinstance(raw, str):
        return raw
    try:
        return _json.loads(raw)
    except ValueError:
        return default


def _parse_share_config(body: dict) -> dict:
    """Decode the share_config carrier (JSON or multipart) into a dict. Both
    share opt-ins (transfer_mode, create_bookmark) read their own key off this."""
    raw = _json_field(body.get("share_config") or body.get("shareConfig") or {}, {})
    return raw if isinstance(raw, dict) else {}


def _parse_share_transfer_mode(body: dict) -> str:
    """Read share_config.transfer_mode from JSON or multipart bodies."""
    config = _parse_share_config(body)
    mode = (
        config.get("transfer_mode")
        or config.get("transferMode")
        or body.get("transfer_mode")
        or body.get("transferMode")
        or "copy"
    )
    mode = str(mode).strip().lower()
    return mode if mode in {"copy", "git", "both"} else "copy"


def _parse_share_create_bookmark(body: dict) -> bool:
    """Read share_config.create_bookmark (the "create bookmark on the recipient's
    desktop" share opt-in) off the same share_config carrier."""
    config = _parse_share_config(body)
    return bool(config.get("create_bookmark") or config.get("createBookmark"))


def _parse_message_share_config(body: dict) -> Optional[MessageShareConfig]:
    """The share settings a send names, None when it names neither a transfer mode nor the bookmark."""
    sources = (_parse_share_config(body), body)
    names_mode = any(source.get(key) for source in sources for key in ("transfer_mode", "transferMode"))
    create_bookmark = _parse_share_create_bookmark(body)
    if not (names_mode or create_bookmark):
        return None
    return MessageShareConfig(transfer_mode=_parse_share_transfer_mode(body), create_bookmark=create_bookmark)


def _parse_share_include_gitignored(body: dict) -> bool:
    """Read share_config.include_gitignored: the sender saw which files git excludes and chose to send
    them anyway. Without it, a copy-mode send that would carry such files is refused once, with the list."""
    config = _parse_share_config(body)
    return bool(config.get("include_gitignored") or config.get("includeGitignored"))


async def _hub_repo_preview(typeid: str) -> "str | None":
    """What a receiver needs to use an attached hub git repo: its name and its clone address.

    No desktop holds a row for a hub-hosted repository, so the bare ``git_repo-<id>`` tells the
    receiver nothing. Carried on the attachment's ``prompt_preview`` (the one header field the hub
    keeps); None for every other type."""
    import json  # noqa: PLC0415

    kind, _, repo_id = typeid.partition("-")
    if kind != "git_repo" or not repo_id:
        return None
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.transport.hub_http import hub_graph_url  # noqa: PLC0415

    row = await HubProxy.try_call("GET", kind, repo_id)
    carried = {
        "name": (row or {}).get("name") if isinstance(row, dict) else None,
        "clone_url": hub_graph_url(kind, repo_id, "git"),
    }
    return json.dumps({key: value for key, value in carried.items() if value})


async def _attach_asset_references(reply_fm: "FlowMessage", asset_typeids: list) -> None:
    """Append TYPE_ID attachments for each asset typeid string on the FlowMessage.

    Mirrors ``_attach_uploaded_files`` for assets — the typeid is stored verbatim
    in ``Attachment.data`` so downstream readers can resolve it via TypeId(...).
    """
    from flow_sdk.builtin.flow_message import Attachment, AttachmentType

    new_attachments: list = list(reply_fm.attachment or [])
    added_any = False
    for tid in asset_typeids:
        if not isinstance(tid, str) or not tid.strip():
            continue
        tid = tid.strip()
        new_attachments.append(
            Attachment(attachment_type=AttachmentType.TYPE_ID, data=tid, prompt_preview=await _hub_repo_preview(tid))
        )
        added_any = True
    if added_any:
        reply_fm.attachment = new_attachments


async def _append_message_to_conversation(
    *,
    conv: Conversation,
    fm_id: str,
    someone_typeid: str,
) -> Conversation:
    """Append a Pointer to conversation.jsonl via the unified write path.

    The FlowMessage row is already saved by the caller (reply send flow); this
    helper only needs to append the pointer + project. We funnel through
    ``materialize_flow_message`` so the WS sequencing (FM CREATE then
    Conversation UPDATE) matches every other producer; the FM upsert is a
    no-op since the row already exists with this id.
    """
    from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
    from flow_sdk.builtin.flow_message import FlowMessage

    fm = await FlowMessage.get_one({"id": fm_id})
    payload = fm.model_dump() if fm else {"id": fm_id, "text": ""}
    await materialize_flow_message(
        payload,
        conversation_id=conv.id,
        someone_typeid=someone_typeid,
    )
    return await Conversation.get_one({"id": conv.id})


# Types that ride along every message as transport plumbing — never treated as
# shared context to merge onto the conversation.
_NON_CONTEXT_TYPES = {"conversation", "flow_message"}


def _parse_context_typeids(
    conv: Conversation,
    asset_references: list,
    shared_context_entities: list,
) -> list[TypeId]:
    """Union of asset_references + shared_context_entities, parsed to TypeIds,
    excluding the conversation's own id and the transport types. Deduped,
    order-preserving."""
    seen: set[str] = set()
    out: list[TypeId] = []
    for raw in [*(asset_references or []), *(shared_context_entities or [])]:
        if not raw:
            continue
        try:
            tid = raw if isinstance(raw, TypeId) else TypeId(str(raw))
        except (ValueError, TypeError):
            continue
        if tid.type in _NON_CONTEXT_TYPES or not tid.id:
            continue
        if tid.id == conv.id:
            continue
        key = str(tid)
        if key in seen:
            continue
        seen.add(key)
        out.append(tid)
    return out


async def _merge_shared_context_into_conversation(
    conv: Conversation,
    typeids: list[TypeId],
    someone_typeid: str,
) -> None:
    """Append the just-shared items to ``conv.shared_context_entities`` and link
    each item back to the conversation (parent_type_id). Idempotent — a re-share
    of the same item is a no-op (dedup by (type, id)). Best-effort: never blocks
    the message send."""
    if not typeids:
        return
    try:
        changed = conv.add_shared_context_entities(*typeids, via="user")  # what the sender attached
        if changed:
            await conv.save(someone_typeid)
        await conv._link_context_to_conversation(typeids, someone_typeid=someone_typeid)
    except Exception as e:  # noqa: BLE001
        logger.warning("[append_conversation] merge shared context failed (non-fatal): %s", e, exc_info=True)


async def _ensure_session_rows(typeids: list[TypeId]) -> None:
    """Sender-side ensure for shared worker-session refs: a session row only exists
    after an indexer walk, so index the shared transcript's one file. Covers refs
    whose id is the session id (claude, copilot); the ``session-transcript``
    action already indexed the rest. Best-effort."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
    from flow_sdk.fs_store.transcript_indexer.handlers.single_file_indexers import (  # noqa: PLC0415
        index_session_file,
    )
    from flow_sdk.transcript_analyzer.resolver import (  # noqa: PLC0415
        SESSION_TYPE_BY_WORKER,
        TranscriptNotFoundError,
        resolve_session_jsonl,
    )

    worker_by_session_type = {t: w for w, t in SESSION_TYPE_BY_WORKER.items()}
    for tid in typeids:
        worker = worker_by_session_type.get(tid.type)
        if worker is None:
            continue
        try:
            if await SchemaRegistry.get_entity_cls(tid.type).get_one({"id": tid.id}) is not None:
                continue
            await index_session_file(tid.type, resolve_session_jsonl(worker, tid.id))
        except (TranscriptNotFoundError, ValueError):
            continue  # no local transcript: the packer's own check reports it
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "[append_conversation] ensure session %s failed (non-fatal): %s",
                tid,
                e,
                exc_info=True,
            )


async def _link_message_into_context_entities(
    reply_fm: "FlowMessage",
    typeids: list[TypeId],
    someone_typeid: str,
) -> None:
    """Mutual context: each just-shared context entity learns about this
    message (``flow_message-<id>`` lands in its ``shared_context_entities``);
    the message side already rides on ``reply_fm.shared_context_entities`` —
    e.g. an AgenticProcess and the FlowMessage that shared its transcript end
    up referencing each other. Idempotent (dedup by (type, id)); best-effort
    per entity — never blocks the send."""
    if not typeids:
        return
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    fm_tid = TypeId(f"{BuiltinEntityType.FLOW_MESSAGE.value}-{reply_fm.id}")
    for tid in typeids:
        if tid.type in MEMBERSHIP_CONTAINER_TYPES:
            # An org / team / project's shared context is hub-mirrored — what
            # its members see — so a message it rides in is never written into it.
            continue
        try:
            cls = SchemaRegistry.get_entity_cls(tid.type)
            if cls is None:
                continue
            ent = await cls.get_one({"id": tid.id})
            if ent is None:
                continue
            if ent.add_shared_context_entities(fm_tid):
                await ent.save(someone_typeid)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "[append_conversation] context backlink %s ← %s failed (non-fatal): %s",
                tid,
                fm_tid,
                e,
                exc_info=True,
            )


#: The sidecar on a conversation's context entry that marks a process as THE conversation's session
#: (a session it was started from or that wrote into it) — not a session shared as an attachment.
SESSION_ROLE = {"role": "session"}
#: The sidecar that marks a linked process as a message's plan-implementation session, with the message it
#: implements (``message_id``). Mirrors the frontend ``PLAN_ROLE``.
PLAN_ROLE = {"role": "plan"}
#: The sidecar on a session's ``flow_message-`` entry for a message the session SENT (``link_origin_session``):
#: the ``--on-reply`` wait reads it to tell the session's own sends from replies. It is not a message the
#: session was started on, so the message shows no session chip for it. Mirrors the frontend ``SENT_ROLE``.
SENT_ROLE = {"role": "sent"}


async def _link_sent_message(
    process_id: str, flow_message_id: Optional[str], someone_typeid: Optional[str], tasks: Sequence[TypeId] = ()
) -> bool:
    """The session learns the message it sent (``SENT_ROLE``: no chip on the message -- only a launch from a
    message starts its own session there), and the tasks it carries (``--task``). False for no such session."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

    proc = await AgenticProcess.get_one({"id": process_id})
    if proc is None:
        return False
    changed = bool(flow_message_id) and proc.add_shared_context_entities(
        TypeId(f"{BuiltinEntityType.FLOW_MESSAGE.value}-{flow_message_id}"), data=SENT_ROLE
    )
    changed = proc.add_shared_context_entities(*tasks) or changed
    if changed:
        await proc.save(someone_typeid)
    return True


async def link_origin_session(
    conversation_id: str,
    flow_message_id: Optional[str],
    process_id: str,
    someone_typeid: Optional[str],
    tasks: Sequence[TypeId] = (),
) -> None:
    """A session wrote into this conversation (``flow conversation send/new/attach/reply``): link it the
    way a launch from the conversation does — the conversation learns its session, the session learns the
    message it sent (``_link_sent_message``). Local links only: the session never rides the message, whose
    shared context is what ships. A conversation it opens joins the others it sent under the same title
    (``group_sent_together``). Best-effort: a stale id or a failed save never undoes the send."""
    from flow_sdk.stream_inbox.sent_together import group_sent_together  # noqa: PLC0415

    try:
        if not await _link_sent_message(process_id, flow_message_id, someone_typeid, tasks):
            return
        conv = await Conversation.get_one({"id": conversation_id})
        session = TypeId(f"agentic_process-{process_id}")
        if conv is not None and conv.add_shared_context_entities(session, data=SESSION_ROLE):
            await conv.save(someone_typeid)
            await group_sent_together(conv, session)
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "[link_origin_session] %s → conversation %s failed (non-fatal): %s",
            process_id,
            conversation_id,
            e,
            exc_info=True,
        )


async def _link_made_by(message: "FlowMessage", made_by: Sequence[TypeId], someone_typeid: Optional[str]) -> None:
    """What a message Flowpad wrote for a run came from: its run, its automation, the message it answers. PRIVATE
    context, so none of it ships when the message is shared. The run learns the message it wrote; the conversation
    does not take the run as its own session (``SESSION_ROLE``), which would make it the header's worker."""
    message.add_private_context_entities(*made_by)
    for run in (t for t in made_by if t.type == BuiltinEntityType.AGENTIC_PROCESS.value):
        try:
            await _link_sent_message(str(run.id), message.id, someone_typeid)
        except Exception as e:  # noqa: BLE001 -- the answer is posted whether or not its run could be told
            logger.warning("[link_made_by] %s → message %s failed (non-fatal): %s", run, message.id, e, exc_info=True)


@action.post(action_name="index-plan-sessions", types=["conversation"])
async def index_plan_sessions(self: Conversation) -> ApiResponse:
    """Link this thread's plan sessions that predate the ``PLAN_ROLE`` link, once; the stamp keeps it from rerunning.
    A process the conversation already gives a role (its own session) keeps that role."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

    if self.plan_sessions_indexed_at is not None:
        return ApiSuccessResponse(data={"linked": 0, "indexed_at": self.plan_sessions_indexed_at})
    thread = {ref.id for ref in self.message_refs()}
    linked = 0
    if thread:
        # One pattern, not one per message: the few visible processes naming any message, narrowed below.
        match = {
            "op": "$AND",
            "operands": [
                {"op": "$EQ", "operands": ["visible", True]},
                {"op": "$LIKE", "operands": ["shared_context_entities", "flow_message-"]},
            ],
        }
        for proc in await AgenticProcess.get_all(QueryFilter.parse({"match": match}, AgenticProcess.get_type())):
            tid = TypeId(f"agentic_process-{proc.id}")
            message_id = next(
                (t.id for t in proc.shared_context_entities if t.type == "flow_message" and t.id in thread), None
            )
            if (
                message_id
                and not self.get_context_entry_data(tid)
                and self.add_shared_context_entities(tid, data={**PLAN_ROLE, "message_id": message_id})
            ):
                linked += 1
    self.plan_sessions_indexed_at = datetime.now(timezone.utc)
    await self.save()
    return ApiSuccessResponse(data={"linked": linked, "indexed_at": self.plan_sessions_indexed_at})


def message_header_kwargs(reply_fm: "FlowMessage") -> dict:
    """``Conversation.add_message_body`` fields for ``reply_fm``: its header, as the hub stores it.
    The FM id is pinned to the local id so the body bundle uploaded next lands under the same key."""
    from flow_sdk.builtin.flow_message import FlowMessageKind  # noqa: PLC0415

    attachments = [a.model_dump(mode="python") for a in (reply_fm.attachment or [])]
    shared_context_entities = [str(c) for c in (reply_fm.shared_context_entities or [])]
    kind_value = getattr(reply_fm.kind, "value", reply_fm.kind)
    sendable_kind = FlowMessageKind.sendable(kind_value) if reply_fm.kind else None
    return {
        "sender_name": reply_fm.sender_name or None,
        "sender_id": reply_fm.sender_id or None,
        "flow_message_id": reply_fm.id,
        "attachments": attachments or None,
        "shared_context_entities": shared_context_entities or None,
        "cloned_from_id": reply_fm.cloned_from_id or None,
        "cloned_from_sender_id": reply_fm.cloned_from_sender_id or None,
        "remote_worker_session_id": reply_fm.remote_worker_session_id or None,
        "kind": sendable_kind.value if sendable_kind else None,
        "reply_to_id": reply_fm.reply_to_id or None,
        "thread_root_id": reply_fm.thread_root_id or None,
        "mentions": reply_fm.mentions or None,
    }


async def _send_conversation_message_header(conv: "Conversation", reply_fm: "FlowMessage") -> "HubFailure | None":
    """Create the hub-side FlowMessage header via the conversation's
    ``add_message`` action.

    Returns ``None`` when the hub has it, else WHY it does not (``HubFailure``).
    ``Conversation.deliver`` calls this and records the answer on the message.

    Unlike the legacy ``flow_message/send`` path, ``add_message`` runs
    ``Conversation.add_child`` on the hub, so the FlowMessage is graph-linked
    to its parent Conversation. Delivery receipts (``_bump_delivery_status``)
    resolve that parent via ``get_ancestor`` — without the link they skip with
    ``no_parent_conversation`` and the sender's checkmarks never advance. The
    FM id is pinned to the local id so the body bundle uploaded next lands
    under the same key.
    """
    try:
        from flow_sdk.builtin.flow_message import BodyStatus  # noqa: PLC0415

        stored = await conv.add_message(reply_fm.text, **message_header_kwargs(reply_fm))
        # The hub decides whether a body is owed. A replay answers with the row it already stored,
        # and one first sent text-only over the socket has none: uploading one now would be refused
        # (NA is terminal) and leave the message looking undelivered for good.
        if isinstance(stored, dict) and stored.get("body_status") == BodyStatus.NA.value:
            reply_fm.body_status = BodyStatus.NA
        return None
    except HubError as e:
        logger.warning("[append_conversation] hub add_message header failed: %s", e)
        return e.failure
    except Exception as e:  # noqa: BLE001 — a local fault: shown to the person, not retried blind
        logger.warning("[append_conversation] hub add_message header failed: %s", e, exc_info=True)
        return HubFailure(kind=HubFailureKind.REJECTED, code="local_error", message=str(e))


async def _upload_body_and_finalize(
    reply_fm: "FlowMessage",
    *,
    transfer_mode: Optional[str] = None,
    create_bookmark: Optional[bool] = None,
) -> "HubFailure | None":
    """Pack + upload the FlowMessage body bundle: ``None`` once the hub has it (READY), else why not.

    ``upload_body`` runs the hub PUT → fs/upload → set_body_status sequence, flipping the hub-side
    body_status to READY (which fans the UPDATE to receivers). On failure the local row is FAILED
    and carries the reason; ``Conversation.deliver`` retries it on the next hub-session transition.
    A bundle whose source no longer exists here can never be packed — that is terminal.
    """
    from flow_sdk.builtin.flow_message import BodyStatus  # noqa: PLC0415
    from flow_sdk.core.network.resource_tracker import make_flow_message_progress_emitter  # noqa: PLC0415

    try:
        await reply_fm.upload_body(
            on_progress=make_flow_message_progress_emitter(reply_fm.id, "upload"),
            transfer_mode=transfer_mode,
            create_bookmark=create_bookmark,
        )
    except HubError as e:
        failure = e.failure
    except (FileNotFoundError, LookupError) as e:
        failure = HubFailure(kind=HubFailureKind.REJECTED, code="local_source_missing", message=str(e))
    except Exception as e:  # noqa: BLE001
        failure = HubFailure(kind=HubFailureKind.SERVER_ERROR, message=str(e))
    else:
        reply_fm.delivery_failure = None
        await reply_fm.save()
        return None
    logger.warning("[append_conversation] body upload failed: %s", failure.message)
    if failure.code == "target_not_found":
        # The hub has no such message (its header never landed, or was lost): send it again,
        # header first. The id is the same, so a header that did land answers as a replay.
        from flow_sdk.builtin.flow_message import DeliveryStatus  # noqa: PLC0415

        reply_fm.delivery_status = DeliveryStatus.CREATED.value
        failure = failure.model_copy(update={"kind": HubFailureKind.SERVER_ERROR})
    reply_fm.body_status = BodyStatus.FAILED
    await reply_fm.record_delivery_failure(failure)
    return failure


async def _finalize_message_dispatch(
    conv: "Conversation",
    fm: "FlowMessage",
    context_typeids: list,
    someone_typeid: str,
    *,
    is_remote_send: bool,
) -> "Conversation":
    """Shared post-save dispatch tail for an already-saved FlowMessage (a reply
    OR a forwarded clone): backlink the shared-context entities, append the
    conversation.jsonl pointer, refresh the sender's UI, and — for hub-mirrored
    conversations — create the hub header and schedule the body-bundle upload.
    The two send handlers differ only in how the FM is built; this is the part
    that must stay in lock-step. Returns the refreshed conversation."""
    # Mutual context: link each just-shared entity back to this message.
    await _link_message_into_context_entities(fm, context_typeids, someone_typeid)
    # Append pointer + project message_ids before the hub header so the
    # conversation.jsonl is consistent when the body bundle packs.
    conv = await _append_message_to_conversation(
        conv=conv,
        fm_id=fm.id,
        someone_typeid=someone_typeid,
    )
    stream_inbox.touch("message-sent")
    # Create the hub-side header (graph-linked to the parent Conversation so
    # delivery receipts work). The body bundle uploads in a background task.
    if is_remote_send:
        # The header now, in order behind anything this conversation still owes; the body after,
        # off the request. Its state is on the row, so a task that dies is resumed, not lost.
        await conv.deliver(bodies=False)
        conv.kick_delivery()
    return conv


async def _draft_is_text_alone(draft: "FlowMessage", conv: "Conversation") -> bool:
    """Whether a draft being sent may take the text-only fast path: it carries nothing but its text, and no
    earlier message of this conversation still waits for the hub (``Conversation.deliver`` sends those in order)."""
    from flow_sdk.builtin.flow_message import DeliveryStatus, FlowMessageKind, delivery_rank  # noqa: PLC0415

    if draft.app is not None or draft.kind != FlowMessageKind.USER:
        return False
    if draft._user_attachments():
        return False
    owed = await conv._owed_messages()
    return all(delivery_rank(fm.delivery_status) >= delivery_rank(DeliveryStatus.SENT) for fm in owed)


async def _hub_knows_conversation(conv_id: str) -> bool:
    """Quick HTTP probe to decide whether the hub knows this conversation."""
    try:
        import httpx

        from flow_sdk.cli.auth.credentials import load_credentials
        from flow_sdk.cloud_client.client import ApiConfig

        creds = load_credentials()
        if not creds or not creds.api_key:
            return False
        api = ApiConfig.from_env()
        url = api._get_full_url(f"/graph/conversation/{conv_id}")
        headers = {"Authorization": f"Bearer {creds.api_key}", "Accept": "application/json"}
        async with httpx.AsyncClient(timeout=3.0) as h:
            r = await h.get(url, headers=headers)
            if r.status_code != 200:
                return False
            body = r.json()
            return (body or {}).get("status") == "SUCCESS" and bool((body or {}).get("data"))
    except Exception:
        return False


async def _try_send_reply_via_hub(
    *,
    conv_id: str,
    flow_message_id: str,
    text: str,
    sender_name: str,
    sender_id: Optional[str],
    someone_typeid: str,
    sent_draft: bool = False,
) -> Optional[ApiResponse]:
    """If ``conv_id`` is a hub-mirrored conversation, push the reply through
    the hub bridge so the other party gets it via their own bridge. Returns
    the API response on success, ``None`` to fall through to local-only.
    """
    try:
        from flow_sdk.cloud_client.hub_bridge import hub_ws_bridge
        from flow_sdk.cloud_client.ws_client import hub_ws_manager
    except Exception:
        return None

    if not hub_ws_manager.is_connected:
        return None

    if not hub_ws_bridge.is_hub_conversation(conv_id):
        # Bridge hasn't seen an inbound event for this conv this session
        # (e.g., it landed on a previous run and the in-memory set didn't
        # survive restart). Probe the hub directly — if the hub knows the
        # conv, treat it as hub-mirrored and remember for the rest of this
        # session.
        if not await _hub_knows_conversation(conv_id):
            return None
        hub_ws_bridge.remember_hub_conversation(conv_id)

    # Stamped BEFORE the send so the recovery probe below can tell OUR message
    # apart from an older identical one (the same text sent twice on purpose).
    try:
        resp = await hub_ws_bridge.add_message(
            conversation_id=conv_id,
            text=text,
            flow_message_id=flow_message_id,
            sender_name=sender_name or None,
        )
    except Exception as e:  # noqa: BLE001
        # A failed CALL is not a failed WRITE: the hub commits before it replies, so a lost reply
        # (a 1011 close, a dropped socket, a timeout) means "unknown". Fall through to the HTTP
        # send of the SAME id - the hub answers a replay with the message it already stored
        # (``test_add_message_ambiguous_send_no_duplicate``), so nothing is sent twice.
        logger.warning("[append_conversation] hub add_message failed: %s", e, exc_info=True)
        return None
    fm_payload = (resp or {}).get("data") or {}
    t_hub = time.monotonic()  # the WS round trip itself is the `hub` tag's `ws add_message` line

    hub_fm_id = fm_payload.get("id")
    if not hub_fm_id:
        logger.warning("[append_conversation] hub add_message returned no id; falling through")
        return None

    # Materialize the hub-confirmed message into the local store. Sender side
    # only — hub fanout skips the sender, so this is the local UI's source of
    # truth for this row.
    try:
        from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message

        payload = dict(fm_payload)
        payload["id"] = hub_fm_id
        payload["text"] = text
        # Sender-side materialize of the sender's OWN message — read from their
        # side. The hub payload carries is_read=False (the hub doesn't track the
        # sender's local read state); adopt True so the sender's conversation
        # doesn't flip unread on send. is_read is a LOCAL_ONLY_FIELD.
        payload["is_read"] = True
        if sender_id and not payload.get("sender_id"):
            payload["sender_id"] = sender_id
        if sender_name and not payload.get("sender_name"):
            payload["sender_name"] = sender_name
        await materialize_flow_message(
            payload,
            conversation_id=conv_id,
            someone_typeid=someone_typeid,
            notify=True,
            # Hub confirmed this send (add_message returned its id); the local
            # row mirrors a hub counterpart.
            remote=True,
            sent_draft=sent_draft,
        )
        stream_inbox.touch("message-sent")
    except Exception as e:
        logger.warning("[append_conversation] hub-side reply materialize failed: %s", e, exc_info=True)
        # Hub got the message; local UI will pick it up on the next refetch.
    t_mat = time.monotonic()

    conv_after = await Conversation.get_one({"id": conv_id})
    toplog.log(
        "conversation.send",
        "send conv=%s materialize ms=%.0f reread ms=%.0f",
        conv_id[:8],
        (t_mat - t_hub) * 1000,
        (time.monotonic() - t_mat) * 1000,
    )
    message_count = conv_after.message_count if conv_after else 0
    # Spread the hub-confirmed FlowMessage fields into the response — see
    # _fm_response_fields for why the id must be carried (SDK mints a random
    # one otherwise).
    return ApiSuccessResponse(
        data={
            **fm_payload,
            "id": hub_fm_id,
            "task_id": "",
            "conversation_id": conv_id,
            "message_count": message_count,
            "flow_message_id": hub_fm_id,
        }
    )


def _unshippable_payload(gaps) -> list[dict]:
    """The wire shape of the refs a send would ship nothing for — shared by the send refusal and the preflight."""
    return [{"type_id": str(tid), "reason": why} for tid, why in gaps]


def _typeids_of(asset_references: list) -> list[TypeId]:
    typeids: list[TypeId] = []
    for raw in dict.fromkeys(asset_references):
        try:
            typeids.append(TypeId(raw))
        except Exception:  # noqa: BLE001 — a malformed ref is the send's problem to report, not the preflight's
            continue
    return typeids


async def find_unshippable_references(asset_references: list) -> list[tuple[TypeId, str]]:
    """Which of these asset references would the packer silently ship nothing for?

    Does what a send does first — a session being shared may have no index row yet, so it is
    indexed from its transcript if one can be found — and then asks the packer's own question.
    Writes nothing else, so a caller can ask BEFORE it creates a conversation or invites anyone.
    """
    from flow_sdk.builtin.flow_message_bundle import attachments_that_would_ship_nothing  # noqa: PLC0415

    typeids = _typeids_of(asset_references)
    await _ensure_session_rows(typeids)
    return await attachments_that_would_ship_nothing(typeids)


#: A library prompt younger than this, never used, attached to a message was made only to send it.
FRESH_PROMPT_WINDOW = timedelta(minutes=10)


async def prompts_minted_just_to_send(asset_references: list) -> list[str]:
    """``prompt-<id>`` references created within ``FRESH_PROMPT_WINDOW`` and never used.

    Such a prompt exists only to ride this message, yet it is a file under the project's
    ``agentic-assets/prompt/`` — private chat text one ``git add`` from a push. The send
    must carry it inline (``prompt_text``); sharing a prompt the user keeps is unaffected."""
    from flow_sdk.builtin.prompt import Prompt  # noqa: PLC0415

    now = datetime.now(timezone.utc)
    minted: list[str] = []
    for tid in _typeids_of(asset_references):
        if tid.type != "prompt":
            continue
        prompt = await Prompt.get_one({"id": tid.id})
        created = getattr(prompt, "created_date", None) if prompt else None
        if not isinstance(created, datetime) or (prompt.use_count or 0) > 0:
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if now - created < FRESH_PROMPT_WINDOW:
            minted.append(str(tid))
    return minted


@action.post(action_name="check-attachments", types=None)
async def check_attachments() -> ApiResponse:
    """Preflight for a share: which of ``asset_references`` would arrive empty? Read-only.

    The share dialog asks this BEFORE it creates a conversation and invites the recipient — a
    refusal after the invite would leave them holding an invitation to an empty conversation.
    ``handle_add_message`` still refuses on its own; this is what lets the UI offer
    "send without it" instead of failing after the fact.
    """
    request_info = get_current_request_info()
    body = (await request_info.get_post_data() if request_info else None) or {}
    refs = _parse_asset_references(body.get("asset_references") if isinstance(body, dict) else None)
    gaps = await find_unshippable_references(refs)
    gitignored = []
    if _parse_share_transfer_mode(body if isinstance(body, dict) else {}) in ("copy", "both"):
        from flow_sdk.builtin.flow_message_bundle import (  # noqa: PLC0415
            attachments_holding_gitignored,
            gitignored_payload,
        )

        gitignored = gitignored_payload(await attachments_holding_gitignored(_typeids_of(refs)))
    return ApiSuccessResponse(data={"unshippable": _unshippable_payload(gaps), "gitignored": gitignored})


async def handle_add_message(
    body: dict,
    someone_typeid: str,
    *,
    pending_send: bool = False,
    origin_process: Optional[str] = None,
    draft: Optional["FlowMessage"] = None,
    app: Optional["MessageAppSpec"] = None,
    made_by: Sequence[TypeId] = (),
) -> ApiResponse:
    """Append a message to a Conversation — the single message-send handler.

    Exposed as the `conversation/<id>/add_message` action. Handles text-only
    sends and attachment sends (files, images, prompts, asset references)
    alike. Requires `conversation_id` (project-scoped conversation path); any
    Task is attached via context_entities, not a separate code path.

    ``pending_send``: the caller (the add_message gate) determined the message
    cannot reach the cloud right now — cloud login is required but unavailable.
    Instead of refusing, persist the message locally stamped
    ``delivery_status=pending_send`` with NO hub push; it stays in the
    conversation.jsonl outbox until ``Conversation.deliver_pending_messages``
    pushes it, from ``share()`` or from the hub-session transition in
    ``flow_sdk.stream_inbox.catchup`` (see that module's docstring).

    ``app``: the message is an app message (``post_app_message``): the row is written with its ``app``. A
    server-side argument, never read from the body.

    ``made_by``: what a message Flowpad writes for a run came from (``_link_made_by``). Server-side too.

    ``draft``: send THIS row instead of building one (``handle_send_draft``). Its files, assets and
    session carrier are already on it; the body restates its text, quote and thread, so the send
    runs every step a fresh one does and the message keeps the draft's id.
    """
    conversation_id = (body.get("conversation_id") or "").strip()
    # ``text`` is the field the SDK's ``Conversation.addMessage(text)`` sends;
    # accept it as an alias for ``message`` so the canonical SDK path works
    # without callers having to hand-roll a raw ``{message}`` body.
    message = (body.get("message") or body.get("text") or "").strip()
    # A private message is a draft the conversation shows: written here, sent only when shared.
    private = bool(body.get("private"))
    is_draft = bool(body.get("is_draft")) or private
    prompt_text_preview = (body.get("prompt_text") or "").strip()
    prompt_files_preview = body.get("prompt_files") or []
    if not isinstance(prompt_files_preview, list):
        prompt_files_preview = [prompt_files_preview]
    uploaded_files_preview = body.get("files") or []
    if not isinstance(uploaded_files_preview, list):
        uploaded_files_preview = [uploaded_files_preview]
    asset_references = _parse_asset_references(body.get("asset_references"))
    # A draft sent with no settings named keeps the ones it was written with.
    share_config = _parse_message_share_config(body) or (draft.share_config if draft is not None else None)
    transfer_mode = share_config.transfer_mode if share_config else "copy"
    # Accept both the new ``shared_context_entities`` name and the legacy
    # ``context_entities`` body key during transition (frontend may not be
    # fully cut over yet). Treat both as wire-bound (shared).
    shared_context_entities = body.get("shared_context_entities") or body.get("context_entities") or []
    if isinstance(shared_context_entities, str):
        shared_context_entities = [shared_context_entities]
    elif not isinstance(shared_context_entities, list):
        shared_context_entities = []
    # Live-session grouping key + the one sendable non-default kind (the enum
    # owns the whitelist, so add-message stays agnostic to which kinds exist).
    from flow_sdk.builtin.flow_message import FlowMessageKind  # noqa: PLC0415

    remote_worker_session_id = (body.get("remote_worker_session_id") or "").strip() or None
    sendable_kind = FlowMessageKind.sendable((body.get("kind") or "").strip() or None)
    message_kind = sendable_kind.value if sendable_kind else None
    # Every prompt is a session turn, and a conversation holds ONE open session per
    # guest. A prompt WITHOUT a session id joins the sender's open session; only
    # when there is none does it open a new one: the sender mints the id here
    # (uuid4; the host validates-on-adopt) and the opening proposal (reply
    # policy) rides the start marker on the carrier attachment. A prompt WITH a
    # session id is a follow-up turn.
    from flow_sdk.builtin.remote_worker_session import (  # noqa: PLC0415
        ALL_TURN_KINDS,
        RemoteWorkerSession,
        RemoteWorkerSessionStatus,
        TurnKind,
        can_transition,
    )
    from flow_sdk.schema.data_spec.session_spec import SessionStartSettings  # noqa: PLC0415

    is_prompt_send = bool(prompt_text_preview or prompt_files_preview)
    start_settings: Optional[SessionStartSettings] = None
    # Refused whenever sent, even on a send that joins a session and won't use it.
    reply_policy = _reply_policy_of(body)
    if reply_policy is None:
        return ApiFailResponse(message="reply_policy must be 'auto' or 'review'", status_code=400)
    # A command or a script is sent only into a session whose host approved that kind,
    # and the check is HERE, on the sender: a host that predates turn kinds reports none
    # and would hand the text to its worker as a prompt.
    turn_kind = str(body.get("turn_kind") or TurnKind.PROMPT.value)
    if turn_kind != TurnKind.PROMPT.value:
        if turn_kind not in ALL_TURN_KINDS or not remote_worker_session_id:
            return ApiFailResponse(message="a command or a script runs in a live session — name it", status_code=400)
        held = await RemoteWorkerSession.resolve_state(remote_worker_session_id)
        if held is not None and held.approved_at and not held.host_version and not held.allows(turn_kind):
            who = held.host_name or "the host"
            return ApiFailResponse(
                message=f"{who}'s Flowpad is too old to run a {turn_kind} in a live session (prompts only): "
                "ask them to update Flowpad, then start a new live session",
                status_code=409,
            )
        if held is None or not held.allows(turn_kind):  # nothing is approved before Approve
            return ApiFailResponse(message=f"this live session is not approved to run a {turn_kind}", status_code=409)
    if is_prompt_send and not remote_worker_session_id:
        me = (await User.current_sender_participant(None)).get("user_id") or None
        open_session = await RemoteWorkerSession.open_for_conversation(conversation_id, me)
        if open_session is not None:
            remote_worker_session_id = open_session.id
    if is_prompt_send and not remote_worker_session_id:
        from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415

        remote_worker_session_id = mint_uuid()
        # A prompt with no open live session is a prompt request: one prompt, then the host ends it.
        start_settings = SessionStartSettings(reply_policy=reply_policy, prompt_limit=1)
    elif remote_worker_session_id and is_prompt_send:
        existing_session = await RemoteWorkerSession.resolve_state(remote_worker_session_id)
        if existing_session is not None and not existing_session.is_open:
            return ApiFailResponse(
                message="this live session has ended — send a new prompt to start another",
                status_code=409,
            )
        if existing_session is not None and not is_draft:
            # A follow-up prompt is activity, and the sender's Live chip reads its
            # direction from the status: RUNNING = a prompt went out. The host's
            # next snapshot replaces it with the real state.
            # Only an approved session: PENDING→RUNNING is the host's pre-granted
            # fast path, never the guest's to claim before the host answered.
            next_status = (
                RemoteWorkerSessionStatus.RUNNING
                if existing_session.status in (RemoteWorkerSessionStatus.IDLE, RemoteWorkerSessionStatus.ERROR)
                and can_transition(existing_session.status, RemoteWorkerSessionStatus.RUNNING)
                else None
            )
            # Never while PENDING: stamping the guest's clock there makes the host's
            # approval snapshot look stale, so the guest would ignore it until the reply.
            if next_status is not None:
                existing_session.mark_activity(next_status)
                await existing_session.save(someone_typeid)

    if not conversation_id:
        return ApiFailResponse(message="conversation_id is required")
    if private and (is_prompt_send or remote_worker_session_id):
        return ApiFailResponse(
            message="a private message cannot carry a prompt or belong to a live session", status_code=400
        )
    reply_to_id = (body.get("reply_to_id") or "").strip() or None
    # Writing INTO a thread without quoting anyone (the composer of an open thread): a message of
    # that thread — its root, normally. A reply_to_id, when given, decides the thread instead.
    join_thread_of = (body.get("thread_root_id") or "").strip() or None
    mentions = _mentions_of(body.get("mentions"))
    if (
        not message
        and not prompt_text_preview
        and not prompt_files_preview
        and not uploaded_files_preview
        and not asset_references
        # A message that is only a value — a prompt call, or its answer — is a message too.
        and not (body.get("call_prompt") or "").strip()
        and not body.get("attachment")
        and draft is None
    ):
        return ApiFailResponse(message="message, prompt, files, or asset_references required")
    # An attachment-only send keeps an empty text: each surface names what it carries.

    conv = await Conversation.get_one({"id": conversation_id})
    if not conv:
        return ApiFailResponse(message=f"Conversation not found: {conversation_id}")
    # A reply QUOTES one message of THIS conversation; it never opens a thread. It stays in the
    # thread its parent is already in; only writing into a thread (``thread_root_id``) threads.
    thread_root_id: Optional[str] = None
    if reply_to_id or join_thread_of:
        from flow_sdk.stream_inbox.native_threads import thread_root_for_reply  # noqa: PLC0415

        anchor = reply_to_id or join_thread_of
        thread_root_id = await thread_root_for_reply(conv.id, anchor, open_new=not reply_to_id)
        if thread_root_id is False:
            field = "reply_to_id" if reply_to_id else "thread_root_id"
            return ApiFailResponse(message=f"{field} {anchor} is not a message of this conversation", status_code=400)
        if join_thread_of and not thread_root_id:
            thread_root_id = await thread_root_for_reply(conv.id, join_thread_of)
            if thread_root_id is False:
                return ApiFailResponse(
                    message=f"thread_root_id {join_thread_of} is not a message of this conversation", status_code=400
                )

    # Merge the items being shared into THIS conversation's context (both the
    # conversation row and the items themselves), so a re-share into an existing
    # conversation updates context just like the new-conversation path does —
    # without minting a new conversation/invitation. The local backend is the
    # single writer of the local Conversation (shared_context_entities is a
    # local-only field; the hub has no such concept), so this lives here, not
    # in an optimistic FE write. Skip the conversation's own typeid and the
    # transport types (conversation/flow_message) that ride every message.
    context_typeids = _parse_context_typeids(conv, asset_references, shared_context_entities)
    # parent_share_on_default expansion: flagged types advertise their parent
    # typeid on the rail so receivers re-materialize it.
    parent_typeids = await collect_parent_share_typeids(context_typeids)
    if parent_typeids:
        context_typeids = [*context_typeids, *parent_typeids]
        shared_context_entities = [
            *(shared_context_entities or []),
            *(str(t) for t in parent_typeids),
        ]
    # Shared ClaudeTranscripts may not be indexed yet — materialize their rows
    # first so the merge/backlink below (and the chip's name lookup) resolve.
    await _ensure_session_rows(context_typeids)
    # Refuse BEFORE anything is written: an attachment the packer would ship nothing for
    # leaves the sender told "sent" and the recipient holding a bundle that cannot be complete.
    from flow_sdk.builtin.flow_message_bundle import attachments_that_would_ship_nothing  # noqa: PLC0415

    if minted := await prompts_minted_just_to_send(asset_references):
        return ApiFailResponse(
            message=(
                f"Cannot send: {', '.join(minted)} was created moments ago and never used — a library "
                "prompt is a file in the project, so a prompt made just to send would be saved there. "
                'Send it inline instead: `flow conversation send <conv> "<text>" --prompt "<prompt>"` '
                "(or `prompt_text`). Nothing was sent."
            ),
            status_code=400,
        )
    gaps = await attachments_that_would_ship_nothing(_parse_context_typeids(conv, asset_references, []))
    if gaps:
        names = "; ".join(f"{tid} — {why}" for tid, why in gaps)
        return ApiFailResponse(
            message=(
                f"Cannot send: {names}. The recipient would receive nothing for it "
                "(the file may have been removed, or it was never created — a session with no "
                "conversation yet has no transcript). Nothing was sent."
            ),
            status_code=400,
            data={"unshippable": _unshippable_payload(gaps)},
        )
    # A copy carries the asset folder whole — files git excludes (often private) included. The sender is
    # told which and decides: refused ONCE, before anything is written; ``include_gitignored`` sends them.
    if transfer_mode in ("copy", "both") and not _parse_share_include_gitignored(body):
        from flow_sdk.builtin.flow_message_bundle import refuse_gitignored  # noqa: PLC0415

        if refused := await refuse_gitignored(_parse_context_typeids(conv, asset_references, [])):
            return refused
    if not is_draft:  # a draft changes nothing outside itself until it is sent
        await _merge_shared_context_into_conversation(conv, context_typeids, someone_typeid)

    sender_participant = await User.current_sender_participant(body.get("sender_name"))
    sender_id = sender_participant.get("user_id") or None
    sender_name = sender_participant.get("name") or ""

    # Mint the logical message exactly once, before choosing its transport.
    # If a WebSocket reply is lost after the hub commits, the HTTP fallback
    # must reuse this id: the hub's unique entity id then makes both delivery
    # attempts one write instead of two indistinguishable messages.
    if draft is not None:
        reply_fm = _promote_draft(
            draft,
            message=message,
            sender_id=sender_id,
            sender_name=sender_name,
            shared_context_entities=shared_context_entities,
            reply_to_id=reply_to_id,
            thread_root_id=thread_root_id,
            mentions=mentions,
        )
    else:
        reply_fm = _build_reply_flow_message(
            conv_id=conv.id,
            message=message,
            sender_id=sender_id,
            sender_name=sender_name,
            is_draft=is_draft,
            shared_context_entities=shared_context_entities,
            remote_worker_session_id=remote_worker_session_id,
            kind=message_kind,
            reply_to_id=reply_to_id,
            thread_root_id=thread_root_id,
            mentions=mentions,
        )
    reply_fm.share_config = share_config
    if app is not None:
        reply_fm.app = app
    if private:
        from flow_sdk.schema.data_spec.message_draft_spec import MessageDraftOptions  # noqa: PLC0415

        reply_fm.draft_options = MessageDraftOptions(private=True)
        reply_fm.is_read = False  # it arrives for the person to read, like a received message
    if origin_process:
        # Link the writing session BEFORE the message is announced: a session's `--on-reply` wait
        # tells its own sends from replies by this link, and the check runs on the save's event.
        carried_tasks = [t for t in context_typeids if t.type == BuiltinEntityType.TASK.value]
        await link_origin_session(conv.id, reply_fm.id, origin_process, someone_typeid, carried_tasks)
    if made_by:
        await _link_made_by(reply_fm, made_by, someone_typeid)

    if start_settings is not None:
        # Guest-side row for the session this prompt opens. The host adopts the
        # same id from the carrier; until its first snapshot lands, this row is
        # what renders the card ("requesting" → PENDING).
        from flow_sdk.app.actions.execute_prompt import _peer_of  # noqa: PLC0415
        from flow_sdk.builtin.remote_worker_session import (  # noqa: PLC0415
            RemoteWorkerSession,
            RemoteWorkerSessionStatus,
        )

        peer_id, peer_name, _ = _peer_of(conv, sender_id)
        guest_session = RemoteWorkerSession(
            id=remote_worker_session_id,
            conversation_id=conv.id,
            starting_message_id=reply_fm.id,
            guest_user_id=sender_id,
            guest_name=sender_name or None,
            host_user_id=peer_id,
            host_name=peer_name,
            reply_policy=start_settings.reply_policy,
            prompt_limit=start_settings.prompt_limit,
            status=RemoteWorkerSessionStatus.DRAFT if is_draft else RemoteWorkerSessionStatus.PENDING,
        )
        guest_session.mark_activity()
        await guest_session.save(someone_typeid)

    uploaded_files = body.get("files") or []
    if not isinstance(uploaded_files, list):
        uploaded_files = [uploaded_files]
    prompt_text = (body.get("prompt_text") or "").strip()
    prompt_files = body.get("prompt_files") or []
    if not isinstance(prompt_files, list):
        prompt_files = [prompt_files]

    # Direct Attachment dicts from the SDK's ``addMessage(text, {attachment})``.
    # These must ride the HTTP slow path (conv.add_message forwards them; the
    # WS bridge body is text-only), so the hub sees the body and stamps
    # body_status=UPLOADING instead of NA.
    raw_attachments = _json_field(body.get("attachment") or [], [])
    if not isinstance(raw_attachments, list):
        raw_attachments = [raw_attachments]
    # ``call_prompt``: a one-shot prompt for the receiver to approve and run (``process_call_spec``).
    # It rides as an attachment value, never as a Prompt entity — the text is the sender's.
    call_prompt = (body.get("call_prompt") or "").strip()
    if call_prompt:
        from flow_sdk.core.compute.process_call import prompt_call  # noqa: PLC0415
        from flow_sdk.schema.data_spec.process_call_spec import call_attachment  # noqa: PLC0415

        raw_attachments = [*raw_attachments, call_attachment(prompt_call(call_prompt))]
    # A message that says what it does to a task (``task_id`` + ``outcome`` / ``hand_to``): checked whole
    # here, before anything is written, and carried on the message as a value both machines apply.
    outcome_task, hand_to = None, _json_field(body.get("hand_to") or {}, {})
    if body.get("task_id") or body.get("outcome") or hand_to:
        from flow_sdk.app.actions.help_task_status import HelpTaskStatusError, carried_outcome  # noqa: PLC0415

        try:
            if is_draft:
                raise HelpTaskStatusError("nothing changed: a draft moves no task; send it with its outcome")
            outcome_task, carried = await carried_outcome(
                conv.id, str(body.get("task_id") or "").strip(), str(body.get("outcome") or "").strip(), bool(hand_to)
            )
        except HelpTaskStatusError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        raw_attachments = [*raw_attachments, carried]
    if raw_attachments:
        from flow_sdk.builtin.flow_message import FlowMessage, check_sent_values  # noqa: PLC0415

        problems = await check_sent_values(raw_attachments, lambda: FlowMessage.sent_in(conv.id))
        if problems:
            return ApiFailResponse(message="; ".join(problems), status_code=400, data={"problems": problems})

    # Text-only WS fast path. The hub handles fan-out + delivery receipts, then
    # we materialize the hub-confirmed FM locally for the sender's UI. Skipped
    # for a pending_send (no cloud login → never touch the hub; save local).
    if (
        not is_draft
        and not pending_send
        and not uploaded_files
        and not prompt_text
        and not prompt_files
        and not asset_references
        and not raw_attachments
        # Session messages always ride the HTTP slow path: the WS bridge body
        # is text-only and would drop the session-snapshot carrier attachment.
        and not remote_worker_session_id
        # So do replies: the WS body has no room for the quote / thread root. A quote of a message
        # outside any thread has no root, so the quote is asked about by itself.
        and not reply_to_id
        and not thread_root_id
        # So do tags: the WS body is text-only, and the hub must read who was tagged.
        and not mentions
        and (draft is None or await _draft_is_text_alone(draft, conv))
    ):
        hub_response = await _try_send_reply_via_hub(
            conv_id=conv.id,
            flow_message_id=reply_fm.id,
            text=message,
            sender_name=sender_name,
            sender_id=sender_id,
            someone_typeid=someone_typeid,
            sent_draft=draft is not None,
        )
        if hub_response is not None:
            if isinstance(hub_response.data, dict):
                hub_response.data = await _send_answer(hub_response.data, conv)
            return hub_response

    if raw_attachments:
        # Direct Attachment dicts ({attachment_type, data}) from the SDK —
        # adopt them onto the FM so the hub push (conv.add_message) forwards
        # them and ``has_body()`` reflects the real payload.
        from flow_sdk.builtin.flow_message import Attachment  # noqa: PLC0415

        _atts = list(reply_fm.attachment or [])
        for _a in raw_attachments:
            if isinstance(_a, dict) and _a.get("attachment_type") and _a.get("data") is not None:
                # Preserve the preview so entity-backed attachments (prompt /
                # prompt_completion) stay previewable before the body downloads.
                _atts.append(
                    Attachment(
                        attachment_type=_a["attachment_type"],
                        data=_a["data"],
                        prompt_preview=_a.get("prompt_preview"),
                    )
                )
        reply_fm.attachment = _atts

    if uploaded_files:
        await _attach_uploaded_files(reply_fm, uploaded_files)

    if asset_references and draft is None:  # a draft carries its assets already
        await _attach_asset_references(reply_fm, asset_references)

    if prompt_text or prompt_files:
        await _attach_prompt(reply_fm, prompt_text, prompt_files)

    if remote_worker_session_id:
        # Authoritative wire carrier for the live-session key (the hub drops
        # the header field until its schema mirrors it): a
        # ``remote_worker_session-<id>`` TYPE_ID attachment. The bundle packer
        # serializes the session row at upload time, so every session message
        # ships a fresh snapshot. Skip when the caller already attached one.
        from flow_sdk.builtin.flow_message import Attachment, AttachmentType  # noqa: PLC0415

        session_att_data = f"remote_worker_session-{remote_worker_session_id}"
        if not any(
            a.attachment_type == AttachmentType.TYPE_ID and a.data == session_att_data
            for a in (reply_fm.attachment or [])
        ):
            import json as _json  # noqa: PLC0415

            from flow_sdk.builtin.flow_message import SESSION_START_MARKER_KEY, SESSION_TURN_MARKER_KEY  # noqa: PLC0415

            carried: dict = {}
            if start_settings is not None:
                carried[SESSION_START_MARKER_KEY] = start_settings.model_dump(exclude_none=True)
            if turn_kind != TurnKind.PROMPT.value:
                # On the turn: what to run. On its answer: what ran, and a command's exit code.
                carried[SESSION_TURN_MARKER_KEY] = {
                    "kind": turn_kind,
                    **({"exit_code": body["turn_exit_code"]} if body.get("turn_exit_code") is not None else {}),
                }
            marker = _json.dumps(carried) if carried else None
            reply_fm.attachment = [
                *(reply_fm.attachment or []),
                Attachment(attachment_type=AttachmentType.TYPE_ID, data=session_att_data, prompt_preview=marker),
            ]
        await _stamp_session_snapshot(reply_fm, remote_worker_session_id)

    # A conversation reply goes to the hub whenever it's hub-mirrored
    # (``conv.remote`` is the load-bearing signal). Local-only conversations
    # keep body_status=NA — the attachment is served off local VFS.
    is_remote_send = not pending_send and is_logged_in() and bool(getattr(conv, "remote", False))
    if is_remote_send and reply_fm.has_body():
        from flow_sdk.builtin.flow_message import BodyStatus  # noqa: PLC0415

        reply_fm.body_status = BodyStatus.UPLOADING

    if pending_send:
        # Composed offline — stamp the local-only pre-accept status so the UI /
        # CLI can show it as queued. It rides the jsonl outbox for a later flush.
        from flow_sdk.builtin.flow_message import DeliveryStatus  # noqa: PLC0415

        reply_fm.delivery_status = DeliveryStatus.PENDING_SEND.value

    if outcome_task is not None and hand_to:
        # The last thing that can refuse: a hand-over the hub turns down sends nothing and changes nothing.
        from flow_sdk.app.actions.help_task_status import hand_task_over  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        try:
            await hand_task_over(outcome_task, hand_to, someone_typeid)
        except HubError as e:
            return e.fail_response("Nothing sent: could not hand the task over")

    reply_fm = await reply_fm.save(someone_typeid)

    if not is_draft:
        from flow_sdk.app.actions.help_task_status import act_on  # noqa: PLC0415

        await act_on(reply_fm, sent_here=True)  # the outcome this message carries moves its task; no outcome, no move

    if reply_fm.thread_root_id and not is_draft:
        from flow_sdk.stream_inbox.native_threads import project_native_thread  # noqa: PLC0415

        await project_native_thread(reply_fm)

    if is_draft:
        # Local-only draft: skip jsonl append and hub push.
        # The UI surfaces the draft via an entity query on (conversation_id, delivery_status=draft).
        if private:
            stream_inbox.touch("private-message")
        return ApiSuccessResponse(data=_fm_response_fields(reply_fm, conv))

    conv = await _finalize_message_dispatch(
        conv,
        reply_fm,
        context_typeids,
        someone_typeid,
        is_remote_send=is_remote_send,
    )

    if is_prompt_send and start_settings is None and remote_worker_session_id:
        await _run_if_hosted_here(remote_worker_session_id)

    if mentions and not pending_send:
        # A tag written HERE never arrives from the hub, so an agent this machine serves would only find it on its next
        # poll: announce it the way an arriving message is.
        from flow_sdk.stream_inbox.stream_inbox_on_tag import emit_conversation_message_tag  # noqa: PLC0415

        emit_conversation_message_tag(str(reply_fm.id), str(conv.id))

    return ApiSuccessResponse(data=await _send_answer(_fm_response_fields(reply_fm, conv), conv))


async def _run_if_hosted_here(session_id: str) -> None:
    """The host typed into its own live session: run the prompt here, now.

    A prompt the GUEST sends reaches the host through the inbound gate; the
    host's own send never does (it is not inbound), so without this it would
    only travel to the guest, which cannot run it.
    """
    import asyncio  # noqa: PLC0415

    from flow_sdk.app.actions.execute_prompt import redrive_session_prompts  # noqa: PLC0415
    from flow_sdk.builtin.remote_worker_session import (  # noqa: PLC0415
        ACTIVE_STATUSES,
        RemoteWorkerSession,
        RemoteWorkerSessionStatus,
    )
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    session = await RemoteWorkerSession.resolve_state(session_id)
    # Approved sessions only (ERROR is runnable — the last turn failed).
    if session is None or session.status not in {*ACTIVE_STATUSES, RemoteWorkerSessionStatus.ERROR}:
        return
    cloud_id = (await User.current_sender_participant()).get("user_id")
    if session.host_process_id or session.is_host(cloud_id):
        asyncio.create_task(redrive_session_prompts(session))


def _reply_policy_of(body: dict) -> Optional[str]:
    """The session reply policy a send proposes (default auto); None when invalid."""
    from flow_sdk.builtin.remote_worker_session import ReplyPolicy  # noqa: PLC0415

    raw = str(body.get("reply_policy") or "").strip() or ReplyPolicy.AUTO.value
    try:
        return ReplyPolicy(raw).value
    except ValueError:
        return None


async def handle_start_live_session(conversation_id: str, body: dict, someone_typeid: str) -> ApiResponse:
    """Open the conversation's live session before any prompt — answer the session.

    The guest clicks the live-session button and lands in the session view with
    the cursor waiting for the first prompt, so the session has to exist first.
    One open session per conversation: an open one is answered as-is. Otherwise
    the guest row starts PENDING and a ``requested`` lifecycle line goes to the
    host — it carries the ``session_start`` marker (so the host's desktop is
    notified, as for an opening prompt) and the snapshot (so the host's mirror
    materializes PENDING with its Approve request). The line is the session's
    first message: where the conversation shows its one line.
    """
    # One start at a time per conversation: the open-session check and the save
    # below are separated by awaits, so two quick clicks would each mint a row.
    from flow_sdk.stream_inbox._locks import keyed_loop_lock  # noqa: PLC0415

    async with keyed_loop_lock(_LIVE_SESSION_START_LOCKS, conversation_id):
        return await _start_live_session_locked(conversation_id, body, someone_typeid)


_LIVE_SESSION_START_LOCKS = weakref.WeakKeyDictionary()


async def _start_live_session_locked(conversation_id: str, body: dict, someone_typeid: str) -> ApiResponse:
    from flow_sdk.app.actions.execute_prompt import _peer_of, emit_session_event  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import SESSION_START_MARKER_KEY  # noqa: PLC0415
    from flow_sdk.builtin.remote_worker_session import (  # noqa: PLC0415
        ALL_TURN_KINDS,
        RemoteWorkerSession,
        RemoteWorkerSessionStatus,
        clean_turn_kinds,
    )
    from flow_sdk.schema.data_spec.session_spec import SessionStartSettings  # noqa: PLC0415

    conv = await Conversation.get_one({"id": conversation_id})
    if conv is None:
        return ApiFailResponse(message=f"Conversation not found: {conversation_id}", status_code=404)
    sender = await User.current_sender_participant(None)
    sender_id = sender.get("user_id") or None
    sender_name = sender.get("name") or ""
    open_session = await RemoteWorkerSession.open_for_conversation(conv.id, sender_id)
    if body.get("status_only"):
        # A read: the open session, else the caller's newest in any state (ended / declined show), else "none".
        # It never requests one -- checking a status must not knock on someone's machine.
        if open_session is None and sender_id:
            mine = await RemoteWorkerSession.get_all({"conversation_id": conv.id, "guest_user_id": sender_id})
            mine = [r for r in mine if not r.is_prompt_request]
            open_session = max(mine, key=lambda r: r.started_at or r.last_activity_at or "") if mine else None
        if open_session is None:
            return ApiSuccessResponse(data={"id": None, "status": "none"})
        return ApiSuccessResponse(data=open_session.model_dump(mode="json"))
    if open_session is not None:
        return ApiSuccessResponse(data=open_session.model_dump(mode="json"))

    reply_policy = _reply_policy_of(body)
    if reply_policy is None:
        return ApiFailResponse(message="reply_policy must be 'auto' or 'review'", status_code=400)
    host_id, host_name, _ = _peer_of(conv, sender_id)
    if not host_id:
        # A conversation opened a moment ago still lists its other member by email alone; the hub
        # already knows who that is. Ask it once, here, rather than refuse a request that is valid.
        from flow_sdk.app.actions.members_action import _refresh_roster  # noqa: PLC0415

        await _refresh_roster(conv)
        host_id, host_name, _ = _peer_of(conv, sender_id)
    if not host_id:
        return ApiFailResponse(
            message="a live session runs on the other participant's machine — this conversation has none",
            status_code=400,
        )

    # What the guest asks to run. Absent = every kind: the host ticks what it allows.
    asked = clean_turn_kinds(body["turn_kinds"]) if body.get("turn_kinds") is not None else list(ALL_TURN_KINDS)
    if not asked:
        return ApiFailResponse(
            message="turn_kinds must name one or more of: " + ", ".join(ALL_TURN_KINDS), status_code=400
        )
    from flow_sdk.preferences import live_session_invite_hours  # noqa: PLC0415

    invite_hours = live_session_invite_hours()
    session = RemoteWorkerSession(
        conversation_id=conv.id,
        guest_user_id=sender_id,
        guest_name=sender_name or None,
        host_user_id=host_id,
        host_name=host_name,
        reply_policy=reply_policy,
        requested_turn_kinds=asked,
        invite_valid_hours=invite_hours,
        status=RemoteWorkerSessionStatus.PENDING,
    )
    session.mark_activity()
    await session.save(someone_typeid)
    # No second save of this row: the host may already have approved it, and the
    # snapshot that brought that here would be overwritten by this stale copy.
    # The line anchors the session in the chat as its first message; the host
    # records it as the starting message when the request lands.
    requested = await emit_session_event(
        session,
        "requested",
        someone_typeid,
        # Read on BOTH sides (the guest's session view shows it too): no "your".
        text=f"{sender_name or 'Your collaborator'} asks {host_name or 'the host'} for a live session",
        marker_extra={
            SESSION_START_MARKER_KEY: SessionStartSettings(
                reply_policy=reply_policy, turn_kinds=asked, invite_valid_hours=invite_hours
            ).model_dump(exclude_none=True)
        },
    )
    origin_process, on_reply = str(body.get("origin_process") or "").strip(), str(body.get("on_reply") or "").strip()
    if requested and origin_process and on_reply:
        # The session that asked waits on the request: its approval or decline wakes it (reply_callbacks).
        from flow_sdk.builtin import reply_callbacks  # noqa: PLC0415

        await reply_callbacks.create(origin_process, str(conv.id), requested, on_reply)
    return ApiSuccessResponse(data=session.model_dump(mode="json"))


def _copy_clone_storage(src_fm: "FlowMessage", clone_fm: "FlowMessage") -> None:
    """Copy FILE / PROMPT-file bytes from the source message's embedded storage
    into the clone's. Embedded storage is keyed by entity id, so the cloned
    attachments' VFS subpaths resolve only once the bytes exist under the new
    id. Missing source files are skipped (an un-downloaded remote body) — the
    clone still references them and the bundle re-pulls from the hub."""
    import shutil  # noqa: PLC0415

    from flow_sdk.builtin.flow_message import (  # noqa: PLC0415
        PROMPT_FILE_VFS_PREFIX,
        AttachmentType,
    )
    from flow_sdk.storage import get_entity_embedded_storage  # noqa: PLC0415

    src_storage = get_entity_embedded_storage(src_fm.typeid)
    clone_storage = get_entity_embedded_storage(clone_fm.typeid)
    for att in clone_fm.attachment or []:
        vfs_subpath: Optional[str] = None
        if att.attachment_type == AttachmentType.FILE:
            vfs_subpath = att.data or ""
        elif att.attachment_type == AttachmentType.PROMPT and (att.data or "").startswith(PROMPT_FILE_VFS_PREFIX):
            vfs_subpath = att.data
        if not vfs_subpath:
            continue
        src_path = Path(src_storage.get_storage_path(vfs_subpath))
        if not src_path.exists():
            continue
        dest_path = Path(clone_storage.get_storage_path(vfs_subpath))
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest_path)


async def handle_forward_message(body: dict, someone_typeid: str) -> ApiResponse:
    """Forward an existing FlowMessage into another conversation.

    Exposed as the ``flow_message/<id>/forward`` action. Clones the source
    message (new id, the forwarder as sender, fresh timestamps,
    ``cloned_from_id`` provenance, deep-copied attachments + bytes) and then
    dispatches the clone exactly like ``handle_add_message`` dispatches a new
    reply: save → context links → conversation.jsonl append → hub header →
    background body upload.
    """
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    flow_message_id = (body.get("flow_message_id") or "").strip()
    conversation_id = (body.get("conversation_id") or "").strip()
    if not flow_message_id:
        return ApiFailResponse(message="flow_message_id is required")
    if not conversation_id:
        return ApiFailResponse(message="conversation_id is required")

    src_fm = await FlowMessage.get_one({"id": flow_message_id})
    if not src_fm:
        return ApiFailResponse(message=f"FlowMessage not found: {flow_message_id}")
    conv = await Conversation.get_one({"id": conversation_id})
    if not conv:
        return ApiFailResponse(message=f"Conversation not found: {conversation_id}")
    if src_fm.conversation_id == conversation_id:
        return ApiFailResponse(message="Cannot forward a message into its own conversation")

    sender_participant = await User.current_sender_participant(body.get("sender_name"))
    sender_id = sender_participant.get("user_id") or None
    sender_name = sender_participant.get("name") or ""

    clone_fm = src_fm.clone_for_forward(
        conversation_id=conv.id,
        sender_id=sender_id,
        sender_name=sender_name,
    )
    clone_fm.outbound = True
    _copy_clone_storage(src_fm, clone_fm)

    # The forwarded content becomes shared context of the TARGET conversation,
    # same as a fresh share of those assets would.
    from flow_sdk.builtin.flow_message import AttachmentType  # noqa: PLC0415

    content_refs = [att.data for att in (clone_fm.attachment or []) if att.attachment_type == AttachmentType.TYPE_ID]
    context_typeids = _parse_context_typeids(conv, content_refs, [])
    # parent_share_on_default expansion — same rule as handle_add_message, so
    # forwarding a chip advertises its parent exactly like a fresh share.
    parent_typeids = await collect_parent_share_typeids(context_typeids)
    if parent_typeids:
        context_typeids = [*context_typeids, *parent_typeids]
        clone_fm.add_shared_context_entities(*parent_typeids)
    await _ensure_session_rows(context_typeids)
    await _merge_shared_context_into_conversation(conv, context_typeids, someone_typeid)

    is_remote_send = is_logged_in() and bool(getattr(conv, "remote", False))
    if is_remote_send and clone_fm.has_body():
        from flow_sdk.builtin.flow_message import BodyStatus  # noqa: PLC0415

        clone_fm.body_status = BodyStatus.UPLOADING

    clone_fm = await clone_fm.save(someone_typeid)

    conv = await _finalize_message_dispatch(
        conv,
        clone_fm,
        context_typeids,
        someone_typeid,
        is_remote_send=is_remote_send,
    )

    return ApiSuccessResponse(
        data={
            "conversation_id": conv.id,
            "message_count": conv.message_count,
            "flow_message_id": clone_fm.id,
            "cloned_from_id": clone_fm.cloned_from_id,
        }
    )


async def handle_refresh_notifications(project_path: str) -> ApiResponse:
    """Git pull the project repo and run the incoming notification scanner."""
    import asyncio as _asyncio

    project_root = find_project_root(project_path) if project_path else None
    if project_root:
        from flow_sdk.builtin.faas.git_repo import GitRepo  # noqa: PLC0415

        pulled = await (await GitRepo.local(project_root)).pull()
        if not pulled.ok:
            logger.info("[notification_action] pull %s for %s: %s", pulled.kind, project_root, pulled.message)
    try:
        from flow_sdk.app.actions.notification_scanner import scan_incoming_notifications

        local_user = await User.get_one({"uname": "local"})
        if local_user:
            await _asyncio.ensure_future(scan_incoming_notifications(local_user.id))
    except Exception as e:
        logger.warning(f"[notification_action] scan error (non-fatal): {e}")
    return ApiSuccessResponse(data={"refreshed": True})


@action.post(action_name="refresh", types=["notification"])
async def refresh_notifications() -> ApiResponse:
    try:
        request_info = get_current_request_info()
        if not request_info:
            return ApiFailResponse(message="No request info found")
        body = await request_info.get_post_data() or {}
        return await handle_refresh_notifications(
            project_path=(body.get("project_path") or "").strip(),
        )
    except Exception as e:
        logger.error(f"[notification_action] refresh error: {e}", exc_info=True)
        return ApiFailResponse(message=f"Failed to refresh: {str(e)}")


@action.post(action_name="update-local-user-name", types=None)
async def update_local_user_name() -> ApiResponse:
    """Update the local user's display name and mark it as manually overridden.

    ``name_overridden`` tells bootstrap not to clobber this name from
    `git config user.name` on future server starts.
    """
    request_info = get_current_request_info()
    if not request_info:
        return ApiFailResponse(message="No request info found")
    body = await request_info.get_post_data() or {}
    new_name = (body.get("name") or "").strip()
    if not new_name:
        return ApiFailResponse(message="name is required")
    local_user = await User.get_one({"uname": "local"})
    if not local_user:
        return ApiFailResponse(message="Local user not found")
    local_user.name = new_name
    local_user.name_overridden = True
    await local_user.save()
    return ApiSuccessResponse(data={"name": new_name})


# ────────────────────────────────────────────────────────────────────────────
# Project mapping (per-instance: remote_project_id → local_project_id)
# Stored as a JSON file in this instance's dir: the local project ids are this
# instance's own, so another instance on the machine must never read them.
# ────────────────────────────────────────────────────────────────────────────


def _project_mapping_path() -> Path:
    from flow_sdk.instance_settings import get_instance_settings

    return get_instance_settings().instance_dir / "project_mapping.json"


def _load_project_mapping() -> dict:
    p = _project_mapping_path()
    if not p.exists():
        return {}
    try:
        return _json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _save_project_mapping(mapping: dict) -> None:
    p = _project_mapping_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_json.dumps(mapping, indent=2), encoding="utf-8")


@action.get(action_name="get-project-mapping", types=None)
async def get_project_mapping() -> ApiResponse:
    """Return this instance's remote→local project mapping dict."""
    return ApiSuccessResponse(data={"mapping": _load_project_mapping()})


@action.post(action_name="set-project-mapping", types=None)
async def set_project_mapping() -> ApiResponse:
    """Set the local project that a remote project_id maps to.

    Body: { remote_project_id: str, local_project_id: str }
    The mapping is keyed by remote_project_id; subsequent messages bound to
    the same remote project route silently to the chosen local project.
    """
    request_info = get_current_request_info()
    if not request_info:
        return ApiFailResponse(message="No request info found")
    body = await request_info.get_post_data() or {}
    remote_id = (body.get("remote_project_id") or "").strip()
    local_id = (body.get("local_project_id") or "").strip()
    if not remote_id or not local_id:
        return ApiFailResponse(message="remote_project_id and local_project_id are required")
    mapping = _load_project_mapping()
    mapping[remote_id] = local_id
    _save_project_mapping(mapping)
    return ApiSuccessResponse(data={"mapping": mapping})


# ────────────────────────────────────────────────────────────────────────────
# PROMPT attachment lifecycle
# ────────────────────────────────────────────────────────────────────────────


async def _stamp_session_snapshot(fm: "FlowMessage", session_id: str) -> None:
    """Put the session's wire snapshot on the carrier's ``prompt_preview``
    (a hub-known field) so the other side flips state on fan-out — seconds
    before the body bundle, which carries the same snapshot durably. Merges
    into whatever marker is already there (``session_start`` /
    ``live_session_event``). No local row → nothing to stamp."""
    import json as _json  # noqa: PLC0415

    from flow_sdk.builtin.flow_message import (  # noqa: PLC0415
        SESSION_SNAPSHOT_MARKER_KEY,
        AttachmentType,
        _carrier_marker,
    )
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession  # noqa: PLC0415

    rws = await RemoteWorkerSession.resolve_state(session_id)
    if rws is None:
        return
    carrier_data = f"remote_worker_session-{session_id}"
    out = []
    for a in fm.attachment or []:
        if a.attachment_type == AttachmentType.TYPE_ID and a.data == carrier_data:
            marker: dict = {**(_carrier_marker(fm) or {}), SESSION_SNAPSHOT_MARKER_KEY: rws.snapshot()}
            a = a.model_copy(update={"prompt_preview": _json.dumps(marker)})
        out.append(a)
    fm.attachment = out


def _is_prompt_attachment(a: Any) -> bool:
    """True for any prompt attachment kind: legacy inline/file ``PROMPT``,
    or an entity-backed TYPE_ID entry pointing at a ``prompt`` entity.

    CONTRACT: the type literal must equal ``Prompt.get_type()`` and the FE
    mirror (``ui/.../attachment-actions/prompt-attachment.ts``) must match —
    both sides gate the same approve/preview behavior off this predicate.
    """
    from flow_sdk.builtin.flow_message import AttachmentType  # noqa: PLC0415

    if a.attachment_type == AttachmentType.PROMPT:
        return True
    if a.attachment_type == AttachmentType.TYPE_ID:
        # data is "<type>-<id>"; type is everything before the first dash
        # (same convention as flow_message._type_id_record_materialized).
        return (a.data or "").split("-", 1)[0] == "prompt"
    return False


async def open_notification_params(notification_id: str) -> "OpenLinkSpec":
    """Deep-link resolver for a notification (``Notification.resolve_open``):
    fetch it from the hub and return the ``action=open`` params for its task."""
    from flow_sdk.server.routes.notify import message_deep_link_params

    data = await HubProxy.try_call("GET", BuiltinEntityType.NOTIFICATION, notification_id)

    meta = data.get("metadata") or {} if data else {}
    # Notification.id is the same as the hub FlowMessage id (set in
    # _save_local_notification), so we use notification_id as fm_id.
    return message_deep_link_params(
        fm_id=notification_id,
        task_id=(meta.get("task_id") or (data or {}).get("task_id") or "").strip(),
        git_origin=(meta.get("git_origin") or (data or {}).get("git_origin")),
        sender_name=(meta.get("sender_name") or (data or {}).get("sender_name") or "").strip(),
        title=(meta.get("task_title") or (data or {}).get("task_title") or "").strip(),
    )
