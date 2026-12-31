"""FlowMessage bundle packing/unpacking.

Bundle format (.flowmsg — a zip file):
  <slug>.flowmsg
  ├── flow_message.json                        (top-level FlowMessage fields; legacy: header.json)
  ├── entities.json                            (portable JSON per involved entity — the metadata axis)
  ├── fs_origins.json                          (optional FSOrigin map)
  ├── git_transfers.json                       (optional git-mode transfer map)
  ├── metadata/<type>-<id>/metadata.json       (optional metadata-only entity copy)
  └── attachment/
      ├── spec-<id>/spec.md                    (frontmatter + content)
      ├── task-<id>/header.json                (task fields)
      ├── conversation-<id>/conversation.jsonl (typed Pointer per line)
      ├── flow_message-<id>/header.json        (FlowMessage fields as dict)
      ├── skill-<id>/.claude/skills/<name>/…   (FS-rooted asset subtree)
      └── agent-<id>/.claude/agents/<name>.md  (FS-rooted asset file)

Entry-dir names are the canonical ``<type>-<id>`` stem (``record_stem``). Bundles
produced before the uname-sigil cleanup used ``<type>-@<id>``; unpack reads both.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Protocol

from flow_sdk.api.api_types.identifier import is_valid_uuid
from flow_sdk.assets.layout import Folder
from flow_sdk.assets.transfer import (
    _attachment_snapshot,
    pack_tree,
    portable_rel_path,
)
from flow_sdk.builtin.flow_message import (
    _NON_MATERIALIZING_TYPE_IDS,
    FILE_VFS_PREFIX,
    PROMPT_FILE_VFS_PREFIX,
    AttachmentType,
    derive_from_hub,
    is_image_filename,
)
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.fs_store.origin.field import ORIGIN_ADAPTER
from flow_sdk.fs_store.record_paths import parse_record_stem, record_stem
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.types import MEMBERSHIP_CONTAINER_TYPES, EntityType
from flow_sdk.utils.archive import is_zip_filename

logger = logging.getLogger(__name__)

_FM_FIELDS = {
    "type",
    "id",
    "text",
    "instruction",
    "shared_context_entities",
    "attachment",
    "sender_id",
    "sender_name",
    "receiver_address",
    "receiver_address_type",
    "conversation_id",
    "kind",
    # Wire-meaningful send-time: the receiver preserves it under
    # remote_reflection, so an unpacked message keeps its original
    # timestamp instead of defaulting to now() (which collapsed the
    # conversation's derived recency to the sync instant).
    "created_date",
    "updated_date",
}

# Task is now a folder-backed asset (``main_subdir="tasks"``), so it packs via
# the ONE generic ``_pack_file_backed_attachment`` (the folder — ``task.md`` +
# inner ``spec.md`` — copied verbatim) and receives via the generic staged →
# install → reindex path, exactly like ``skill``. There is no bespoke task
# packer or ``_TASK_FIELDS`` whitelist anymore. The old sender-local strip
# (``my_process_id`` / ``project_root`` / ``project_id`` / ``project_name``) now
# lives in ``_task_default_body``'s frontmatter whitelist (task_type_info.py):
# those keys are never written to ``task.md``, so the verbatim folder copy can't
# leak them and the receiver still allocates its own ``my_process_id`` (runnable
# received task) and maps its own local project.

if TYPE_CHECKING:
    from flow_sdk.builtin.flow_message import FlowMessage

_TRANSFER_MODE_COPY = "copy"
_TRANSFER_MODE_GIT = "git"
# A share's default: every entry with a usable git origin carries its pointer AND
# its bytes, and each receiver opens it by git when it can, else from the bytes.
_TRANSFER_MODE_BOTH = "both"
_GIT_TRANSFERS_FILE = "git_transfers.json"

# The origin map: ``{"<type>-<id>": <FSOrigin dump>}`` for every git/local-backed
# entry. The transfers file (``git_transfers.json``) is transfer-STRATEGY
# metadata, a separate axis.
_FS_ORIGINS_FILE = "fs_origins.json"
# Message-level sender share options (a small side-manifest, like the origin
# maps). Currently just ``{"create_bookmark": bool}`` — the receiver stamps it
# onto each staged MessageAttachment so install can mint a favorite.
_SHARE_OPTIONS_FILE = "share_options.json"
# The portable entity-JSON envelope map: { "<type>-<id>": <common_json> } for
# every involved entity (attachments + best-effort descendants). ALWAYS embedded,
# independent of transfer mode — the metadata axis. The receiver overlays each
# entry onto its materialized row by id (``apply_entities_overlay``).
_ENTITIES_FILE = "entities.json"
# The top-level FlowMessage envelope, renamed from the legacy ``header.json`` for
# clarity (the message is itself an entity). Readers accept both (legacy bundles).
_FLOW_MESSAGE_FILE = "flow_message.json"
_LEGACY_HEADER_FILE = "header.json"
# DB-record types with their own bespoke per-attachment header serializer +
# receive reconstruction (jsonl merge, snapshot merge, file-rewrite, auto-install
# row overrides). They carry their entity JSON via that path, so they are
# excluded from the ``entities.json`` metadata axis (no double-carry, no overlay
# re-applying their sender-local host ids).
_HEADER_SERIALIZED_TYPES = frozenset(
    {
        "conversation",
        "flow_message",
        "flowpad_diagnosis",
        "remote_worker_session",
    }
)


#: Distinguishes "parsed to null" from "could not be parsed" in _read_json.
_UNREADABLE = object()


def _write_origin_files(root: Path, origins: dict) -> None:
    """Write the origin map to the bundle root — THE wire seam for origins.
    Values are already-dumped FSOrigin dicts and are written through unchanged."""
    if origins:
        _write_json(root / _FS_ORIGINS_FILE, origins)


def _read_origin_map(root: Path) -> dict:
    """The bundle's origin map; ``{}`` when absent or unreadable (the ordinary
    case for a bundle with no git-backed assets)."""
    path = root / _FS_ORIGINS_FILE
    if not path.is_file():
        return {}
    data = _read_json(path, _UNREADABLE)
    if data is _UNREADABLE:
        logger.warning("[bundle] unreadable %s; ignoring", _FS_ORIGINS_FILE)
        return {}
    return data or {}


def _json_default(obj):
    """JSON serializer that converts Enum members to their values."""
    if isinstance(obj, Enum):
        return obj.value
    return str(obj)


class FlowMessageExistsError(Exception):
    """Raised when an attachment entity already exists and overwrite=False."""

    def __init__(self, conflicts: list[dict]):
        self.conflicts = conflicts  # [{"type": ..., "id": ...}]
        super().__init__(f"FlowMessage entities already exist: {conflicts}")


class GitShareOriginError(Exception):
    """Raised when an asset explicitly shared in Git mode has no valid Git origin
    at pack time. Fails the share/upload VISIBLY — never silently falls back to
    copying bytes (the sender selected Git; a copy would misrepresent the share).
    The dialog's preflight blocks ineligible assets up front; this is the pack-time
    backstop for an origin that vanished between preflight and packing."""


@dataclass(frozen=True)
class ReferencePack:
    """A git-reference type's bundle entry (``GitReferenceType.pack_reference``): the
    metadata that rides, and the transportable origin the recipient resolves."""

    metadata: dict
    origin: Any


class GitReferenceType(Protocol):
    """What an entity class implements when its ``TypeInfo`` declares
    ``receive_transfer`` as a git reference (artifact, folder, project).
    The bundle code is generic; these hooks hold what is particular to a type."""

    @classmethod
    async def pack_reference(
        cls, entity_id: str, *, transfer_mode: str, repo_cache: dict | None = None
    ) -> ReferencePack | None:
        """The bundle entry: the metadata that rides and the origin the
        recipient resolves. ``None`` packs no reference — the packer falls
        through to the next family."""

    @classmethod
    async def restore_reference(
        cls,
        entity_id: str,
        metadata: dict,
        origin: Any,
        *,
        overwrite: bool,
        owner_typeid: str | None = None,
        project_root: Path | None = None,
        project_id: str | None = None,
    ) -> bool:
        """Install a staged reference: write the received row, and whatever else
        makes it usable here. ``project_root``/``project_id`` are the receiver's
        project to open it in. ``False`` means it could not be restored."""


def git_reference_cls(entry_type: str) -> type[GitReferenceType] | None:
    """The entity class of a type that travels as a git reference
    (``TypeInfo.receive_transfer``), or ``None``."""
    from flow_sdk.fs_store.schema_registry import RECEIVE_TRANSFER_GIT_REFERENCE, SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entry_type)
    if info is None or info.receive_transfer != RECEIVE_TRANSFER_GIT_REFERENCE:
        return None
    return SchemaRegistry.get_entity_cls(entry_type)


# ---------------------------------------------------------------------------
# pack_bundle
# ---------------------------------------------------------------------------


def _write_top_level_header(flow_message: "FlowMessage", tmp_root: Path) -> None:
    """Serialize the FlowMessage's own fields to ``<root>/header.json``.

    Binary attachments are stored locally as VFS subpaths (FILE: ``data/<name>``,
    PROMPT-with-file: ``prompt/<name>``) but the receiver locates them at
    ``attachment/files/<basename>`` inside the zip — rewrite the ``data``
    field accordingly so both sides agree. Inline-text PROMPT attachments
    (data is the prompt text, not a VFS path) have no file and pass through.
    """
    msg_data = flow_message.model_dump(
        mode="python",
        include=_FM_FIELDS,
        context={"skip_api_serializer": True},
    )
    for att in msg_data.get("attachment", []):
        raw = att.get("data", "")
        if raw.startswith((FILE_VFS_PREFIX, PROMPT_FILE_VFS_PREFIX)):
            att["data"] = f"attachment/files/{Path(raw).name}"
    _write_json(tmp_root / _FLOW_MESSAGE_FILE, msg_data)


def _pack_file_attachment(entry, flow_message: "FlowMessage", attachment_dir: Path) -> None:
    """Copy a binary attachment (FILE or PROMPT-with-file) into ``attachment/files/``.

    The local VFS layout (``data/<name>`` for FILE, ``prompt/<name>`` for
    PROMPT-with-file) tells us whether bytes exist on disk. Inline-text
    PROMPT attachments (no path prefix) are skipped — their text rides on
    header.json. The receiver's ``_rewrite_file_attachments`` re-splits FILE
    vs. PROMPT into ``data/`` / ``prompt/`` based on ``attachment_type``,
    so the zip uses a single ``files/`` dir for both.
    """
    from flow_sdk.storage import get_entity_embedded_storage

    raw = entry.data or ""
    if not raw.startswith((FILE_VFS_PREFIX, PROMPT_FILE_VFS_PREFIX)):
        return
    storage = get_entity_embedded_storage(flow_message.typeid)
    file_path = Path(storage.get_storage_path(raw))
    if not file_path.exists():
        return
    files_dir = attachment_dir / "files"
    files_dir.mkdir(exist_ok=True)
    shutil.copy2(file_path, files_dir / file_path.name)


async def _pack_flowpad_diagnosis_attachment(entry_id: str, attachment_dir: Path) -> None:
    """Write ``attachment/flowpad_diagnosis-@<id>/header.json`` (the recorded
    diagnosis fields).

    Metadata-only entity (no backing source file), so the header IS the record:
    the receiver re-materializes the row via ``.save()`` — the same create-or-
    fill-merge contract as TASK / CLAUDE_SESSION. Without this the forwarded
    diagnosis never transfers, the receiver can't materialize it, and their
    ``body_downloaded`` (hence the Download button) never clears.

    The environment snapshot (``reported_by`` / ``occurred_at`` / ``os`` /
    ``app_version``) is part of the header because the receiver cannot recompute
    it — their machine's OS and version describe the helper, not the reporter.
    ``occurred_at`` is carried instead of ``created_date`` for the same reason:
    the install stamps ``created_date`` locally."""
    from flow_sdk.builtin.flowpad_diagnosis import FlowpadDiagnosis

    diag = await FlowpadDiagnosis.get_one({"id": entry_id})
    if not diag:
        return
    diag_dir = attachment_dir / _entry_key(EntityType.FLOWPAD_DIAGNOSIS.value, entry_id)
    diag_dir.mkdir(parents=True, exist_ok=True)
    diag_data = diag.model_dump(
        mode="python",
        include={
            "id",
            "type",
            "name",
            "title",
            "symptoms",
            "rca",
            "fix",
            "summary",
            "user_report",
            "reported_by",
            "occurred_at",
            "os",
            "app_version",
        },
        context={"skip_api_serializer": True},
    )
    _write_json(diag_dir / "header.json", diag_data)


async def _pack_remote_worker_session_attachment(entry_id: str, attachment_dir: Path) -> None:
    """Write ``attachment/remote_worker_session-@<id>/header.json`` — the
    live-session snapshot.

    Metadata-only entity: the header IS the record, re-materialized on the
    receiver via ``RemoteWorkerSession.apply_snapshot`` (guest adopts
    host-authoritative fields by activity clock; a host row is never
    regressed). Serialized at pack/upload time, so every session message —
    prompts, PromptCompletion replies, SESSION_EVENT lines — ships the session's
    state as of that turn for free. ``host_process_id`` / ``project_id`` are
    host-local (path-leaking) and never travel — the include list is
    ``RemoteWorkerSession.SNAPSHOT_FIELDS``."""
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession

    rws = await RemoteWorkerSession.get_one({"id": entry_id})
    if not rws:
        return
    rws_dir = attachment_dir / _entry_key(EntityType.REMOTE_WORKER_SESSION.value, entry_id)
    rws_dir.mkdir(parents=True, exist_ok=True)
    rws_data = rws.model_dump(
        mode="python",
        include=set(RemoteWorkerSession.SNAPSHOT_FIELDS),
        context={"skip_api_serializer": True},
    )
    _write_json(rws_dir / "header.json", rws_data)


async def _pack_conversation_attachment(
    entry_id: str,
    flow_message: "FlowMessage",
    attachment_dir: Path,
) -> None:
    """Write ``attachment/conversation-@<id>/`` (jsonl + remote-project header)
    plus the current FlowMessage's own entry.

    Only the *current* FlowMessage is packed — prior messages already reached
    the receiver in earlier bundles, and re-shipping them risks reverting
    the receiver's local replies that haven't yet round-tripped.
    """
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.project import Project

    conv = await Conversation.get_one({"id": entry_id})
    if not conv or not conv.data_path:
        return
    jsonl_path = Path(conv.data_path)
    if not jsonl_path.exists():
        return

    conv_dir = attachment_dir / _entry_key("conversation", entry_id)
    conv_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(jsonl_path, conv_dir / "conversation.jsonl")

    # Header carries the conversation's remote provenance from the receiver's
    # POV: the sender's local ``project_id`` and a snapshot of that Project's
    # name. Receiver stores them as ``remote_project_id`` /
    # ``remote_project_name`` to drive the per-machine remote→local mapping
    # table.
    sender_project_id = conv.project_id or None
    sender_project_name = None
    if sender_project_id:
        proj = await Project.get_one({"id": sender_project_id})
        if proj is not None:
            sender_project_name = proj.name or None
    conv_header = {
        "type": "conversation",
        "id": conv.id,
        "project_id": sender_project_id,
        "project_name": sender_project_name,
        # members drive the reply-recipient resolver on the receiver side
        # (see _resolve_reply_recipient_email): when there's no Task, the reply
        # routes to the member whose email isn't the local user's.
        "members": list(conv.members or []),
        # User-set display title (NewConversationDialog autofill). Receiver
        # stores it on the local Conversation so both sides render the same row.
        "title": (conv.title or None),
    }
    _write_json(conv_dir / "header.json", conv_header)
    await _pack_flow_message_entry(flow_message.id, attachment_dir)


async def _pack_attachment_entry(
    entry,
    flow_message: "FlowMessage",
    attachment_dir: Path,
    origins: dict | None = None,
    repo_cache: dict | None = None,
    transfers: dict | None = None,
    transfer_mode: str = _TRANSFER_MODE_COPY,
    *,
    mirror_repo_layout: bool = True,
) -> None:
    """Dispatch a single attachment entry to the correct FAMILY packer.

    Three families, not per-type instances:
      - native file (FILE/PROMPT bytes) → ``_pack_file_attachment``.
      - DB-record (no on-disk asset_ref: task/conversation/flow_message/
        claude_session/flowpad_diagnosis) → their header.json serializers.
      - file-backed asset (``TypeInfo.main_subdir is not None``: skill, agent,
        workflow, chart, spec, prompt, markdown, plan, command, rule) →
        the ONE generic ``_pack_file_backed_attachment``.
    URL attachments have no bytes to bundle — silently skipped.
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    if entry.attachment_type in (AttachmentType.FILE, AttachmentType.PROMPT):
        _pack_file_attachment(entry, flow_message, attachment_dir)
        return
    if entry.attachment_type != AttachmentType.TYPE_ID:
        return
    tid = TypeId(entry.data)
    entry_type, entry_id = tid.type, tid.id
    if not entry_type or not entry_id:
        return
    if entry_type == BuiltinEntityType.CONVERSATION.value:
        await _pack_conversation_attachment(entry_id, flow_message, attachment_dir)
    elif entry_type == BuiltinEntityType.FLOW_MESSAGE.value:
        await _pack_flow_message_entry(entry_id, attachment_dir)
    elif entry_type == EntityType.FLOWPAD_DIAGNOSIS.value:
        await _pack_flowpad_diagnosis_attachment(entry_id, attachment_dir)
    elif entry_type == EntityType.REMOTE_WORKER_SESSION.value:
        await _pack_remote_worker_session_attachment(entry_id, attachment_dir)
    else:
        if transfer_mode == _TRANSFER_MODE_BOTH and await _pack_both_reference_attachment(
            entry_type, entry_id, attachment_dir, origins, repo_cache, transfers
        ):
            return
        if await _pack_git_reference_attachment(
            entry_type,
            entry_id,
            attachment_dir,
            origins,
            repo_cache,
            transfers,
            _TRANSFER_MODE_COPY if transfer_mode == _TRANSFER_MODE_BOTH else transfer_mode,
        ):
            return
        if await _pack_webapp_artifact_attachment(
            entry_type,
            entry_id,
            attachment_dir,
            transfers,
            _TRANSFER_MODE_COPY if transfer_mode == _TRANSFER_MODE_BOTH else transfer_mode,
        ):
            return
        info = SchemaRegistry.get(entry_type)
        if info is not None and getattr(info, "main_subdir", None) is not None:
            await _pack_file_backed_attachment(
                entry_type,
                entry_id,
                attachment_dir,
                origins,
                repo_cache,
                transfers=transfers,
                transfer_mode=transfer_mode,
                mirror_repo_layout=mirror_repo_layout,
            )


