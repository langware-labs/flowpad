"""Single write path for FlowMessage records.

Every producer (REST POST, hub-mirror sync, .flowmsg bundle unpack, draft
send, future email pull) goes through ``materialize_flow_message`` so that:

* the FlowMessage is saved before the conversation is notified,
* the typed Pointer is appended to the canonical ``conversation.jsonl``,
* ``Conversation.message_ids`` / ``message_count`` are projected via
  ``ConversationRecord.sync_to_db`` (never mutated by application code),
* WS sync is dispatched in load-bearing order: FM CREATE first, then
  Conversation UPDATE.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from datetime import datetime
from typing import Optional

from flow_sdk._compat import UTC
from flow_sdk.builtin.conversation import Conversation, conversation_row_lock
from flow_sdk.builtin.flow_message import (
    FlowMessage,
    FlowMessageKind,
    derive_guest_message,
    derive_help_request_kind,
    derive_issue_reply,
    derive_it_reply,
    derive_session_fields,
    derive_steer,
    derive_ticket_event,
    session_snapshot_from_header,
)
from flow_sdk.core.entity.entity_model import remote_reflection
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.fs_store.operations.conversation import (
    advance_projection,
    append_message_pointer,
    default_jsonl_path,
    from_jsonl,
    message_pointers,
)
from flow_sdk.fs_store.record_types import RecordType

logger = logging.getLogger(__name__)


#: Bare rows already asked about in this process: a hub that answers nothing is not asked again per message.
_ASKED_HUB: set[str] = set()


async def _with_hub_metadata(conv: Conversation, someone_typeid) -> Conversation:
    """A conversation first met through one of its hub messages takes the hub's own row (kind, status, who opened
    it): a help-desk ticket the hub opened for this person (their welcome) is a ticket here too, not a bare chat.
    Best effort -- the bare row stands when the hub answers nothing."""
    from flow_sdk.app.actions.flow_message_action import _upsert_hub_conversation_metadata  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    _ASKED_HUB.add(str(conv.id))
    try:
        data = await HubProxy.try_call("GET", BuiltinEntityType.CONVERSATION, str(conv.id))
        if isinstance(data, dict) and data.get("id"):
            return await _upsert_hub_conversation_metadata(data, str(someone_typeid) if someone_typeid else None, existing=conv) or conv
    except Exception as e:  # noqa: BLE001
        logger.warning("[materialize_fm] hub metadata for %s failed (non-fatal): %s", conv.id, e)
    return conv


async def ensure_conversation_entity(
    conversation_id: str,
    parent_typeid,
    *,
    project_id: Optional[str] = None,
    remote_project_id: Optional[str] = None,
    remote_project_name: Optional[str] = None,
    members: Optional[list] = None,
    title: Optional[str] = None,
    someone_typeid: Optional[str] = None,
    created_by: Optional[str] = None,
    remote: bool = False,
    owner=None,
) -> Conversation:
    """Idempotent: return the local Conversation entity, creating it if missing.

    Also (re)creates the canonical ``conversation.jsonl`` and links the
    ConversationRecord to its parent record. Replaces the parallel
    ``_create_conversation_entity`` (sender) and ``_create_conversation_from_disk``
    (recipient) helpers — same behavior on both sides.

    ``parent_typeid`` may be a ``TypeId`` for the Task (preferred) or None when
    this conversation is project-scoped (uses ``project_id`` instead).

    ``remote_project_id`` / ``remote_project_name`` are the cross-machine
    identity of the *sender's* project. Stamped on receive so the per-machine
    remote→local mapping table can route future messages from the same remote
    project to the same local Project without re-prompting. Null on
    local-origin conversations.

    ``created_by`` — the hub-authoritative creator for REMOTE materialization,
    carried VERBATIM (may be ``None`` when the hub sent no owner). The receiver
    must never fabricate it or claim the local user. Pass ``remote=True`` for a
    hub reflection so the driver preserves created_by/updated_by/dates as-is
    instead of stamping the local request user. Sender-side callers omit both
    (a locally-born conversation IS created by the local user).
    """
    async with conversation_row_lock(conversation_id):
        conv = await Conversation.get_one({"id": conversation_id})
        title_clean = (title or "").strip() or None
        if conv is None:
            # Derive the owning project from the shared/target entity (the parent
            # Task here), deterministically and once — the same rule the local
            # create path uses. Falls back to a caller-supplied ``project_id``; a
            # pure entity-less cross-user chat stays project-less (None) by design.
            if parent_typeid is not None:
                project_id = await Conversation.resolve_project_id([str(parent_typeid)], fallback=project_id)
            payload: dict = {"id": conversation_id}
            if created_by:
                payload["created_by"] = created_by
            if remote:
                payload["remote"] = True
            if project_id:
                payload["project_id"] = project_id
            if remote_project_id:
                payload["remote_project_id"] = remote_project_id
            if remote_project_name:
                payload["remote_project_name"] = remote_project_name
            if members:
                payload["members"] = list(members)
            if title_clean:
                payload["title"] = title_clean
            if parent_typeid is not None:
                payload["shared_context_entities"] = [str(parent_typeid)]
            # Whose stream inbox lists it. The thread that minted it says for an ingested
            # conversation; every other path is the local user's. Distinct from
            # ``someone_typeid`` (the save-time attribution stamp) and from
            # ``created_by`` (the hub's creator mirror).
            resolved_owner = owner
            if resolved_owner is None:
                from flow_sdk.stream_inbox.projection import default_owner  # noqa: PLC0415

                resolved_owner = await default_owner()
            if resolved_owner is not None:
                payload["owner"] = str(resolved_owner)
            conv = Conversation.model_validate(payload)
            conv.id = conversation_id
            # Remote bare row → reflect (preserve hub attribution); local → normal stamp.
            with remote_reflection() if remote else nullcontext():
                conv = await conv.save(someone_typeid, notify=False)
        else:
            dirty = False
            if owner is not None and getattr(conv, "owner", None) is None:
                # A pre-owner row being touched by a caller that knows the owner:
                # stamp it, so the stream inbox filter finds it without the backfill.
                conv.owner = owner
                dirty = True
            if members and not (conv.members or []):
                # Backfill the roster from the bundle so the reply-recipient
                # resolver can find the other party's email.
                conv.members = list(members)
                dirty = True
            if title_clean and not (conv.title or "").strip():
                # Backfill title on first receive — keep an existing local override.
                conv.title = title_clean
                dirty = True
            if parent_typeid is not None:
                # Backfill the parent link on an existing local conv. Recipients
                # often have a bare Conversation row materialized by the
                # invitation-preview flow before the bundle unpack runs; that
                # earlier row has no ``shared_context_entities``. Without this
                # backfill, ``conversation.firstContextOfType('task')`` returns
                # null on the recipient, ``useConversation`` resolves a null
                # task, and the Implement Plan / Approve & Execute chips never
                # render (they gate on task presence).
                parent_str = str(parent_typeid)
                existing_ctx = list(conv.shared_context_entities or [])
                existing_strs = {str(t) for t in existing_ctx}
                if parent_str not in existing_strs:
                    conv.shared_context_entities = existing_ctx + [parent_str]
                    dirty = True
            if dirty:
                conv = await conv.save(someone_typeid, notify=False)

    if parent_typeid is not None and parent_typeid.type == BuiltinEntityType.TASK.value:
        parent_id = parent_typeid.id
        parent_record_type = RecordType.TASK
    else:
        parent_id = project_id or ""
        parent_record_type = RecordType.PROJECT

    rec = from_jsonl(
        default_jsonl_path(conv.id),
        parent_id,
        conv.id,
        parent_type=parent_record_type,
    )
    rec.save()
    return conv


async def _adopt_header_session_snapshot(fm: "FlowMessage", someone_typeid: str) -> None:
    """Fast path for live-session state: a hub-origin session message carries
    the session's wire snapshot in its carrier preview; adopt it now rather
    than after the body bundle downloads. Best-effort — never fails the
    materialize."""
    snap = session_snapshot_from_header(fm)
    if not snap:
        return
    try:
        from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession  # noqa: PLC0415

        await RemoteWorkerSession.adopt_snapshot(snap, someone_typeid=someone_typeid)
    except Exception as e:  # noqa: BLE001
        logger.warning("[session] header snapshot adopt failed for fm=%s: %s", fm.id, e)


async def materialize_flow_message(
    payload: dict,
    conversation_id: str,
    *,
    someone_typeid: Optional[str],
    bundle_ts: Optional[str] = None,
    notify: bool = True,
    emit_live_create: bool = False,
    remote: bool = False,
    classify_message: bool = False,
) -> Optional[FlowMessage]:
    """Create or upsert a FlowMessage, append its pointer to the conversation,
    project ``message_ids`` / ``message_count``, and (optionally) notify.

    Sequence (ordering is load-bearing — the FM row must exist before the
    Conversation update goes out, so the UI has it to render when it refetches):

    1. Save the FlowMessage record (notify=False).
    2. Append a typed Pointer to the canonical ``conversation.jsonl``.
    3. ``ConversationRecord.sync_to_db`` projects ``message_ids`` /
       ``message_count`` onto the Conversation entity.
    4. If ``notify``: re-read the Conversation and ``notify_updated()`` it (the
       in-process entity event the UI's ``useEntity`` hooks re-render on).

    ``payload`` is anything ``FlowMessage.model_validate`` accepts; ``id`` may
    be omitted (allocated) or pre-populated (idempotent upsert when the same
    id already exists).

    ``remote=True`` marks the payload as a hub-origin copy: the saved row is
    flagged ``remote=True`` and, on re-materialize of an existing row, the
    invalidation rule (LWW by ``updated_date``, see ``Entity.is_stale``) is
    applied — refreshing hub-owned fields while preserving local-only state.
    Local-origin producers (e.g. draft send) leave it ``False``; those paths
    flip ``remote`` themselves after a successful hub push.
    """
    if FlowMessageKind.hub_only(str(payload.get("kind") or "")):
        # A hub-only kind (a sealed value, its ack) is read from the hub, never kept as a local row. A frame that
        # arrived without its kind may have left one already: drop it now that the kind is known.
        stray = await FlowMessage.get_one({"id": payload.get("id")}) if payload.get("id") else None
        if stray is not None:
            try:
                await stray.delete()
            except Exception:  # noqa: BLE001 — the next sync tries again
                logger.debug("hub-only stray row %s not removed yet", payload.get("id"), exc_info=True)
        return None
    if remote:
        from flow_sdk.core.compute.remote_control_mirror import hub_only_conversation  # noqa: PLC0415

        # The hub's copy of a Remote control conversation is not kept on the machine it drives: that machine
        # writes its own, and two would show the same exchange twice.
        if await hub_only_conversation(conversation_id):
            return None
    payload = dict(payload)  # don't mutate caller's dict
    payload.setdefault("conversation_id", conversation_id)
    if conversation_id:
        payload.setdefault("parent_type_id", f"{BuiltinEntityType.CONVERSATION.value}-{conversation_id}")

    # Single hub-origin signal: either the explicit param or a remote flag
    # carried in the payload (some callers, e.g. invitation preview, set it
    # inline). Both route the existing-row path through the LWW invalidation.
    remote = remote or bool(payload.get("remote"))

    fm_id = payload.get("id")
    existing = await FlowMessage.get_one({"id": fm_id}) if fm_id else None
    is_new = existing is None
    if existing is not None:
        fm = existing
        # ``remote`` marks this as a hub-origin payload. For those we apply the
        # invalidation rule (LWW by ``updated_date``): refresh the local copy
        # only when the hub copy is newer, preserving local-only fields
        # (body/download state). A local-origin re-materialize keeps the row
        # untouched (idempotent upsert).
        if remote and FlowMessage.is_stale(existing, payload):
            merged = FlowMessage.merge_hub_payload(existing, payload)
            merged["remote"] = True
            fm = FlowMessage.model_validate(merged)
            # Refill live-session fields the hub may have stripped (unknown-
            # field drop) from the authoritative attachment carrier.
            derive_session_fields(fm)
            derive_help_request_kind(fm)
            derive_it_reply(fm, payload)
            derive_issue_reply(fm, payload)
            derive_guest_message(fm, payload)
            derive_steer(fm, payload)
            derive_ticket_event(fm, payload)
            # Pure reflection: preserve the hub's created_by/updated_by/dates
            # verbatim, never the local sync user.
            with remote_reflection():
                fm = await fm.save(someone_typeid, notify=False)
            await _adopt_header_session_snapshot(fm, someone_typeid)
        elif remote and not existing.remote:
            # Not stale, but the local row never got flagged remote (legacy
            # rows from before remote-marking) — flip the flag without touching
            # content or re-stamping attribution.
            existing.remote = True
            with remote_reflection():
                fm = await existing.save(someone_typeid, notify=False)
    else:
        if remote:
            # Hub-origin row: carry the wire created_by VERBATIM (the hub stamps
            # it from the sender's auth token; absent → stays null). NEVER
            # fabricate it from sender_id/'system', and never let the driver
            # stamp the local request user — the reflection block guarantees the
            # latter.
            payload = {**payload, "remote": True}
        fm = FlowMessage.model_validate(payload)
        if not payload.get("id"):
            fm.id = FlowMessage.allocate_id(payload)
        # Refill live-session fields the hub may have stripped (unknown-field
        # drop) from the authoritative attachment carrier. Covers every arrival
        # path — hub WS, bundle unpack, catch-up sync — in this one chokepoint.
        derive_session_fields(fm)
        derive_help_request_kind(fm)
        derive_it_reply(fm, payload)
        derive_issue_reply(fm, payload)
        derive_guest_message(fm, payload)
        derive_steer(fm, payload)
        derive_ticket_event(fm, payload)
        if classify_message:
            from flow_sdk.stream_inbox.message_tags import enroll

            await enroll(fm)
        # Save with notify=False — the CREATE is emitted explicitly below. Remote
        # rows reflect (preserve hub attribution); local rows stamp normally.
        with remote_reflection() if remote else nullcontext():
            fm = await fm.save(someone_typeid, notify=False)
        if remote:
            await _adopt_header_session_snapshot(fm, someone_typeid)

    if not is_new and classify_message and emit_live_create:
        from flow_sdk.stream_inbox.message_tags import enroll_live_existing

        # Catch-up can win the row-creation race before the live hub CREATE.
        # Its historical materialization is not classification enrollment; the
        # explicit live arrival claims an eligible unprocessed row atomically.
        fm = await enroll_live_existing(str(fm.id)) or fm

    # Emit the explicit local CREATE that drives entity-event subscribers
    # (TS SDK ``conv.on('message')``).
    #
    # A brand-new row always emits. An *existing* row emits too when the
    # caller passes ``emit_live_create`` — that flag is the hub WS bridge
    # saying "this is a live arrival". Without it, a background catch-up
    # that materialized the row first would swallow the live create event
    # (the "doorbell rings once" bug): the second materialize was silent,
    # so body-bearing messages never reached the open conversation.
    if notify and (is_new or emit_live_create):
        from flow_sdk.api.api_types.messages import DataOpMessage, OperationType  # noqa: PLC0415
        from flow_sdk.core.network.resource_tracker import handle_entity_op  # noqa: PLC0415

        # A reference row's in-memory text survives its save (`FlowMessage.save`
        # blanks around persistence only), so this display event already
        # carries the read shape — no re-hydration here.
        await handle_entity_op(DataOpMessage(data=fm, op=OperationType.CREATE, to_entity=fm.typeid))

    if is_new and not fm.is_draft:
        from flow_sdk.app.actions.help_task_status import act_on  # noqa: PLC0415

        await act_on(fm, sent_here=False)  # whose turn it is: the conversation's tasks follow its latest message

    if is_new:
        # A native thread travels as ``thread_root_id``: place this message (and the root it
        # names) in THIS machine's thread row, or — when this is a root that arrived after its
        # replies — join the thread they opened. After the CREATE, so the update follows it.
        from flow_sdk.stream_inbox.native_threads import heal_thread_root, project_native_thread  # noqa: PLC0415

        try:
            if fm.thread_root_id:
                await project_native_thread(fm, notify=notify)
            else:
                await heal_thread_root(fm, notify=notify)
        except Exception as e:  # noqa: BLE001 — a thread is grouping, never a reason to drop a message
            logger.warning("[materialize_fm] native thread for %s failed: %s", fm.id, e)

    # Resolve parent (Task preferred, else Project) for the record's parent_ref.
    conv = await Conversation.get_one({"id": conversation_id})
    if conv is None:
        # Caller didn't pre-create the conversation — build a bare one. For a
        # hub-origin message the bare row is a remote reflection too: carry the
        # hub message's created_by VERBATIM (never synthesize an owner from
        # sender_id/'system'), and never let the driver stamp the local user.
        conv = await ensure_conversation_entity(
            conversation_id,
            parent_typeid=None,
            someone_typeid=someone_typeid,
            created_by=payload.get("created_by") if remote else None,
            remote=remote,
        )
    if remote and not conv.initiated_by and not conv.members and conv.id not in _ASKED_HUB:
        # Met through a message (or left bare by an earlier one): the hub's own row says what it is. A synced row
        # always carries its opener, so this asks the hub once per bare row.
        conv = await _with_hub_metadata(conv, someone_typeid)

    parent_typeid = conv.first_context_of_type(BuiltinEntityType.TASK.value)
    if parent_typeid:
        parent_id = parent_typeid.id
        parent_type = RecordType.TASK
    else:
        parent_id = conv.project_id or ""
        parent_type = RecordType.PROJECT

    rec = from_jsonl(
        default_jsonl_path(conv.id),
        parent_id,
        conv.id,
        parent_type=parent_type,
    )

    # The message IS a child of the conversation — model it as a real local edge,
    # matching the hub (``Conversation.add_child`` inside ``add_message``).
    # ``attach_child`` is silent on re-convergence, so the repeat materializations
    # this function sees (live frame then catch-up, or a bundle re-unpack) emit at
    # most one ``child_created``. notify rides the caller's flag: a live arrival
    # announces, a bulk catch-up pass does not.
    announce_child = False
    async with conversation_row_lock(conv.id):
        conv = await Conversation.get_one({"id": conv.id}) or conv
        try:
            if fm.parent_type_id != str(conv.typeid):
                fm.parent_type_id = str(conv.typeid)
                with remote_reflection() if getattr(fm, "remote", False) else nullcontext():
                    await fm.save(someone_typeid, notify=False)
            # Attach silently; announce only after the projection below carries this
            # message. A client reacts to ``child_created`` by re-reading the
            # conversation, so announcing at attach time hands it the pre-arrival
            # ``message_ids`` and the silent projection write never corrects it.
            announce_child = notify and not await conv._has_child_edge(fm)
            await conv.attach_child(fm, notify=False)
        except Exception as e:  # noqa: BLE001
            logger.warning("[materialize_flow_message] child edge conv=%s failed: %s", conv.id, e)

        ts = bundle_ts or datetime.now(UTC).isoformat()
        existing_ids = {p.id for p in message_pointers(rec)}
        if fm.id not in existing_ids:
            append_message_pointer(rec, fm.id, ts)
            if not existing_ids or not conv.message_count:
                # First pointer (or a freshly rebuilt row with no projected messages yet)
                # initializes the on-disk record metadata & FTS row; subsequent appends
                # only advance the DB projection below.
                await rec.sync_to_db(notify=False)
                conv = await Conversation.get_one({"id": conv.id}) or conv
            conv = (
                await advance_projection(
                    rec,
                    fm,
                    notify=False,
                    conv=conv,
                    before_ids=existing_ids,
                    owner_typeid=someone_typeid,
                )
                or conv
            )

    if announce_child:
        try:
            from flow_sdk.api.api_types.messages import OperationType  # noqa: PLC0415

            await conv.emit_child_op(fm, OperationType.CHILD_CREATED)
        except Exception as e:  # noqa: BLE001
            logger.warning("[materialize_flow_message] child announce conv=%s failed: %s", conv.id, e)

    if notify:
        try:
            # Entity-event channel: what makes React useEntity hooks re-render.
            await conv.notify_updated()
        except Exception as e:  # noqa: BLE001
            logger.warning("[materialize_flow_message] notify failed: %s", e)

    if classify_message and fm.message_processing is not None:
        from flow_sdk.stream_inbox.trust import held, restamp_on_arrival

        if held(fm) or conv.blocked:   # the conversation's count moves, or somebody not blocked wrote in it
            await restamp_on_arrival(conv, fm)
        if not held(fm):   # a held message waits for the user: nothing to wake
            from flow_sdk.db import get_db_driver
            from flow_sdk.stream_inbox.message_tags import wake

            async def wake_processing(message_id=str(fm.id)):
                wake(message_id)

            await get_db_driver().after_commit(wake_processing)
    return fm
