"""Conversation operations — free functions over FSRecord(type='conversation').

Conversation layout::

    <records_data_root>/conversation/conversation-@<id>/conversation.jsonl

Each line in the jsonl is a typed ``Pointer`` to a FlowMessage record.

Surface (all free functions, no class):
- ``default_data_dir(record_id)`` / ``default_jsonl_path(record_id)``
- ``message_pointers(rec)`` / ``append_message_pointer(rec, mid, ts)``
- ``append_pointer(rec, p)`` / ``write_pointers(rec, ptrs)``
- ``prune_message_pointer(rec, mid)`` / ``prune_message_pointers(rec, mids)``
- ``from_jsonl(jsonl_path, parent_id, record_id, *, parent_type)``
- ``project_pointers_to_entity(rec, notify)``
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from flow_sdk._compat import UTC
from flow_sdk.fs_store import Pointer
from flow_sdk.fs_store.fs_record import FSRecord, write_text_if_changed
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.type_id import TypeId


def default_data_dir(record_id: str) -> Path:
    if not record_id:
        raise ValueError("record_id is required")
    from flow_sdk.fs_store.record_paths import data_dir_for

    return data_dir_for(RecordType.CONVERSATION, record_id)


def default_jsonl_path(record_id: str) -> Path:
    return default_data_dir(record_id) / "conversation.jsonl"


def _jsonl_path_for(rec: FSRecord) -> Path | None:
    rid = rec.id
    return default_jsonl_path(rid) if rid else None


def message_pointers(rec: FSRecord) -> list[Pointer]:
    path = _jsonl_path_for(rec)
    if not path or not path.exists():
        return []
    out: list[Pointer] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(Pointer.from_jsonl_line(line))
            except Exception:
                continue
    except Exception:
        pass
    return out


def append_message_pointer(rec: FSRecord, message_id: str, timestamp: str) -> Pointer:
    """Append a pointer line for a FlowMessage and return the Pointer."""
    path = _jsonl_path_for(rec)
    if not path:
        raise ValueError("FSRecord has no id; cannot resolve jsonl path")
    path.parent.mkdir(parents=True, exist_ok=True)
    ptr = Pointer(TypeId(type=Pointer.DEFAULT_MESSAGE_TYPE, id=message_id), timestamp)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(ptr.to_jsonl_line() + "\n")
    return ptr


def append_pointer(rec: FSRecord, pointer: Pointer) -> None:
    path = _jsonl_path_for(rec)
    if not path:
        raise ValueError("FSRecord has no id; cannot resolve jsonl path")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(pointer.to_jsonl_line() + "\n")


def write_pointers(rec: FSRecord, pointers: list[Pointer]) -> None:
    path = _jsonl_path_for(rec)
    if not path:
        raise ValueError("FSRecord has no id; cannot resolve jsonl path")
    # Identical-content rewrites are skipped: the record freshness fingerprint
    # is mtime+size, so a byte-identical rewrite would still read as "source
    # changed" and re-arm the GET-time record refresh — the authoritative
    # reconcile calls this on every conversation open.
    write_text_if_changed(path, "".join(p.to_jsonl_line() + "\n" for p in pointers))


async def prune_message_pointer(rec: FSRecord, flow_message_id: str, notify: bool = True) -> bool:
    """Drop the pointer to ``flow_message_id`` from the conversation index and
    re-project. Mirror of ``append_message_pointer`` for removal.

    Pointer ids may carry the local ``@`` marker (``flow_message-@<id>``) while
    the caller passes the bare id, so both sides are normalised before compare.
    Idempotent: returns ``False`` (no re-projection) when the pointer is absent.
    """
    return await prune_message_pointers(rec, [flow_message_id], notify=notify)


async def prune_message_pointers(rec: FSRecord, flow_message_ids: list[str], notify: bool = True) -> bool:
    """``prune_message_pointer`` for several messages of one conversation: one index write and ONE
    re-projection. The projection reads the whole thread, so pruning a purge's messages one at a time
    cost the thread's length each (250 messages: 100-180s)."""
    targets = {t for t in ((i or "").lstrip("@") for i in flow_message_ids) if t}
    if not targets:
        return False
    pointers = message_pointers(rec)
    kept = [p for p in pointers if (p.id or "").lstrip("@") not in targets]
    if len(kept) == len(pointers):
        return False
    write_pointers(rec, kept)
    await project_pointers_to_entity(rec, notify=notify)
    return True