# ---------------------------------------------------------------------------
# File-backed asset packing — ONE family handler for skill, agent, workflow,
# chart, spec, prompt, markdown, plan, command, rule (any type whose
# TypeInfo declares ``main_subdir``). The canonical record is the on-disk
# asset_ref (a file or a folder); pack copies it verbatim under the bundle at
# ``attachment/<type>-@<id>/<main_subdir>/<leaf>`` so the in-bundle relpath
# equals what the receiver's ``compute_asset_ref(project_root, ent)`` produces.
# No per-type code — layout/main_file all come from TypeInfo.
# ---------------------------------------------------------------------------


async def _resolve_file_backed_source(entry_type: str, entry_id: str):
    """Return ``(info, entity, src_root)`` for a file-backed asset, or None.

    ``src_root`` is the on-disk subtree to ship: for a folder type it's the
    folder (the asset_ref itself, or its parent for spec-style where asset_ref
    is the inner main_file); for a file type it's the file. None when the type
    isn't file-backed or the entity/asset can't be located on disk.
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entry_type)
    if info is None or getattr(info, "main_subdir", None) is None:
        return None
    cls = SchemaRegistry.get_entity_cls(entry_type)
    if cls is None:
        return None
    ent = await cls.get_one({"id": entry_id})
    if ent is None:
        return None
    ar = getattr(ent, "asset_ref", None)
    if not isinstance(ar, str) or not ar:
        return (info, ent, None)  # no on-disk source — caller may render a body
    ar_path = Path(ar)
    if not ar_path.exists():
        return (info, ent, None)
    src_root = info.storage_root_for(ar_path)  # the folder for a folder type, the file otherwise
    return (info, ent, src_root)


async def attachments_that_would_ship_nothing(typeids) -> list[tuple["TypeId", str]]:
    """The TYPE_ID refs the receiver will REQUIRE in the bundle but the packer would ship nothing for.

    The receiver's probe (``_type_id_attachment_present``) treats every TYPE_ID attachment outside
    ``_NON_MATERIALIZING_TYPE_IDS`` as something the bundle must carry. For a file-backed type
    whose row or file is gone, ``_pack_file_backed_attachment`` writes nothing and says nothing —
    the sender sees success, the hub marks the body ready, and every recipient downloads a bundle
    that cannot be complete. This answers, BEFORE the message exists, which refs would do that,
    as ``(typeid, reason)`` pairs; an empty list means everything ships.

    It mirrors the two silent returns of ``_pack_file_backed_attachment`` — no resolvable row, and
    a row with neither a file nor anything renderable — and only for the types that packer
    actually owns: the git-reference types and artifacts have their own packers, and the types
    the receiver never expects are not a gap. ``test_send_session_with_missing_transcript`` pins the
    pairing, so the two cannot drift apart unnoticed.
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    gaps: list[tuple[TypeId, str]] = []
    for tid in typeids:
        if tid.type in _NON_MATERIALIZING_TYPE_IDS or tid.type == EntityType.ARTIFACT.value:
            continue
        info = SchemaRegistry.get(tid.type)
        if info is None or getattr(info, "main_subdir", None) is None or getattr(info, "receive_transfer", None):
            continue
        resolved = await _resolve_file_backed_source(tid.type, tid.id)
        if resolved is None:
            gaps.append((tid, "there is no local record of it"))
            continue
        info, ent, src_root = resolved
        if src_root is None and info.serializer().render(ent, info) is None:
            gaps.append((tid, "its file is not on this machine"))
    return gaps


async def attachments_holding_gitignored(typeids) -> list[tuple["TypeId", list[str]]]:
    """The TYPE_ID refs whose bytes, packed as a COPY, would carry files git excludes — with those files.

    A file kept out of git (a data source's local copy, an ``.env.local``, a gitignored dataset's rows)
    is often private; a copy-mode bundle packs the asset folder whole, so sharing it would carry them.
    This answers BEFORE the message exists, so the sender is warned and chooses — the send itself still
    packs everything once they do. Paths are relative to the asset, ``.`` for an asset that is itself
    excluded. A git-mode share sends a reference, never the working tree, so it is not asked."""
    from flow_sdk.assets.transfer import is_pack_cruft  # noqa: PLC0415
    from flow_sdk.utils.git_ignore import IGNORED, ignore_status, ignored_under  # noqa: PLC0415

    found: list[tuple[TypeId, list[str]]] = []
    for tid in typeids:
        if tid.type in _NON_MATERIALIZING_TYPE_IDS:
            continue
        root = await _local_copy_root(tid)
        if root is None:
            continue
        if root.is_dir():
            hits = await asyncio.to_thread(ignored_under, root)
            rel = sorted("." if h == root.resolve() else h.relative_to(root.resolve()).as_posix() for h in hits)
            # What the packer drops anyway (``.venv``, ``node_modules``…) is not shared, so not asked about.
            rel = [r for r in rel if r == "." or not is_pack_cruft(r)]
        else:
            rel = ["."] if await asyncio.to_thread(ignore_status, root) == IGNORED else []
        if rel:
            found.append((tid, rel))
    return found


def gitignored_payload(found) -> list[dict]:
    """The wire shape of ``attachments_holding_gitignored`` — the share preflight's and the refusal's."""
    return [{"type_id": str(tid), "paths": paths} for tid, paths in found]


async def refuse_gitignored(typeids):
    """The ONE refusal of a copy that would carry git-excluded files (``share_has_gitignored``, 409, with the
    list), or None when nothing would. The sender sends again with ``include_gitignored`` to share them."""
    from flow_sdk.responses.response import ApiFailResponse  # noqa: PLC0415

    held = await attachments_holding_gitignored(typeids)
    if not held:
        return None
    names = "; ".join(f"{tid} ({', '.join(paths)})" for tid, paths in held)
    return ApiFailResponse(
        message=f"Not sent yet: {names} holds files git excludes, which may be private. "
        "Send again with include_gitignored to share them anyway.",
        status_code=409,
        data={"code": "share_has_gitignored", "gitignored": gitignored_payload(held)},
    )


async def _local_copy_root(tid: "TypeId") -> "Path | None":
    """What a copy-mode share of ``tid`` packs from this machine: a file-backed asset's tree, or a
    local folder artifact's folder. None when nothing on disk would be copied."""
    if tid.type == EntityType.ARTIFACT.value:
        from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415

        ent = await Artifact.get_one({"id": tid.id})
        origin = getattr(ent, "origin", None) if ent is not None else None
        if getattr(origin, "kind", None) != "local":
            return None
        src = Path(str(origin.base)) / str(origin.rel_path or ".")
        return src if src.is_dir() else None
    resolved = await _resolve_file_backed_source(tid.type, tid.id)
    return resolved[2] if resolved is not None else None


def _entry_key(entry_type: str, entry_id: str) -> str:
    # Canonical self-describing bundle-arc token: <type>-<id> (no uname @).
    return record_stem(entry_type, entry_id)


def _read_file_backed_metadata(entry_type: str, entry_id: str, ent) -> dict:
    """Return the sender's FSRecord metadata payload for a file-backed entity."""
    from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415

    try:
        record = FSRecord.load(entry_type, entry_id)
        return record.meta_dict()
    except Exception:
        payload = {"type": entry_type, "id": entry_id}
        metadata_payload = getattr(ent, "metadata_payload", None)
        if callable(metadata_payload):
            try:
                payload.update(metadata_payload())
            except Exception:
                pass
        asset_ref = getattr(ent, "asset_ref", None)
        if asset_ref:
            payload["asset_ref"] = str(asset_ref)
        return payload


def _write_git_transfer_metadata(
    tmp_root: Path,
    entry_type: str,
    entry_id: str,
    ent,
) -> str:
    """Write the sender metadata.json copy for a git-mode file-backed entity."""
    key = _entry_key(entry_type, entry_id)
    rel = PurePosixPath("metadata") / key / "metadata.json"
    dest = tmp_root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    _write_json(dest, _read_file_backed_metadata(entry_type, entry_id, ent))
    return rel.as_posix()


def graph_entity_metadata(entry_type: str, entry_id: str, ent, strip: tuple[str, ...] = ()) -> dict:
    """Return the sender's graph entity payload for metadata-only git transfer.

    ``strip`` removes machine-local fields that must not travel (e.g. a
    Folder's resolved local ``path`` — the receiver derives its own).
    """
    payload = ent.model_dump(
        mode="python",
        context={"skip_api_serializer": True},
    )
    payload.pop("expand", None)
    for field in strip:
        payload.pop(field, None)
    payload["type"] = entry_type
    payload["id"] = entry_id
    return payload


def _write_reference_metadata(tmp_root: Path, entry_type: str, entry_id: str, payload: dict) -> str:
    """Write a git reference's metadata file; returns its bundle-relative path."""
    rel = PurePosixPath("metadata") / _entry_key(entry_type, entry_id) / "metadata.json"
    dest = tmp_root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    _write_json(dest, payload)
    return rel.as_posix()


def _write_graph_git_transfer_metadata(
    tmp_root: Path,
    entry_type: str,
    entry_id: str,
    ent,
) -> str:
    return _write_reference_metadata(tmp_root, entry_type, entry_id, graph_entity_metadata(entry_type, entry_id, ent))


async def resolve_git_reference_origin(ent, stored, repo_cache: dict | None):
    """The GitOrigin to ship for a graph entity: ``stored`` if usable, else a
    LIVE probe of the entity's local ``path``.

    The stored origin goes stale — a directory git-init'd (or given a remote)
    after the entity was minted still carries whatever it had then, and a Folder
    keeps a non-transportable LocalOrigin forever. Preflight probes live, so
    packing must too or the two contradict each other on the same asset. Returns
    None when neither yields a transportable origin; the CALLER owns what that
    means (a folder must fail closed, an artifact falls through to a byte copy).
    """
    from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415

    if stored is not None and getattr(stored, "transportable", False):
        return stored
    path = getattr(ent, "path", None)
    if not path and callable(getattr(ent, "local_origin_path", None)):
        # An artifact keeps no path of its own; its LOCAL origin is where it is.
        path = ent.local_origin_path()
    if not path:
        return None
    live = await asyncio.to_thread(GitOrigin.for_asset_path, str(path), repo_cache)
    return live if live is not None and getattr(live, "transportable", False) else None


async def _pack_git_reference_attachment(
    entry_type: str,
    entry_id: str,
    attachment_dir: Path,
    origins: dict | None,
    repo_cache: dict | None,
    transfers: dict | None,
    transfer_mode: str,
) -> bool:
    """Pack an entity whose data is expected to arrive through git.

    Applies to the types that declare ``TypeInfo.receive_transfer`` as a git
    reference: their metadata and GitOrigin ride — zero repository bytes, and
    nothing is cloned at pack time. The type's ``pack_reference`` hook decides
    whether it packs in this transfer mode and what metadata rides; ``False``
    falls through to the next family.
    """
    if transfers is None:
        return False
    cls = git_reference_cls(entry_type)
    if cls is None:
        return False
    packed = await cls.pack_reference(entry_id, transfer_mode=transfer_mode, repo_cache=repo_cache)
    if packed is None:
        return False

    key = _entry_key(entry_type, entry_id)
    if origins is not None:
        origins[key] = packed.origin.model_dump(mode="python")
    metadata_path = _write_reference_metadata(attachment_dir.parent, entry_type, entry_id, packed.metadata)
    transfers[key] = {
        "transfer_mode": _TRANSFER_MODE_GIT,
        "metadata_path": metadata_path,
        "entity_mode": "metadata",
    }
    return True


async def _pack_both_reference_attachment(
    entry_type: str,
    entry_id: str,
    attachment_dir: Path,
    origins: dict | None,
    repo_cache: dict | None,
    transfers: dict | None,
) -> bool:
    """``both`` for a git-reference type: its git pointer, plus — for an artifact
    whose bytes can ride (a shared file, a webapp folder) — those bytes, under ONE
    transfers entry marked ``both``. A reference with no bytes to carry (a folder,
    a project) stays a plain git reference. False when it has no git origin, so
    the caller falls through to the copy carriers."""
    if not await _pack_git_reference_attachment(
        entry_type, entry_id, attachment_dir, origins, repo_cache, transfers, _TRANSFER_MODE_GIT
    ):
        return False
    key = _entry_key(entry_type, entry_id)
    git_entry = transfers[key]
    if await _pack_webapp_artifact_attachment(entry_type, entry_id, attachment_dir, transfers, _TRANSFER_MODE_COPY):
        transfers[key] = {
            **transfers[key],
            "metadata_path": git_entry["metadata_path"],
            "transfer_mode": _TRANSFER_MODE_BOTH,
        }
    else:
        transfers[key] = git_entry
    return True


async def _pack_webapp_artifact_attachment(
    entry_type: str,
    entry_id: str,
    attachment_dir: Path,
    transfers: dict | None,
    transfer_mode: str,
) -> bool:
    """Copy-mode carrier for a local ``artifact``: a webapp folder, or one shared file.

    ``artifact`` is a graph entity (no ``main_subdir``, no walker), so the
    file-backed packer never handles it and the git-reference packer only fires in
    git mode. A Claude-Design-handoff app (a real local folder, not pushed
    anywhere) must ship its BYTES so the receiver can serve it with no clone: the
    folder is copied under ``attachment/<key>/webapps/<slug>/`` and the artifact
    declaration is written as ``metadata/<key>/metadata.json``, recorded in
    ``git_transfers.json`` with ``transfer_mode="copy"`` so the staging loop picks
    it up. The receiver mirrors the folder into the target project and materializes
    the row pointing ``path`` at the served folder (see
    ``_restore_webapp_artifact_entry``). Returns True when it handled the entry.

    A shared FILE (``SHARED_FILE_KIND``: a page, doc, image or video shared as
    itself) rides the same way as ``shared/<id>/<name>``, marked ``single_file`` so the
    receiver may keep it in their own folder rather than a project.
    """
    if transfer_mode != _TRANSFER_MODE_COPY or transfers is None:
        return False
    if entry_type != EntityType.ARTIFACT.value:
        return False

    from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415

    ent = await Artifact.get_one({"id": entry_id})
    if ent is None:
        return False
    origin = getattr(ent, "origin", None)
    if getattr(origin, "kind", None) != "local":
        return False
    src = Path(str(origin.base)) / str(origin.rel_path or ".")
    if src.is_file():
        from flow_sdk.builtin.artifact import SHARED_FILE_KIND  # noqa: PLC0415

        if getattr(ent, "kind", None) != SHARED_FILE_KIND:
            return False
        # One folder per shared file: two different files named index.html must not collide.
        slug, bytes_rel, single_file = src.name, f"shared/{entry_id}/{src.name}", True
    elif src.is_dir():
        slug = _safe_entity_name(ent)
        bytes_rel, single_file = f"webapps/{slug}", False
    else:
        return False  # only a folder or a shared file rides as bytes; nothing to serve otherwise

    key = _entry_key(entry_type, entry_id)
    dest = attachment_dir / key / bytes_rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if single_file:
        await asyncio.to_thread(shutil.copy2, src, dest)  # an image or video can be large
    else:
        pack_tree(src, dest, type_name=entry_type)
    transfers[key] = {
        "transfer_mode": _TRANSFER_MODE_COPY,
        "metadata_path": _write_graph_git_transfer_metadata(attachment_dir.parent, entry_type, entry_id, ent),
        "entity_mode": "metadata",
        "slug": slug,
        "bytes_rel": bytes_rel,
        **({"single_file": True} if single_file else {}),
    }
    return True


