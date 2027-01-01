"""Bridge between the hub WS (HubWebSocketManager) and the local UI WS.

Wires inbound hub frames (data_op_msg for FlowMessage / Conversation) into
the local entity-save path so the existing local UI fan-out lights up
automatically. Outbound, exposes thin convenience methods for the realtime
conversation actions (start_guest_conversation, add_message, mark_received)
that callers route through the bridge instead of HTTP.

The hub side reaches members by user id (notify_user_through_websocket),
so this bridge does NOT subscribe to entity watches on connect — being in a
conversation's ``members`` IS the subscription.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from typing import Any, Optional

from flow_sdk import stream_inbox
from flow_sdk.builtin.flow_message import HANDLING_FIELDS, has_session_carrier
from flow_sdk.cloud_client.ws_client import HubWebSocketManager, hub_ws_manager
from flow_sdk.db import get_db_driver
from flow_sdk.notifications.should_notify import is_session_traffic
from flow_sdk.preferences import message_status_sharing_enabled
from flow_sdk.tags.envelope import parse_target

logger = logging.getLogger(__name__)


def _opens_from_bundle(type_name: str) -> bool:
    """An attachment of this type is files (or a project's git reference) that must
    be on disk before its chip can open. A session's transcript stays a download the
    person starts."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
    from flow_sdk.transcript_analyzer.resolver import SESSION_TYPE_BY_WORKER  # noqa: PLC0415

    if type_name == "project":
        return True
    info = SchemaRegistry.get(type_name)
    return info is not None and info.main_subdir is not None and type_name not in SESSION_TYPE_BY_WORKER.values()


def _has_asset_typeid_attachment(attachments: Any) -> bool:
    """True iff ``attachments`` includes a TYPE_ID attachment whose files the
    recipient needs (``_opens_from_bundle``). FILE attachments stay manual.

    Tolerates both the hub wire shape (list of dicts) and the local model
    shape (list of ``Attachment`` instances) — the ``data`` field is a
    ``"<type>-<id>"`` string in either case.
    """
    if not attachments:
        return False
    for att in attachments:
        att_type = att.get("attachment_type") if isinstance(att, dict) else getattr(att, "attachment_type", None)
        if att_type != "type_id":
            continue
        data = att.get("data") if isinstance(att, dict) else getattr(att, "data", None)
        if not isinstance(data, str):
            continue
        dash = data.find("-")
        if dash <= 0:
            continue
        if _opens_from_bundle(data[:dash]):
            return True
    return False


async def _tags_me(payload: dict) -> bool:
    """Whether an inbound message tags the person this computer belongs to: ``mentions`` carries hub user ids, and
    this machine's person has more than one id (``User.self_ids``)."""
    tagged = {m for m in payload.get("mentions") or [] if isinstance(m, str)}
    if not tagged:
        return False
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    return bool(tagged & await User.self_ids())


def _announce_message(message: Any, fm_id: str, conversation_id: str) -> None:
    """Announce a message to the automations, and to the sources that read its conversation (a help desk's queue). A
    held one reaches the automations only on its release; the sources read it now, as their scheduled read would
    minutes later. ``message`` is None for a Remote control conversation, which keeps no row here."""
    from flow_sdk.stream_inbox.trust import held  # noqa: PLC0415

    if held(message):
        from flow_sdk.ingest.bus_sources import nudge_message_sources  # noqa: PLC0415
        from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

        create_detached_task(nudge_message_sources(), name=f"held-nudge:{fm_id}")
    else:
        from flow_sdk.stream_inbox.stream_inbox_on_tag import emit_conversation_message_tag  # noqa: PLC0415

        emit_conversation_message_tag(fm_id, conversation_id)


def _attachment_only_body(payload: dict) -> str:
    """The notification line for a message with no text. ``Sent you: <type>`` is a fixed
    sentence the UI matches and rebuilds in the person's language (``localizedBody``)."""
    from flow_sdk.builtin.flow_message import BODY_FILENAME  # noqa: PLC0415

    for a in payload.get("attachment") or []:
        if not isinstance(a, dict) or a.get("attachment_type") != "type_id":
            continue
        entity_type = str(a.get("data") or "").split("-", 1)[0]
        # A prompt call and its answer are values, not things sent: say what happened.
        if entity_type == "process_call":
            return "Sent you a prompt to run"
        if entity_type == "returned_value":
            return "Ran your prompt"
        if entity_type == "message_form":
            return "Sent you questions"
        if entity_type == "form_answers":
            return "Answered your questions"
        if entity_type and entity_type not in ("conversation", "flow_message"):
            return f"Sent you: {entity_type}"
    filename = (payload.get("attachment_filename") or "").strip()
    return filename if filename and filename != BODY_FILENAME else "Sent you a message"


def _carries_nano_app(attachments: Any) -> bool:
    """True iff ``attachments`` carry a nano-app (``app.html``): the conversation draws it in place of the text, so its
    bytes are pulled on arrival rather than behind a Download button."""
    from flow_sdk.core.webapp.nano import APP_FILE  # noqa: PLC0415

    for att in attachments or []:
        att_type = att.get("attachment_type") if isinstance(att, dict) else getattr(att, "attachment_type", None)
        data = att.get("data") if isinstance(att, dict) else getattr(att, "data", None)
        if att_type == "file" and isinstance(data, str) and data.rsplit("/", 1)[-1] == APP_FILE:
            return True
    return False


def _has_prompt_attachment(attachments: Any) -> bool:
    """True iff ``attachments`` includes a runnable prompt — a legacy inline/file
    PROMPT attachment or a ``prompt-<id>`` TYPE_ID reference.

    Tolerates both the hub wire shape (list of dicts) and the local model shape
    (list of ``Attachment`` instances) — ``attachment_type`` is a str-Enum that
    compares equal to its value either way. Single source for the bridge's
    "is there a prompt to auto-run?" pre-check, shared by the CREATE-time trigger
    and the body-READY re-trigger.
    """
    if not attachments:
        return False
    for att in attachments:
        att_type = att.get("attachment_type") if isinstance(att, dict) else getattr(att, "attachment_type", None)
        if att_type == "prompt":
            return True
        if att_type == "type_id":
            data = att.get("data") if isinstance(att, dict) else getattr(att, "data", None)
            if isinstance(data, str) and data.split("-", 1)[0] == "prompt":
                return True
    return False


def _is_session_request(attachments: Any) -> bool:
    """True iff ``attachments`` carry a guest's ``requested`` live-session line —
    a session opened before any prompt (its carrier marker names the event)."""
    from flow_sdk.builtin.flow_message import LIVE_SESSION_EVENT_MARKER_KEY, carrier_marker  # noqa: PLC0415

    return (carrier_marker(attachments or []) or {}).get(LIVE_SESSION_EVENT_MARKER_KEY) == "requested"


# In-flight bundle pulls keyed by fm_id — guards against the bridge
# scheduling two concurrent downloads for the same FM (CREATE-with-READY
# arriving before the UPDATE-to-READY, or two UPDATEs in quick succession).
_INFLIGHT_BUNDLE_PULLS: set[str] = set()


async def _maybe_eager_pull_bundle(
    fm_id: str,
    attachment_filename: str,
    attachments: Any,
    body_status: Any = None,
) -> None:
    """Pull the .flowmsg bundle in the background when the FM carries an
    asset-entity TYPE_ID attachment, a live-session carrier or a nano-app. No-op
    otherwise — keeps media-bearing FMs on the manual-download path.

    Intentionally swallows exceptions: the eager pull is best-effort. If it
    fails the user can still trigger the manual download from the file chip
    (or the next ``notification_scanner`` sweep will retry).
    """
    if not attachment_filename:
        return
    if not (
        _has_asset_typeid_attachment(attachments) or has_session_carrier(attachments) or _carries_nano_app(attachments)
    ):
        return
    if fm_id in _INFLIGHT_BUNDLE_PULLS:
        return
    _INFLIGHT_BUNDLE_PULLS.add(fm_id)
    try:
        from flow_sdk.app.actions.flow_message_action import _download_and_unpack_bundle

        await _download_and_unpack_bundle(
            fm_id,
            attachment_filename,
            # Live WS arrival: no hub list payload in hand, and the send-time is
            # ~now anyway, so the bundle's own pointer index is the right source.
            hub_updated=None,
            body_status=body_status,
        )
        logger.info("[bridge] eager bundle pulled fm=%s", fm_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("[bridge] eager bundle pull failed fm=%s (non-fatal): %s", fm_id, e)
    finally:
        _INFLIGHT_BUNDLE_PULLS.discard(fm_id)


async def _fill_empty_blobs(cls: Any, entity_type: str, entity_id: str, data: Any) -> Any:
    """Refill blob fields a hub op left empty, from one ``expand=blobs`` GET.

    The hub op usually embeds the in-memory entity (blobs included), but a
    payload built from the hub's DB row carries blob fields EMPTY — they're
    db-excluded. Materializing that leaves the row bodyless, and on a row we
    already hold it would BLANK a body we have. So when a blob-declaring type
    arrives with every blob field empty, fetch the expanded entity once and
    merge. Harmless when the body is genuinely empty; a no-op for types with no
    blob fields.

    Shared by every inbound op that materializes an entity (children and tasks
    alike) — the guard belongs to the boundary, not to one handler.
    """
    blob_fields = cls.get_blob_fields_names() if hasattr(cls, "get_blob_fields_names") else []
    if not blob_fields or not isinstance(data, dict) or any(data.get(f) for f in blob_fields):
        return data
    try:
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

        expanded = await HubProxy.try_call("GET", BuiltinEntityType(entity_type), entity_id, params={"expand": "blobs"})
        if isinstance(expanded, dict) and any(expanded.get(f) for f in blob_fields):
            return {**data, **{f: expanded[f] for f in blob_fields if expanded.get(f)}}
    except Exception:  # noqa: BLE001
        logger.debug("hub_bridge: blob follow-up fetch failed for %s-%s", entity_type, entity_id, exc_info=True)
    return data


async def _conversation_allows_inbound_materialization(conversation_id: str) -> bool:
    """Authorize a message frame whose parent is absent from the local mirror.

    Hub delivery and local cleanup can cross in flight: a queued FlowMessage
    CREATE may execute after its Conversation was owner-deleted. Materializing
    that stale frame would recreate the deleted parent. A locally present parent
    is already authorized; otherwise the exact Hub row must still be readable
    and live. Missed assignment frames remain recoverable, while tombstoned or
    inaccessible parents reject the stale child.
    """
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

    if await Conversation.get_one({"id": conversation_id}) is not None:
        return True
    hub_conv = await HubProxy.try_call("GET", BuiltinEntityType.CONVERSATION, conversation_id)
    return bool(isinstance(hub_conv, dict) and hub_conv.get("id") == conversation_id and not hub_conv.get("deleted_at"))


class HubWsBridge:
    """Glue layer: hub WS frames ↔ local entity save path."""

    def __init__(self, manager: HubWebSocketManager = hub_ws_manager):
        self.manager = manager
        self._installed = False
        # Conversations the bridge has seen at least one hub event for —
        # used by the UI Reply path to decide whether to push outbound via
        # hub_ws_bridge.add_message() vs the local-only append path.
        self._hub_conv_ids: set[str] = set()
        # Process-lifetime tombstones for conversations deleted locally. A
        # detached inbound materializer may already be in flight when DELETE
        # lands; this set lets it abort before write or roll its write back.
        self._deleted_conv_ids: set[str] = set()
        # The subset of the above owned by the CURRENT cloud session rather than
        # by a real delete: logout's bulk wipe tombstones every hub conversation
        # to protect its purge, but those conversations still exist on the hub.
        # Tracked separately so the next login can release exactly these and
        # leave a genuine delete's tombstone standing.
        self._session_deleted_conv_ids: set[str] = set()
        # Inbound CREATE persists still running, by message id. The hub sends a
        # message's UPDATEs right behind its CREATE, and the persist is detached —
        # an UPDATE handled before it lands finds no row. It waits for the
        # persist instead of being dropped (see the UPDATE branch).
        self._inbound_persists: dict[str, asyncio.Task] = {}
        # Changes to a message already here, by message id: the last one still to finish. They run
        # beside the socket's reader (``_take_data_op``), one at a time.
        self._message_changes: dict[str, asyncio.Task] = {}
        self._one_change = asyncio.Lock()

    def install(self) -> None:
        """Register inbound handlers on the manager. Idempotent."""
        if self._installed:
            return
        self.manager.register_handler("data_op_msg", self._take_data_op)
        self.manager.register_handler("install_request", self._on_install_request)
        self.manager.register_handler("oauth_msg", self._on_oauth_msg)
        from flow_sdk.cloud_client import webhook_relay  # noqa: PLC0415

        # A desktop webhook's delivery (the hub's public URL for this laptop): replayed here, then acked.
        self.manager.register_handler("webhook_delivery", webhook_relay.on_delivery)
        self.manager.register_handler("open_message", self._on_open_message)
        self._installed = True

    async def _on_open_message(self, message: dict) -> None:
        """Hub → this desktop: "open this message" (its email landing page, the person
        asked to open it here). Resolved exactly as the deep link is (fetch, unpack,
        sync the conversation), then the active tab is sent there and brought forward."""
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.builtin.user import User  # noqa: PLC0415
        from flow_sdk.core.navigate import pick_connection  # noqa: PLC0415
        from flow_sdk.notifications.ui_command import send_ui_command  # noqa: PLC0415

        fm_id = str((message or {}).get("flow_message_id") or "")
        if not fm_id:
            logger.warning("[hub-bridge] open_message without a flow_message_id: %s", message)
            return
        local_user = await User.get_local()
        link = await FlowMessage.resolve_open(fm_id, local_user.typeid if local_user else None)
        tab = pick_connection(None)
        if isinstance(tab, tuple):
            # macOS never lets a background app put itself in front: the banner is how a window
            # left behind gets the person there (its click raises the window on the conversation).
            # Sent first — the open reloads the page, and a command after it would be lost.
            conversation_id = getattr(link, "conversation_id", "") or ""
            if conversation_id:
                from flow_sdk.notifications.desktop import notify_desktop  # noqa: PLC0415

                await notify_desktop(
                    "message",
                    title=getattr(link, "sender_name", "") or "Message",
                    body="Opened in FlowPad",
                    click_target={"view_type": "conversation", "pointer": f"{conversation_id}/message/{fm_id}"},
                )
            await send_ui_command(tab[1], "open_link", query=link.to_query())
            return
        # No Flowpad tab is open: open one at the message, as an ask does (`ask_window._open_a_window`).
        # Never under Electron (it has its own window) or a test (`FLOWPAD_NO_BROWSER`).
        if os.environ.get("FLOWPAD_NO_BROWSER"):
            logger.info("[hub-bridge] open_message %s: no Flowpad tab is open", fm_id)
            return
        import webbrowser  # noqa: PLC0415
        from urllib.parse import urlencode  # noqa: PLC0415

        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        url = f"http://localhost:{get_instance_settings().ui_port}/dock/home?{urlencode(link.to_query())}"
        await asyncio.to_thread(webbrowser.open, url)

    async def _on_oauth_msg(self, message: dict) -> None:
        """The hub says a grant it runs ended: finish the matching flow here too.

        Covers a browser whose return to this instance never arrives (tab closed,
        redirect blocked). Same completion as the landing route and the poll.
        """
        from flow_sdk.app.actions.oauth_action import complete_hub_flow  # noqa: PLC0415
        from flow_sdk.core.oauth.flows import AuthFlowKind, get_flow  # noqa: PLC0415

        flow_id = str(message.get("oauth_request_id") or "")
        flow = get_flow(flow_id)
        if flow is None or flow.kind != AuthFlowKind.HUB_CODE:
            return
        await complete_hub_flow(flow.provider, flow_id)

    def is_hub_conversation(self, conversation_id: str) -> bool:
        """Whether this conversation has been seen on the hub WS — i.e., is
        mirrored from the hub and should round-trip outbound there."""
        return conversation_id in self._hub_conv_ids

    def remember_hub_conversation(self, conversation_id: str) -> None:
        if conversation_id:
            self._hub_conv_ids.add(conversation_id)

    def suppress_conversation_materialization(self, conversation_id: str, *, session_scoped: bool = False) -> None:
        """Prevent queued Hub children from recreating a locally deleted parent.

        ``session_scoped`` marks a tombstone that belongs to the current cloud
        session instead of to a real delete — logout's wipe sets it, and the next
        login releases exactly those. Default False: a genuine delete's tombstone
        outlives any number of logins, as it must.
        """
        if conversation_id:
            self._deleted_conv_ids.add(conversation_id)
            self._hub_conv_ids.discard(conversation_id)
            if session_scoped:
                self._session_deleted_conv_ids.add(conversation_id)

    def conversation_materialization_suppressed(self, conversation_id: str) -> bool:
        return conversation_id in self._deleted_conv_ids

    def release_session_conversation_suppressions(self) -> None:
        """Release the tombstones logout's wipe set — call when a cloud session begins.

        The tombstone is an in-flight guard, not an account-scoped one: it stops a
        queued hub materializer from recreating a parent a delete just removed.
        Logout's bulk wipe (``clear_stream_inbox``) borrows the same guard, but logout is
        not delete — those conversations still exist on the hub and the next login's
        catch-up pulls them back. The tombstones are memory-only and nothing else
        clears them, so a stale one silently drops every future inbound frame for
        that conversation, the catch-up's own backlog included, for the rest of the
        process. Only the session-scoped ids go: a genuine delete keeps its guard.
        """
        self._deleted_conv_ids -= self._session_deleted_conv_ids
        self._session_deleted_conv_ids.clear()

    def _dispatch_event(
        self,
        *,
        op: str,
        entity_type: str,
        entity_id: str,
        parent_type: Optional[str],
        parent_id: Optional[str],
        data: dict,
    ) -> None:
        """Relay a hub event onto the unified bus.

        Called from the inbound ``_on_data_op`` dispatcher AFTER any
        type-specific materialization, so listeners observe the local store in
        its post-event state.
        """
        # Unified-bus dual-publish (docs/flow-events.md phase 6): hub-origin
        # events relay under their OWN family — see hub_on_tag.py.
        from flow_sdk.cloud_client.hub_on_tag import emit_hub_entity

        emit_hub_entity(
            op,
            entity_type,
            entity_id,
            parent_type,
            parent_id,
            str(data.get("actor")) if isinstance(data, dict) and data.get("actor") else None,
        )

    async def _on_install_request(self, message: dict) -> None:
        """Hub → this desktop: "install this published asset". The hub only
        relays the row (typeid + origin + provenance); nothing is fetched or
        written here. Every open window gets a ``ui_command`` that opens the
        Add-asset dialog — the person picks the project and confirms there —
        plus a desktop notification for a window that is not in front."""
        from flow_sdk.notifications.desktop import notify_desktop  # noqa: PLC0415
        from flow_sdk.notifications.ui_command import broadcast_ui_command  # noqa: PLC0415

        envelope = {"message_type", "message_id", "instance_id"}
        request = {k: v for k, v in (message or {}).items() if k not in envelope}
        if not request.get("typeid"):
            logger.warning("[hub-bridge] install_request without a typeid: %s", message)
            return
        await broadcast_ui_command("install_request", request=request)
        try:
            await notify_desktop(
                "install",
                title=f"Install {request.get('name') or request.get('typeid')}",
                body=f"from {request.get('source_project_name') or 'a project'} — open Flowpad to add it",
            )
        except Exception:  # noqa: BLE001 — the dialog is the real surface
            logger.debug("[hub-bridge] desktop notification skipped", exc_info=True)

    async def _take_data_op(self, message: dict) -> None:
        """Handle a data_op_msg off the socket, where every frame waits for the one before it.

        A change to a message already here (a receipt, its body) is handled beside the reader: it writes
        to the database, and a new message behind it waited for that. Changes to one message keep their
        order and come after its CREATE; every other frame is handled in place, in the order it came.
        """
        fm_id = next(
            (eid for etype, eid in map(parse_target, (message.get("to_entity"), message.get("from_entity")))
             if etype == "flow_message" and eid),
            None,
        )
        is_new = str(message.get("op") or "").lower() in ("create", "child_created")
        if not fm_id or not (fm_id in self._message_changes or (not is_new and await self._has_message(fm_id))):
            await self._on_data_op(message)
            return
        change = asyncio.create_task(self._change_message(fm_id, message, self._message_changes.get(fm_id)))
        self._message_changes[fm_id] = change
        change.add_done_callback(
            lambda t: self._message_changes.pop(fm_id, None) if self._message_changes.get(fm_id) is t else None
        )

    async def _has_message(self, fm_id: str) -> bool:
        """Whether the message is stored here, or its CREATE is being stored now."""
        return fm_id in self._inbound_persists or bool(
            await get_db_driver().get_all_rows("flow_message", fields=(), ids=(fm_id,))
        )

    async def _change_message(self, fm_id: str, message: dict, before: Optional[asyncio.Task]) -> None:
        """Handle one change to a message, after the change ``before`` it and after its CREATE is stored."""
        waits = [task for task in (before, self._inbound_persists.get(fm_id)) if task is not None]
        if waits:
            await asyncio.wait(waits)
        async with self._one_change:
            await self._on_data_op(message)

    async def _on_data_op(self, message: dict) -> None:
        """Inbound data_op_msg dispatcher.

        Routes by the changed entity's type. Membership-container assignments
        use the same mirror materializer as invitation acceptance.
        """
        from flow_sdk.app.actions.membership_sync import MEMBERSHIP_MIRROR_TYPES  # noqa: PLC0415

        op = str(message.get("op") or "").lower()
        etype, eid = parse_target(message.get("to_entity"))
        # Parent envelope: hub sends a flow_message CREATE with from_entity =
        # the parent conversation. Used as the authoritative source for
        # conversation_id since the FlowMessage payload doesn't carry it.
        from_etype, from_eid = parse_target(message.get("from_entity"))
        data = message.get("data")
        # The hub's row delete carries no payload (``data: null``) -- the row is
        # already gone. Dropping it here left every mirror of a deleted team or
        # organization behind, offered in pickers forever.
        if op == "delete" and data is None and eid:
            data = {"id": eid}
        if op == "child_deleted" and data is None and from_etype and from_eid:
            data = {"id": from_eid}
        if not etype or not eid or not isinstance(data, dict):
            logger.debug("hub_bridge: ignoring data_op_msg with missing parts: %s", message)
            return

        try:
            if op in ("child_created", "child_updated", "child_deleted"):
                # child_* ops invert the envelope: ``to_entity`` is the PARENT
                # (etype/eid here), ``from_entity`` is the changed child, and
                # ``data`` is the child JSON. Materialize the child locally as
                # an is_child of the parent. The local save(notify=True) then
                # drives the FE via the normal create/update/delete op path.
                if not from_etype or not from_eid:
                    return
                if data.get("id", from_eid) != from_eid or data.get("type", from_etype) != from_etype:
                    return
                etype, eid, from_etype, from_eid = from_etype, from_eid, etype, eid
                await self._handle_child_op(
                    op,
                    parent_type=from_etype,
                    parent_id=from_eid,
                    child_type=etype,
                    child_id=eid,
                    data=data,
                )
            elif etype == "flow_message":
                parent_conv_id = from_eid if from_etype == "conversation" else None
                await self._handle_flow_message_op(op, eid, data, parent_conv_id)
            elif etype == "conversation":
                await self._handle_conversation_op(op, eid, data)
            elif etype == "invitation":
                await self._handle_invitation_op(op, eid, data)
            elif etype == "task":
                await self._handle_task_op(op, eid, data)
            elif etype == "deployment":
                await self._handle_deployment_op(op, eid, data)
            elif etype == "llm_endpoint":
                await self._handle_llm_endpoint_op(op, eid, data)
            elif etype == "diagnosis_request":
                if op == "update":
                    from flow_sdk.builtin.diagnosis_request import DiagnosisRequest  # noqa: PLC0415

                    await DiagnosisRequest.take_hub_update(eid, data)
            elif etype in MEMBERSHIP_MIRROR_TYPES:
                await self._handle_membership_container_op(op, etype, eid, data)
            elif etype == "compute_node":
                await self._handle_shared_machine_op(op, eid, data)
            else:
                logger.debug("hub_bridge: no handler for data_op_msg type=%s op=%s", etype, op)
        except Exception:
            logger.exception("hub_bridge: error handling data_op_msg type=%s op=%s id=%s", etype, op, eid)

        # Unified-bus relay — runs for EVERY data_op_msg regardless of whether
        # a type-specific handler materialized it locally, so listeners see
        # entities the bridge does not natively understand (rooms, devices, …).
        # For flow_message CREATE the bridge resolved the conversation_id
        # via parents_path; pass it as parent_id so subscribers scoped to a
        # conversation receive child events even when the hub omitted
        # from_entity.
        resolved_parent_id = from_eid
        if etype == "flow_message" and not resolved_parent_id and isinstance(data, dict):
            resolved_parent_id = data.get("conversation_id")
        self._dispatch_event(
            op=op,
            entity_type=etype,
            entity_id=eid,
            parent_type=from_etype,
            parent_id=resolved_parent_id,
            data=data if isinstance(data, dict) else {},
        )

    async def _handle_child_op(
        self,
        op: str,
        parent_type: Optional[str],
        parent_id: Optional[str],
        child_type: Optional[str],
        child_id: Optional[str],
        data: dict,
    ) -> None:
        """Materialize a peer's is_child change locally.

        Generic for any child type: upsert (create/update) or delete the child
        with ``parent_type_id`` pointing at the parent and ``remote=True``. The
        ``save(notify=True)`` / ``delete`` then emits the normal local
        create/update/delete data_op that the FE already reacts to (e.g. the
        comment gutter re-queries on a comment op).
        """
        from flow_sdk.builtin.user import User  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        # child identity comes from from_entity; fall back to the payload.
        if not child_type:
            child_type = data.get("type") if isinstance(data, dict) else None
        if not child_id:
            child_id = data.get("id") if isinstance(data, dict) else None
        if not child_type or not child_id:
            logger.debug("hub_bridge: child op %s missing child identity", op)
            return
        cls = SchemaRegistry.get_entity_cls(child_type)
        if cls is None:
            logger.debug("hub_bridge: child op for unknown type %s", child_type)
            return

        # A frame may only touch a row the hub knows: one it holds a counterpart of (``remote``), or
        # our own child of the frame's parent whose echo this is. A row that never left this machine
        # is nobody's to delete or rewrite from outside, whatever id the frame names.
        envelope_ref = f"{parent_type}-{parent_id}" if parent_type and parent_id else None
        existing = await cls.get_one({"id": child_id})
        local_only = False
        if existing is not None and not existing.remote:
            parent = str(existing.parent_type_id or "")
            local_only = not parent or parent not in (envelope_ref, data.get("parent_type_id"))

        # A member published into the project's repo: the row says so, the repo holds the files. An asset that is
        # new here comes with them; made from its row, it would be a second copy outside the project. So does one
        # this member never published: its row stays as it is, its files still have to come.
        in_repo = (
            op != "child_deleted"
            and parent_type == "project"
            and parent_id
            and (data.get("git_origin") or {}).get("kind") == "hub_repo"
        )
        if in_repo:
            from flow_sdk.builtin.asset_publishing import comes_as_files  # noqa: PLC0415
            from flow_sdk.builtin.project import Project  # noqa: PLC0415

            if existing is None or local_only:
                if await comes_as_files(data, child_type, await Project.get_one({"id": parent_id}), existing):
                    Project.schedule_files_update(parent_id)
                    return
        if local_only:
            logger.warning("hub_bridge: %s refused, %s-%s is local only", op, child_type, child_id)
            return

        if op == "child_deleted":
            try:
                await cls.delete_by_id(child_id)
            except Exception:
                logger.exception("hub_bridge: child_deleted local delete failed %s-%s", child_type, child_id)
            return

        # create / update → upsert via the shared helper. The child's own
        # ``parent_type_id`` (e.g. the markdown doc) wins over the op envelope's
        # hub container (e.g. the conversation, used only for fanout).
        if isinstance(data, dict) and not data.get("id"):
            data = {**data, "id": child_id}
        data = await _fill_empty_blobs(cls, child_type, child_id, data)
        local_user = await User.get_local()
        someone_typeid = local_user.typeid if local_user else None
        try:
            await cls.upsert_from_hub_child(data, envelope_ref, someone_typeid)
            logger.info("[bridge] %s materialized %s-%s", op, child_type, child_id)
        except Exception:
            logger.exception("hub_bridge: child upsert save failed %s-%s", child_type, child_id)
        if in_repo:
            Project.schedule_files_update(parent_id)

    async def _handle_flow_message_op(
        self,
        op: str,
        fm_id: str,
        data: dict,
        parent_conv_id: Optional[str] = None,
    ) -> None:
        """CREATE → materialize locally + auto-ack delivery. UPDATE → status sync."""
        from flow_sdk.builtin.flow_message import FlowMessage, FlowMessageKind
        from flow_sdk.builtin.user import User

        if op == "create":
            payload = dict(data)
            payload.setdefault("id", fm_id)
            # Hub fires TWO create frames per add_message: the entity-save
            # auto-notify (no from_entity, broadcast to the sender and any
            # owners) and the explicit Conversation._fanout_message (with
            # from_entity, sent only to participants other than the sender).
            # The auto-notify version is useless to us — we already know
            # about our own sends — and lacks the conversation parent, so it
            # would hit the policy-denied parents_path fallback. Skip it by
            # matching ``sender_id`` against the signed-in *cloud* principal's id
            # (a person, or the agent's Identity on its box; the local ``User``
            # row uses a different per-machine id).
            try:
                from flow_sdk.cli.app_config import get_principal as _get_cloud_principal
                from flow_sdk.cli.auth.credentials import credential_id

                cloud_user = _get_cloud_principal() or {}
                cloud_user_id = credential_id(cloud_user)
                if cloud_user_id and payload.get("sender_id") == cloud_user_id:
                    return
            except Exception:
                pass
            conversation_id = payload.get("conversation_id") or parent_conv_id
            if not conversation_id:
                # The hub may carry the conversation id under the wire-bound
                # context field; fall back when conversation_id isn't directly
                # populated. Tolerate three names during transition:
                #   * ``shared_context_entities`` (new local name)
                #   * ``context_entities`` (legacy unified field on the hub)
                #   * ``context`` (legacy hub-only key)
                ctx = (
                    payload.get("shared_context_entities")
                    or payload.get("context_entities")
                    or payload.get("context")
                    or []
                )
                for entry in ctx:
                    if isinstance(entry, dict) and entry.get("type") == "conversation":
                        conversation_id = entry.get("id")
                        break
                    if isinstance(entry, str) and entry.startswith("conversation-"):
                        conversation_id = entry.split("-", 1)[1]
                        break
            if not conversation_id:
                # Hub's fanout doesn't include a parent reference in the
                # FlowMessage data — fall back to a direct HTTP call to the
                # parents_path action, which walks the ownership chain
                # user→conversation→…→fm. WS-based send_request to
                # parents_path is not supported by the hub.
                try:
                    conversation_id = await self._fetch_conversation_id(fm_id)
                except Exception:
                    logger.exception("hub_bridge: parents_path HTTP lookup failed for fm=%s", fm_id)
            if not conversation_id:
                logger.warning(
                    "hub_bridge: flow_message create with no resolvable conversation_id, skipping fm=%s",
                    fm_id,
                )
                return

            self.remember_hub_conversation(conversation_id)
            logger.info(
                "[bridge] flow_message CREATE received fm=%s conv=%s sender=%s",
                fm_id,
                conversation_id,
                payload.get("sender_id"),
            )

            local_user = await User.get_local()
            someone_typeid = local_user.typeid if local_user else None

            # Persist + notify in the background — keeps the bridge handler
            # off the critical path. ``materialize_flow_message`` is the single
            # ordered emitter: it fires the FlowMessage CREATE *and* the
            # Conversation UPDATE (in that load-bearing order).
            #
            # The bridge used to pre-emit just the CREATE here for latency and
            # call materialize with notify=False — but notify=False also
            # suppressed the Conversation UPDATE, so an already-open
            # conversation view never re-rendered: inbound messages were
            # persisted (pointer appended) yet silently failed to appear until
            # a full reload. Correctness wins — emit both through materialize.
            async def _persist_inbound() -> None:
                try:
                    if self.conversation_materialization_suppressed(conversation_id):
                        logger.info(
                            "[bridge] suppressed inbound skipped fm=%s conv=%s",
                            fm_id,
                            conversation_id,
                        )
                        return
                    if not await _conversation_allows_inbound_materialization(conversation_id):
                        logger.info(
                            "[bridge] stale inbound skipped fm=%s conv=%s (parent absent/deleted)",
                            fm_id,
                            conversation_id,
                        )
                        return
                    if FlowMessageKind.hub_only(str(payload.get("kind") or "")):
                        # Never a local row (materialize refuses it): only the conversation's sealed-values card reads again.
                        from flow_sdk.secrets.sealed_transfer import on_sealed_arrival  # noqa: PLC0415

                        await on_sealed_arrival(conversation_id)
                        return
                    from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message

                    materialized = await materialize_flow_message(
                        payload,
                        conversation_id=conversation_id,
                        someone_typeid=someone_typeid,
                        notify=True,
                        # Live hub arrival: emit the local CREATE even if a catch-up
                        # sync already materialized the row, so the open conversation
                        # ``on('message')`` listener still fires.
                        emit_live_create=True,
                        # A session's line included: `enroll` decides, from what was approved on this machine.
                        classify_message=True,
                        # Inbound from the hub: this row mirrors a hub counterpart.
                        remote=True,
                    )
                    # DELETE can land while materialize_flow_message is doing
                    # filesystem/DB work. Roll back deterministically if the
                    # tombstone appeared after our pre-write check.
                    if self.conversation_materialization_suppressed(conversation_id):
                        try:
                            await materialized.destroy()
                            from flow_sdk.app.actions.flow_message_action import _hard_delete_local_conversation
                            from flow_sdk.builtin.conversation import Conversation

                            recreated = await Conversation.get_one({"id": conversation_id})
                            if recreated is not None:
                                await _hard_delete_local_conversation(recreated)
                        except Exception:  # noqa: BLE001
                            logger.exception(
                                "hub_bridge: suppressed inbound rollback failed fm=%s conv=%s",
                                fm_id,
                                conversation_id,
                            )
                        return
                    logger.info(
                        "[bridge] inbound persisted fm=%s conv=%s",
                        fm_id,
                        conversation_id,
                    )

                    # Republish the unread projection now that the row + pointer
                    # projection have settled (never on the intermediate CREATE).
                    stream_inbox.touch("inbound-message")

                    # Announce it — after the row landed, so a rule's subject reads it. Our own
                    # echoes are refused by the subject.
                    if not is_session_traffic(payload.get("attachment") or [], payload.get("remote_worker_session_id")):
                        _announce_message(materialized, fm_id, conversation_id)

                    # The new-message notification -- emitted HERE, after the row landed: the unread count is
                    # recomputed from persisted rows. Whether this message gets one (not our own echo, not
                    # live-session traffic, not an IT reply) is ``should_notify``'s call, inside. Own
                    # try/except so a notify hiccup is never mistaken for a persist failure.
                    try:
                        from flow_sdk.notifications import notify_message_arrival

                        await notify_message_arrival(
                            conversation_id,
                            fm_id,
                            sender_name=payload.get("sender_name") or "",
                            text=payload.get("text") or "",
                            fallback=_attachment_only_body(payload),
                            mentioned=await _tags_me(payload),
                        )
                    except Exception as _notify_err:
                        logger.warning(
                            "[bridge] desktop notify failed fm=%s (non-fatal): %s",
                            fm_id,
                            _notify_err,
                        )

                    # Route a contact's prompt through the session gate (the
                    # session's state decides; only the host's Approve starts it). Cheap
                    # pre-check on the raw payload so a plain text message never
                    # spawns the task (and its DB fetch). Detached so a slow/failed run never blocks persist
                    # or the auto-ack below; failure-isolated inside the hook.
                    #
                    # But a body-bearing prompt (image/file attached) must NOT run
                    # while its body is still UPLOADING on the hub: build_merged_prompt
                    # downloads the body to resolve each attachment to an absolute
                    # on-disk path, and download_body refuses until body_status=READY —
                    # so running now would strand the prompt with an unreadable
                    # relative VFS path (e.g. ``prompt/image.png``). Defer to the
                    # UPDATE below that leaves the row READY, which re-fires this
                    # hook; the ``prompt_auto_handled`` marker keeps the trigger
                    # points idempotent (only one run executes).
                    #
                    # Decided from the ROW, not this frame: a conversation catch-up
                    # can pull the body (and stamp READY) before this frame is even
                    # handled, and then no UPLOADING→READY UPDATE is left to come —
                    # deferring on the frame's stale "uploading" stranded the prompt.
                    if _has_prompt_attachment(payload.get("attachment")):
                        row = await FlowMessage.get_one({"id": fm_id})
                        if getattr(row, "body_status", None) in ("uploading", "failed"):  # str-Enum values
                            logger.info(
                                "[bridge] prompt body still uploading — deferring auto-run until READY fm=%s",
                                fm_id,
                            )
                        else:
                            from flow_sdk.app.actions.execute_prompt import process_inbound_prompt

                            asyncio.create_task(process_inbound_prompt(fm_id, conversation_id))
                    elif _is_session_request(payload.get("attachment")):
                        # A session opened before any prompt: the host's own
                        # identity on the row; it waits for the host's Approve.
                        from flow_sdk.app.actions.execute_prompt import process_session_request

                        asyncio.create_task(process_session_request(fm_id, conversation_id))
                except Exception as _err:
                    logger.warning(
                        "[bridge] inbound persist failed fm=%s (non-fatal): %s",
                        fm_id,
                        _err,
                    )
                    # The hub says it once, and a message that was not stored is listed nowhere here: read the
                    # conversation from the hub now, not at the next reconnect.
                    if not self.conversation_materialization_suppressed(conversation_id):
                        from flow_sdk.app.actions.flow_message_action import _fetch_conversation_messages

                        await _fetch_conversation_messages(conversation_id, someone_typeid)

            persist = asyncio.create_task(_persist_inbound())
            self._inbound_persists[fm_id] = persist
            persist.add_done_callback(
                lambda t, _id=fm_id: (
                    self._inbound_persists.pop(_id, None) if self._inbound_persists.get(_id) is t else None
                )
            )

            # Eager bundle pull for asset-bearing FMs — see
            # ``_maybe_eager_pull_bundle``. Only fires when body_status is
            # already READY at CREATE time (the sender uploaded before our
            # bridge saw the message); the READY transition for messages we
            # observed mid-upload arrives as an UPDATE op handled below.
            if payload.get("body_status") == "ready":
                asyncio.create_task(
                    _maybe_eager_pull_bundle(
                        fm_id,
                        (payload.get("attachment_filename") or "").strip(),
                        payload.get("attachment") or [],
                        body_status=payload.get("body_status"),
                    )
                )

            # Auto-ack delivery only when this user chose to share message
            # status. The preference belongs to the reporting user, not to the
            # message or conversation.
            if (
                message_status_sharing_enabled()
                and local_user
                and payload.get("sender_id")
                and payload["sender_id"] != local_user.id
            ):
                self.manager.send(
                    {
                        "message_type": "rest_api_msg",
                        "message_id": str(uuid.uuid4()),
                        "method": "POST",
                        "scope": [],
                        "direct_resource_type": "flow_message",
                        "action": "mark_delivered",
                        "body": {"flow_message_ids": [fm_id]},
                    }
                )
            return

        if op == "update":
            if FlowMessageKind.hub_only(str(data.get("kind") or "")):
                # What this person sent, from here or from another of their computers: the hub confirms a send to
                # all of them with an UPDATE, and gives them no CREATE.
                if parent_conv_id:
                    from flow_sdk.secrets.sealed_transfer import sealed_changed  # noqa: PLC0415

                    sealed_changed(parent_conv_id)
                return
            pending = self._inbound_persists.get(fm_id)
            if pending is not None and not pending.done():
                # The CREATE is still persisting. Dropping this UPDATE lost the
                # body READY frame for good — the row stayed UPLOADING and a
                # deferred prompt never ran. Apply it once the row exists.
                async def _after_create() -> None:
                    await asyncio.wait([pending])
                    await self._handle_flow_message_op(op, fm_id, data, parent_conv_id)

                asyncio.create_task(_after_create())
                return
            existing = await FlowMessage.get_one({"id": fm_id})
            if existing is None:
                # What this principal sent from elsewhere (the browser, another computer; a graph
                # requester acts directly on the hub) arrives only as a full UPDATE: the hub gives
                # the sender no CREATE. A send from here has its row before the hub hears of it.
                from flow_sdk.cli.app_config import get_principal, graph_principal
                from flow_sdk.cli.auth.credentials import credential_id

                graph = graph_principal()
                me = graph["typeid"] if graph else credential_id(get_principal())
                parent = parent_conv_id or data.get("conversation_id")
                if (
                    me
                    and data.get("sender_id") == me
                    and data.get("id") == fm_id
                    and "text" in data
                    and parent
                    and not self.conversation_materialization_suppressed(parent)
                    and await _conversation_allows_inbound_materialization(parent)
                ):
                    from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message

                    local_user = None if graph else await User.get_local()
                    await materialize_flow_message(
                        data,
                        conversation_id=parent,
                        someone_typeid=me if graph else (local_user.typeid if local_user else None),
                        # Its place in the conversation is when it was sent: a receipt can bring an old one.
                        bundle_ts=str(data.get("created_date") or "") or None,
                        remote=True,
                    )
                return
            local_user = await User.get_local()
            someone_typeid = local_user.typeid if local_user else None
            prev_body_status = getattr(existing, "body_status", None)
            from flow_sdk.builtin.flow_message import delivery_advances  # noqa: PLC0415

            # ``is_read`` / ``is_archived`` are declared ``Sharing.HUB_WRITE`` (see
            # flow_message.py) — per-machine stream inbox state the hub must NOT
            # dictate. A body-READY UPDATE fans the full FlowMessage back to
            # every participant *including the sender*, carrying the hub's
            # is_read=False; copying it here clobbered the local read state
            # (e.g. re-marked the sender's own just-sent message unread). Only
            # sync the delivery/body fields the hub actually owns.
            values: dict[str, object] = {}
            fields: tuple[str, ...] = (
                "delivery_status",
                "delivered_at",
                "received_at",
                *HANDLING_FIELDS,
                "body_status",
                "attachment_filename",
            )
            # A Monitoring message is ONE message per Issue that the hub keeps current: a repeat or a status
            # change rewrites its ``metadata.issue`` (and its text). Only those messages take ``text`` from an
            # UPDATE -- every other message's text is the sender's and stays as it arrived.
            from flow_sdk.builtin.flow_message import issue_of  # noqa: PLC0415

            issue = issue_of(data)
            if issue is not None:
                data = {**data, "issue_reply": issue}
                fields = (*fields, "issue_reply", *(("text",) if isinstance(data.get("text"), str) else ()))
            # A guest message is screened and a steer is delivered on the hub: their metadata moves with them.
            from flow_sdk.builtin.flow_message import hub_refs  # noqa: PLC0415
            from flow_sdk.schema.data_spec.guest_message_spec import GuestMessageStatus  # noqa: PLC0415

            for kind, ref in hub_refs(data).items():
                data = {**data, kind.value: ref.model_dump(mode="json")}
                # A guest message's text fills in on the UPDATE that flips it to passed; no other text moves.
                take_text = kind is FlowMessageKind.GUEST_MESSAGE and isinstance(data.get("text"), str)
                fields = (*fields, kind.value, *(("text",) if take_text else ()))
            for field in fields:
                # The hub leaves a cleared field out of a full message: no ``handling_at`` on a message that is
                # otherwise whole means "not working any more".
                if (
                    field in HANDLING_FIELDS
                    and field not in data
                    and ("sender_id" in data or "delivery_status" in data)
                ):
                    data = {**data, field: None}
                if field not in data:
                    continue
                if (
                    field == "body_status"
                    and getattr(existing, "body_status", None) == "ready"
                    and data[field] != "ready"
                ):
                    # READY is terminal on the hub; a lower status here is an older
                    # frame delivered late (the entity auto-notify and the
                    # conversation fan-out race). Taking it rolled a READY row back
                    # to UPLOADING.
                    continue
                if field == "delivery_status" and not delivery_advances(
                    getattr(existing, "delivery_status", None), data[field]
                ):
                    # Monotonic: never let a lower-ranked (or unknown) status
                    # downgrade the local row — e.g. a body-status UPDATE that
                    # carries a stale "created", or an out-of-order frame, must
                    # not knock "sent"/"delivered" backward.
                    continue
                values[field] = data[field]
            persisted = None
            if values:
                # ONE TARGETED UPDATE of these fields, never a whole-row save. ``existing``
                # was read at the top of this handler, and the handler is slow (a hub
                # round-trip); a ``save()`` here round-trips that stale copy and
                # silently rolls back whatever another task wrote to the row in the
                # meantime. That is not hypothetical: it un-consumed a prompt's
                # ``prompt_auto_handled`` marker mid-turn, so the turn ran twice and
                # the guest got two replies. ``is_read`` / ``is_archived``
                # are per-machine state sitting behind the same race — the "don't copy
                # the hub's value" note above only stops the hub supplying a wrong
                # value, not this handler overwriting a local one.
                persisted, _ = await existing._db.update_existing_data_fields(
                    existing.id, existing.get_type(), values
                )
                if persisted is not None:
                    # Keep the in-memory copy current for the code below WITHOUT
                    # dirtying it — nothing may save this stale object again.
                    was_dirty = existing._dirty
                    for field in values:
                        setattr(existing, field, getattr(persisted, field))
                    existing._dirty = was_dirty
            if persisted is not None:
                from flow_sdk.core.entity.entity_model import (  # noqa: PLC0415
                    _publish_server_managed_field_update,
                )

                # Publish the freshly persisted row, the way every other
                # server-managed field write does (``mark-edit`` is the precedent).
                # In its READ shape: a source message stores no text of its own, and
                # announcing the stored row blanked it in every open view until the
                # next poll (a staff member's own reply, the moment the hub said "sent").
                await FlowMessage._hydrate([persisted])
                await _publish_server_managed_field_update(existing, persisted, next(reversed(values)))
                # A guest message's text only exists here once it passed screening: that is its arrival.
                guest_ref = data.get("guest_message")
                if isinstance(guest_ref, dict) and guest_ref.get("status") == GuestMessageStatus.PASSED:
                    _announce_message(existing, fm_id, str(existing.conversation_id or parent_conv_id or ""))
            # Body just landed on the hub — pull it now so asset chips become
            # clickable without a refresh. ``_maybe_eager_pull_bundle`` is a
            # no-op when the FM carries no asset TYPE_ID attachments.
            #
            # Skip when we ARE the sender: the hub fans the body_status=READY
            # UPDATE back to all participants (including the sender), and the
            # sender's bundle is already on disk — re-downloading and
            # re-unpacking it would just churn the local FS for no gain.
            # Mirrors the existing sender-skip in the CREATE branch.
            new_body_status = getattr(existing, "body_status", None)
            is_self_send = False
            try:
                from flow_sdk.cli.app_config import get_principal as _get_cloud_principal
                from flow_sdk.cli.auth.credentials import credential_id

                cloud_user_id = credential_id(_get_cloud_principal())
                sender_id = getattr(existing, "sender_id", None)
                if cloud_user_id and sender_id and sender_id == cloud_user_id:
                    is_self_send = True
            except Exception:
                pass
            if new_body_status == "ready" and not is_self_send:
                if prev_body_status != "ready":
                    asyncio.create_task(
                        _maybe_eager_pull_bundle(
                            fm_id,
                            (getattr(existing, "attachment_filename", "") or "").strip(),
                            getattr(existing, "attachment", None) or [],
                            body_status=new_body_status,
                        )
                    )
                # A body-bearing prompt whose auto-run was deferred at CREATE (the
                # body was still UPLOADING) runs now that body_status=READY —
                # build_merged_prompt can download the body and resolve every
                # attachment to an absolute path. Idempotent via prompt_auto_handled
                # (and re-checked inside the gate: drafts, our own sends, a parked
                # or terminal session all no-op), so this is safe for prompts
                # already run or never ours to run.
                #
                # On the READY STATE, not the UPLOADING→READY transition: the
                # conversation catch-up stamps READY when it pulls the body, and
                # it can do that between the deferral and this frame. The frame
                # then sees prev=READY, nothing fires, and the prompt was stranded
                # — the session's last prompt had no later arrival to drain it.
                #
                # A row already consumed is skipped up front: no save clears
                # ``prompt_auto_handled`` (``FlowMessage.preserved_fields_on_save``),
                # so a True here is final and the task would only no-op.
                conv_id = parent_conv_id or getattr(existing, "conversation_id", None)
                if (
                    conv_id
                    and not getattr(existing, "prompt_auto_handled", False)
                    and _has_prompt_attachment(getattr(existing, "attachment", None))
                ):
                    from flow_sdk.app.actions.execute_prompt import process_inbound_prompt

                    asyncio.create_task(process_inbound_prompt(fm_id, conv_id))
            return

        if op == "delete":
            from flow_sdk.secrets.sealed_transfer import on_message_removed  # noqa: PLC0415

            on_message_removed(fm_id)
            existing = await FlowMessage.get_one({"id": fm_id})
            conv_id = parent_conv_id or (getattr(existing, "conversation_id", None) if existing is not None else None)
            if existing is not None:
                # Child edge, then the row and its record folder (``delete_by_id`` would
                # leave the folder behind). Announces CHILD_DELETED to the conversation's watchers.
                await existing.erase_local(conv_id)
            # Drop the dangling conversation pointer so an open conversation view
            # removes the bubble instead of rendering a permanent "Loading
            # message…" placeholder for the now-deleted FlowMessage.
            if conv_id:
                from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415
                from flow_sdk.fs_store.operations.conversation import prune_message_pointer  # noqa: PLC0415
                from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

                try:
                    rec = FSRecord(type=RecordType.CONVERSATION, id=conv_id)
                    await prune_message_pointer(rec, fm_id, notify=True)
                except Exception:
                    logger.exception("hub_bridge: pointer prune failed fm=%s conv=%s", fm_id, conv_id)
            stream_inbox.touch("message-deleted")
            return

    async def _handle_conversation_op(self, op: str, conv_id: str, data: dict) -> None:
        """A hub conversation changed: land it here through the one mirror
        (``Conversation.mirror_from_hub``) — the fields the hub owns, a hub ``null`` never clearing a
        local value, the row marked ``remote``. A delete drops the local copy and keeps later frames
        for it from re-creating it."""
        from flow_sdk.builtin.conversation import Conversation, conversation_row_lock
        from flow_sdk.builtin.user import User

        if op == "delete" or data.get("deleted_at"):
            self.suppress_conversation_materialization(conv_id)
            await Conversation.drop_hub_deleted(conv_id)
            return
        if self.conversation_materialization_suppressed(conv_id):
            return
        self.remember_hub_conversation(conv_id)
        local_user = await User.get_local()
        someone_typeid = local_user.typeid if local_user else None
        # One writer at a time per row — see ``conversation_row_lock``.
        async with conversation_row_lock(conv_id):
            try:
                await Conversation.mirror_from_hub({**data, "id": conv_id}, someone_typeid)
            except Exception:
                logger.exception("hub_bridge: conversation mirror failed conv=%s", conv_id)
        if data.get("kind") == "helpdesk":
            # A ticket is a task on the hub: its pickup, turn and close move with the ticket's conversation.
            from flow_sdk.app.actions.task_receive import pull_ticket_task  # noqa: PLC0415

            try:
                await pull_ticket_task(conv_id, someone_typeid)
            except Exception:
                logger.exception("hub_bridge: desk task pull failed conv=%s", conv_id)

    async def _handle_llm_endpoint_op(self, op: str, eid: str, data: dict) -> None:
        """A budget this user holds a role on changed on the hub.

        These frames were already arriving and falling through to the "no handler" debug
        line, which is why a box went on spending a budget that had been deleted -- and on
        DESKTOP nothing else ever told it: the hub's other route (``configure_llm_endpoint``)
        dials into a box by ``ComputeNode`` row, and a desktop install has none. This is the
        route both kinds of box already share, so it needs no new transport and cannot wake a
        sleeping sandbox: a sleeping box holds no connection, so there is nothing to deliver
        to.

        Two things happen, and only two:

        * the cached listing is dropped, because any change makes our picture of "what may I
          spend" stale -- a new share to offer, a limit moved, a row gone;
        * a binding naming an endpoint that was just DELETED is cleared, so the resolver falls
          back down its own ladder instead of pointing every spawn at a row the hub will
          answer ``Entity ... not found`` for.

        What deliberately does NOT happen is re-selecting a different budget. On desktop the
        binding is an explicit user choice, and quietly moving someone onto another pot is the
        exact failure the "an explicit preference is a constraint" rule exists to prevent. The
        hub re-selects for a SANDBOX through ``setup_llm_endpoint``, where it knows the
        accountable principal; here we only ever clear.

        A refresh is attempted afterwards so a newly shared budget is spendable without the
        user opening a screen -- best effort, because the listing is repaired on the next read
        either way and an unreachable hub must not raise into the bridge's dispatcher.
        """
        from flow_sdk.instance_settings import llm_endpoint as settings

        settings.invalidate_endpoint_listing()

        bound = settings.get_hub_llm_endpoint()
        if bound is not None and bound.endpoint_typeid == f"llm_endpoint-{eid}":
            if op == "delete" or data.get("deleted_at"):
                settings.clear_hub_llm_endpoint()
                logger.info("hub_bridge: bound LLM endpoint %s was deleted on the hub; binding cleared", eid)

        try:
            await settings.fetch_hub_llm_endpoints()
        except Exception as e:  # noqa: BLE001 -- the listing repairs itself on the next read
            logger.debug("hub_bridge: llm_endpoint listing refresh failed: %s", e)

    async def _handle_invitation_op(self, op: str, inv_id: str, data: dict) -> None:
        """A new/updated Invitation was pushed by the hub.

        The bridge can't materialize the invitation row from the WS payload
        alone — the hub embeds the target Conversation + preview FlowMessage
        only in the ``invitation/pending`` HTTP response. So treat the frame
        as a nudge and run the lightweight ``handle_invitation_sync`` pull,
        which materializes the placeholder conversation + invitation-kind
        FlowMessage with ``notify=True`` so the conversations strip refreshes
        without a manual refresh.
        """
        if op == "delete":
            # Invitation revocation is reconciled by the conversation prune
            # step on the next conversation-list; nothing to do live.
            return
        from flow_sdk.app.actions.flow_message_action import handle_invitation_sync
        from flow_sdk.builtin.user import User

        local_user = await User.get_local()
        if local_user is None:
            return
        await handle_invitation_sync(local_user.typeid)

    async def _handle_shared_machine_op(self, op: str, entity_id: str, data: dict) -> None:
        """A machine someone shared with this user: the hub grants it at invite time and pushes the
        row, so it is mirrored here as ``remote`` — the Machine page and the invite's Open read it.
        A machine this box holds as its own (not ``remote``) is never touched by a push."""
        from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415
        from flow_sdk.core.entity.entity_model import mirror_delete  # noqa: PLC0415

        local = await ComputeNode.get_by_id(entity_id)
        if local is not None and not getattr(local, "remote", False):
            return
        if op == "delete" or data.get("deleted_at"):
            if local is not None:
                with mirror_delete():  # the hub already deleted it
                    await ComputeNode.delete_by_id(entity_id)
            return
        await ComputeNode.mirror_from_hub({**data, "id": entity_id}, None, notify=True)

    async def _handle_membership_container_op(
        self,
        op: str,
        entity_type: str,
        entity_id: str,
        data: dict,
    ) -> None:
        """Materialize an Organization, Team, or Project assignment locally.

        The Hub grants these targets immediately and pushes their full payload;
        there is no later invitation-accept transition to create the local
        mirror. Project payloads also carry value-free shared context and secret
        declarations, which the shared membership materializer expands.
        """
        from flow_sdk.app.actions.membership_sync import (  # noqa: PLC0415
            materialize_remote_membership_entity,
        )
        from flow_sdk.builtin.user import User  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        cls = SchemaRegistry.get_entity_cls(entity_type)
        if cls is None:
            logger.debug("hub_bridge: membership op for unknown type %s", entity_type)
            return
        if op == "delete" or data.get("deleted_at"):
            from flow_sdk.core.entity.entity_model import mirror_delete  # noqa: PLC0415

            with mirror_delete():  # the hub already deleted it
                await cls.delete_by_id(entity_id)
            return

        local_user = await User.get_local()
        someone_typeid = local_user.typeid if local_user else None
        entity = await materialize_remote_membership_entity(
            cls,
            {**data, "id": entity_id},
            someone_typeid,
            notify=True,
        )
        logger.info(
            "[bridge] membership op %s materialized %s-%s",
            op,
            entity_type,
            getattr(entity, "id", None),
        )
        # A role that just landed may be one a driver makes a source for (a help desk's staff get its tickets).
        from flow_sdk.stream_inbox.catchup import ensure_driver_sources  # noqa: PLC0415

        await ensure_driver_sources("membership")

    async def _handle_task_op(self, op: str, task_id: str, data: dict) -> None:
        """A task was handed to this user — materialize it locally.

        Assignment is not an offer: once the hub grants the assignee their role
        it pushes the task here, and it must simply BE on their machine, the way
        an assigned issue appears on a board. The frame is treated as a nudge
        rather than the source of truth — ``materialize_accepted_task_invitation``
        pulls the pair the local surfaces need (a member task's parent carries
        the body and every display field, and its ``asset_ref`` anchors the
        child's deduped folder), which the single-entity payload can't supply.

        Its ``save(notify=True)`` emits the ordinary local op, so the task list
        updates without a refresh.

        A delete closes this machine's copy: the task is gone for everyone, so it must stop waiting on
        the person it was asked of. The copy is kept, canceled and detached from the hub, so nothing
        the helper wrote in it is lost.
        """
        if op == "delete":
            await self._close_hub_deleted_task(task_id)
            return
        from flow_sdk.app.actions.task_receive import (
            materialize_accepted_task_invitation,
            materialize_remote_task,
        )
        from flow_sdk.builtin.task import Task
        from flow_sdk.builtin.user import User

        local_user = await User.get_local()
        if local_user is None:
            return

        # Only a task we've never seen needs the full pull (parent + child, two
        # hub GETs): the parent supplies the body and the asset_ref that anchors
        # the child's folder. Once it's local, an update is just this row — the
        # parent almost never changes, and re-pulling it on every status flip
        # would double the hub traffic and re-notify a parent nobody touched.
        existing = await Task.get_one({"id": task_id})
        if existing is None:
            task = await materialize_accepted_task_invitation(task_id, local_user.typeid)
        else:
            # The sender receives its OWN op too, so check staleness before doing
            # any work: an echo would otherwise spend a hub round-trip refilling
            # blobs for a merge that then declines to run.
            if not Task.is_stale(existing, data):
                return
            # Same blob guard the child path uses: a DB-row payload carries
            # ``description`` empty, and this row already HAS a body — merging
            # the empty value would blank the issue text on a status flip.
            payload = await _fill_empty_blobs(Task, "task", task_id, {**data, "id": task_id})
            task = await materialize_remote_task(payload, local_user.typeid)
        logger.info("[bridge] task op %s materialized %s", op, getattr(task, "id", None))

    async def _close_hub_deleted_task(self, task_id: str) -> None:
        from flow_sdk.builtin.task import Task
        from flow_sdk.schema.data_spec.task_spec import TERMINAL_STATUSES, TaskStatus

        task = await Task.get_one({"id": task_id})
        if task is None or task.remote is not True:  # my own delete (no row), or a task that never left here
            return
        task.remote = False
        if task.status not in TERMINAL_STATUSES:
            task.status = TaskStatus.CANCELED.value
        await task.save()
        logger.info("[bridge] task %s was deleted on the hub — closed here", task_id)

    async def _handle_deployment_op(self, op: str, deployment_id: str, data: dict) -> None:
        """A placement changed on the hub — mirror it here, at the same id.

        This is what makes "open a remote resource and it is correct" true
        without anything polling: the hub is the only party that can see the
        provider, so it re-observes and pushes, and the desktop takes the answer
        through the ordinary staleness kernel.

        A delete is honoured rather than ignored (unlike a task's): the row IS
        the record of a cloud resource, so keeping a local copy of a placement
        the hub no longer has would show a box that does not exist.
        """
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415

        payload = {**(data or {}), "id": deployment_id}
        # A delete carries no row: the parent the list is under is the local copy's.
        existing = await Deployment.get_one({"id": deployment_id}) if op == "delete" else None
        if await Deployment.mirror_hub_row(payload, op):
            logger.info("[bridge] deployment op %s mirrored %s", op, deployment_id)
            parent = payload.get("parent_type_id") or getattr(existing, "parent_type_id", None)
            if parent:
                Deployment.announce_synced(str(parent))

    # ------------------------------------------------------------------
    # Outbound helpers — thin wrappers around send_request for callers that
    # want a clean coroutine API instead of building rest_api_msg payloads.
    # ------------------------------------------------------------------

    async def start_guest_conversation(
        self,
        *,
        project_id: str,
        text: str,
        receiver_id: Optional[str] = None,
        timeout: float = 10.0,
    ) -> dict:
        body: dict = {"text": text}
        if receiver_id:
            body["receiver_address"] = receiver_id
            body["receiver_address_type"] = "id"
        return await self.manager.send_request(
            {
                "message_type": "rest_api_msg",
                "method": "POST",
                "scope": [],
                "target_typeid": {"type": "project", "id": project_id},
                "action": "start_guest_conversation",
                "body": body,
            },
            timeout=timeout,
        )

    async def add_message(
        self,
        *,
        conversation_id: str,
        text: str,
        flow_message_id: Optional[str] = None,
        sender_name: Optional[str] = None,
        timeout: float = 10.0,
    ) -> dict:
        body: dict = {"text": text}
        if flow_message_id:
            body["id"] = flow_message_id
        if sender_name:
            body["sender_name"] = sender_name
        return await self.manager.send_request(
            {
                "message_type": "rest_api_msg",
                "method": "POST",
                "scope": [],
                "target_typeid": {"type": "conversation", "id": conversation_id},
                "action": "add_message",
                "body": body,
            },
            timeout=timeout,
        )

    async def _fetch_conversation_id(self, fm_id: str) -> Optional[str]:
        """Walk the ownership chain via HTTP /flow_message/<id>/parents_path
        and return the conversation entry, or None (no hub, or this box is signed out)."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

        try:
            # strict: refuse to send without a login (SIGNED_OUT), as the old hand-built call did.
            chain = await HubProxy.call("GET", "flow_message", fm_id, "parents_path", strict=True, timeout=5.0)
        except HubError as e:
            if e.kind in (HubFailureKind.NOT_CONFIGURED, HubFailureKind.SIGNED_OUT):
                return None
            raise
        for ent in chain or []:
            if isinstance(ent, dict) and ent.get("type") == "conversation":
                return ent.get("id")
        return None

    async def mark_received(self, *, flow_message_ids: list[str], timeout: float = 5.0) -> dict:
        if not message_status_sharing_enabled():
            return {
                "data": {
                    "updated": [],
                    "skipped": [
                        {"id": message_id, "reason": "message_status_sharing_disabled"}
                        for message_id in flow_message_ids
                    ],
                }
            }
        return await self.manager.send_request(
            {
                "message_type": "rest_api_msg",
                "method": "POST",
                "scope": [],
                "direct_resource_type": "flow_message",
                "action": "mark_received",
                "body": {"flow_message_ids": list(flow_message_ids)},
            },
            timeout=timeout,
        )


hub_ws_bridge = HubWsBridge()