def from_jsonl(
    jsonl_path: Path,
    parent_id: str,
    record_id: str,
    *,
    parent_type: str = RecordType.TASK,
) -> FSRecord:
    """Construct an FSRecord for the canonical conversation.jsonl path.

    ``jsonl_path`` is accepted for callsite back-compat but the record always
    resolves its data file via ``default_jsonl_path(record_id)``.
    """
    canonical = default_jsonl_path(record_id)
    canonical.parent.mkdir(parents=True, exist_ok=True)
    if not canonical.exists():
        canonical.touch()
    rec = FSRecord(
        type=RecordType.CONVERSATION,
        id=record_id,
        name=f"conversation-{parent_id[:8]}" if parent_id else f"conversation-{record_id[:8]}",
        parent_id=parent_id,
        parent_type=parent_type,
    )
    if parent_type == RecordType.TASK:
        rec.__dict__["task_id"] = parent_id
    rec.asset_ref = FSRef(canonical)
    return rec


async def project_pointers_to_entity(rec: FSRecord, notify: bool = True) -> None:
    """Mirror the conversation's messages into ``message_ids``/``message_count``/``attachment_count``
    and set ``conv.updated_date`` to the conversation's recency.

    Membership and ORDER now come from the parent→child ``is_child`` edges,
    ordered by ``created_date`` — not from the on-disk pointer index. The jsonl
    keeps its other three jobs (outbound outbox, recipient-side import,
    DB-rebuild durability) and is still appended; it simply stopped being the
    ordering source, so there is one representation of "which messages are in
    this conversation" instead of two that could silently disagree.

    Edges are newer than the data, so a conversation that predates them has
    none — reading edges alone would blank its projection. The drift check
    below backfills first and re-reads; a converged conversation pays one set
    comparison and writes nothing.

    ONE CLOCK: a message has an EVENT time (when the human sent it) and
    PROCESSING times (when a row was written); rendering the second as the
    first is how a year-old Slack backfill once read "11h ago", and how a
    read receipt made a two-day-old message read "1h ago".

    * ORDER and the pointer ``ts`` — where a message sits in the feed and the
      time on its bubble — read ``FlowMessage.occurred_at``
      (``sent_at or created_date``). A message's place is fixed when it is
      sent; no later bookkeeping may move it.
    * RECENCY — the conversation's ``updated_date``, the stream inbox's "Xm ago"
      and sort key — is the newest message's ``occurred_at`` (``Conversation.recency``),
      which for a hub conversation is the hub's own ``latest_message_at``.

    A message's ``updated_date`` is read by neither: the hub re-saves its row
    on a delivery or read receipt, the next sync adopts that stamp, and reading
    it once reordered a conversation and floated threads nobody had written in.
    See ``occurred_at``. With NO messages there is no max to take — see the
    empty-case comment below.
    """
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.fs_store.pointer import Pointer
    from flow_sdk.fs_store.type_id import TypeId

    conv = await Conversation.get_one({"id": rec.id})
    if not conv:
        return

    messages = await conv.messages_by_edge()
    # Legacy data (or a lost edge) — heal from the pointer index / conversation_id
    # before deriving anything, then re-read. Skipped entirely once converged.
    pointer_ids = {p.id for p in message_pointers(rec)}
    if pointer_ids - {m.id for m in messages}:
        await conv.ensure_message_edges()
        messages = await conv.messages_by_edge()

    new_count = len(messages)
    new_attachments = Conversation.count_listed_files(messages)
    new_ids = (
        json.dumps(
            [
                Pointer(
                    TypeId(type=Pointer.DEFAULT_MESSAGE_TYPE, id=m.id),
                    (m.occurred_at.isoformat() if m.occurred_at is not None else ""),
                ).to_dict()
                for m in messages
            ]
        )
        if messages
        else None
    )

    new_updated = Conversation.recency(messages)
    if new_updated is None:
        # No messages ⇒ no message activity ⇒ the honest recency is the birth
        # time. NEVER ``now()``: an empty conversation has not just happened, and
        # since ``updated_date`` is the stream inbox sort key, stamping the current time
        # here promoted every message-less conversation above genuinely recent
        # mail on each catch-up that touched it. It also never converged — a
        # fresh ``now()`` differs from the stored value every time, so the row
        # re-saved and re-broadcast on every single sync. Reading ``created_date``
        # (rather than keeping the stored value) is also what lets a row already
        # carrying a fabricated timestamp repair itself on its next touch.
        new_updated = Conversation._as_datetime(conv.created_date)

    projection = {"message_ids": new_ids, "message_count": new_count, "attachment_count": new_attachments}
    projection_changed = any(getattr(conv, k) != v for k, v in projection.items())
    recency_changed = Conversation._as_datetime(conv.updated_date) != new_updated
    if not projection_changed and not recency_changed:
        return
    await _write_projection(conv.id, projection if projection_changed else {}, new_updated, notify=notify)