async def _pack_file_backed_attachment(
    entry_type: str,
    entry_id: str,
    attachment_dir: Path,
    origins: dict | None = None,
    repo_cache: dict | None = None,
    *,
    transfers: dict | None = None,
    transfer_mode: str = _TRANSFER_MODE_COPY,
    mirror_repo_layout: bool = True,
) -> None:
    """Copy a file-backed asset's on-disk subtree into the bundle.

    ``mirror_repo_layout=False`` (an offline export) ignores the sender's repo
    entirely: no origin, always the portable path (``portable_rel_path``). A file handed to a
    stranger has no shared checkout to mirror, and keying by the sender's
    repo-relative path would nest the asset under that repo's folders on the
    receiver (a shipped asset landed at ``flow_sdk/system_projects/…``).

    Bundle layout: ``attachment/<type>-@<id>/<in_bundle_rel>/…`` where
    ``in_bundle_rel`` is the asset's repo-relative ``rel_path`` when the asset
    lives inside a git repo (a ``GitOrigin`` is then recorded in ``origins``),
    else the portable ``portable_rel_path`` — ``<main_subdir>/<leaf>``, kept nested
    under its enclosing repo asset when it lives inside one. Keying by ``rel_path`` lets the
    receiver mirror the sender's repo layout via the anchor-free restore. The
    leaf name and every capsule byte are preserved from an existing source.

    Build/environment cruft — plus anything the type declares as
    ``pack_exclude`` — is filtered via ``_pack_ignore`` (deep ``.venv``/cache
    trees blow past Windows MAX_PATH on extractall).
    """
    # A TASK chip is a record-carrier (its folder is task.md bookkeeping), not
    # a git-shareable asset. In a git-mode message — the assignment message
    # mixes a member-task chip with origin-only folder chips — the task must
    # ship as BYTES: the receiver has no clone of the sender's repos, and the
    # fail-closed origin guard below would otherwise kill the whole bundle for
    # tasks living outside any repo (e.g. ~/tasks).
    if transfer_mode in (_TRANSFER_MODE_GIT, _TRANSFER_MODE_BOTH) and entry_type == BuiltinEntityType.TASK.value:
        transfer_mode = _TRANSFER_MODE_COPY
    from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415

    resolved = await _resolve_file_backed_source(entry_type, entry_id)
    if resolved is None:
        return
    info, ent, src_root = resolved
    entry_root = attachment_dir / _entry_key(entry_type, entry_id)
    subdir = entry_root / info.main_subdir

    # Git provenance + placement: when the on-disk asset lives inside a repo,
    # record a GitOrigin and store the subtree keyed by its repo-relative path so
    # the receiver mirrors the sender's layout (else canonical main_subdir/leaf).
    # ``for_asset_path`` runs blocking git subprocesses — keep them off the loop.
    origin = (
        await asyncio.to_thread(GitOrigin.for_asset_path, str(src_root), repo_cache)
        if src_root is not None and mirror_repo_layout
        else None
    )
    if origin is not None and origins is not None:
        origins[_entry_key(entry_type, entry_id)] = origin.model_dump(mode="python")

    # Fail closed: Git mode was explicitly selected but this on-disk asset has no
    # valid Git origin. Never fall through to the copy path below (that would ship
    # bytes under a Git share). Structural / no-source entries (src_root is None)
    # are not Git-shareable assets and are handled by the render path.
    if transfer_mode == _TRANSFER_MODE_GIT and src_root is not None and origin is None:
        raise GitShareOriginError(
            f"{_entry_key(entry_type, entry_id)} was shared with Git but is not in a "
            f"Git repository with a usable origin — turn Git sharing off for this asset."
        )

    if transfer_mode == _TRANSFER_MODE_GIT and origin is not None and src_root is not None and transfers is not None:
        key = _entry_key(entry_type, entry_id)
        metadata_path = _write_git_transfer_metadata(
            attachment_dir.parent,
            entry_type,
            entry_id,
            ent,
        )
        transfers[key] = {
            "transfer_mode": _TRANSFER_MODE_GIT,
            "metadata_path": metadata_path,
        }
        return

    if transfer_mode == _TRANSFER_MODE_BOTH and origin is not None and src_root is not None and transfers is not None:
        # The pointer rides beside the bytes packed below.
        transfers[_entry_key(entry_type, entry_id)] = {
            "transfer_mode": _TRANSFER_MODE_BOTH,
            "metadata_path": _write_git_transfer_metadata(attachment_dir.parent, entry_type, entry_id, ent),
        }

    if src_root is None:
        # No on-disk source — render the main doc through the type's serializer
        # (covers a DB-backed spec/prompt/markdown whose file was never written).
        text = info.serializer().render(ent, info)
        if text is None:
            return  # nothing renderable to ship
        from flow_sdk.assets.transfer import materialize_rendered_asset

        materialize_rendered_asset(info, subdir, _safe_entity_name(ent), text, TypeId(type=entry_type, id=entry_id))
        return

    # Origin present → key by repo-relative path (mirror sender layout); else the
    # portable <main_subdir>/<leaf> — kept nested under its enclosing asset when
    # it lives inside one. The restore is anchor-free, so the in-bundle relpath
    # IS the receiver's placement relpath under the project root.
    dest = entry_root / PurePosixPath(origin.rel_path if origin is not None else portable_rel_path(src_root, info))
    dest.parent.mkdir(parents=True, exist_ok=True)
    pack_tree(src_root, dest, type_name=entry_type)


def _safe_entity_name(entity) -> str:
    """Filesystem-safe leaf name from an entity's name/title (fallback path)."""
    raw = getattr(entity, "name", None) or getattr(entity, "title", None) or getattr(entity, "id", "asset")
    from flow_sdk.assets.transfer import portable_asset_name

    return portable_asset_name(str(raw))


def _restore_file_backed_entry(
    entry_dir: Path,
    project_root: Path,
    overwrite: bool,
    *,
    placed: list[Path] | None = None,
    kept: list[Path] | None = None,
) -> bool:
    from flow_sdk.assets.transfer import AssetTransferConflict, restore_tree

    try:
        return restore_tree(entry_dir, project_root, overwrite=overwrite, placed=placed, kept=kept)
    except AssetTransferConflict as exc:
        raise FlowMessageExistsError(exc.conflicts) from exc


async def _reindex_root(root: Path, record_type, *, types=None, project_id: str | None = None) -> None:
    """Drive ``FSIndexer.index(force=True)`` over a single restored ``root``.

    ``build_default_indexer()`` for the full function registry; the root is
    overridden per-call so we never walk the user's real home dir. ``record_type``
    selects which walkers fire: ``USER_HOME_FOLDER`` for FS-rooted assets
    (``.claude/…``), ``REAL_PROJECT_CWD`` for project-scoped types (``specs/…``).
    ``types`` optionally scopes the materialized set. ``project_id`` is stamped
    onto the root ref so installed rows inherit the chosen project (without
    this every materialized row would land projectless).
    """
    from flow_sdk.fs_store.fs_ref import FSRef
    from flow_sdk.fs_store.indexer import IndexerOptions
    from flow_sdk.fs_store.indexer.builtin import build_default_indexer
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

    # Scope follows the root's ``record_type`` — the FSRef provenance convention
    # (docs/fs-ref.md): USER_HOME_FOLDER → user, REAL_PROJECT_CWD/CWD_ROOT →
    # project, SYSTEM_ROOT → system. This used to hardcode "user", so an
    # install INTO a project walked under a user-scoped root and every row
    # landed scope='user' with project_id set — which project-scoped views
    # (scope in {project, system}) filter out, hiding the asset in the very
    # project it was installed into.
    scope = {
        RecordType.USER_HOME_FOLDER: "user",
        RecordType.REAL_PROJECT_CWD: "project",
        RecordType.CWD_ROOT: "project",
        RecordType.SYSTEM_ROOT: "system",
    }.get(record_type, "user")

    indexer = build_default_indexer()
    await indexer.index(
        IndexerOptions(
            roots=(FSRef(root, record_type=record_type, scope=scope, project_id=project_id),),
            types=types,
            force=True,
            verbose=False,
            # A received asset arrives at a new path carrying the SENDER's id in
            # its capsule — that's an intentional same-id install, NOT a local
            # copy to re-key. Exempt it from dedup-on-adopt (belt-and-suspenders
            # on top of the structural exemption: the sender's local path doesn't
            # exist on the receiver, so it already classifies as a move).
            dedup_on_adopt=False,
        )
    )


async def _reindex_received_assets(project_root: Path, types, *, project_id: str | None = None) -> None:
    """Reindex the project after received file-backed assets were copied in.

    One project-cwd walk scoped to the received types materializes every row
    from its real file (idempotent + body-aware). ``REAL_PROJECT_CWD`` reaches
    all file-backed families; markdown is reached via the FOLDER walker, kept by
    the type-gating since FOLDER → MARKDOWN. ``project_id`` (the conversation's
    owning project) is threaded onto the root ref so received rows are stamped
    with it instead of landing projectless.
    """
    from flow_sdk.fs_store.record_types import RecordType

    await _reindex_root(project_root, RecordType.REAL_PROJECT_CWD, types=tuple(types) or None, project_id=project_id)


async def _reindex_git_origin_scopes(
    project_root: Path,
    received_entries: "set[tuple[str, str]]",
    origins_map: dict,
    *,
    project_id: str | None = None,
) -> None:
    """Reindex each git-origin asset at its repo-relative SCOPE.

    A git-origin asset is placed at ``project_root/<rel_path>`` (mirroring the
    sender's repo layout), which may be NESTED below the project root (e.g.
    ``tools/kit/.claude/skills/foo``). The project-root walk doesn't materialize
    it: the walker IS recursive, but the received reindex prunes ignored ancestor
    directories (``.gitignore`` / the hardcoded ``_WALK_IGNORED`` basenames), and
    force-include only protects paths *under* a ``.claude`` ancestor — not the
    prefix *above* it. So a denied/ignored intermediate dir stops the descent
    before the nested ``.claude`` is reached. Re-rooting the walk at the asset's
    own scope (``project_root`` joined with the rel_path prefix BEFORE
    ``main_subdir``) starts below any pruned ancestor, so the entity (hence the
    git_origin stamp) materializes. A canonical/top-level placement has no prefix
    and is already covered by the project-root walk.
    """
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    scopes: dict[Path, set] = {}
    for entry_type, entry_id in received_entries:
        raw = origins_map.get(_entry_key(entry_type, entry_id))
        if not raw:
            continue
        rel = str(raw.get("rel_path") or "")
        info = SchemaRegistry.get(entry_type)
        scope = _git_origin_index_scope(project_root, rel, info)
        if scope == project_root:
            continue  # canonical/top-level — the project-root walk already covers it
        try:
            scopes.setdefault(scope, set()).add(RecordType(entry_type))
        except ValueError:
            continue
    for scope, types in scopes.items():
        if scope.is_dir():
            await _reindex_root(scope, RecordType.REAL_PROJECT_CWD, types=tuple(types), project_id=project_id)


@dataclass(frozen=True)
class ReceivedAsset:
    """One just-copied file-backed attachment awaiting indexing.

    Carries everything ``index_attachments`` needs per item so the single entry
    point can serve both the interactive install (one item) and any batch
    reception path. ``record_type is None`` ⇒ bytes were copied but there is no
    walker (a raw non-markdown file) — copy-only, no walk. ``git_origin`` set ⇒
    the asset lives at a repo-relative nested scope and its provenance is stamped.
    """

    root: Path
    scope: str  # AttachmentScope value ("user" | "project")
    asset_type: str
    asset_id: str
    entry_key: str
    record_type: object | None = None
    origin: dict | None = None
    # The files the copy just placed under ``root`` — what a single-file asset
    # is indexed by, instead of a walk.
    files: tuple[Path, ...] = ()


async def _index_received_files(files, asset_type: str, *, project_id: str | None) -> bool:
    """Index a just-installed single-file asset by its own path(s); True when a
    row was synced (the caller then skips the project walk)."""
    from flow_sdk.fs_store.resolve import NotAnAsset, index_one, resolve_asset  # noqa: PLC0415

    indexed = False
    for path in files:
        try:
            resolved = await resolve_asset(path, write=True, type_name=asset_type)
        except NotAnAsset:
            continue
        if await index_one(resolved, notify=True, scope="project", project_id=project_id) is not None:
            indexed = True
    return indexed


async def index_attachments(attachments: "list[ReceivedAsset]", *, project_id: str | None, owner) -> None:
    """Index a batch of just-copied file-backed attachments — the single reception
    indexer.

    Consolidates the per-attachment reindex block that used to live inline in
    ``handle_attachment_install``: the copy-scope walk (project → ``REAL_PROJECT_CWD``
    via ``_reindex_received_assets``; user → ``USER_HOME_FOLDER`` via
    ``_reindex_root``, now threading ``project_id`` uniformly), the git-origin
    nested-scope re-walk, and the git-origin stamping. It preserves the three
    "don't index here" cases by construction: raw non-markdown files arrive with
    ``record_type=None`` (copy-only); git-**transfer** and git-**reference**
    attachments index via their own restore path and are never passed in.
    """
    from flow_sdk.builtin.message_attachment import AttachmentScope  # noqa: PLC0415
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    # A repo asset's nested children (of any repo type) ride inside its folder as
    # bytes; widen the reindex to every repo type so the recursive
    # ``agentic-assets`` walker materializes the WHOLE subtree, not just the top
    # asset's type. Non-repo assets keep the tight scope. The widened tuple is
    # constant across items, so build it (and the membership set) once.
    repo_types = set(SchemaRegistry.get_repo_types())
    repo_reindex_types = tuple(RecordType(t) for t in repo_types)

    for item in attachments:
        if item.record_type is not None:
            types = repo_reindex_types if str(item.asset_type) in repo_types else (item.record_type,)
            # A single-file project asset (a ``File`` shape) is indexed by its
            # own installed path: a whole-root walk held the DB writer 16–18 s
            # per message, and re-rooting the walk at the family folder found
            # nothing (walkers look for ``<root>/<main_subdir>`` under the root
            # they are handed). Folder assets and user-scope placements keep the
            # wide walk — their nested children live outside one family folder.
            # The shape is the test, not the legacy ``main_file`` (None for all).
            info = SchemaRegistry.get(item.asset_type)
            single_file = info is not None and not isinstance(info.shape, Folder)
            if item.scope == AttachmentScope.PROJECT.value:
                if not (
                    single_file and await _index_received_files(item.files, item.asset_type, project_id=project_id)
                ):
                    await _reindex_received_assets(item.root, types, project_id=project_id)
            else:
                await _reindex_root(item.root, RecordType.USER_HOME_FOLDER, types=types, project_id=project_id)
        if item.origin:
            origins = {item.entry_key: item.origin}
            entries = {(item.asset_type, item.asset_id)}
            if item.scope == AttachmentScope.PROJECT.value:
                await _reindex_git_origin_scopes(item.root, entries, origins, project_id=project_id)
            await _stamp_origins(entries, origins, owner)
        await _notify_received_assets({(item.asset_type, item.asset_id)})


def _parse_entry_key(key: str) -> tuple[str, str] | None:
    # Reads both the canonical <type>-<id> and the legacy uname-sigil <type>-@<id>.
    try:
        entry_type, entry_id = parse_record_stem(key or "")
    except ValueError:
        return None
    if not entry_type or not entry_id:
        return None
    return entry_type, entry_id


def _asset_ref_for_git_origin(checkout_root: Path, rel_path: str, info) -> Path | None:
    from flow_sdk.fs_store.origin.fs_origin import safe_join  # noqa: PLC0415

    return safe_join(checkout_root, rel_path)


def _git_origin_index_scope(checkout_root: Path, rel_path: str, info) -> Path:
    main_subdir = getattr(info, "main_subdir", None) if info else None
    if not rel_path or not main_subdir:
        return checkout_root
    drop = len(PurePosixPath(main_subdir.replace("\\", "/")).parts) + 1
    rel_parts = PurePosixPath(rel_path.replace("\\", "/")).parts
    prefix_parts = rel_parts[:-drop] if len(rel_parts) > drop else ()
    return checkout_root / PurePosixPath(*prefix_parts) if prefix_parts else checkout_root


def _read_transfer_metadata(tmp_root: Path, transfer: dict) -> dict:
    rel = str(transfer.get("metadata_path") or "")
    if not rel:
        return {}
    from flow_sdk.fs_store.origin.git_origin import is_safe_rel_path  # noqa: PLC0415

    if not is_safe_rel_path(rel):
        return {}
    path = tmp_root / PurePosixPath(rel)
    try:
        path.resolve().relative_to(tmp_root.resolve())
    except ValueError:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except Exception:
        logger.warning("[bundle] unreadable git transfer metadata at %s", rel, exc_info=True)
        return {}


async def _save_entity_db_only(ent, owner_typeid: str | None) -> None:
    """Persist entity fields without rewriting the file-backed record/FTS row."""
    from flow_sdk.core.entity.entity_model import _SUPPRESS_STORE  # noqa: PLC0415

    token = _SUPPRESS_STORE.set(True)
    try:
        await ent.save(owner_typeid)
    finally:
        _SUPPRESS_STORE.reset(token)


async def _overlay_fields_on_row(ent, patch: dict, owner_typeid: str | None, *, label: str = "") -> None:
    """The shared apply loop: setattr each ``patch`` field (except ``id``/``type``)
    onto a materialized row and persist DB-only. Used by both the git-transfer
    metadata apply and the ``entities.json`` overlay. Skips the save when nothing
    actually changed (the indexer usually already wrote the same values)."""
    fields = getattr(ent.__class__, "model_fields", {}) or {}
    changed = False
    for k, v in patch.items():
        if k in ("id", "type") or not (k in fields or hasattr(ent, k)):
            continue
        try:
            if getattr(ent, k, None) != v:
                setattr(ent, k, v)
                changed = True
        except Exception:
            pass
    if not changed:
        return
    try:
        await _save_entity_db_only(ent, owner_typeid)
    except Exception:
        logger.warning("[bundle] overlay apply failed for %s", label or getattr(ent, "id", ent), exc_info=True)


async def _apply_git_transfer_metadata(
    tmp_root: Path,
    transfer: dict,
    entry_type: str,
    entry_id: str,
    *,
    asset_ref: Path,
    project_id: str | None,
    owner_typeid: str | None,
) -> None:
    from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    patch = _read_transfer_metadata(tmp_root, transfer)
    patch["type"] = entry_type
    patch["id"] = entry_id
    patch["asset_ref"] = str(asset_ref)
    if project_id:
        patch["project_id"] = project_id
    else:
        patch.pop("project_id", None)

    record = FSRecord(type=entry_type, id=entry_id)
    record.asset_ref = str(asset_ref)
    await asyncio.to_thread(record.save_metadata, patch)

    cls = SchemaRegistry.get_entity_cls(entry_type)
    if cls is None:
        return
    ent = await cls.get_one({"id": entry_id})
    if ent is None:
        return
    await _overlay_fields_on_row(ent, patch, owner_typeid, label=f"{entry_type}-@{entry_id} (git)")


async def _restore_git_transfer_entry(
    tmp_root: Path,
    key: str,
    transfer: dict,
    origins_map: dict,
    *,
    preferred_project_root: Path | None,
    preferred_project_id: str | None,
    overwrite: bool,
    owner_typeid: str | None,
) -> "str | None":
    """Open a git share's asset in the receiver's checkout and index it. Answers the asset's id HERE,
    else None. That id is the one the receiver's own folder carries — a git checkout brings no sender id
    (``.flow/`` is not committed), so the sender's id would name nothing on this machine."""
    from flow_sdk.builtin.fs_origin_driver import get_origin_driver  # noqa: PLC0415
    from flow_sdk.fs_store.origin.field import ORIGIN_ADAPTER  # noqa: PLC0415
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    if not isinstance(transfer, dict) or transfer.get("transfer_mode") not in (_TRANSFER_MODE_GIT, _TRANSFER_MODE_BOTH):
        return None
    parsed = _parse_entry_key(key)
    if parsed is None:
        return None
    entry_type, entry_id = parsed
    info = SchemaRegistry.get(entry_type)
    if info is None or getattr(info, "main_subdir", None) is None:
        return None
    raw_origin = origins_map.get(key)
    if not raw_origin:
        return None
    try:
        origin = ORIGIN_ADAPTER.validate_python(raw_origin)
    except Exception:
        logger.warning("[bundle] invalid transfer origin for %s", key, exc_info=True)
        return None

    # Materialize the bytes to a local path via the kind's driver (git = clone/
    # pull/reuse-local; local = resolve an existing mount). Everything below is
    # origin-kind-agnostic — it operates only on the returned local_root + the
    # universal rel_path.
    # A received share comes into the receiver's OWN checkout — opened in place
    # when it already holds that version, else pulled / cherry-picked with
    # their consent (``receive``).
    local_root, project_id = await get_origin_driver(origin.kind).receive(
        origin,
        preferred_root=preferred_project_root,
        preferred_project_id=preferred_project_id,
    )
    asset_ref = _asset_ref_for_git_origin(local_root, origin.rel_path, info)
    if asset_ref is None or not asset_ref.exists():
        raise FileNotFoundError(f"transfer asset not found: {local_root / origin.rel_path}")

    cls = SchemaRegistry.get_entity_cls(entry_type)
    existing = await cls.get_one({"id": entry_id}) if cls is not None else None
    existing_asset_raw = (getattr(existing, "asset_ref", "") or "") if existing is not None else ""
    existing_asset = Path(existing_asset_raw) if existing_asset_raw else None
    if existing is not None and existing_asset is not None and not overwrite:
        try:
            same_asset = existing_asset.resolve() == asset_ref.resolve()
        except OSError:
            same_asset = str(existing_asset) == str(asset_ref)
        # The same shared asset (same repo + path) arriving at a newer commit is
        # a new VERSION of what the receiver has, not a clash with their work.
        existing_origin = getattr(existing, "origin", None)
        same_share = (
            existing_origin is not None
            and getattr(existing_origin, "key", None) is not None
            and (existing_origin.key() == origin.key())
        )
        if not same_asset and not same_share:
            raise FlowMessageExistsError(
                [
                    {
                        "type": entry_type,
                        "id": entry_id,
                        "path": str(existing_asset),
                    }
                ]
            )

    try:
        RecordType(entry_type)
    except ValueError:
        return None
    await _index_git_checkout(entry_type, local_root, origin, info, project_id)
    # Adopt the id the walk indexed at this path (the natural key), not the sender's.
    from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415

    indexed = await Entity.get_by_asset_ref(asset_ref)
    if indexed is not None and str(indexed.typeid.type) == entry_type and str(indexed.id) != entry_id:
        logger.info("[bundle] git share %s opens as %s-%s here", key, entry_type, indexed.id)
        entry_id = str(indexed.id)
        key = _entry_key(entry_type, entry_id)
    await _apply_git_transfer_metadata(
        tmp_root,
        transfer,
        entry_type,
        entry_id,
        asset_ref=asset_ref,
        project_id=project_id,
        owner_typeid=owner_typeid,
    )
    await _stamp_origins({(entry_type, entry_id)}, {key: origin.model_dump(mode="python")}, owner_typeid)
    # The walk persists with notify=False: announce the row, as the copy path
    # does, so a receiver UI that already asked for it (and cached the miss)
    # sees it without a reload.
    await _notify_received_assets({(entry_type, entry_id)})
    return entry_id


#: (checkout, commit) pairs whose ``received_with`` companions are already
#: indexed: a checkout at a commit never changes, so re-opening it skips the walk.
_COMPANIONS_INDEXED: set[tuple[str, str]] = set()


async def _index_git_checkout(entry_type: str, local_root: Path, origin, info, project_id: str | None) -> None:
    """Index the asset of a git share from the checkout it was opened in, and
    what its type declares it needs from the same checkout (``received_with``)
    — in ONE walk over the checkout when the asset's own type is among those."""
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

    companions = tuple(dict.fromkeys(info.received_with)) if info is not None else ()
    seen = (str(local_root), getattr(origin, "head_commit", None) or "")
    if entry_type not in companions:
        scope = _git_origin_index_scope(local_root, origin.rel_path, info)
        await _reindex_root(scope, RecordType.REAL_PROJECT_CWD, types=(RecordType(entry_type),), project_id=project_id)
    elif seen in _COMPANIONS_INDEXED:
        # The companions are indexed; the asset itself may be new at this commit.
        scope = _git_origin_index_scope(local_root, origin.rel_path, info)
        await _reindex_root(scope, RecordType.REAL_PROJECT_CWD, types=(RecordType(entry_type),), project_id=project_id)
        return
    if companions and seen not in _COMPANIONS_INDEXED:
        await _reindex_root(
            local_root,
            RecordType.REAL_PROJECT_CWD,
            types=tuple(RecordType(t) for t in companions),
            project_id=project_id,
        )
        if seen[1]:
            _COMPANIONS_INDEXED.add(seen)


async def reopen_git_share(entry_type: str, entry_id: str, origin, local_root: Path, project_id: str | None) -> Path:
    """Point an already-received git share at another checkout of it (a newer
    commit): index it there and stamp the origin with that commit. Answers the
    asset's new path."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entry_type)
    asset_ref = _asset_ref_for_git_origin(local_root, origin.rel_path, info)
    if asset_ref is None or not asset_ref.exists():
        raise FileNotFoundError(f"shared asset not found: {local_root / origin.rel_path}")
    # The row already exists (it was received before), so a walk alone does not
    # move it: point its record and row at the new checkout first, then index there.
    from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415

    patch = {"type": entry_type, "id": entry_id, "asset_ref": str(asset_ref)}
    if project_id:
        patch["project_id"] = project_id
    record = FSRecord(type=entry_type, id=entry_id)
    record.asset_ref = str(asset_ref)
    await asyncio.to_thread(record.save_metadata, patch)
    cls = SchemaRegistry.get_entity_cls(entry_type)
    ent = await cls.get_one({"id": entry_id}) if cls is not None else None
    if ent is not None:
        await _overlay_fields_on_row(ent, patch, None, label=f"{entry_type}-@{entry_id} (git update)")
    await _index_git_checkout(entry_type, local_root, origin, info, project_id)
    await _stamp_origins(
        {(entry_type, entry_id)}, {_entry_key(entry_type, entry_id): origin.model_dump(mode="python")}, None
    )
    await _notify_received_assets({(entry_type, entry_id)})
    return asset_ref


async def _restore_git_reference_entity_entry(
    tmp_root: Path,
    key: str,
    transfer: dict,
    origins_map: dict,
    *,
    overwrite: bool,
    owner_typeid: str | None,
    name: str | None = None,
    project_root: Path | None = None,
    project_id: str | None = None,
) -> bool:
    """Materialize an entity whose bytes are supplied by git, not the bundle.

    Generic over the types that declare ``TypeInfo.receive_transfer`` as a git
    reference: read the staged metadata and origin, then let the type's
    ``restore_reference`` hook write its row (and, for a project, clone it).
    ``name`` replaces the sender's name — the receiver's choice when it is taken here.
    """
    if not isinstance(transfer, dict) or transfer.get("transfer_mode") not in (_TRANSFER_MODE_GIT, _TRANSFER_MODE_BOTH):
        return False
    parsed = _parse_entry_key(key)
    if parsed is None:
        return False
    entry_type, entry_id = parsed
    cls = git_reference_cls(entry_type)
    if cls is None:
        return False
    payload = _read_transfer_metadata(tmp_root, transfer)
    if name:
        payload = {**payload, "name": name}
    origin = ORIGIN_ADAPTER.validate_python(origins_map.get(key) or payload.get("origin"))
    if origin is None:
        return False
    return await cls.restore_reference(
        entry_id,
        payload,
        origin,
        overwrite=overwrite,
        owner_typeid=owner_typeid,
        project_root=project_root,
        project_id=project_id,
    )


async def _restore_webapp_artifact_entry(
    entry_dir: Path,
    project_root: Path,
    transfer: dict,
    unpacked_root: Path,
    *,
    asset_id: str,
    project_id: str | None,
    overwrite: bool,
    owner_typeid: str | None,
) -> Path | None:
    """Install a copy-mode artifact: mirror its staged bytes (a webapp folder or a
    shared file) under ``project_root`` and materialize the ``Artifact`` row
    pointing at them (no clone).

    The counterpart of ``_pack_webapp_artifact_attachment``. ``entry_dir`` holds
    only the bytes (the declaration rode separately at
    ``metadata/<key>/metadata.json``), so ``_restore_file_backed_entry`` mirrors it
    verbatim under ``project_root``. Returns the served path, or None.
    """
    from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415
    from flow_sdk.fs_store.origin.local_origin import LocalOrigin  # noqa: PLC0415

    slug = str(transfer.get("slug") or "")
    bytes_rel = str(transfer.get("bytes_rel") or (f"webapps/{slug}" if slug else ""))
    if not slug or not bytes_rel:
        return None

    # Mirror the staged webapps/<slug>/ subtree under the project root (anchor-free,
    # verbatim — raises FlowMessageExistsError on a real collision when overwrite=False).
    _restore_file_backed_entry(entry_dir, project_root, overwrite)
    served = project_root / PurePosixPath(bytes_rel)
    single_file = bool(transfer.get("single_file"))
    if not (served.is_file() if single_file else served.is_dir()):
        return None

    # Materialize the row from the shipped declaration — pick only the artifact's
    # own fields (never the sender-local project_id / audit columns).
    payload = _read_transfer_metadata(unpacked_root, transfer)
    # Where the bytes now live. A shared file also opens as the file itself
    # (``_shared_file_target`` reads asset_ref).
    location = {"origin": LocalOrigin(base=str(served.parent), rel_path=served.name)}
    if single_file:
        location["asset_ref"] = str(served)

    existing = await Artifact.get_one({"id": asset_id})
    if existing is not None and not overwrite:
        # Idempotent re-receive: heal a missing location, leave the rest untouched.
        if getattr(existing, "origin", None) is None or (single_file and existing.asset_ref != str(served)):
            for field, value in location.items():
                setattr(existing, field, value)
            await existing.save(owner_typeid)
        return served

    new_payload = {
        "type": EntityType.ARTIFACT.value,
        "id": asset_id,
        "name": payload.get("name") or f"artifact-{asset_id[:8]}",
        "kind": payload.get("kind") or "application.web",
        "description": payload.get("description"),
        "project_id": project_id,
        **location,
    }

    artifact = Artifact.model_validate(new_payload)
    artifact.id = asset_id
    await artifact.save(owner_typeid)
    return served


async def _stamp_origins(
    received_entries: "set[tuple[str, str]]",
    origins_map: dict,
    owner_typeid: str | None,
) -> None:
    """Stamp ``origin`` on received file-backed entities (best-effort).

    The indexer materialized the rows from disk (preserving the sender's pinned
    id); here we attach the provenance carried in ``fs_origins.json`` so the
    receiver records the asset's upstream repo + repo-relative position. Written
    to the backend record metadata (``persist=TRUE``), never the user-facing file.
    A malformed entry is dropped rather than persisted raw.
    """
    from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415
    from flow_sdk.fs_store.origin.field import ORIGIN_ADAPTER  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    for entry_type, entry_id in received_entries:
        raw = origins_map.get(_entry_key(entry_type, entry_id))
        if not raw:
            continue
        origin = ORIGIN_ADAPTER.validate_python(raw)
        if origin is None:
            continue
        cls = SchemaRegistry.get_entity_cls(entry_type)
        if cls is None:
            continue
        ent = await cls.get_one({"id": entry_id})
        if ent is None:
            continue
        origin_payload = origin.model_dump(mode="python")
        try:
            await asyncio.to_thread(
                FSRecord(type=entry_type, id=entry_id).save_metadata_field,
                "origin",
                origin_payload,
            )
        except Exception:
            logger.warning("[bundle] failed to persist origin metadata on %s-@%s", entry_type, entry_id, exc_info=True)
        ent.origin = origin
        try:
            await _save_entity_db_only(ent, owner_typeid)
        except Exception:
            logger.warning("[bundle] failed to stamp origin on %s-@%s", entry_type, entry_id, exc_info=True)


async def _notify_received_assets(entries: "set[tuple[str, str]]") -> None:
    """Announce just-materialized received assets to the receiver's live UI.

    The FSIndexer persists received-asset rows with ``notify=False`` (correct: a
    bulk index walk must not flood the WS). But a share-receive genuinely
    *creates* a small, known set of entities on this user, and the live page has
    to learn about them — otherwise each asset's conversation chip stays stuck on
    the 404 it negative-cached before the download ("not found locally"),
    un-openable until a manual reload.

    So the importer announces its own imports: one CREATE ``DataOpMessage`` per
    received entity, via the SAME channel ``Entity.save(notify=True)`` uses
    (``add_entity_op_notification`` → ``handle_entity_op`` → WS fanout). It must
    be CREATE, not UPDATE: the receiver never had these cached, and the
    frontend's update/entity-event handlers bail on an uncached entity — only a
    CREATE adds it and wakes the chip's ``useEntity`` subscriber.

    Type-agnostic: entity classes resolve generically through ``SchemaRegistry``,
    so every file-backed family rides this with zero per-type code. ``entries`` is
    a set, so each asset is announced exactly once.
    """
    from flow_sdk.api.api_types.messages import DataOpMessage, OperationType  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    for entry_type, entry_id in entries:
        try:
            cls = SchemaRegistry.get_entity_cls(entry_type)
            if cls is None:
                continue
            ent = await cls.get_one({"id": entry_id})
            if ent is None:
                continue
            op = DataOpMessage(data=ent, op=OperationType.CREATE, to_entity=ent.typeid)
            await ent.add_entity_op_notification(op, notify_immediately=True)
        except Exception:
            logger.exception("[bundle] notify CREATE failed for %s-%s", entry_type, entry_id)


async def _stage_attachment(
    *,
    top_fm_id: str,
    conversation_id: "str | None",
    entry_key: str,
    entry_type: str,
    entry_id: str,
    unpacked_path: str,
    name: "str | None",
    description: "str | None",
    origin: "dict | None",
    title: "str | None" = None,
    git_transfer: "dict | None" = None,
    transfer_mode: str = "copy",
    user_scope_allowed: "bool | None" = None,
    create_bookmark: bool = False,
    owner_typeid=None,
):
    """Upsert the MessageAttachment row for one staged bundle entry.

    Deterministic id ⇒ a re-download refreshes the snapshot fields while
    PRESERVING install state (scope/project_id/installed_root/installed_at).
    Saved with notify=False — CREATE data_ops are batched after the
    FlowMessage/Conversation sync (see ``_notify_staged_attachments``).

    ``user_scope_allowed`` — when given, overrides the schema-derived policy
    (raw ``file`` entries have no TypeInfo to derive it from, and are always
    user-installable under ``~/.claude``).
    """
    from flow_sdk.assets.placement import (  # noqa: PLC0415
        user_scope_allowed as user_scope_allowed_policy,
    )
    from flow_sdk.builtin.message_attachment import MessageAttachment, TransferMode  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    ma_id = MessageAttachment.allocate_deterministic_id(top_fm_id, entry_key)
    existing = await MessageAttachment.get_one({"id": ma_id})
    ma = existing or MessageAttachment(id=ma_id)
    ma.flow_message_id = top_fm_id
    if conversation_id:
        ma.conversation_id = conversation_id
    ma.asset_type = entry_type
    ma.asset_id = entry_id
    ma.name = name
    ma.title = title
    ma.description = description
    ma.unpacked_path = unpacked_path
    if name:
        from flow_sdk.fs_store.operations.flow_message import default_data_dir  # noqa: PLC0415
        from flow_sdk.values import kind_of_value_file  # noqa: PLC0415

        ma.value_kind = kind_of_value_file(default_data_dir(top_fm_id) / unpacked_path / name)
    ma.transfer_mode = transfer_mode
    ma.origin = origin
    ma.git_transfer = git_transfer
    ma.create_bookmark = create_bookmark
    # Schema-derived, stamped ONCE here so the UI never re-encodes the policy
    # (the install action re-enforces it through the same predicate).
    if user_scope_allowed is not None:
        ma.user_scope_allowed = user_scope_allowed
    else:
        info = SchemaRegistry.get(entry_type)
        asset_class = info._resolved_layout[0] if info else None
        ma.user_scope_allowed = user_scope_allowed_policy(asset_class, is_git=transfer_mode == TransferMode.GIT.value)
    await ma.save(owner_typeid, notify=False)
    return ma


# ---------------------------------------------------------------------------
# Raw FILE attachment staging (the OS-file-picker lane)
# ---------------------------------------------------------------------------

# A raw file attached via the File picker (attachment_type=file) is NOT an
# asset entity — it has no TypeInfo/main_subdir/RecordType. To let it ride the
# same staged→review→install lifecycle as asset entries, unpack synthesizes a
# per-file ``file-@<id>`` entry dir whose in-bundle relpath is the canonical
# install layout, so ``_restore_file_backed_entry`` (anchor-free verbatim
# mirror) and the scoped reindex work unchanged.
#
# An untyped file follows its ``FSOrigin`` when the attachment carries one (so the
# receiver's tree mirrors the sender's repo); otherwise it falls back by class —
# markdown to ``docs/``, anything else to the project root. Both are owned by
# ``placement.untyped_rel_subdir``. Non-markdown still has no dedicated walker, so
# it is copied but not auto-indexed — it is at least visible and git-tracked now,
# which the old ``.claude/files/`` was not.
_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
# Videos the bubble renders inline as a card — no staged chip. Images use the
# shared ``is_image_filename`` predicate (single source of truth for pictures).
_INLINE_VIDEO_SUFFIXES = frozenset({".mp4", ".webm", ".mov", ".m4v", ".ogg"})


def is_markdown_filename(filename: str) -> bool:
    return PurePosixPath(filename).suffix.lower() in _MARKDOWN_SUFFIXES


def file_attachment_rel_subdir(filename: str, *, origin: object | None = None) -> str:
    """Install-layout subdir for an untyped file, mirrored in its staged entry dir.

    Delegates to ``placement.untyped_rel_subdir`` — the single owner of that
    layout — so stage-time and install-time can never disagree. ``origin``, when
    the attachment carries one, puts the file back at its position in the sender's
    tree; without one the fallback is ``docs/`` for markdown, the project root
    otherwise."""
    from flow_sdk.assets.placement import untyped_rel_subdir  # noqa: PLC0415

    return untyped_rel_subdir(filename, origin=origin)


def _should_stage_file_attachment(filename: str) -> bool:
    # Images/videos render inline as media cards instead of staged file cards.
    return not (is_image_filename(filename) or PurePosixPath(filename).suffix.lower() in _INLINE_VIDEO_SUFFIXES)


def _bundled_file(tmp_root: Path, rel: str) -> Path | None:
    """The file an attachment's ``data`` names under ``attachment/files/`` of the extracted bundle,
    or None. The bundle's sender wrote that path: one that leaves the extracted folder names no file."""
    from flow_sdk.fs_store.origin.fs_origin import safe_join  # noqa: PLC0415

    if not rel.startswith("attachment/files/"):
        return None
    src = safe_join(tmp_root, rel)
    return src if src is not None and src.is_file() else None