async def _write_projection(conversation_id: str, projection: dict, recency, *, notify: bool) -> None:
    """Save a derived projection on the row as it is now: deriving it read the thread, and the row moved on since."""
    from flow_sdk.builtin.conversation import _PROJECTION_SENTINEL, Conversation

    local_user_typeid = await _resolve_local_owner_typeid()
    async with Conversation.held(conversation_id) as conv:
        if conv is None:
            return
        for field, value in projection.items():
            conv._set_projection(field, value, _PROJECTION_SENTINEL)
        # The projection write IS the "reconciled from hub/disk" moment for a
        # conversation — make it observable on the row the UI renders. Normal
        # field (not in _PROJECTED_FIELDS), so no sentinel needed.
        conv.fetched_at = datetime.now(UTC)
        conv.updated_date = recency
        await conv.save(local_user_typeid, notify=notify)


def _utc(value: "datetime | None") -> "datetime | None":
    """A stored time with no zone is UTC; comparing it with a zoned one would raise."""
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


async def advance_projection(rec, fm, *, notify: bool) -> None:
    """Project one message just appended to ``rec``, without reading the whole thread.

    ``project_pointers_to_entity`` reads every message to derive the projection; on each send
    that cost grew with the thread (900 messages: 1.2-4.3s a send against 0.1-0.5s without it,
    2026-12-03). When the stored projection is the thread before ``fm`` and ``fm`` is its newest
    message, the new projection is the old one plus ``fm``. Anything else (a stale or legacy
    projection, a message landing out of order) takes the full derivation, which also heals.
    """
    from flow_sdk.builtin.conversation import Conversation

    conv = await Conversation.get_one({"id": rec.id})
    if not conv:
        return
    try:
        stored = json.loads(conv.message_ids) if conv.message_ids else []
        stored_ids = {TypeId(p["typeid"]).id for p in stored}
    except (TypeError, ValueError, KeyError):
        stored = None
    before = {p.id for p in message_pointers(rec)} - {fm.id}
    at = _utc(Conversation._as_datetime(fm.occurred_at))
    # The newest message's time is read from the stored pointers, never from ``conv.updated_date``: the caller's
    # ``sync_to_db`` has just stamped that with the jsonl's mtime (now), which no message's send time reaches.
    times = [_utc(Conversation._as_datetime(p.get("ts") or None)) for p in stored or []]
    converged = (
        stored is not None
        and conv.message_count == len(stored)
        and stored_ids == before
        and None not in times
    )
    if not converged or at is None or any(at < t for t in times):
        await project_pointers_to_entity(rec, notify=notify)
        return
    pointer = Pointer(TypeId(type=Pointer.DEFAULT_MESSAGE_TYPE, id=fm.id), fm.occurred_at.isoformat()).to_dict()
    projection = {
        "message_ids": json.dumps([*stored, pointer]),
        "message_count": len(stored) + 1,
        "attachment_count": (conv.attachment_count or 0) + Conversation.count_listed_files([fm]),
    }
    await _write_projection(conv.id, projection, at, notify=notify)


async def _resolve_local_owner_typeid():
    try:
        from flow_sdk.builtin.user import User

        u = await User.get_one({"uname": "local"})
        return u.typeid if u else None
    except Exception:
        return None