async def _stage_file_attachments(
    msg_data: dict,
    tmp_root: Path,
    top_fm_id: str,
    staging_conv_id: "str | None",
    owner_typeid,
) -> list:
    """Stage each raw FILE attachment as a MessageAttachment row.

    Reads the FILE sources from ``attachment/files/<name>`` in the extracted
    tree (BEFORE ``_rewrite_file_attachments`` rewrites the paths) and copies
    them into a synthesized ``unpacked/attachment/file-@<id>/<subdir>/<name>``
    entry dir under the message's staging area. Deterministic id ⇒ a re-unpack
    upserts the same row, preserving install state. Images/videos and
    transcripts are skipped (see ``_should_stage_file_attachment``)."""
    from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
    from flow_sdk.assets.placement import untyped_fallback_class, user_scope_allowed  # noqa: PLC0415
    from flow_sdk.fs_store.operations import flow_message as fm_data_ops  # noqa: PLC0415

    staged: list = []
    for att in msg_data.get("attachment", []) or []:
        if not isinstance(att, dict):
            continue
        if att.get("attachment_type") != AttachmentType.FILE.value:
            continue
        src = _bundled_file(tmp_root, att.get("data") or "")
        if src is None:
            continue
        filename = src.name
        if not _should_stage_file_attachment(filename):
            continue
        asset_id = mint_uuid(f"flow_message_file:{top_fm_id}:{filename}")
        entry_key = _entry_key("file", asset_id)
        # Synthesize the entry dir under the persisted staging tree, laid out
        # at the canonical install relpath so install mirrors it verbatim.
        entry_dir = fm_data_ops.staged_entry_dir(top_fm_id, entry_key)
        if is_zip_filename(filename):
            # A zip stages as its EXTRACTED folder: review browses it, and
            # "Copy to project" lands the folder, never the archive.
            entry_type, scope_class = await _stage_zip_contents(src, entry_dir)
        else:
            entry_type, scope_class = "file", untyped_fallback_class(filename)
            dest = entry_dir / file_attachment_rel_subdir(filename) / filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        ma = await _stage_attachment(
            top_fm_id=top_fm_id,
            conversation_id=staging_conv_id,
            entry_key=entry_key,
            entry_type=entry_type,
            entry_id=asset_id,
            unpacked_path=fm_data_ops.staged_entry_rel_path(entry_key),
            name=filename,
            description=None,
            origin=None,
            transfer_mode="copy",
            # There's no TypeInfo for 'file', so the class comes from the filename
            # and the ONE policy owner answers from it: a markdown doc is
            # user-installable (``~/docs``), untyped bytes are project-only —
            # a bare file dropped in the user's home is never a sane destination.
            user_scope_allowed=user_scope_allowed(scope_class),
            owner_typeid=owner_typeid,
        )
        staged.append(ma)
    return staged


def _zip_asset_type(root: Path) -> str | None:
    """The ONE registered folder type whose shape ``root`` holds (``SKILL.md``,
    ``agent.json``…), else None. Ambiguous (two types claim it) is None too —
    an untyped folder is the safe reading."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    hits = []
    for name in SchemaRegistry.get_all_types():
        info = SchemaRegistry.get(name)
        shape = getattr(info, "shape", None)
        if not isinstance(shape, Folder) or not shape.main or info._resolved_layout[2] is None:
            continue
        if info.layout_of(root, verify=True).root is not None:
            hits.append(name)
    return hits[0] if len(hits) == 1 else None


async def _stage_zip_contents(zip_src: Path, entry_dir: Path) -> "tuple[str, Any]":
    """Extract a received zip into its staged entry dir; return ``(type, class)``
    it stages as.

    The zip is classified by what it holds: when its root — or the one folder it
    wraps — is a registered folder asset (a zipped skill), it is laid out at that
    type's canonical install relpath and stages as that type; otherwise it is a
    plain folder named after the zip, at the project root (``<stem>/…``)."""
    from flow_sdk.builtin.asset_placement import resolve_default_harness  # noqa: PLC0415

    return await asyncio.to_thread(_place_zip_sync, zip_src, entry_dir, await resolve_default_harness())


def _place_zip_sync(zip_src: Path, entry_dir: Path, default_worker) -> "tuple[str, Any]":
    from flow_sdk.assets.placement import family_subdir, untyped_fallback_class  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
    from flow_sdk.utils.archive import safe_extract_zip, unwrap_single_folder  # noqa: PLC0415

    stem = PurePosixPath(zip_src.name).stem
    # Extracted beside the entry dir — same volume, so placing it is a rename.
    scratch = entry_dir.with_name(f"{entry_dir.name}.extracting")
    shutil.rmtree(scratch, ignore_errors=True)
    try:
        safe_extract_zip(zip_src, scratch)
        content = unwrap_single_folder(scratch)
        asset_type = _zip_asset_type(content)
        if asset_type is not None:
            asset_class, harness, family = SchemaRegistry.get(asset_type)._resolved_layout
            subdir = family_subdir(asset_class, harness, family, default_worker=default_worker) or ""
            dest = entry_dir / subdir / (content.name if content != scratch else stem)
        else:
            asset_class = untyped_fallback_class(zip_src.name)
            dest = entry_dir / file_attachment_rel_subdir(zip_src.name) / stem
        shutil.rmtree(entry_dir, ignore_errors=True)  # a re-download restages from scratch
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(content, dest)
        return asset_type or "file", asset_class
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


async def _notify_staged_attachments(mas: list) -> None:
    """Announce staged MessageAttachments to the live UI (one CREATE each).

    Same channel + rationale as ``_notify_received_assets``, but announcing the
    in-hand rows directly (no by-id re-fetch): rows were saved notify=False
    during unpack; the chips' query subscription needs a CREATE to flip
    Download → staged. Fired AFTER the FM CREATE / Conversation UPDATE so the
    message bubble exists before its chips re-render.
    """
    from flow_sdk.api.api_types.messages import DataOpMessage, OperationType  # noqa: PLC0415

    for ma in mas:
        try:
            op = DataOpMessage(data=ma, op=OperationType.CREATE, to_entity=ma.typeid)
            await ma.add_entity_op_notification(op, notify_immediately=True)
        except Exception:
            logger.exception("[bundle] notify CREATE failed for message_attachment %s", ma.id)


def _zip_bundle(tmp_root: Path, dest_dir: Path | None, fm_id: str | None) -> Path:
    """Zip ``tmp_root`` contents into ``<dest_dir>/<slug>.flowmsg`` and return the path."""
    short_id = fm_id[:8] if fm_id else "msg"
    slug = f"flow-message-{short_id}"
    if dest_dir is None:
        dest_dir = Path(tempfile.mkdtemp(prefix="flowmsg_zip_"))
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir / f"{slug}.flowmsg"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in tmp_root.rglob("*"):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(tmp_root))
    return zip_path


async def _stamp_sender_project(conversation_id: str | None, share_opts: dict, owner_typeid) -> None:
    """Record where a share came from on the receiver's conversation
    (``remote_project_id``), unless it already says."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    project_id = share_opts.get("project_id")
    if not conversation_id or not project_id:
        return
    conv = await Conversation.get_one({"id": conversation_id})
    if conv is None or conv.remote_project_id:
        return
    conv.remote_project_id = project_id
    conv.remote_project_name = share_opts.get("project_name") or conv.remote_project_name
    await conv.save(owner_typeid, notify=False)


async def _sender_project_of(flow_message: "FlowMessage") -> dict:
    """``{project_id, project_name}`` of the sender's conversation, if it has a project."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    conv = await Conversation.get_one({"id": flow_message.conversation_id}) if flow_message.conversation_id else None
    project_id = getattr(conv, "project_id", None)
    if not project_id:
        return {}
    project = await Project.get_one({"id": project_id})
    return {"project_id": project_id, "project_name": getattr(project, "name", None)}


def _normalize_transfer_mode(transfer_mode: str | None) -> str:
    mode = (transfer_mode or _TRANSFER_MODE_COPY).strip().lower()
    if mode not in {_TRANSFER_MODE_COPY, _TRANSFER_MODE_GIT, _TRANSFER_MODE_BOTH}:
        raise ValueError(f"Unsupported bundle transfer_mode: {transfer_mode!r}")
    return mode


# ---------------------------------------------------------------------------
# entities.json — the metadata axis. One portable-JSON envelope per involved
# entity (attachments + best-effort descendants), always embedded, overlaid onto
# the receiver's rows regardless of how the body traveled.
# ---------------------------------------------------------------------------


async def _row_as_its_file_says(entry_type: str, ent):
    """A file-backed asset's row re-read from its file before it is snapshotted.

    The envelope rides beside the file and the receiver overlays it onto the row
    it indexed from that file — so the two must agree, and the FILE is the truth.
    A row can lag its file (an ``agent.json`` edited after the last index shipped
    ``mcp_servers: []`` beside a file naming the MCP, and the receiver's agent
    lost its tool). Best-effort: a file that cannot be re-read keeps the row as is.
    """
    from flow_sdk.fs_store.resolve import index_one, resolve_asset  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entry_type)
    ref = str(getattr(ent, "asset_ref", "") or "")
    eid = getattr(ent, "id", None)
    if info is None or info.main_subdir is None or not eid or not ref or not Path(ref).exists():
        return ent
    try:
        resolved = await resolve_asset(ref, write=False, type_name=entry_type, owner_id=eid)
        await index_one(resolved, scope=getattr(ent, "scope", None), project_id=getattr(ent, "project_id", None))
        return await type(ent).get_one({"id": eid}) or ent
    except Exception:  # noqa: BLE001
        logger.warning(
            "[bundle] could not re-read %s-%s from its file; packing the row", entry_type, eid, exc_info=True
        )
        return ent


async def _collect_attachment_envelopes(entry, entities: dict) -> None:
    """Add ``to_common_json()`` for a TYPE_ID attachment entity + its nested
    repo descendants into ``entities`` (keyed ``<type>-<id>``). Best-effort:
    anything missed is recovered by the receiver's natural indexing.

    Scoped to FILE-BACKED / repo assets — the family whose entity JSON was being
    dropped in copy mode. The header-serialized DB-record types (conversation,
    flow_message, claude_session, flowpad_diagnosis, remote_worker_session) carry
    their own envelope + bespoke receive reconstruction, so they are NOT
    double-carried here (that would let the overlay re-apply their sender-local
    host ids — cwd/worker_session_id/host_process_id — over the receive-local
    overrides)."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    if entry.attachment_type != AttachmentType.TYPE_ID:
        return
    tid = TypeId(entry.data)
    entry_type, entry_id = tid.type, tid.id
    if not entry_type or not entry_id:
        return
    if entry_type in _HEADER_SERIALIZED_TYPES:
        return
    if entry_type in MEMBERSHIP_CONTAINER_TYPES:
        # Org / team / project rows are written only by the hub membership
        # mirror; an envelope here would let the install overlay write the
        # sender's copy over the recipient's. A project rides as its git
        # reference instead.
        return
    cls = SchemaRegistry.get_entity_cls(entry_type)
    if cls is None:
        return
    ent = await cls.get_one({"id": entry_id})
    if ent is None:
        return
    ent = await _row_as_its_file_says(entry_type, ent)
    try:
        entities[f"{entry_type}-{entry_id}"] = ent.to_common_json()
    except Exception:
        logger.debug("[bundle] to_common_json failed for %s-%s", entry_type, entry_id, exc_info=True)
    await _collect_descendant_envelopes(entry_type, ent, entities)


async def _collect_descendant_envelopes(entry_type: str, ent, entities: dict) -> None:
    """Walk a folder-backed entity's on-disk subtree for nested repo assets and
    add each one's ``to_common_json()``. Best-effort (wrapped)."""
    try:
        from flow_sdk.fs_store.fs_ref import FSRef  # noqa: PLC0415
        from flow_sdk.fs_store.indexer.functions.repo_assets import repo_assets_fn  # noqa: PLC0415
        from flow_sdk.fs_store.indexer.index_function import IndexerOptions, ref_typeid  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        info = SchemaRegistry.get(entry_type)
        ar = getattr(ent, "asset_ref", None)
        if info is None or not ar or not isinstance(info.shape, Folder):
            return
        folder = info.storage_root_for(Path(ar))
        if not folder.is_dir():
            return
        for ref in repo_assets_fn([FSRef(folder)], IndexerOptions()):
            key = ref_typeid(ref)  # <type>-<id>, shared resolver
            if key is None:
                continue
            ccls = SchemaRegistry.get_entity_cls(str(ref.record_type))
            if ccls is None:
                continue
            try:
                cent = await ccls.get_one({"id": key.split("-", 1)[1]})
                if cent is not None:
                    entities[key] = cent.to_common_json()
            except Exception:
                continue
    except Exception:
        logger.debug("[bundle] descendant envelope collection skipped for %s", entry_type, exc_info=True)


def _read_entities_map(unpacked_root: Path) -> dict:
    """Read the bundle's ``entities.json`` map (empty if absent/unreadable)."""
    data = _read_json(unpacked_root / _ENTITIES_FILE, {})
    return data if isinstance(data, dict) else {}


async def apply_entities_overlay(
    unpacked_root: Path, owner_typeid: str | None, adopted: dict[str, str] | None = None
) -> None:
    """Overlay every ``entities.json`` envelope onto its materialized row by id.

    The metadata axis of receive: after bodies land + the tree is indexed, the
    portable entity JSON (parent_type_id, status, …) is applied on top of
    what the indexer rebuilt from the body. Sender-local fields never travel
    (stripped at pack via ``to_common_json``, and refused here: the map is the
    sender's word), so the receiver's own scope/project_id/asset_ref — set by the
    indexer — are left intact. Entries
    whose row does not exist yet (another attachment, not installed) are skipped;
    the overlay is idempotent."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    for key, common in _read_entities_map(unpacked_root).items():
        if not isinstance(common, dict):
            continue
        entry_type, _, entry_id = key.partition("-")
        if not entry_type or not entry_id:
            continue
        entry_id = (adopted or {}).get(key, entry_id)  # the id its install adopted on this machine
        cls = SchemaRegistry.get_entity_cls(entry_type)
        if cls is None:
            continue
        try:
            ent = await cls.get_one({"id": entry_id})
        except Exception:
            continue
        if ent is None:
            continue  # row not materialized yet — skip (idempotent)
        private = cls.fields_not_in_bundle()
        common = {k: v for k, v in common.items() if k not in private}
        await _overlay_fields_on_row(ent, common, owner_typeid, label=key)


def _gives_asset(attachments) -> bool:
    from flow_sdk.builtin.flow_message import carried_value  # noqa: PLC0415
    from flow_sdk.schema.data_spec.asset_exchange_spec import ASSET_SHARE_TYPE  # noqa: PLC0415

    return carried_value(attachments, ASSET_SHARE_TYPE) is not None


async def pack_bundle(
    flow_message: "FlowMessage",
    dest_dir: Path | None = None,
    *,
    transfer_mode: str = _TRANSFER_MODE_COPY,
    create_bookmark: bool = False,
    mirror_repo_layout: bool = True,
) -> Path:
    """Build a .flowmsg zip from a FlowMessage entity. Returns the zip path.

    File-backed assets that live inside a git repo on the sender contribute a
    origin to the top-level ``fs_origins.json`` map (keyed by the asset
    typeid). Those entries are stored in the bundle keyed by their repo-relative
    ``rel_path`` so the receiver mirrors the sender's repo layout; assets with no
    git origin keep the canonical ``<main_subdir>/<leaf>`` layout.

    ``transfer_mode='git'`` switches git-backed file-backed assets to metadata-
    only transfer: the bundle carries ``fs_origins.json`` + ``git_transfers.json``
    + the sender's ``metadata.json`` copy, and the receiver indexes from the git
    checkout instead of copying asset bytes out of the bundle.

    A message that gives an asset (``asset_share``) carries it at its portable path:
    it goes to whoever asked, wherever they want it, not into the sender's repo.
    """
    transfer_mode = _normalize_transfer_mode(transfer_mode)
    mirror_repo_layout = mirror_repo_layout and not _gives_asset(flow_message.attachment)
    tmp_root = Path(tempfile.mkdtemp(prefix="flowmsg_pack_"))
    try:
        _write_top_level_header(flow_message, tmp_root)
        attachment_dir = tmp_root / "attachment"
        attachment_dir.mkdir()
        # The metadata axis: every involved entity's portable JSON, collected into
        # one root ``entities.json`` map — ALWAYS embedded, regardless of how the
        # body travels (embedded/git). The receiver overlays these onto its rows.
        entities: dict = {}
        # type-@id -> GitOrigin dict; populated by file-backed packing when the
        # asset resolves to a git repo. Written once at the top level. ``repo_cache``
        # memoizes per-repo git reads so co-shared assets from one checkout probe once.
        origins: dict[str, dict] = {}
        transfers: dict[str, dict] = {}
        repo_cache: dict = {}
        for entry in flow_message.attachment:
            await _pack_attachment_entry(
                entry,
                flow_message,
                attachment_dir,
                origins,
                repo_cache,
                transfers=transfers,
                transfer_mode=transfer_mode,
                mirror_repo_layout=mirror_repo_layout,
            )
            await _collect_attachment_envelopes(entry, entities)
        if entities:
            _write_json(tmp_root / _ENTITIES_FILE, entities)
        _write_origin_files(tmp_root, origins)
        if transfers:
            _write_json(tmp_root / _GIT_TRANSFERS_FILE, transfers)
        share_options: dict = {"create_bookmark": True} if create_bookmark else {}
        if origins:
            # A share of repo assets says which project it came from, so the
            # receiver can open it in the matching project of theirs.
            share_options.update(await _sender_project_of(flow_message))
        if share_options:
            _write_json(tmp_root / _SHARE_OPTIONS_FILE, share_options)
        return _zip_bundle(tmp_root, dest_dir, flow_message.id)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


async def _pack_flow_message_entry(fm_id: str, attachment_dir: Path) -> None:
    """Write ``attachment/flow_message-@<id>/header.json`` (idempotent)."""
    from flow_sdk.builtin.flow_message import FlowMessage

    fm_dir = attachment_dir / _entry_key("flow_message", fm_id)
    if fm_dir.exists():
        return
    fm = await FlowMessage.get_one({"id": fm_id})
    if not fm:
        return
    fm_dir.mkdir(parents=True, exist_ok=True)
    fm_data = fm.model_dump(
        mode="python",
        include=_FM_FIELDS,
        context={"skip_api_serializer": True},
    )
    _write_json(fm_dir / "header.json", fm_data)


def _write_json(path: Path, data) -> None:
    """Serialize ``data`` to ``path``. The write counterpart to ``_read_json``,
    holding the three encoding decisions (``_json_default`` for Enums, no ASCII
    escaping, utf-8) in one place so a bundle file cannot drift from the rest."""
    path.write_text(json.dumps(data, default=_json_default, ensure_ascii=False), encoding="utf-8")


def _read_json(path: Path, default):
    """Read + parse a JSON file, returning ``default`` if it is missing or
    unreadable. The one raw-JSON-read primitive for the bundle module."""
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _read_entity_header(entity_dir: Path) -> dict | None:
    """Read the entity's ``header.json`` descriptor, or None if missing/invalid."""
    return _read_json(entity_dir / "header.json", None)


def _read_top_level_header(tmp_root: Path) -> dict | None:
    """Read the top-level FlowMessage envelope: prefer ``flow_message.json`` (new),
    fall back to legacy ``header.json`` so already-received / in-flight bundles
    still open (first existing file wins)."""
    if (tmp_root / _FLOW_MESSAGE_FILE).is_file():
        return _read_json(tmp_root / _FLOW_MESSAGE_FILE, None)
    return _read_json(tmp_root / _LEGACY_HEADER_FILE, None)


def _read_task_md_header(entry_dir: Path) -> dict | None:
    """Read a staged task's ``task.md`` frontmatter → flat field dict.

    The generic file-backed packer stores the folder under
    ``attachment/task-@<id>/tasks/<name>/task.md``. Locate that inner doc, then
    delegate the parse to the one canonical task frontmatter reader."""
    task_md = next(entry_dir.glob("tasks/*/task.md"), None) or next(entry_dir.rglob("task.md"), None)
    if task_md is None:
        return None
    from flow_sdk.assets.types.task import _read_task_md_fields

    fields = _read_task_md_fields(task_md)
    return fields or None


def _fill_merge_entity(existing, payload: dict, skip_keys: tuple[str, ...]) -> bool:
    """Re-unpack onto an existing row: FILL-MERGE, never skip.

    The bundle header is authoritative for fields the receiver hasn't
    populated; receiver-local state (anything in ``skip_keys``, plus any
    already-set value) is never clobbered. Returns True if anything changed.
    Shared by the TASK and CLAUDE_SESSION unpack branches — the per-type
    variance is the skip list, not the loop."""
    changed = False
    for k, v in payload.items():
        if k in skip_keys or v in (None, "", []):
            continue
        if getattr(existing, k, None) in (None, "", []):
            setattr(existing, k, v)
            changed = True
    return changed


# ---------------------------------------------------------------------------
# _rewrite_file_attachments
# ---------------------------------------------------------------------------


def _rewrite_file_attachments(fm_data: dict, tmp_root: Path, fm_id: str) -> None:
    """Copy binary attachments from the extracted zip into the FlowMessage's embedded
    storage and rewrite their `data` field to the receiver-side VFS subpath.

    FILE attachments land at ``data/<filename>``; PROMPT-with-file attachments
    land at ``prompt/<filename>`` — the same layout the sender uses, so
    ``/fs/download/`` resolves identically on both sides. Inline-text PROMPT
    attachments are passed through.
    """
    from flow_sdk.fs_store.type_id import TypeId
    from flow_sdk.storage import get_entity_embedded_storage

    fm_typeid = TypeId(type="flow_message", id=fm_id)
    storage = get_entity_embedded_storage(fm_typeid)
    for att in fm_data.get("attachment", []):
        att_type = att.get("attachment_type")
        if att_type == AttachmentType.FILE.value:
            vfs_prefix = FILE_VFS_PREFIX.rstrip("/")
        elif att_type == AttachmentType.PROMPT.value:
            vfs_prefix = PROMPT_FILE_VFS_PREFIX.rstrip("/")
        else:
            continue
        src = _bundled_file(tmp_root, att.get("data") or "")
        if src is None:
            continue
        vfs_subpath = f"{vfs_prefix}/{src.name}"
        dest = Path(storage.get_storage_path(vfs_subpath))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        att["data"] = vfs_subpath


# ---------------------------------------------------------------------------
# _merge_conversation_jsonl
# ---------------------------------------------------------------------------


def _send_time_from_pointer_index(tmp_root: Path, fm_id: str) -> str | None:
    """Recover a message's send-time from the pointer index inside the bundle.

    ``_FM_FIELDS`` only gained ``created_date`` on 2026-06-30, so every bundle
    packed by an older sender ships a header with no send-time — and those bundles
    are frozen that way on the hub forever. Without a fallback the receiver stamps
    ``now()``, which for a months-old message re-download throws the stream inbox order
    out (and, once stamped, looks newer than the hub, so no later sync repairs it).

    The time is not actually lost: ``_pack_conversation_attachment`` copies the
    sender's ``conversation.jsonl`` into the bundle, and its Pointer for this
    message carries the real send-time. Read it from there.
    """
    from flow_sdk.fs_store.pointer import Pointer  # noqa: PLC0415

    attachment_dir = tmp_root / "attachment"
    if not attachment_dir.is_dir():
        return None
    for entry_dir in sorted(attachment_dir.iterdir()):
        jsonl_path = entry_dir / "conversation.jsonl"
        if not jsonl_path.is_file():
            continue
        try:
            lines = jsonl_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or fm_id not in line:
                continue
            try:
                ptr = Pointer.from_jsonl_line(line)
            except Exception:  # noqa: BLE001
                continue
            if ptr.id == fm_id and ptr.ts:
                return str(ptr.ts)
    return None


def _restore_send_time(fm_data: dict, tmp_root: Path, fm_id: str, hub_updated: str | None = None) -> None:
    """Fill a legacy bundle's missing send-time and hub clock on ``fm_data``, in place.

    THE one place that decides a message's send-time on receive. It must be
    applied at EVERY site that can persist a FlowMessage out of a bundle — a
    message rides a bundle twice (top-level header AND
    ``attachment/flow_message-@<id>/header.json``), and the attachment entry is
    written first. Restoring only at the top-level materialize is too late: the
    row is already born stamped ``now()``, and the materialize then takes its
    existing-row branch and never applies the recovered value.

    Both clocks: stream inbox recency is the newest message's ``created_date``, so one left at
    ``now()`` drags the whole conversation to the sync instant; ``updated_date`` is the sync clock.

    ``updated_date`` is NOT the send-time and must not be guessed from it.
    ``created_date`` is when the message was written; ``updated_date`` is when
    the delivery lifecycle last touched it — in practice when it reached the
    recipient, which the hub stamps (``received_at`` is ``HUB_WRITE``). Those
    diverge by however long the message sat undelivered: days, for a backlog.
    The pointer index only knows the send-time, so filling ``updated_date`` from
    it sends the conversation DAYS into the past until the hub corrects it a
    beat later — measured live at 10–11 stream inbox positions, dipping and snapping
    back. Hence ``hub_updated``: the caller passes the hub's authoritative value
    when it has one (it is sitting in the same payload that triggered the
    download), so the row is born correct instead of corrected afterwards.

    Falling back to the send-time is still right when there is no hub value — a
    ``.flowmsg`` shared as a file has no delivery lifecycle and no second writer,
    so nothing dips.
    """
    if fm_data.get("created_date"):
        return
    ts = _send_time_from_pointer_index(tmp_root, fm_id)
    # No pointer index: the hub clock is the only one left. Not the send-time, but never ``now()`` --
    # the conversation shows its newest message's ``created_date`` -- and the next hub sync replaces
    # it with the real one (``adopt_hub_created_date``).
    if ts or hub_updated:
        fm_data["created_date"] = ts or hub_updated
    if not fm_data.get("updated_date") and (hub_updated or ts):
        fm_data["updated_date"] = hub_updated or ts


def _merge_conversation_jsonl(bundle_jsonl: Path, dest: Path) -> None:
    """Write a merged conversation.jsonl to dest.

    Keeps all existing local pointers in dest, then appends any pointers from
    bundle_jsonl whose target id is not already present (preserving local replies).
    """
    from flow_sdk.fs_store.pointer import Pointer  # noqa: PLC0415

    def _read_ptrs(path: Path) -> list[Pointer]:
        ptrs: list[Pointer] = []
        if not path.exists():
            return ptrs
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ptrs.append(Pointer.from_jsonl_line(line))
            except Exception:
                pass
        return ptrs

    existing = _read_ptrs(dest)
    existing_ids = {p.id for p in existing}
    new_ptrs = [p for p in _read_ptrs(bundle_jsonl) if p.id not in existing_ids]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8") as fh:
        for ptr in existing + new_ptrs:
            fh.write(ptr.to_jsonl_line() + "\n")


# ---------------------------------------------------------------------------
# unpack_bundle
# ---------------------------------------------------------------------------


@dataclass
class _UnpackCtx:
    """The unpack-time state the header-carried entry unpackers read: one
    object instead of a closure over ``unpack_bundle``'s locals."""

    tmp_root: Path
    top_fm_id: str | None
    staging_conv_id: str | None
    bound_project_id: str | None
    overwrite: bool
    owner_typeid: str | None
    create_bookmark: bool
    msg_data: dict
    task_id: str | None
    hub_updated: Any
    staged_mas: list


async def _unpack_auto_policy_entry(
    entry_dir: Path, name: str, entry_type: str, entry_id: str, ctx: "_UnpackCtx"
) -> None:
    """Row-only auto payload (claude_session, flowpad_diagnosis): staged like
    every payload entry, then installed IMMEDIATELY through the one install
    action — 'auto' means "no review gate", not "skip the pipeline". The row
    materializes inside the install (create-or-fill-merge from the staged
    header, plus the type's receive_row_overrides — e.g. claude_session stamps
    received=True), so chips resolve exactly as before; project_id stays null
    and scope inherits live via the parent-chain fallback."""
    from flow_sdk.fs_store.operations import flow_message as fm_data_ops  # noqa: PLC0415

    header = _read_entity_header(entry_dir) or {}
    ma = await _stage_attachment(
        top_fm_id=ctx.top_fm_id,
        conversation_id=ctx.staging_conv_id,
        entry_key=name,
        entry_type=entry_type,
        entry_id=entry_id,
        unpacked_path=fm_data_ops.staged_entry_rel_path(name),
        name=header.get("name") or header.get("title"),
        description=None,
        origin=None,
        create_bookmark=ctx.create_bookmark,
        owner_typeid=ctx.owner_typeid,
        user_scope_allowed=True,
    )
    ctx.staged_mas.append(ma)
    from flow_sdk.app.actions.message_attachment_action import (  # noqa: PLC0415
        handle_attachment_install,
    )

    # A conversation bound to a project claims its auto payloads
    # too; otherwise they install user-scoped as before.
    _auto_scope, _auto_pid = ("project", ctx.bound_project_id) if ctx.bound_project_id else ("user", None)
    res = await handle_attachment_install(
        ma.id,
        _auto_scope,
        _auto_pid,
        overwrite=ctx.overwrite,
        someone_typeid=ctx.owner_typeid,
    )
    if getattr(res, "status", None) != "SUCCESS":
        logger.warning(
            "[unpack] auto-install failed for %s-%s: %s",
            entry_type,
            entry_id,
            getattr(res, "message", res),
        )


async def _unpack_remote_worker_session_entry(entry_dir: Path, entry_id: str, ctx: "_UnpackCtx") -> None:
    """Live-session snapshot: materialize/refresh the local session row from
    the packed header, hub-free. Merge discipline lives in ``apply_snapshot``
    — a host row is never regressed by an inbound snapshot; a guest row adopts
    host-authoritative fields only when the snapshot's activity clock is
    fresher. The inverse of ``_pack_remote_worker_session_attachment``."""
    rws_data = _read_entity_header(entry_dir)
    if rws_data is not None:
        from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession  # noqa: PLC0415

        await RemoteWorkerSession.adopt_snapshot(
            {**rws_data, "id": rws_data.get("id") or entry_id},
            someone_typeid=ctx.owner_typeid,
        )


async def _unpack_conversation_entry(entry_dir: Path, entry_id: str, ctx: "_UnpackCtx") -> str | None:
    """The inverse of ``_pack_conversation_attachment``: copy the shipped
    ``conversation.jsonl`` to its permanent task dir and materialize the local
    Conversation (notify=False — the sync fires in step 7, after the referenced
    FlowMessage exists). Returns the conversation id, or None."""
    from flow_sdk.app.actions.notification_scanner import _create_conversation_from_disk  # noqa: PLC0415
    from flow_sdk.builtin.task import Task  # noqa: PLC0415

    jsonl_file = entry_dir / "conversation.jsonl"
    if not jsonl_file.exists():
        return None
    task_id_for_conv = (
        next(
            (
                TypeId(c).id
                for c in ctx.msg_data.get("shared_context_entities", [])
                if TypeId(c).type == BuiltinEntityType.TASK.value
            ),
            None,
        )
        or ctx.task_id
    )
    # The bundle's conversation header carries the sender's
    # local project_id / project_name. The receiver stores
    # them as the conversation's `remote_project_id` /
    # `remote_project_name` — provenance for the per-machine
    # remote→local mapping table.
    conv_header = _read_entity_header(entry_dir) or {}
    bundle_remote_project_id = conv_header.get("project_id") or None
    bundle_remote_project_name = conv_header.get("project_name") or None
    bundle_members = conv_header.get("members") or []
    bundle_title = (conv_header.get("title") or "").strip() or None
    # Copy conversation.jsonl to a permanent location before the
    # temp dir is cleaned up — _create_conversation_from_disk
    # stores data_path pointing at task_dir, so it must survive.
    import re as _re

    from flow_sdk.instance_settings import get_instance_settings

    task_obj = await Task.get_one({"id": task_id_for_conv}) if task_id_for_conv else None
    task_title_slug = (
        _re.sub(r"[^a-z0-9]+", "-", (task_obj.title or "task").lower()).strip("-")[:60] if task_obj else "task"
    )
    perm_task_dir = get_instance_settings().tasks_dir / f"{task_title_slug}-{(task_id_for_conv or entry_id)[:8]}"
    perm_task_dir.mkdir(parents=True, exist_ok=True)
    perm_jsonl = perm_task_dir / "conversation.jsonl"
    _merge_conversation_jsonl(jsonl_file, perm_jsonl)
    # notify=False — the conversation save would otherwise fire a
    # sync notification before the referenced FlowMessage is saved
    # (step 5), causing the UI to fetch a not-yet-saved FM (404).
    # We send the conversation sync explicitly in step 7 instead.
    conv = await _create_conversation_from_disk(
        task_dir=perm_task_dir,
        task_id=task_id_for_conv or "",
        conversation_id=entry_id,
        owner_typeid=ctx.owner_typeid,
        notify=False,
        project_id=None,
        remote_project_id=bundle_remote_project_id,
        remote_project_name=bundle_remote_project_name,
        members=bundle_members,
        title=bundle_title,
    )
    # Frontend notification is deferred to step 7 — firing it here would
    # tell the UI to refetch the conversation before the referenced
    # FlowMessage is saved (step 5), causing 404s.
    return conv.id if conv else None


async def _unpack_flow_message_entry(entry_dir: Path, entry_id: str, ctx: "_UnpackCtx") -> None:
    """The inverse of ``_pack_flow_message_entry``: this entry — not the
    top-level materialize — is where a bundled message's row is born, so its
    send-time is restored here (else it is stamped now() and every later
    writer leaves the existing row alone). ``hub_updated`` describes the
    TOP-level message only; a nested entry holds no hub payload."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    fm_data = _read_entity_header(entry_dir)
    if fm_data is None:
        return
    fm_data.pop("metadata", None)  # as for the message itself
    fm_id = fm_data.get("id") or entry_id
    existing_fm = await FlowMessage.get_one({"id": fm_id})
    if existing_fm is not None and not ctx.overwrite:
        return  # already exists — skip without aborting the whole unpack
    _rewrite_file_attachments(fm_data, ctx.tmp_root, fm_id)
    _restore_send_time(fm_data, ctx.tmp_root, fm_id, ctx.hub_updated if fm_id == ctx.top_fm_id else None)
    inner_fm = FlowMessage.model_validate(FlowMessage.accepted_from_hub(fm_data))
    inner_fm.id = fm_id
    derive_from_hub(inner_fm, fm_data)
    await inner_fm.save(ctx.owner_typeid)


#: Header-carried families: the entry types packed as ``header.json`` (not
#: bytes), keyed to their unpackers. ``_HEADER_SERIALIZED_TYPES`` is this
#: table's keys plus flowpad_diagnosis, which unpacks through the auto policy.
_HEADER_UNPACKERS: dict[str, Any] = {
    EntityType.REMOTE_WORKER_SESSION.value: _unpack_remote_worker_session_entry,
    BuiltinEntityType.CONVERSATION.value: _unpack_conversation_entry,
    BuiltinEntityType.FLOW_MESSAGE.value: _unpack_flow_message_entry,
}


async def unpack_bundle(
    zip_path: Path,
    local_user_id: str,
    *,
    overwrite: bool = False,
    hub_updated: str | None = None,
    expected_id: str | None = None,
) -> "FlowMessage":
    """Extract .flowmsg into the message's STAGING area, return FlowMessage.

    ``expected_id`` is the message a pull asked for: a bundle that names another one is refused.

    File-backed assets (skill, agent, workflow, chart, spec, prompt,
    markdown, plan, command, rule) and git-transfer assets are NOT copied into
    any project or indexed here. The extracted tree persists under the
    FlowMessage's record-data dir (``download/`` + ``unpacked/`` — see
    ``fs_store/operations/flow_message.py``) and each such attachment is
    represented by a staged ``MessageAttachment`` row (scope=None). The user
    reviews and explicitly installs via the ``message_attachment`` install
    action — that is where copy + reindex (today's restore primitives) run.
    Consent boundary: nothing a sender ships becomes live for agents (skills,
    commands, rules, repo clones) without an explicit install.

    Git-REFERENCE artifacts still materialize their DB row here: that writes no
    filesystem state and no agent work area — resolving the checkout is already
    an explicit wizard step on open.

    Row-only PAYLOAD types with ``TypeInfo.receive_policy == "auto"``
    (claude_session, flowpad_diagnosis) are staged like every payload entry
    and then installed IMMEDIATELY through ``handle_attachment_install`` —
    'auto' waives the review gate for passive, non-executable content, not the
    pipeline. TRANSPORT entries (conversation, its flow_messages,
    remote_worker_session snapshots) are not attachments at all — they are the
    message plumbing itself and always materialize here. TASK additionally
    materializes a slim row for the conversation branch, but its chip state
    follows the MessageAttachment (staged until reviewed+installed).

    Raises ``FlowMessageExistsError`` on a FLOW_MESSAGE header conflict when
    overwrite=False.
    """
    from flow_sdk._compat import UTC
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.builtin.task import Task
    from flow_sdk.builtin.user import User

    tmp_root = Path(tempfile.mkdtemp(prefix="flowmsg_unpack_"))
    try:
        # 1. Extract zip. On Windows, anchor extraction at an extended-length
        # (``\\?\``) path so members whose full path exceeds the 260-char
        # MAX_PATH still extract instead of raising FileNotFoundError mid-way
        # (which would silently abort the whole unpack). Hardening in depth —
        # the packer already strips the deep `.venv`/cache trees that used to
        # trip this; this keeps a legitimately-deep asset from breaking a share.
        def _extract() -> None:
            from flow_sdk.utils.archive import safe_extract_zip  # noqa: PLC0415

            # The one extractor for sender-controlled archives: zip-slip and
            # zip-bomb refused, symlink members skipped.
            safe_extract_zip(zip_path, tmp_root)

        # Off-thread: a multi-MB bundle extraction on the sync path must not
        # stall the event loop (same rationale as the indexer's I/O-to-threads).
        await asyncio.to_thread(_extract)

        # 2. Read the top-level FlowMessage envelope (new: flow_message.json;
        #    legacy bundles: header.json).
        msg_data = _read_top_level_header(tmp_root)
        if msg_data is None:
            raise ValueError("Invalid .flowmsg: missing flow_message.json/header.json")
        msg_data.pop("expand", None)  # strip transient field before validation
        msg_data.pop("metadata", None)  # what the hub writes on a message; this header is its sender's
        gives_asset = _gives_asset(msg_data.get("attachment"))

        # Resolve owner
        local_user = await User.get_one({"uname": "local"})
        owner_typeid = local_user.typeid if local_user else None

        # Resolve the top-level FM id EARLY — the staging dirs are keyed by it.
        # The sender wrote this id and it names the staging folder: it is an id, never a path, and
        # the one that was asked for, or the bundle is refused before anything is written.
        header_id = msg_data.get("id")
        if header_id and not (is_valid_uuid(header_id) and expected_id in (None, header_id)):
            raise ValueError("Invalid .flowmsg: its message id is not the one that was asked for")
        top_fm_id = header_id or FlowMessage.allocate_id(msg_data)

        # Persist the bundle into the message's record-data dir: raw zip under
        # download/, extracted tree under unpacked/ (the STAGING area install
        # reads from later). The materializer stages each replacement before
        # publishing it; install state lives on MessageAttachment rows,
        # not in these folders, so it survives.
        from flow_sdk.builtin.flow_message import BODY_FILENAME as _BODY_FILENAME  # noqa: PLC0415
        from flow_sdk.fs_store.operations import flow_message as fm_data_ops  # noqa: PLC0415

        def _canonicalize_arcs() -> None:
            """Back-compat: rename any legacy ``<type>-@<id>`` entry dir (from a
            bundle produced before the uname-sigil cleanup) to the canonical
            ``<type>-<id>``, so the persisted staging, ``unpacked_path``, and the
            installer's recomputed ``record_stem`` all agree on the same key."""
            for sub in ("attachment", "metadata"):
                d = tmp_root / sub
                if not d.is_dir():
                    continue
                for entry in list(d.iterdir()):
                    if not entry.is_dir():
                        continue
                    parsed = _parse_entry_key(entry.name)
                    if parsed is None:
                        continue
                    canonical = _entry_key(*parsed)
                    target = entry.parent / canonical
                    if canonical != entry.name and not target.exists():
                        entry.rename(target)

        _canonicalize_arcs()

        def _persist_staging() -> None:
            from flow_sdk.assets.materialize import materialize_asset_sync

            dl_dir = fm_data_ops.download_dir(top_fm_id)
            materialize_asset_sync(Path(zip_path), dl_dir / _BODY_FILENAME, overwrite=True)
            materialize_asset_sync(tmp_root, fm_data_ops.unpacked_dir(top_fm_id), overwrite=True)

        await asyncio.to_thread(_persist_staging)

        attachment_dir = tmp_root / "attachment"

        # 3. Conflict check: detect if the top-level FlowMessage already exists, but do NOT
        # raise yet — we still need to process attachments (step 4) so the conversation.jsonl
        # is merged and the Conversation entity is updated even on re-unpacks.
        top_fm_id_check = msg_data.get("id")
        top_fm_already_exists = False
        if top_fm_id_check and not overwrite:
            existing_top = await _check_entity_exists(BuiltinEntityType.FLOW_MESSAGE.value, top_fm_id_check)
            if existing_top:
                top_fm_already_exists = True

        # 4. Materialize attachments
        # Process in dependency order: prompt/spec → task → conversation → flow_message
        _TYPE_ORDER = {
            EntityType.PROMPT.value: 0,
            BuiltinEntityType.SPEC.value: 0,
            BuiltinEntityType.TASK.value: 1,
            BuiltinEntityType.CONVERSATION.value: 2,
            BuiltinEntityType.FLOW_MESSAGE.value: 3,
        }

        def _entry_sort_key(p: Path) -> int:
            try:
                t, _ = parse_record_stem(p.name)
            except ValueError:
                t = ""
            return _TYPE_ORDER.get(t, 99)

        conversation_id: str | None = None
        task_id: str = ""
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        # The conversation this bundle belongs to (best-effort, for stamping
        # conversation_id on the staged MessageAttachment rows so the UI can
        # query them per conversation). No project is resolved here anymore —
        # staging needs none; install resolves its target explicitly.
        staging_conv_id = (msg_data.get("conversation_id") or "").strip() or next(
            (
                TypeId(c).id
                for c in (msg_data.get("shared_context_entities") or [])
                if TypeId(c).type == BuiltinEntityType.CONVERSATION.value
            ),
            None,
        )
        # If the receiver already bound this conversation to a local project
        # (picked one for an earlier attachment), every attachment in it — now
        # and later — installs straight into that project instead of staying
        # staged / user-scoped. Best-effort: a lookup miss falls back to the
        # unbound staging path.
        bound_project_id = None
        if staging_conv_id:
            try:
                _bound_conv = await Conversation.get_one({"id": staging_conv_id})
                bound_project_id = getattr(_bound_conv, "project_id", None) or None
            except Exception:
                logger.warning(
                    "[unpack] bound-project lookup failed for conv %s; staging unbound",
                    staging_conv_id,
                    exc_info=True,
                )
        staged_mas: list = []

        # Git provenance/placement map (type-@id -> GitOrigin dict). Optional; only
        # present when the sender packed assets that lived inside a git repo. Used
        # to (a) place assets at their repo-relative path — already encoded in the
        # bundle layout by the packer — and (b) stamp ``origin`` on the
        # materialized receiver entities after reindex.
        # Origin map (fs_origins.json): kind-tagged FSOrigin dicts (a dict with
        # no ``kind`` reads as git downstream).
        git_origins_map: dict = _read_origin_map(tmp_root)

        git_transfers_map: dict = {}
        _gt_path = tmp_root / _GIT_TRANSFERS_FILE
        if _gt_path.exists():
            try:
                git_transfers_map = json.loads(_gt_path.read_text(encoding="utf-8")) or {}
            except Exception:
                logger.warning("[bundle] unreadable %s; ignoring", _GIT_TRANSFERS_FILE, exc_info=True)

        # Message-level sender share options (currently: create_bookmark). Stamped
        # onto each staged MessageAttachment so install can mint a favorite.
        create_bookmark = False
        _so_path = tmp_root / _SHARE_OPTIONS_FILE
        if _so_path.exists():
            try:
                _share_opts = json.loads(_so_path.read_text(encoding="utf-8")) or {}
                create_bookmark = bool(_share_opts.get("create_bookmark"))
            except Exception:
                logger.warning("[bundle] unreadable %s; ignoring", _SHARE_OPTIONS_FILE, exc_info=True)
            else:
                await _stamp_sender_project(staging_conv_id, _share_opts, owner_typeid)

        # Every git-transfer entry (file-backed asset OR graph artifact) is STAGED
        # like a file-backed asset — nothing materializes at download; the row +
        # any favorite are gated behind an explicit install.
        for key, transfer in sorted(git_transfers_map.items()):
            parsed = _parse_entry_key(key)
            if parsed is None:
                continue
            # Git-TRANSFER entry (file-backed asset OR a graph artifact). STAGED —
            # the clone/pull (file-backed) or the graph-row materialize (artifact)
            # runs inside the explicit install action, not at download.
            entry_type, entry_id = parsed
            gt_payload = _read_transfer_metadata(tmp_root, transfer)
            raw_origin = git_origins_map.get(key)
            # The transfers manifest carries both git transfers AND copy-mode
            # webapp-artifact byte carriers. Honor the per-entry mode: git points
            # unpacked_path at the metadata file; copy points it at the staged
            # bytes dir (attachment/<key>/) and forces project-only install (a
            # webapp can't live under ~/.claude).
            _tmode = (transfer or {}).get("transfer_mode") or "git"
            if _tmode in (_TRANSFER_MODE_COPY, _TRANSFER_MODE_BOTH):
                _unpacked = fm_data_ops.staged_entry_rel_path(key)
                # A shared file may live in the recipient's own folder; a webapp needs a project.
                _user_scope: bool | None = bool((transfer or {}).get("single_file"))
            else:
                _unpacked = str(transfer.get("metadata_path") or "")
                _user_scope = None
            staged_mas.append(
                await _stage_attachment(
                    top_fm_id=top_fm_id,
                    conversation_id=staging_conv_id,
                    entry_key=key,
                    entry_type=entry_type,
                    entry_id=entry_id,
                    unpacked_path=_unpacked,
                    name=(gt_payload.get("name") or None),
                    description=(gt_payload.get("description") or None),
                    origin=raw_origin if isinstance(raw_origin, dict) else None,
                    git_transfer=transfer if isinstance(transfer, dict) else None,
                    transfer_mode=_tmode,
                    user_scope_allowed=_user_scope,
                    create_bookmark=create_bookmark,
                    owner_typeid=owner_typeid,
                )
            )

        unpack_ctx = _UnpackCtx(
            tmp_root=tmp_root,
            top_fm_id=top_fm_id,
            staging_conv_id=staging_conv_id,
            bound_project_id=bound_project_id,
            overwrite=overwrite,
            owner_typeid=owner_typeid,
            create_bookmark=create_bookmark,
            msg_data=msg_data,
            task_id=task_id,
            hub_updated=hub_updated,
            staged_mas=staged_mas,
        )
        if attachment_dir.exists():
            for entry_dir in sorted(attachment_dir.iterdir(), key=_entry_sort_key):
                if not entry_dir.is_dir():
                    continue
                name = entry_dir.name
                parsed = _parse_entry_key(name)
                if parsed is None:
                    continue
                entry_type, entry_id = parsed

                # FILE-BACKED ASSET FAMILY (TypeInfo.main_subdir set): one branch
                # for skill/agent/workflow/chart/spec/prompt/markdown/plan/
                # command/rule. STAGED — the subtree already persists under the
                # message's unpacked/ dir; record a MessageAttachment row so the
                # UI can review + explicitly install (copy + reindex live in the
                # install action, not here).
                info = SchemaRegistry.get(entry_type)
                if info is not None and getattr(info, "main_subdir", None) is not None:
                    if name in git_transfers_map:
                        continue  # staged above as a git-transfer attachment
                    said = _attachment_snapshot(entry_dir, entry_type)
                    file_ma = await _stage_attachment(
                        top_fm_id=top_fm_id,
                        conversation_id=staging_conv_id,
                        entry_key=name,
                        entry_type=entry_type,
                        entry_id=entry_id,
                        unpacked_path=fm_data_ops.staged_entry_rel_path(name),
                        name=said.name,
                        title=said.title,
                        description=said.description,
                        origin=(git_origins_map.get(name) or None),
                        create_bookmark=create_bookmark,
                        owner_typeid=owner_typeid,
                    )
                    staged_mas.append(file_ma)
                    # TASK rides the generic staged→install→reindex path like any
                    # folder asset, BUT a collaboration bundle also carries a
                    # CONVERSATION whose branch (below) wants the Task row to exist
                    # for its perm-dir slug + chip resolution. Install/reindex runs
                    # later, so materialize a slim row NOW from the staged
                    # ``task.md`` frontmatter. Sender-local keys never travel in
                    # ``task.md`` (the whitelist in ``_task_default_body``), so
                    # there is nothing to re-strip. project_id stays receiver-null;
                    # the mapping dialog stamps the local project.
                    if entry_type == BuiltinEntityType.TASK.value:
                        task_data = _read_task_md_header(entry_dir)
                        if task_data is not None:
                            task_id = task_data.get("id") or entry_id
                            bundle_sender_email = task_data.get("sender_email") or ""
                            bundle_sender_name = task_data.get("sender_name") or None
                            if bundle_sender_email:
                                await User.upsert_contact(email=bundle_sender_email, name=bundle_sender_name)
                            task_payload = {
                                **task_data,
                                "id": task_id,
                                "title": task_data.get("title", ""),
                                "status": task_data.get("status", "to_do"),
                                "spec_type": task_data.get("spec_type") or None,
                                "project_id": None,
                                # DOWNLOADED carries NO scope — the install
                                # action stamps the chosen user/project scope
                                # (docs/collab/messages-and-attachments.md §6).
                                # Declared explicitly so the save chokepoint
                                # honors it instead of deriving 'user' from the
                                # phantom user-home placement of a row that is
                                # never written to disk.
                                "scope": None,
                            }
                            existing_task = await Task.get_one({"id": task_id})
                            if existing_task is None or overwrite:
                                await _save_entity_db_only(Task.model_validate(task_payload), owner_typeid)
                            elif _fill_merge_entity(
                                existing_task,
                                task_payload,
                                ("id", "type", "project_id", "status"),
                            ):
                                await _save_entity_db_only(existing_task, owner_typeid)
                    # Conversation already bound to a project → install this
                    # attachment straight in instead of leaving it staged: nobody
                    # pressed Install, so nothing in it starts, and what would run
                    # by itself waits for them. An asset given on purpose
                    # (``asset_share``) installs only for who asked for it.
                    waits = gives_asset or await file_ma.runs_when_installed()
                    if bound_project_id and file_ma.id and not waits:
                        from flow_sdk.app.actions.message_attachment_action import (  # noqa: PLC0415
                            handle_attachment_install,
                        )

                        _res = await handle_attachment_install(
                            file_ma.id,
                            "project",
                            bound_project_id,
                            overwrite=overwrite,
                            someone_typeid=owner_typeid,
                            start=False,
                        )
                        if getattr(_res, "status", None) != "SUCCESS":
                            logger.warning(
                                "[unpack] conv-bound auto-install failed for %s-%s: %s",
                                entry_type,
                                entry_id,
                                getattr(_res, "message", _res),
                            )
                    continue

                if getattr(SchemaRegistry.get(entry_type), "receive_policy", None) == "auto":
                    await _unpack_auto_policy_entry(entry_dir, name, entry_type, entry_id, unpack_ctx)
                elif entry_type in _HEADER_UNPACKERS:
                    result = await _HEADER_UNPACKERS[entry_type](entry_dir, entry_id, unpack_ctx)
                    if entry_type == BuiltinEntityType.CONVERSATION.value and result:
                        conversation_id = result

        # 5. Resolve FILE attachment paths and materialize the top-level FlowMessage
        # via the unified write path. ``materialize_flow_message`` saves the
        # FM, appends a typed Pointer to conversation.jsonl, projects
        # message_ids/message_count, and dispatches WS sync (FM CREATE then
        # Conversation UPDATE) — same sequence every other producer uses.
        from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message

        # (top_fm_id was resolved early — the staging dirs are keyed by it.)
        # Stage raw FILE attachments (the OS-file-picker lane) as MessageAttachment
        # rows so they join the same download→review→install flow as asset
        # entities. Runs BEFORE _rewrite_file_attachments, which reads the FILE
        # sources from ``attachment/files/`` in tmp_root and then rewrites their
        # ``data`` to the receiver-side embedded VFS subpath.
        staged_mas.extend(
            await _stage_file_attachments(
                msg_data,
                tmp_root,
                top_fm_id,
                staging_conv_id,
                owner_typeid,
            )
        )
        _rewrite_file_attachments(msg_data, tmp_root, top_fm_id)
        msg_data["id"] = top_fm_id
        if not msg_data.get("conversation_id") and conversation_id:
            msg_data["conversation_id"] = conversation_id
        target_conv_id = (
            conversation_id
            or msg_data.get("conversation_id")
            or next(
                (
                    TypeId(c).id
                    for c in msg_data.get("shared_context_entities", [])
                    if TypeId(c).type == BuiltinEntityType.CONVERSATION.value
                ),
                None,
            )
        )
        # Lightweight bundles (no Conversation attachment dir, no
        # shared_context_entities entry) still reference the parent
        # conversation as a TypeId attachment — recover it from there so the
        # FM materializes via the conversation path instead of orphan-saving.
        if not target_conv_id:
            for att in msg_data.get("attachment", []) or []:
                if not isinstance(att, dict):
                    continue
                if att.get("attachment_type") != "type_id":
                    continue
                ref = att.get("data") or ""
                try:
                    tid = TypeId(ref)
                except Exception:
                    continue
                if tid.type == BuiltinEntityType.CONVERSATION.value:
                    target_conv_id = tid.id
                    if not msg_data.get("conversation_id"):
                        msg_data["conversation_id"] = target_conv_id
                    break
        if top_fm_already_exists and not overwrite and not conversation_id:
            # A body pull fills an already-received header. Header-only bundles
            # need not include a Conversation payload to identify that same row.
            # Keep the conflict for standalone imports or a different parent.
            existing_top = await FlowMessage.get_one({"id": top_fm_id_check}) if target_conv_id else None
            if existing_top is None or existing_top.conversation_id != target_conv_id:
                raise FlowMessageExistsError([{"type": BuiltinEntityType.FLOW_MESSAGE.value, "id": top_fm_id_check}])
        if not target_conv_id:
            # Bundle has no conversation pointer — fall back to a bare save.
            top_fm = FlowMessage.model_validate(FlowMessage.accepted_from_hub(msg_data))
            top_fm.id = top_fm_id
            derive_from_hub(top_fm, msg_data)
            saved_fm = await top_fm.save(owner_typeid)
            await _notify_staged_attachments(staged_mas)
            return saved_fm

        # Send-time precedence, one place: the header (post-2026-06-30 senders) →
        # the pointer index the bundle already carries (pre-fix senders) → now().
        # Recovered time goes onto the ROW too, not just the pointer: the row's
        # ``created_date`` is what the stream inbox sorts on, and a ``now()`` there is
        # self-sealing (it outranks the hub, so no later sync repairs it).
        # Same restore as the attachment entry above — this path is reached when the
        # bundle has no per-message attachment entry, so the row is born here instead.
        _restore_send_time(msg_data, tmp_root, top_fm_id, hub_updated)
        bundle_ts = msg_data.get("created_date") or datetime.now(UTC).isoformat()
        top_fm = await materialize_flow_message(
            msg_data,
            conversation_id=target_conv_id,
            someone_typeid=owner_typeid,
            bundle_ts=bundle_ts,
            # A .flowmsg bundle is a hub-delivered message; its row mirrors a
            # hub counterpart.
            remote=True,
        )

        # Entity-event channel: useEntity hooks in the UI re-render on this,
        # not just send_resource_sync. Keep the explicit notify in addition to
        # the WS sync materialize_flow_message already dispatched.
        try:
            conv_to_notify = await Conversation.get_one({"id": target_conv_id})
            if conv_to_notify:
                await conv_to_notify.notify_updated()
        except Exception:
            pass

        # 7. Announce the staged attachments LAST — after the FM CREATE and the
        # Conversation UPDATE above — so the message bubble exists before its
        # chips flip from "Download" to staged. Backfill conversation_id on rows
        # staged before the conversation resolved (lightweight bundles).
        for ma in staged_mas:
            if not getattr(ma, "conversation_id", None) and target_conv_id:
                ma.conversation_id = target_conv_id
                await ma.save(owner_typeid, notify=False)
        await _notify_staged_attachments(staged_mas)
        return top_fm
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


async def _check_entity_exists(entity_type: str, entity_id: str) -> bool:
    """Return True if an entity of the given type+id already exists in the DB."""
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.builtin.spec import Spec
    from flow_sdk.builtin.task import Task

    type_map = {
        BuiltinEntityType.SPEC.value: Spec,
        BuiltinEntityType.TASK.value: Task,
        BuiltinEntityType.CONVERSATION.value: Conversation,
        BuiltinEntityType.FLOW_MESSAGE.value: FlowMessage,
    }
    cls = type_map.get(entity_type)
    if cls is None:
        return False
    result = await cls.get_one({"id": entity_id})
    return result is not None


# ---------------------------------------------------------------------------
# Re-homing a packed body onto a new message (message templating)
# ---------------------------------------------------------------------------

#: Packed-header fields that belong to one send; a re-homed header takes them from the new message.
_SEND_FIELDS = ("id", "conversation_id", "sender_id", "sender_name", "receiver_address", "receiver_address_type",
                "created_date", "updated_date")


def _rehome_header(raw: bytes, new_message: dict) -> bytes:
    """A packed message header re-tied to ``new_message`` (from ``message_template.instantiate``).

    The content is re-derived from THIS header (its attachment paths are the packed form,
    ``attachment/files/<name>``, not the stored row's); of the other header fields
    (``_FM_FIELDS``) only those that are not about one send are kept.
    """
    from flow_sdk.builtin.message_template import instantiate, template_from  # noqa: PLC0415

    packed = json.loads(raw)
    fresh = instantiate(
        template_from(packed),
        conversation_id=new_message["conversation_id"],
        sender_id=new_message.get("sender_id"),
        sender_name=new_message.get("sender_name") or "",
        message_id=new_message["id"],
    )
    kept = {k: v for k, v in packed.items() if k in _FM_FIELDS and k not in _SEND_FIELDS}
    return json.dumps({**kept, **fresh}, default=_json_default, ensure_ascii=False).encode("utf-8")


def rehome_bundle(bundle: bytes, new_message: dict) -> bytes:
    """A stored ``.flowmsg`` re-homed onto ``new_message``: bytes in, bytes out, in memory.

    The envelope and the source message's own entry are rewritten to the new message (the entry
    renamed to its id); the source conversation's entry — its id, members, title and history — is
    dropped. Every other entry (files, assets, a conversation shared AS content) is copied as is,
    without re-compressing it.
    """
    import io  # noqa: PLC0415

    with zipfile.ZipFile(io.BytesIO(bundle)) as src:
        names = set(src.namelist())
        envelope = _FLOW_MESSAGE_FILE if _FLOW_MESSAGE_FILE in names else _LEGACY_HEADER_FILE
        source = json.loads(src.read(envelope))
        own_message = f"attachment/{_entry_key(BuiltinEntityType.FLOW_MESSAGE.value, source.get('id') or '')}/"
        own_conversation = f"attachment/{_entry_key(BuiltinEntityType.CONVERSATION.value, source.get('conversation_id') or '')}/"
        new_entry = f"attachment/{_entry_key(BuiltinEntityType.FLOW_MESSAGE.value, new_message['id'])}/"
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as dst:
            for info in src.infolist():
                name = _canonical_member(info.filename)
                if name.startswith(own_conversation):
                    continue
                if name == envelope or name == own_message + "header.json":
                    target = envelope if name == envelope else new_entry + "header.json"
                    dst.writestr(target, _rehome_header(src.read(info), new_message), zipfile.ZIP_DEFLATED)
                    continue
                if name.startswith(own_message):
                    name = new_entry + name[len(own_message):]
                copy = zipfile.ZipInfo(name, info.date_time)
                copy.compress_type, copy.external_attr = info.compress_type, info.external_attr
                dst.writestr(copy, src.read(info))
        return out.getvalue()


def _canonical_member(name: str) -> str:
    """A member path with a legacy ``<type>-@<id>`` entry dir read as the canonical ``<type>-<id>``."""
    parts = name.split("/")
    if len(parts) > 1 and parts[0] == "attachment" and (parsed := _parse_entry_key(parts[1])):
        parts[1] = _entry_key(*parsed)
    return "/".join(parts)
