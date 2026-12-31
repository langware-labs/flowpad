from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, ClassVar, NamedTuple, Optional

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from flow_sdk.api.api_types.api_field import APIField, EntityField, Persist, Sharing
from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.core import Entity
from flow_sdk.core.webapp.nano import APP_FILE
from flow_sdk.fs_store.origin.cloud_origin import CloudOrigin, CloudOriginLocal
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.guest_message_spec import GuestMessageRef, SteerRef, TicketEventRef
from flow_sdk.schema.data_spec.hub_failure_spec import HubFailure
from flow_sdk.schema.data_spec.message_app_spec import MessageAppSpec
from flow_sdk.schema.data_spec.message_draft_spec import MessageDraftOptions
from flow_sdk.schema.data_spec.message_invite_spec import MessageInvite
from flow_sdk.schema.data_spec.message_processing_spec import MessageProcessing
from flow_sdk.schema.data_spec.message_reaction_spec import MessageReaction
from flow_sdk.schema.data_spec.message_sender_spec import MessageSender, SenderKind
from flow_sdk.schema.data_spec.message_share_spec import MessageShareConfig
from flow_sdk.schema.data_spec.spec import DataSpec, Tagged
from flow_sdk.sources.values.items import MessageMarkSpec, UserProfile
from flow_sdk.tags.envelope import parse_target

# An async progress callback: ``await on_progress(bytes_done, bytes_total)``.
ProgressCallback = Callable[[int, int], Awaitable[None]]

if TYPE_CHECKING:
    from flow_sdk.schema.data_spec.open_link_spec import OpenLinkSpec

logger = logging.getLogger(__name__)

#: True only inside ``releasing_prompt`` — the one writer allowed to clear a
#: consumed ``prompt_auto_handled`` (see ``FlowMessage.preserved_fields_on_save``).
_RELEASING_PROMPT: ContextVar[bool] = ContextVar("flow_message_releasing_prompt", default=False)


@contextmanager
def releasing_prompt():
    """Scope a save that hands a consumed prompt back to the session queue."""
    token = _RELEASING_PROMPT.set(True)
    try:
        yield
    finally:
        _RELEASING_PROMPT.reset(token)


class AttachmentType(str, Enum):
    TYPE_ID = "type_id"
    FILE = "file"
    URL = "url"
    PROMPT = "prompt"


class BodyStatus(str, Enum):
    """Lifecycle of a FlowMessage's body bundle on the hub.

    NA        — no body needed (text-only, or inline-only attachments).
    UPLOADING — sender is staging the body; receivers must wait.
    READY     — body is available at fs/download/<BODY_FILENAME>.
    FAILED    — an upload attempt failed; the sender's outbox retries it. Receivers
                wait exactly as for UPLOADING (the hub has stamped it since its own
                upload errors; a client without it could not even parse such a row).

    NA is terminal; UPLOADING / FAILED → READY.
    """

    NA = "na"
    UPLOADING = "uploading"
    READY = "ready"
    FAILED = "failed"


class FlowMessageKind(str, Enum):
    """Discriminator for special FlowMessage kinds.

    USER       — a normal message (the default for everything the user or
                 hub produces).
    INVITATION — a local-only placeholder FlowMessage representing a pending
                 hub Invitation as the first row of a conversation; its
                 ``context_entities`` carry the backing Invitation TypeId so
                 the UI can read invitation_id off it for the Accept action.
    SESSION_EVENT — a live-session lifecycle line ("Dana approved the live
                 session"), rendered as a slim system line, not a bubble. It
                 doubles as the session-snapshot carrier: its
                 ``remote_worker_session-<id>`` TYPE_ID attachment ships the
                 fresh session state in the body bundle. The hub may strip
                 the ``kind`` header field (unknown-field drop) — receivers
                 re-derive it from the attachment marker via
                 ``derive_session_fields``.
    """

    USER = "user"
    INVITATION = "invitation"
    SESSION_EVENT = "session_event"
    #: Secured transfer (``flow_sdk/secrets/sealed_transfer.py``): a sealed credential value and its answer. They
    #: live on the hub only — opaque ``metadata`` the hub relays — and never become a local row (:meth:`hub_only`).
    SEALED_VALUE = "sealed_value"
    SEALED_ACK = "sealed_ack"
    #: Secured transfer to someone with no key yet: the sender's promise, and the recipient's "get it" (hub-only).
    SEALED_PENDING = "sealed_pending"
    SEALED_REQUEST = "sealed_request"
    #: The quiet, automatic line of that exchange ("Bob shared public key for secured transfer") — a real local row,
    #: rendered as a slim line in the share's thread.
    SEALED_NOTE = "sealed_note"
    #: Ask for help: a person's request, sent like any message. Its attachments (the diagnosis, the screen and
    #: session) are ordinary files; the hub may strip this field, so receivers re-derive it from the
    #: ``help_request.value.json`` carrier (:func:`derive_help_request_kind`).
    HELP_REQUEST = "help_request"
    #: A help request's diagnosis, posted when the background run finishes: its text is the bottom line, its
    #: ``diagnosis.value.json`` the details. Receivers re-derive it from that file when the hub strips the field.
    DIAGNOSIS = "diagnosis"
    #: What an automation answered (the Daily usage summary): its text the headline, a ``<kind>.value.json`` the
    #: details. Local only -- an automation's conversation is private to this computer.
    AUTOMATION_RESULT = "automation_result"
    #: An act on a help-desk ticket (picked up, returned, closed, reopened, solved): the hub writes this line into the
    #: ticket, which is how everyone learns of it (``metadata.ticket_event`` = ``{event, by}``, kept as
    #: ``ticket_event``). Its text names the desk, never a staffer; its ``sender_id`` is who did it.
    TICKET_EVENT = "ticket_event"
    #: What the support agent (untrusted) writes to a ticket's team side: the hub screens it in a queue and the team
    #: conversation holds only a reference (``metadata.guest_message`` = ``{id, status, reasons}``) whose text fills in
    #: once it passed. Hub-written; re-derived from that metadata on every arrival (:func:`derive_guest_message`).
    GUEST_MESSAGE = "guest_message"
    #: The internal agent's message into the support agent's ticket process, kept in the team conversation with its
    #: delivery status (``metadata.steer`` = ``{agent, ticket, status}``); re-derived like the guest message.
    STEER = "steer"

    @classmethod
    def hub_only(cls, value: "str | None") -> bool:
        """A kind that stays on the hub: ``materialize_flow_message`` refuses it, so no path makes it a chat row."""
        return value in (
            cls.SEALED_VALUE.value,
            cls.SEALED_ACK.value,
            cls.SEALED_PENDING.value,
            cls.SEALED_REQUEST.value,
        )

    @classmethod
    def sendable(cls, value: "str | None") -> "FlowMessageKind | None":
        """The kind a caller may set via ``add_message``, or None to fall back
        to USER. USER is implicit; INVITATION is a local-only first-row
        placeholder no caller mints; SESSION_EVENT and SEALED_NOTE are the
        explicitly sendable non-default kinds, and HELP_REQUEST is Ask for help's."""
        return next(
            (
                k
                for k in (cls.SESSION_EVENT, cls.SEALED_NOTE, cls.HELP_REQUEST, cls.DIAGNOSIS, cls.AUTOMATION_RESULT)
                if value == k.value
            ),
            None,
        )


class DeliveryStatus(str, Enum):
    """Delivery-receipt lifecycle of a FlowMessage. Monotonic. Single source of
    truth — imported by both the client (here) and the hub.

    DRAFT     — written here and not sent: nobody asked to send it yet. A whole
                  message (text, files, quote, thread) that only this machine holds,
                  out of the conversation's pointers, counts and outbox. Sending moves
                  the SAME row on to PENDING_SEND / CREATED. Outside ``DELIVERY_ORDER``
                  like PENDING_SEND.
    PENDING_SEND — composed locally while cloud login was unavailable; the user
                  asked to send but we could not even attempt the hub push, so
                  it is queued for a later (manual) re-send. Strictly more local
                  than CREATED and below it in rank (deliberately NOT in
                  ``DELIVERY_ORDER`` — see below — so any real hub status
                  advances over it and it can never downgrade a sent message).
    CREATED   — local only; the hub has NOT accepted it (🕐 Pending).
    SENT      — accepted/stored on the hub (✓).
    DELIVERED — recipient's client pulled it (✓✓).
    RECEIVED  — recipient read it (✓✓ blue).

    The hub never stores DRAFT / PENDING_SEND / CREATED — those are purely
    client-local pre-accept states.
    """

    DRAFT = "draft"
    PENDING_SEND = "pending_send"
    CREATED = "created"
    SENT = "sent"
    DELIVERED = "delivered"
    RECEIVED = "received"


# Monotonic order — list index is the rank.
DELIVERY_ORDER: tuple[DeliveryStatus, ...] = (
    DeliveryStatus.CREATED,
    DeliveryStatus.SENT,
    DeliveryStatus.DELIVERED,
    DeliveryStatus.RECEIVED,
)
# O(1) rank lookup. ``DeliveryStatus`` is a str-Enum, so each member hashes and
# compares equal to its value — one key per status serves both enum and raw-str
# callers (e.g. ``_RANK["sent"]`` and ``_RANK[DeliveryStatus.SENT]`` both hit).
_RANK: dict[Any, int] = {s: i for i, s in enumerate(DELIVERY_ORDER)}


def delivery_rank(status: Any) -> int:
    """Rank of a delivery status (enum or raw str). Unknown/None → -1."""
    return _RANK.get(status, -1)


def delivery_advances(current: Any, incoming: Any) -> bool:
    """True iff ``incoming`` is a known status whose rank is >= ``current``'s.

    Enforces the monotonic lifecycle so a stale/out-of-order update can't
    downgrade a row. Unknown ``incoming`` is rejected; unknown/None ``current``
    is treated as CREATED (rank 0).
    """
    ir = delivery_rank(incoming)
    if ir < 0:
        return False
    return ir >= max(delivery_rank(current), 0)


# Single source of truth for the body filename on the hub blob store.
# Bodies live under flow_message/<id>/fs/<BODY_FILENAME>.
BODY_FILENAME = "body.flowmsg"


class _BodyUpload(NamedTuple):
    """A body upload that is running, and the share settings it packs with."""

    config: MessageShareConfig
    task: "asyncio.Task[None]"


# Coalesce concurrent ``upload_body`` calls for the same FM id. Two callers can
# race the body upload for one FM — the auto background upload
# (``Conversation.deliver`` → ``_upload_body_and_finalize``, from a send or the outbox)
# and an explicit ``upload_body`` action — and the hub's ``fs/upload`` is not
# concurrency-safe for one VFSPath: two concurrent sessions to the same object
# path clobber each other and the blob is lost (receiver download 404 → 500).
# So the first caller runs the real upload; a concurrent second caller AWAITS
# that in-flight upload's result instead of firing its own ``fs/upload``. Keyed
# by fm.id; the entry is cleared on completion, so a sequential re-call after
# the first finishes re-uploads exactly as before (retry semantics preserved).
# A caller asking for OTHER share settings than the running upload's waits for it
# to end and then runs its own: never two at once, never the wrong bundle.
# Single-process, single-loop: all sends dispatch through the one backend event
# loop, so a plain dict is a correct coalescing point.
_upload_body_inflight: dict[str, _BodyUpload] = {}


class BodyNotReadyError(Exception):
    """download_body() called on an FM whose body_status != READY."""


# VFS subpath prefixes for binary attachment storage. Sender and receiver use
# the same layout so /fs/download/ resolves identically on both sides:
#   FILE  attachments → data/<filename>
#   PROMPT-with-file  → prompt/<filename>
# Inline-text PROMPT attachments don't use a prefix — their `data` is the text.
FILE_VFS_PREFIX = "data/"
PROMPT_FILE_VFS_PREFIX = "prompt/"

# File extensions the UI renders inline as an image (mirrors the frontend's
# ``isImagePath``). Backend paths that decide "is this attachment a picture?"
# share this one set so both sides agree on what shows as an image.
IMAGE_FILE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp", ".ico"})


def is_image_filename(name: str) -> bool:
    """True when ``name`` ends in an image extension the UI renders inline."""
    from pathlib import Path  # noqa: PLC0415

    return Path(name).suffix.lower() in IMAGE_FILE_EXTENSIONS


# TYPE_ID attachment types that ride in the body bundle but never materialize a
# standard local record folder (which is what ``_type_id_attachment_present``
# probes) — conversation plumbing (conversation/flow_message/task, the UI's
# STRUCTURAL_ATTACHMENT_TYPES) and the live-session carrier. They must NOT gate
# the message-level ``body_downloaded`` signal, or a message carrying one would
# be stuck behind the Download button forever.
_NON_MATERIALIZING_TYPE_IDS = frozenset(
    # A project never rides the bundle: it is delivered by a membership grant
    # and cloned from its Git origin. Treating it as materializable pinned
    # every project share at body_downloaded=false with a permanent
    # ``body_missing_attachments: [project-<id>]``.
    #
    # A ``prompt_completion`` is the same kind of thing: a typed reply marker
    # whose full text rides in the attachment's header ``prompt_preview``. The
    # entity itself stays on the host (it declares no ``main_subdir``, so the
    # packer never ships it), and the receiver never gets a row or folder for it.
    # Probing for one reported EVERY reply as missing, forever.
    #
    # ``process_call`` / ``returned_value`` are a call on a message and its answer
    # (``process_call_spec``): the value IS the header ``prompt_preview``, never a row.
    # ``message_form`` / ``form_answers`` likewise: a form on a message and its answers (``message_form_spec``).
    # ``prompt_run_summary`` likewise: what a prompt request's run did, on its reply (``prompt_run_summary_spec``).
    # ``git_repo``: a hub-hosted repository lives on the hub only; a desktop reaches it by cloning.
    # ``asset_*``: an asset somebody needs, asks for or gives (``asset_exchange_spec``); the given asset itself is an
    # attachment of its own on the same message.
    {
        "conversation",
        "flow_message",
        "task",
        "remote_worker_session",
        "project",
        "prompt_completion",
        "process_call",
        "returned_value",
        "message_form",
        "form_answers",
        "prompt_run_summary",
        "git_repo",
        "asset_need",
        "asset_request",
        "asset_share",
    }
)

# Body-bearing indexed types whose VALUE is a markdown body: a record folder
# that has only ``metadata.json`` and no backing source file is a content-less
# STUB (e.g. a spec row minted from a body-less hub reflect ahead of its
# bundle). Such a stub must NOT count as "downloaded" — otherwise the bundle
# carrying the real body is never (re-)pulled and the entity renders blank.
#
# The worker-session types belong here, not in the non-materializing set above:
# a session IS its transcript file. Listing them as non-materializing made a
# message report ``body_downloaded=true`` with no transcript on disk at all,
# which both hid the Download affordance and told the catch-up loop there was
# nothing left to pull.
_BODY_BEARING_TYPE_IDS = frozenset({"spec", "markdown", "plan", "claude_session", "codex_session", "copilot_session"})

# Marker key inside a ``remote_worker_session-<id>`` attachment's
# ``prompt_preview`` (a hub-known field, so it survives the hub's
# unknown-field drop): ``{"live_session_event": "approved"}`` flags the
# message as a lifecycle system line (kind=SESSION_EVENT).
LIVE_SESSION_EVENT_MARKER_KEY = "live_session_event"
# Marker key on the carrier of the prompt that OPENS a session:
# ``{"session_start": {"reply_policy": "auto"}}`` — the guest's proposed
# session settings (``SessionStartSettings``), adopted fill-only by the host.
SESSION_START_MARKER_KEY = "session_start"


def carried_value(attachments, kind: str) -> "tuple[str, dict] | None":
    """``(id, JSON object)`` from the first ``<kind>-<id>`` TYPE_ID attachment, if any —
    a VALUE riding the header's ``prompt_preview`` (a hub-known field), not an entity.
    THE parser of such carriers (the session marker, a process call, its answer).
    ``attachments`` may be ``Attachment`` models or the raw dicts a hub payload carries;
    a carrier whose preview is missing or not a JSON object reads as none."""
    import json as _json  # noqa: PLC0415

    prefix = f"{kind}-"
    for a in attachments or []:
        if _get(a, "attachment_type") != AttachmentType.TYPE_ID:
            continue
        data = str(_get(a, "data") or "")
        if not data.startswith(prefix):
            continue
        try:
            value = _json.loads(_get(a, "prompt_preview") or "")
        except (ValueError, TypeError):
            return None
        return (data[len(prefix) :], value) if isinstance(value, dict) else None
    return None


def value_attachment(kind: str, value_id: str, payload: dict) -> dict:
    """The ``<kind>-<id>`` TYPE_ID attachment that carries ``payload`` as a value — what
    ``carried_value`` reads back. The dict ``handle_add_message`` adopts (``body["attachment"]``)."""
    import json as _json  # noqa: PLC0415

    return {"attachment_type": "type_id", "data": f"{kind}-{value_id}", "prompt_preview": _json.dumps(payload)}


#: Typed values a message carries that every door checks: ``<prefix>-<id>`` → the kind of its
#: ``prompt_preview``. A new message type is a schema registered here plus a renderer — never
#: an endpoint. A schema may add ``check_in(value, find) -> list[str]`` for rules that need the
#: conversation (answers must fit their form).
VALUE_KINDS: dict[str, str] = {
    "message_form": "message.form",
    "form_answers": "message.form_answers",
    "event_invite": "message.event_invite",
    "event_answer": "message.event_answer",
    "task_outcome": "task.outcome",
    "asset_need": "message.asset_need",
    "asset_request": "message.asset_request",
    "asset_share": "message.asset_share",
}


def check_values(attachments, *, find) -> list[str]:
    """Problems with the typed values ``attachments`` carry, one line each — ``[]`` when they fit.
    ``find(prefix, id)`` returns another value carried in the same conversation, or ``None``.
    Called by both doors (the desktop's ``handle_add_message``, the hub's ``add_message``)."""
    from flow_sdk.schema.data_spec._kinds import register_builtin_kinds, resolve_kind  # noqa: PLC0415

    problems: list[str] = []
    for prefix, kind in VALUE_KINDS.items():
        if not any(str(_get(a, "data") or "").startswith(f"{prefix}-") for a in attachments or []):
            continue
        found = carried_value(attachments, prefix)
        if found is None:
            problems.append(f"{prefix}: its value is missing or not a JSON object")
            continue
        schema = resolve_kind(kind)
        if schema is Any:
            register_builtin_kinds()
            schema = resolve_kind(kind)
        try:
            value = schema.model_validate(found[1])
        except ValueError as exc:
            problems.append(f"{prefix}: {exc}")
            continue
        check_in = getattr(schema, "check_in", None)
        if check_in is not None:
            problems.extend(check_in(value, find))
    return problems


async def check_sent_values(attachments, load_messages) -> list[str]:
    """``check_values`` at a door: ``load_messages()`` (awaited only when a typed value rides the
    send) returns the conversation's messages, whose carried values ``find`` reads."""
    if not any(str(_get(a, "data") or "").split("-", 1)[0] in VALUE_KINDS for a in attachments or []):
        return []
    sent = await load_messages() or []

    def find(prefix: str, value_id: str):
        for fm in sent:
            found = carried_value(fm.attachment, prefix)
            if found is not None and found[0] == value_id:
                return found[1]
        return None

    return check_values(attachments, find=find)


def _get(a, key):
    return a.get(key) if isinstance(a, dict) else getattr(a, key, None)


#: How the agent that hears a message is doing with it: the hub writes them, this machine mirrors them.
HANDLING_FIELDS = ("handling_at", "handling_state", "handling_by", "handling_doing", "handling_detail")


def has_session_carrier(attachments: Any) -> bool:
    """True iff ``attachments`` includes a ``remote_worker_session-<id>``
    TYPE_ID carrier. Session messages must eager-pull their bundle: the
    per-turn session snapshot lives in the bundle's header, and without the
    pull a guest whose replies render inline never applies it — the session
    row stays PENDING ("waiting for approve") while replies stream."""
    return any(
        _get(att, "attachment_type") == AttachmentType.TYPE_ID
        and str(_get(att, "data") or "").startswith("remote_worker_session-")
        for att in attachments or ()
    )


def carrier_marker(attachments) -> "dict | None":
    """The JSON object in the session carrier's ``prompt_preview``, if any."""
    found = carried_value(attachments, "remote_worker_session")
    return found[1] if found else None


def _carrier_marker(fm: "FlowMessage") -> "dict | None":
    """``carrier_marker`` over a message's attachments."""
    return carrier_marker(fm.attachment)


def live_session_event_of(fm: "FlowMessage") -> Optional[str]:
    """What a live session's own line says happened (``requested``, ``approved``, ``failed`` …; "" when
    it does not say) — None for any other message."""
    if fm.kind != FlowMessageKind.SESSION_EVENT:
        return None
    return str((_carrier_marker(fm) or {}).get(LIVE_SESSION_EVENT_MARKER_KEY) or "")


# Marker key carrying the session's wire snapshot on ANY session message's
# carrier: ``{"snapshot": {...SNAPSHOT_FIELDS}}`` — the hub-optional FAST
# path. The body bundle still carries the same snapshot durably; the header
# copy lets a receiver flip state on fan-out, seconds before the bundle lands.
SESSION_SNAPSHOT_MARKER_KEY = "snapshot"


# Marker key naming what a session turn runs: ``{"turn": {"kind": "command"}}`` on the
# turn's carrier. The text to run is the message's inline PROMPT attachment, so the hub
# and a peer that predates the key carry it unchanged. Absent = a prompt.
SESSION_TURN_MARKER_KEY = "turn"


def turn_kind_of(fm: "FlowMessage") -> str:
    """The ``TurnKind`` value a session message asks to run ("prompt" when it names none)."""
    turn = (_carrier_marker(fm) or {}).get(SESSION_TURN_MARKER_KEY)
    kind = turn.get("kind") if isinstance(turn, dict) else None
    return str(kind) if kind else "prompt"


def session_snapshot_from_header(fm: "FlowMessage") -> "dict | None":
    """The session snapshot riding the carrier's ``prompt_preview``, if any."""
    marker = _carrier_marker(fm)
    snap = (marker or {}).get(SESSION_SNAPSHOT_MARKER_KEY)
    return snap if isinstance(snap, dict) and snap.get("id") else None


def session_start_settings(fm: "FlowMessage"):
    """``SessionStartSettings`` from the starting prompt's carrier, else None."""
    from flow_sdk.schema.data_spec.session_spec import SessionStartSettings  # noqa: PLC0415

    marker = _carrier_marker(fm)
    raw = (marker or {}).get(SESSION_START_MARKER_KEY)
    if not isinstance(raw, dict):
        return None
    try:
        return SessionStartSettings(**{k: v for k, v in raw.items() if k in SessionStartSettings.model_fields})
    except Exception:  # noqa: BLE001 — a malformed proposal is no proposal
        return None


def derive_session_fields(fm: "FlowMessage") -> None:
    """Refill live-session header fields the hub may have stripped (F1).

    The hub validates FlowMessage through its own pydantic model and silently
    drops unknown fields, so ``remote_worker_session_id`` / ``kind=session_event``
    can arrive empty even though the sender stamped them. The
    ``remote_worker_session-<id>`` TYPE_ID attachment is the authoritative
    carrier (``data`` and ``prompt_preview`` are hub-known Attachment fields):
    derive the session id from it, and flip ``kind`` to SESSION_EVENT when its
    ``prompt_preview`` carries the lifecycle-event marker. Idempotent.
    """
    session_prefix = "remote_worker_session-"
    for a in fm.attachment or []:
        if a.attachment_type != AttachmentType.TYPE_ID:
            continue
        data = a.data or ""
        if not data.startswith(session_prefix):
            continue
        if not fm.remote_worker_session_id:
            fm.remote_worker_session_id = data[len(session_prefix) :] or None
        if fm.kind == FlowMessageKind.USER and (_carrier_marker(fm) or {}).get(LIVE_SESSION_EVENT_MARKER_KEY):
            fm.kind = FlowMessageKind.SESSION_EVENT
        break


#: The file a help request carries (a ``help.request`` value): what marks the message as one on every machine.
HELP_REQUEST_FILE = "help_request.value.json"
#: The value a message is drawn by, when it carries one: a ``<kind>`` value its kind's viewer shows in place
#: of the text (``FlowMessage.card``).
CARD_FILE = "card.value.json"


def carrier_attachment(fm: "FlowMessage") -> "Attachment | None":
    """A help request's carrier file (``help_request.value.json``) among its attachments, or None."""
    return next(
        (
            a
            for a in fm.attachment or []
            if a.attachment_type == AttachmentType.FILE and (a.data or "").rsplit("/", 1)[-1] == HELP_REQUEST_FILE
        ),
        None,
    )


def derive_help_request_kind(fm: "FlowMessage") -> None:
    """Refill ``kind=help_request`` the hub may have stripped, from its carrier file. Idempotent."""
    if fm.kind == FlowMessageKind.USER and carrier_attachment(fm) is not None:
        fm.kind = FlowMessageKind.HELP_REQUEST


def is_upgrade_reply(it: Optional[dict]) -> bool:
    """Whether a machine's IT reply says how a deployment's upgrade ended. Its operation is ``upgrade-<deployment
    id>`` (hub ``upgrade_messages``): one machine answers, once, and the person who asked waits for it."""
    prefix, _, deployment_id = str((it or {}).get("op_id") or "").partition("-")
    return prefix == "upgrade" and is_valid_entity_id(deployment_id)


def derive_it_reply(fm: "FlowMessage", payload: dict) -> None:
    """Carry an IT message's ``metadata.it`` (hub-written) onto the message. Idempotent; absent leaves it as is.

    A MACHINE's reply names its node and lands on ``it_reply``; it arrives READ -- one send answers once per
    machine, in a table, so it holds nothing unread; an upgrade's outcome stays unread, as any message. The owner's request carries ``metadata.it`` too;
    when it names its send (``send_id``) its ids land on ``it_request`` -- never the request body, which only the
    hub keeps for a rerun."""
    metadata = payload.get("metadata")
    it = metadata.get("it") if isinstance(metadata, dict) else None
    if not isinstance(it, dict):
        return
    if it.get("node_typeid"):
        fm.it_reply = dict(it)
        if not is_upgrade_reply(it):
            fm.is_read = True
    elif it.get("send_id"):
        fm.it_request = {k: it.get(k) for k in ("agent_id", "op_id", "send_id")}


def issue_of(payload: dict) -> "dict | None":
    """The ``metadata.issue`` a hub Monitoring message carries (it names ``issue_typeid``), else None."""
    metadata = payload.get("metadata")
    issue = metadata.get("issue") if isinstance(metadata, dict) else None
    return dict(issue) if isinstance(issue, dict) and issue.get("issue_typeid") else None


def hub_refs(payload: dict) -> "dict[FlowMessageKind, GuestMessageRef | SteerRef | TicketEventRef]":
    """The hub-written references in a message's ``metadata`` (a guest message's, a steer's), by the kind each makes
    the message -- whose name is also the field and the metadata key that carry it."""
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        return {}
    found = {}
    for kind, spec in (
        (FlowMessageKind.GUEST_MESSAGE, GuestMessageRef),
        (FlowMessageKind.STEER, SteerRef),
        (FlowMessageKind.TICKET_EVENT, TicketEventRef),
    ):
        ref = spec.from_hub(metadata.get(kind.value))
        if ref is not None:
            found[kind] = ref
    return found


def derive_guest_message(fm: "FlowMessage", payload: dict) -> None:
    """Carry a guest message's reference (``metadata.guest_message``, hub-written) onto ``guest_message`` and make the
    message that kind. Idempotent; absent leaves it as is, so a refresh without metadata keeps the last status."""
    ref = hub_refs(payload).get(FlowMessageKind.GUEST_MESSAGE)
    if ref is not None:
        fm.guest_message = ref
        fm.kind = FlowMessageKind.GUEST_MESSAGE


def derive_steer(fm: "FlowMessage", payload: dict) -> None:
    """Carry a steer's ``metadata.steer`` (hub-written) onto ``steer`` and make the message that kind. Idempotent."""
    steer = hub_refs(payload).get(FlowMessageKind.STEER)
    if steer is not None:
        fm.steer = steer
        fm.kind = FlowMessageKind.STEER


def derive_ticket_event(fm: "FlowMessage", payload: dict) -> None:
    """Carry a ticket event's ``metadata.ticket_event`` (hub-written) onto ``ticket_event``. Idempotent."""
    metadata = payload.get("metadata")
    if isinstance(metadata, dict) and metadata.get("desk_reply") is True:
        fm.desk_reply = True
    ref = hub_refs(payload).get(FlowMessageKind.TICKET_EVENT)
    if ref is not None:
        fm.ticket_event = ref
        fm.kind = FlowMessageKind.TICKET_EVENT


def derive_issue_reply(fm: "FlowMessage", payload: dict) -> None:
    """Carry a Monitoring message's ``metadata.issue`` (hub-written) onto ``issue_reply``. Idempotent; absent
    leaves it as is, so a refresh without metadata keeps the last status the hub sent. The "Resolved: …"
    follow-up arrives READ: the issue's card already shows it, and the conversation does not draw it."""
    issue = issue_of(payload)
    if issue is not None:
        fm.issue_reply = issue
        if issue.get("follow_up"):
            fm.is_read = True


def derive_from_hub(fm: "FlowMessage", payload: dict) -> None:
    """Everything a message says in what the hub wrote on it (its attachments, ``payload["metadata"]``), put on its own
    fields. The one list, for every path a message arrives by."""
    derive_session_fields(fm)
    derive_help_request_kind(fm)
    for derive in (derive_it_reply, derive_issue_reply, derive_guest_message, derive_steer, derive_ticket_event):
        derive(fm, payload)


def _type_id_attachment_present(fm_id: "str | None", data: str) -> bool:
    """Sync disk probe: is the entity referenced by a TYPE_ID attachment
    locally present? See ``_type_id_attachment_path`` for where it looks.
    References that never materialize (and unparseable ones) count as present."""
    etype, eid = parse_target(data)
    if not etype or not eid or etype in _NON_MATERIALIZING_TYPE_IDS:
        return True
    return _type_id_attachment_path(fm_id, data) is not None


def _type_id_attachment_path(fm_id: "str | None", data: str) -> "Path | None":
    """Where the entity a TYPE_ID attachment references lives on this machine:
    its record folder, or its entry STAGED under the owning message's
    unpacked/ dir — else None.

    Staged entries count: since reception stages file-backed assets instead of
    materializing them, a staged entry is "downloaded" (the catch-up loop must
    NOT re-pull the bundle forever waiting for a record folder that install — a
    user choice — may never create). The record folder still counts so
    pre-staging messages whose assets were already materialized into a project
    resolve without a data migration.

    Body-bearing types (spec/markdown/plan) additionally require their
    ``asset_ref`` source file to exist on the record-folder path — a
    metadata-only stub does not count, so a body-less spec re-pulls its bundle
    instead of being stranded blank."""
    etype, eid = parse_target(data)
    if not etype or not eid:
        return None
    try:
        # Record-folder (installed / pre-staging) check FIRST: for an installed
        # asset it short-circuits without paying the staged-dir stat — this
        # runs per TYPE_ID attachment on every serialize (hot path).
        from flow_sdk.fs_store.record_paths import record_stem, shadow_dir_for

        folder = shadow_dir_for(etype, eid)
        meta = folder / "metadata.json"
        if meta.exists():
            import json  # noqa: PLC0415

            record = json.loads(meta.read_text(encoding="utf-8")) or {}
            # A row that is itself a RECEIVED git share pins someone's earlier
            # version: it is not this message's — only this message's own staged
            # pointer counts below (so a re-share is fetched and offers its version).
            origin = record.get("origin")
            if not (isinstance(origin, dict) and origin.get("head_commit")):
                if etype not in _BODY_BEARING_TYPE_IDS:
                    return folder
                # A metadata-only stub has no resolvable asset_ref → fall through
                # to the staged check (a staged body still counts as downloaded).
                asset_ref = record.get("asset_ref")
                if asset_ref and Path(asset_ref).exists():
                    return folder
        if fm_id:
            from flow_sdk.fs_store.operations.flow_message import staged_entry_dir, staged_git_entry_dir

            staged = staged_entry_dir(fm_id, record_stem(etype, eid))
            if staged.exists():
                return staged
            # A git share stages its pointer (metadata only); the bytes come by
            # git at install, so the pointer IS the downloaded attachment.
            pointer = staged_git_entry_dir(fm_id, record_stem(etype, eid))
            if (pointer / "metadata.json").exists():
                return pointer
        return None
    except Exception:
        return None


class Attachment(BaseModel):
    """A single item attached to a FlowMessage.

    attachment_type controls how `data` is interpreted:
      - TYPE_ID : data is a TypeId string ("type-id") referencing a local entity
      - FILE    : data is a path relative to the .flowmsg root
      - URL     : data is a URL
      - PROMPT  : data is the prompt text (inline) or a VFS subpath like "prompt/<filename>"

    local_path is a transient field populated at serialization time (API responses
    only — never stored in DB). For FILE attachments it holds the absolute filesystem
    path resolved via the entity's embedded storage.

    prompt_preview applies to prompt-entity TYPE_ID attachments: an inline
    copy of the prompt text that rides the message header so receivers can
    preview the prompt BEFORE pulling the body bundle. On a
    ``remote_worker_session-<id>`` carrier it holds the session marker JSON
    instead (``session_start`` / ``live_session_event``).

    HUB SCHEMA MIRROR: ``prompt_preview`` must also exist on the hub's
    Attachment model (FlowPad: ``flowpad/hub/core/network/flow_message.py``) —
    the hub validates attachments through its own pydantic model and silently
    DROPS unknown fields on the round-trip. The hub still mirrors the retired
    ``proposer_id`` / ``approved_by``; they arrive as nulls and are ignored.
    Consent is a property of the session, never stamped per attachment.
    """

    attachment_type: AttachmentType
    data: str
    local_path: Optional[str] = None
    prompt_preview: Optional[str] = None

    @property
    def is_listed_file(self) -> bool:
        """A file the conversation lists as an attachment: a FILE, or a ``prompt/`` file.
        The same rule as the UI's ``buildAttachmentEntries``, so the StreamInbox count matches the list."""
        if self.attachment_type == AttachmentType.FILE:
            return True
        return self.attachment_type == AttachmentType.PROMPT and str(self.data or "").startswith(PROMPT_FILE_VFS_PREFIX)


def app_message_at(path: str) -> Optional[str]:
    """The typeid (``flow_message-<id>``) of the app message whose ``app.html`` the machine path ``path`` is,
    or None. What lets whoever shows that file name the message in the page's state key."""
    if Path(path).name != APP_FILE:
        return None
    from flow_sdk.fs_store.record_paths import data_dir_for  # noqa: PLC0415
    from flow_sdk.storage import get_entity_embedded_storage  # noqa: PLC0415

    shown = Path(path).resolve()
    try:
        typeid = TypeId(
            type="flow_message", id=shown.relative_to(data_dir_for("flow_message", "x").parent.resolve()).parts[0]
        )
    except (ValueError, IndexError):  # not under a message's folder
        return None
    own = _local_file(get_entity_embedded_storage(typeid), f"{FILE_VFS_PREFIX}{APP_FILE}")
    return str(typeid) if own and Path(own).resolve() == shown else None


def _local_file(storage, data: str) -> Optional[str]:
    """A message file's path on this machine, or None when its bytes are not here."""
    resolved = storage.get_storage_path(data) if data else None
    return resolved if resolved and Path(resolved).is_file() else None


class ListedFileSpec(DataSpec):
    """One file a conversation lists (``Attachment.is_listed_file``): the message it rides and the
    attachment, ``local_path`` set only when its bytes are on this machine."""

    message_id: str
    ts: Optional[str] = None
    attachment: Attachment


class MessageEnvelope(DataSpec):
    """A cached message's header, as the projection read it from the item's payload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: Optional[str] = None
    sender: Optional[UserProfile] = None
    recipients: tuple[UserProfile, ...] = ()
    sent_at: Optional[AwareDatetime] = None


class FlowMessage(Entity):
    # A FlowMessage owns its body/download and read state locally — see the
    # ``Sharing.HUB_WRITE`` declarations on those fields below (`body_status`,
    # `is_read`, `is_archived`, `received_at`, `prompt_auto_handled`):
    # they travel outward, but a hub metadata refresh must never reset them.
    # This used to be a ``LOCAL_ONLY_FIELDS`` union of the base set, which a
    # subclass could silently drop by forgetting to union.

    type: str = APIField(default="flow_message")
    message_processing: Optional[MessageProcessing] = EntityField(
        default=None,
        sharing=Sharing.PRIVATE,
        persist=Persist.TRUE,
        description="Local classification, tag provenance and once-per-message automation queue.",
    )

    async def _change_tags(self, **delta):
        """Every tag change goes through the message's processing state, and this row takes the result."""
        from flow_sdk.core.entity.entity_model import tags_attached
        from flow_sdk.stream_inbox.message_tags import change_tags

        before = self.tags
        fresh = await change_tags(str(self.id), **delta)
        if fresh is not None:
            self.tags, self.message_processing = fresh.tags, fresh.message_processing
            await tags_attached(self, before)
        return self

    async def set_tags(self, tags: list[str]):
        return await self._change_tags(replace=tags)

    async def add_tag(self, *names: str):
        from flow_sdk.core.entity.entity_model import _require_tag

        return await self._change_tags(add=[_require_tag(name) for name in names])

    async def remove_tag(self, *names: str):
        from flow_sdk.core.entity.entity_model import _require_tag

        return await self._change_tags(remove=[_require_tag(name) for name in names])

    async def replace_tag(self, old: str, new: str):
        from flow_sdk.core.entity.entity_model import _require_tag

        return await self._change_tags(swap=(_require_tag(old), _require_tag(new)))

    text: str = APIField(...)
    instruction: Optional[str] = APIField(None)
    attachment: list[Attachment] = APIField(default_factory=list)
    # The wire form of the author — what travels to the hub and in bundles. Read `sender`.
    sender_id: Optional[str] = APIField(None)
    sender_name: Optional[str] = APIField(None)
    # Who wrote this message, typed (`MessageSender`: a user, an Agent, or someone on a
    # channel) — the field every reader tests, instead of parsing `sender_id`. PRIVATE:
    # a hub-native author is always a user, and an Agent or channel author is a fact
    # only this machine's projection knows, which a hub refresh must never reset.
    sender: Optional[MessageSender] = APIField(None, sharing=Sharing.PRIVATE)
    receiver_address: Optional[str] = APIField(None)
    receiver_address_type: Optional[str] = APIField(None)  # "email"|"id"|"slack"|...
    attachment_filename: Optional[str] = APIField(None)  # original .flowmsg filename stored on hub
    conversation_id: Optional[str] = APIField(
        None, description="ID of the parent Conversation, or None for legacy messages"
    )
    # Forward provenance. Set only on a forwarded clone (see clone_for_forward):
    # the id of the source FlowMessage and its original sender. Metadata-only —
    # rides the bundle (model_dump) and the hub header (mirrored on the hub
    # schema; the hub drops unknown fields, so keep the two models in sync).
    cloned_from_id: Optional[str] = APIField(
        None, description="Id of the source FlowMessage this one was forwarded from"
    )
    cloned_from_sender_id: Optional[str] = APIField(None, description="Original sender of the source message")
    # Live-session grouping key. Stamped at send time by the guest (who mints
    # the session id) and on PromptCompletion replies by the host. The hub drops
    # unknown header fields until its schema mirrors this one, so the
    # ``remote_worker_session-<id>`` TYPE_ID attachment is the authoritative
    # wire carrier — ``derive_session_fields`` refills this on receive.
    remote_worker_session_id: Optional[str] = APIField(
        None, description="Live session this message belongs to (grouping key)"
    )
    # ── cloud provenance ───────────────────────────────────────────────────
    # Where the real record lives when this message is a CACHE of one (a Gmail
    # message, a Slack post). None means the message is ours — which is exactly
    # the rule the UI needs: no origin, no channel badge, no "open in origin".
    # HUB_WRITE: the projection writes it and a peer renders from it, but a
    # hub payload never carries it — letting its absence blank it would strip
    # a projected message of its channel the moment the mirror refreshes the
    # row (the help desk's rows are written by both).
    origin: Optional[CloudOrigin] = APIField(
        None,
        sharing=Sharing.HUB_WRITE,
        description="The cloud record this message caches; None = Flowpad-native",
    )
    # SHARED above, PRIVATE here, deliberately. `origin` is transportable — the
    # receiver renders the badge and the "Open in ..." link from it. These two are
    # row ids in OUR database; shipping them let a receiver dereference ids that
    # cannot resolve, which `outbound` then reported as a deleted record rather
    # than a foreign one.
    origin_local: Optional[CloudOriginLocal] = APIField(
        None,
        sharing=Sharing.PRIVATE,
        description="Local row pointers behind `origin`; never leaves this machine",
    )
    # The queryable twin of ``origin_local.source_item_id``. ``origin_local``
    # is a nested JSON value the SQLite driver cannot index or IN-query, so the
    # projection, the purge cascade and read-time hydration all key on this
    # top-level copy instead. Set only on reference rows (messages projected
    # from an ingested SourceItem); None = Flowpad-native. PRIVATE for the same
    # reason as ``origin_local``: it is a row id in OUR database.
    source_item_id: Optional[str] = APIField(
        None,
        sharing=Sharing.PRIVATE,
        description="SourceItem this row references; None = Flowpad-native",
    )

    # The header the cached record arrived with — who, to whom, about what, when.
    # Written only by the stream inbox projection, from the item's payload, so a viewer
    # renders it and derives nothing. PRIVATE like ``sent_at``: re-derived here,
    # and a hub refresh must never blank it.
    envelope: Optional[MessageEnvelope] = APIField(
        None,
        sharing=Sharing.PRIVATE,
        description="Sender, recipients, subject and event time of the cached record",
    )

    @classmethod
    def accepted_from_hub(cls, payload: dict) -> dict:
        """What a new row takes of a message that arrived: all but what only this machine writes (``PRIVATE``). A
        sender's ``app`` would make their page an app of ours, their ``value`` be read as this machine's word. Who
        made the message is the hub's to say."""
        refused = cls.fields_not_in_bundle() - {"created_by", "updated_by"}
        return {k: v for k, v in payload.items() if k not in refused}

    @model_validator(mode="before")
    @classmethod
    def _lift_sender(cls, data):
        """``sender`` from ``sender_id`` wherever this machine did not type it.

        A row with no ``sender`` — written before the field, received from the hub, or built
        by any writer that only knows the wire id — takes the sender that id names. A USER
        sender follows its wire id (a send flushed after login is re-stamped with the cloud
        id). An AGENT or EXTERNAL sender was typed by the projection and stands: the hub's
        copy of an agent's reply carries the authenticated person's id, and taking it would
        turn the agent back into that person.
        """
        if not isinstance(data, dict) or "sender_id" not in data:
            return data
        current = data.get("sender")
        if isinstance(current, dict):
            current = MessageSender.model_validate(current)
        if current is not None and current.kind is not SenderKind.USER:
            return data
        wire = MessageSender.from_wire(data.get("sender_id"))
        if current is None or (wire is not None and wire.kind is SenderKind.USER):
            data = {**data, "sender": wire}
        return data

    @model_validator(mode="before")
    @classmethod
    def _lift_legacy_origin_ids(cls, data):
        """Rows written before the split carry the row ids INSIDE ``origin``.

        ``CloudOrigin`` no longer declares them, so without this they are dropped
        on parse and the message can never be replied to again — and unlike a
        re-poll, which repairs any message still inside the provider's window,
        nothing repairs one that has fallen out of it. The values are still in
        the stored dict; this just moves them to the field that now owns them.

        Same shape as ``DataSource._adopt_legacy_enabled``: read-side only, no
        migration pass, and a no-op once the row is next saved.
        """
        if not isinstance(data, dict) or data.get("origin_local"):
            return data
        origin = data.get("origin")
        if not isinstance(origin, dict):
            return data
        ds_id, item_id = origin.get("data_source_id"), origin.get("source_item_id")
        if not (ds_id or item_id):
            return data
        data = dict(data)
        data["origin_local"] = {
            "data_source_id": ds_id or "",
            "source_item_id": item_id or "",
        }
        return data

    # The MessageThread this belongs to. None = ungrouped, which is how every
    # existing message renders — flat, exactly as before.
    # Both HUB_WRITE for the same reason as `origin`: the projection owns them.
    thread_id: Optional[str] = APIField(
        None, sharing=Sharing.HUB_WRITE, description="MessageThread id; None = flat (no thread grouping)"
    )
    # The FlowMessage this replies to — the quote. On a channel the projection
    # links it from the provider's in-reply-to; on Flowpad's own chat the sender
    # sets it, and since native message ids are the hub's, it means the same
    # message on every member's machine. Provenance for quoting only — a channel
    # thread is decided by the provider's thread id (see MessageThread).
    reply_to_id: Optional[str] = APIField(
        None, sharing=Sharing.HUB_WRITE, description="Id of the message this one replies to (the quote)"
    )
    # Flowpad's own chat: the message whose thread this one is in — the wire
    # fact a native thread travels as. Each member's machine resolves it to its
    # own MessageThread row (``stream_inbox.native_threads``) and stamps
    # ``thread_id``; a channel message never sets it (its thread comes from the
    # provider). Fixed at creation, like ``reply_to_id``: HUB_WRITE, because a
    # new row takes the hub payload whole and nothing may rewrite it later.
    thread_root_id: Optional[str] = APIField(
        None, sharing=Sharing.HUB_WRITE, description="Native thread root message id; None = not in a native thread"
    )
    # The people the sender tagged (``@name``): hub user ids. The sender names them; the hub keeps only members who
    # may read the conversation and tells them by email, so a receiver reads who was really tagged. Fixed at
    # creation, like ``reply_to_id``: HUB_WRITE.
    mentions: list[str] = APIField(
        default_factory=list, sharing=Sharing.HUB_WRITE, description="Hub user ids tagged in this message"
    )

    # Who reacted with what, on a channel message — projected from ``SourceItem.reactions``
    # (``stream_inbox.reactions``). PRIVATE like ``envelope``: re-derived here, so a hub refresh
    # never blanks it, and never sent where the hub would drop it.
    reactions: list[MessageReaction] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    # Our answer to the calendar invite this channel message carries — projected from ``SourceItem.rsvp``
    # (``stream_inbox.invites``). PRIVATE like ``reactions``.
    rsvp: str = APIField(default="", sharing=Sharing.PRIVATE)
    # What the channel message did (approved, merged) — projected from ``MessageData.mark``. PRIVATE
    # like ``envelope``: re-derived here, so a hub refresh never blanks it.
    mark: Optional[MessageMarkSpec] = APIField(None, sharing=Sharing.PRIVATE)
    # A machine's reply in an IT conversation (``ConversationKind.IT``): the hub writes it with
    # ``metadata.it`` = ``{node_typeid, code_last4, state, woke, value, call_id}``. PRIVATE like ``mark``:
    # re-derived from that metadata on every arrival (``derive_it_reply``), never sent back.
    it_reply: Optional[dict] = APIField(None, sharing=Sharing.PRIVATE)
    # The owner's request in an IT conversation: ``{agent_id, op_id, send_id}`` from its ``metadata.it``. The
    # conversation draws the replies that name the same ``send_id`` as a table under it. PRIVATE, re-derived
    # like ``it_reply``.
    it_request: Optional[dict] = APIField(None, sharing=Sharing.PRIVATE)
    # An Issue in a project's Monitoring conversation (``ConversationKind.MONITORING``): the hub's
    # ``metadata.issue`` = ``{issue_typeid, kind, severity, status, count, title, detail, fix, subject_typeid,
    # cause, machine, opened_at, resolved_at}`` (``follow_up`` marks the "Resolved: …" line posted after it).
    # The hub updates the same message as the issue moves (count, status). PRIVATE, re-derived like ``it_reply``.
    issue_reply: Optional[dict] = APIField(None, sharing=Sharing.PRIVATE)
    # A guest message's screening reference and a steer's delivery status in a ticket's team conversation: the hub's
    # ``metadata.guest_message`` / ``metadata.steer``. PRIVATE, re-derived like ``issue_reply``.
    guest_message: Optional[GuestMessageRef] = APIField(None, sharing=Sharing.PRIVATE)
    steer: Optional[SteerRef] = APIField(None, sharing=Sharing.PRIVATE)
    # An act on a help-desk ticket: the hub's ``metadata.ticket_event``. PRIVATE, re-derived like ``steer``.
    ticket_event: Optional[TicketEventRef] = APIField(None, sharing=Sharing.PRIVATE)
    desk_reply: bool = APIField(False, sharing=Sharing.PRIVATE)
    # An app message (it carries ``APP_FILE``): its status and its app's header slot as text, written when it
    # is posted (``post_app_message``). PRIVATE: a message posted on this machine, never the hub's to reset.
    app: Optional[MessageAppSpec] = APIField(None, sharing=Sharing.PRIVATE)
    # What this machine wrote the message about, as a value of any registered kind: its conversation's app reads it
    # (``AppMessage.value``), so a new app needs no field of its own here. PRIVATE: it never leaves this machine.
    value: Optional[Tagged[DataSpec]] = APIField(None, sharing=Sharing.PRIVATE)

    is_read: bool = APIField(default=False, sharing=Sharing.HUB_WRITE)
    is_archived: bool = APIField(default=False, sharing=Sharing.HUB_WRITE)
    # Receipt state — mirrors the hub-side schema. Monotonic:
    # created → sent → delivered → received.
    #   created  — local only; the hub has NOT accepted it (no add_message ACK).
    #   sent     — accepted/stored on the hub (the hub stamps it on persist and
    #              returns it in the add_message response).
    #   delivered/received — stamped by the hub on mark_delivered / mark_received.
    # The bridge propagates hub updates to the local row via data_op_msg(update),
    # guarded so a lower-ranked status can never downgrade a higher one.
    delivery_status: str = APIField(default=DeliveryStatus.CREATED.value)
    delivered_at: Optional[datetime] = APIField(default=None)
    received_at: Optional[datetime] = APIField(default=None, sharing=Sharing.HUB_WRITE)
    #: Set by the hub while the recipient agent is working on an answer: the sender's "working..." status.
    handling_at: Optional[datetime] = APIField(default=None, sharing=Sharing.HUB_WRITE)
    #: How that agent is doing: ``starting`` (its machine wakes up), ``working``, or ``failed`` (it could not start;
    #: ``handling_at`` is None then). By whom, and for a working one the operation it is at and the file's name.
    handling_state: Optional[str] = APIField(default=None, sharing=Sharing.HUB_WRITE)
    handling_by: Optional[str] = APIField(default=None, sharing=Sharing.HUB_WRITE)
    handling_doing: Optional[str] = APIField(default=None, sharing=Sharing.HUB_WRITE)
    handling_detail: Optional[str] = APIField(default=None, sharing=Sharing.HUB_WRITE)
    #: EVENT time — when the human sent this, on its original channel. Stamped
    #: (and convergently re-stamped) ONLY by the stream inbox projection, from
    #: ``SourceItem.occurred_at``; every other lane leaves it None and falls
    #: through ``occurred_at`` to ``created_date``. PRIVATE like
    #: ``source_item_id``: hub sync's LWW refresh rebuilds the row from the
    #: hub's schema, which does not carry this field — a SHARED classification
    #: would blank it on every pass (the ``parent_type_id`` trap below).
    sent_at: Optional[datetime] = APIField(default=None, sharing=Sharing.PRIVATE)
    # NOTE: ``context`` (list[TypeId]) was renamed and consolidated into the
    # unified ``context_entities`` on the base ``Entity``. Read via
    # ``msg.context_entities`` / ``msg.first_context_of_type('task')``.
    # What a draft remembers beyond the message itself (``DeliveryStatus.DRAFT``): which thread's
    # composer it is typed in, and the choices made for its send. None on every sent message.
    draft_options: Optional[MessageDraftOptions] = EntityField(
        default=None,
        sharing=Sharing.PRIVATE,
        persist=Persist.TRUE,
        description="A draft's composer thread and send choices; None once sent.",
    )
    # Discriminator for special message kinds. "user" is a normal message
    # (the default for everything the user or hub produces). "invitation"
    # marks a local-only placeholder FlowMessage that represents a pending
    # hub Invitation as a first-row in the conversation strip — its
    # ``context_entities`` carry the backing Invitation TypeId so the UI
    # can read invitation_id off it for the Accept action.
    kind: FlowMessageKind = APIField(default=FlowMessageKind.USER)
    # An invite message (``kind=invitation``) names the share it carries and what became of it. The hub
    # writes it and updates ``state`` in place (accepted / declined / revoked), so the card in the
    # conversation always reads the current answer. None on every other message.
    invite: Optional[MessageInvite] = APIField(default=None)
    # Body-bundle lifecycle on the hub. NA when the message has no body
    # (text-only, or only URL/REPO/inline-PROMPT attachments). UPLOADING is
    # stamped at hub-side add_message time when the incoming FM's attachments
    # require a packed body; the sender flips it to READY after the body is
    # uploaded. Receivers gate on this before issuing a download.
    body_status: BodyStatus = APIField(default=BodyStatus.NA, sharing=Sharing.HUB_WRITE)
    # Why the body is FAILED, in user-readable words. The hub sets it (e.g. when
    # its stored copy of a READY body was lost) and clears it on a re-upload.
    body_error: Optional[str] = APIField(default=None, sharing=Sharing.HUB_WRITE)
    # Local-only: set once the host has CONSUMED this message as a session
    # turn — see ``process_inbound_prompt``.
    # Set before the run so a re-delivered op can't double-run; survives every
    # hub refresh. A parked prompt (session PENDING) stays False until approve
    # re-drives it.
    prompt_auto_handled: bool = APIField(default=False, sharing=Sharing.HUB_WRITE)
    # The outbox. ``outbound`` marks a message THIS machine wrote to send — set once, where it is
    # composed, never by a hub refresh — so "what do I still owe the hub" never depends on
    # ``sender_id`` (empty while signed out) or on who the hub says created it. While the hub
    # has not taken it, ``delivery_failure`` says why; it is cleared the moment it lands.
    # Both PRIVATE: facts about this machine's sending, meaningless anywhere else.
    outbound: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    delivery_failure: Optional[HubFailure] = APIField(default=None, sharing=Sharing.PRIVATE)
    # How this message's body is packed, as its send named it; every upload of the body reads it. None: the
    # send named nothing (packed as a copy). PRIVATE: a receiver reads the bundle, never the sender's settings.
    share_config: Optional[MessageShareConfig] = EntityField(
        default=None,
        sharing=Sharing.PRIVATE,
        persist=Persist.TRUE,
        description="Transfer mode and bookmark opt-in this message was sent with; None = not named.",
    )

    @classmethod
    async def find_composer_draft(
        cls, conversation_id: str, thread_id: Optional[str] = None
    ) -> Optional["FlowMessage"]:
        """The draft typed in a conversation's composer (``thread_id``: that thread's composer) — at
        most one. A reply held for review is a draft too, but belongs to its session, not a composer; a
        private message is nobody's typing."""
        rows = await cls.get_all(
            {"match": {"conversation_id": str(conversation_id), "delivery_status": DeliveryStatus.DRAFT.value}}
        )
        for row in rows:
            typed_in = row.draft_options.thread_id if row.draft_options else None
            if not row.remote_worker_session_id and not row.is_private and typed_in == (thread_id or None):
                return row
        return None

    @classmethod
    async def private_unread(cls) -> dict[str, int]:
        """How many private messages of each conversation are not read yet (``{conversation id: n}``). Every recount
        of the stream inbox asks, so no message is built."""
        from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

        unread = QueryFilter.parse(
            {"match": {"delivery_status": DeliveryStatus.DRAFT.value, "draft_options.private": True, "is_read": False}},
            cls.get_type(),
        )
        ids = await cls._db.field_values([cls.get_type()], "id", unread.match)
        rows = await cls.get_all_rows(["conversation_id"], ids) if ids else []
        return dict(Counter(str(row["conversation_id"]) for row in rows if row["conversation_id"]))

    @classmethod
    async def sent_in(cls, conversation_id: str, **match) -> list["FlowMessage"]:
        """The messages of a conversation — what was sent or received, never a draft: a draft is
        not in the conversation until it is sent. THE read for "this conversation's messages"."""
        rows = await cls.get_all({"match": {"conversation_id": str(conversation_id), **match}})
        return [row for row in rows if row.delivery_status != DeliveryStatus.DRAFT.value]

    @property
    def is_draft(self) -> bool:
        """Written here and not sent yet — ``DeliveryStatus.DRAFT``, the one place that says so."""
        return self.delivery_status == DeliveryStatus.DRAFT.value

    @property
    def is_private(self) -> bool:
        """A private message: a draft shown in the conversation to this machine's user only."""
        return self.is_draft and bool(self.draft_options and self.draft_options.private)

    @property
    def owes_delivery(self) -> bool:
        """Whether this is a message I sent that the hub does not fully have yet.

        THE outbox predicate: the header not accepted (below SENT), or accepted with a body
        still owed. ``pending_send`` rows count however they were written — the logged-out
        composer has always meant "send this later".
        """
        # ``kind`` is a bare str once validated (use_enum_values), the enum only as an untouched default.
        if self.is_draft or getattr(self.kind, "value", self.kind) == FlowMessageKind.INVITATION.value:
            return False
        if not self.written_here:
            return False
        if delivery_rank(self.delivery_status) < delivery_rank(DeliveryStatus.SENT):
            return True
        return self.body_status in (BodyStatus.UPLOADING, BodyStatus.FAILED)

    @property
    def origin_url(self) -> str:
        """Where the message is on its channel (a comment on a pull request, a mail), or ""."""
        return str(getattr(self.origin, "url", None) or "")

    @property
    def written_here(self) -> bool:
        """A message this machine wrote — sent, or composed signed out to send later."""
        return bool(self.outbound or self.delivery_status == DeliveryStatus.PENDING_SEND.value)

    async def mark_sent(self) -> None:
        """The hub took the header: SENT, remote, and no failure left to show."""
        if delivery_advances(self.delivery_status, DeliveryStatus.SENT):
            self.delivery_status = DeliveryStatus.SENT.value
        self.remote = True
        self.delivery_failure = None
        await self.save()

    async def record_delivery_failure(self, failure: HubFailure) -> None:
        """Why the hub does not have it yet — kept until it lands, broadcast to the sender's UI."""
        self.delivery_failure = failure
        await self.save()
        if not failure.kind.stays_owed:
            from flow_sdk.builtin import reply_callbacks  # noqa: PLC0415

            await reply_callbacks.undelivered(self)

    @classmethod
    def preserved_fields_on_save(cls, current_data: dict) -> tuple[str, ...]:
        """A consumed prompt stays consumed through every stale whole-row save.

        Message writes are whole-row upserts, and several writers hold a copy read
        before the host consumed the prompt — the conversation catch-up's LWW
        refresh (``_process_single_hub_message``: ``get_one`` … hub download …
        ``merge_hub_payload`` … ``save``) is the one caught in the act. Whichever
        saved last wrote ``False`` back over the consume, the session drain
        re-selected the prompt, and the guest got the same turn answered twice.

        Read under the writer transaction (``_preserve_managed_data_fields``), so
        no consume can land between the check and the write. Only
        ``release_prompt`` — crash recovery handing a dead turn back — may clear
        it, and it says so through ``releasing_prompt``.
        """
        kept = ("tags", "message_processing") if current_data.get("message_processing") is not None else ()
        if current_data.get("prompt_auto_handled") and not _RELEASING_PROMPT.get():
            kept += ("prompt_auto_handled",)
        return kept

    #: The body held across a reference row's write — see ``save``.
    _hydrated_text: Optional[str] = None
    _api_visible: ClassVar[bool] = True
    #: A message is an envelope; ``.sent`` / ``.received`` badge the direction (icon_pack.json).
    _icon: ClassVar[str | None] = "flowpad.message"

    @classmethod
    def is_stale(cls, local, hub_payload):  # type: ignore[override]
        """LWW staleness, with a *touch* guard on top of the base date compare.

        The base rule (``hub.updated_date > local.updated_date``) treats any
        newer hub clock as a real change. But the hub re-stamps a message's
        ``updated_date`` on bare touches too — re-materializing / re-downloading
        the body, re-emitting an otherwise-unchanged row — which would drag the
        local message clock (and, via projection, the conversation's stream inbox
        recency) forward for no real change. So when the base says "newer",
        confirm an actual content/state delta before adopting: serialize the
        local row and the merged candidate, ignoring ``updated_date`` and the
        local-only state, and treat byte-identical payloads as NOT stale.

        A real edit (text, delivery_status, attachment, …) still differs and
        stays stale; only the pure touch is filtered out.
        """
        if not super().is_stale(local, hub_payload):
            return False
        # super() already handled: no local row / no hub updated_date → here the
        # hub clock is strictly newer. Decide real-change vs. touch by content.
        try:
            candidate = cls.model_validate(cls.merge_hub_payload(local, hub_payload))
        except Exception:  # noqa: BLE001
            return True  # can't prove it's a touch → fail safe to "stale"
        ctx = {"skip_api_serializer": True}
        # Ignore the fields the hub may not dictate, plus the clocks themselves
        # (a touch is not a change). Derived, so a new HUB_WRITE/PRIVATE field is
        # covered without editing a second list.
        stale_ignore = cls.fields_not_accepted_from_hub() | {"updated_date", "updated_by"}
        before = local.model_dump(mode="json", exclude=stale_ignore, context=ctx)
        after = candidate.model_dump(mode="json", exclude=stale_ignore, context=ctx)
        return before != after

    @model_serializer(mode="wrap")
    def _serialize_with_local_paths(self, handler: SerializerFunctionWrapHandler, info: Any):
        # No return annotation: pydantic would take it as the serialization schema and hide every field
        # from the bootstrap schema, which lists the fields this server keeps.
        data = handler(self)
        # Skip local_path resolution when serializing for DB storage
        if info.context and info.context.get("skip_api_serializer"):
            return data
        data.update(self._body_download_state(data.get("attachment") or []))
        return data

    def listed_files(self) -> list[ListedFileSpec]:
        """This message's listed files, each with ``local_path`` resolved — one storage lookup, no
        whole-message serialize; ``_body_download_state`` resolves the API dump's through the same ``_local_file``."""
        listed = [a for a in self.attachment or [] if a.is_listed_file]
        if not listed:
            return []
        storage = self._embedded_storage()
        ts = self.occurred_at.isoformat() if self.occurred_at is not None else None
        return [
            ListedFileSpec(
                message_id=self.id, ts=ts, attachment=a.model_copy(update={"local_path": _local_file(storage, a.data)})
            )
            for a in listed
        ]

    def _embedded_storage(self):
        from flow_sdk.storage import get_entity_embedded_storage  # noqa: PLC0415

        return get_entity_embedded_storage(TypeId(type="flow_message", id=self.id))

    def _body_download_state(self, atts: list[dict[str, Any]]) -> dict[str, Any]:
        """One local availability probe for API serialization and catch-up.

        An unpacked bundle is downloaded even when its sender omitted assets.
        Report those separately so callers do not keep fetching the same ZIP.
        Files expose local_path only when their bytes actually exist.
        """
        has_body = self.has_body()
        unpacked = has_body and self.is_body_unpacked()
        missing: list[dict[str, str]] = []
        storage = None
        for att in atts:
            atype = att.get("attachment_type")
            raw = att.get("data") or ""
            if atype == AttachmentType.TYPE_ID.value:
                present = _type_id_attachment_present(self.id, raw)
            elif atype == AttachmentType.FILE.value or (
                atype == AttachmentType.PROMPT.value and raw.startswith(PROMPT_FILE_VFS_PREFIX)
            ):
                if storage is None:
                    storage = self._embedded_storage()
                att["local_path"] = _local_file(storage, raw)
                present = bool(att["local_path"])
            else:
                continue
            if not present:
                ref = {"attachment_type": atype, "data": raw}
                if ref not in missing:
                    missing.append(ref)
        if has_body and not self.has_downloadable_body():
            # Body-free received references: nothing to pull, so nothing is
            # pending (no Download affordance) and nothing is a missing asset.
            return {"body_downloaded": True, "body_unpacked": False, "body_missing_attachments": []}
        return {
            "body_downloaded": has_body and (unpacked or not missing),
            "body_unpacked": unpacked,
            "body_missing_attachments": missing,
        }

    def _local_body_state(self) -> dict[str, Any]:
        """The serializer's own body probe, off throwaway attachment copies.

        Copies because ``_body_download_state`` stamps ``local_path`` onto the
        dicts it walks — that belongs to serialization, not to a predicate.
        """
        return self._body_download_state([att.model_dump() for att in self.attachment or []])

    def is_body_complete(self) -> bool:
        """True when the bundle is unpacked AND every attachment it carries is
        locally present — i.e. re-pulling the same bundle cannot add anything.

        STRICTER than ``is_body_downloaded``, deliberately: that one reports an
        unpacked bundle as downloaded even when the sender shipped it short, so
        gating a re-pull on it would strand a genuinely incomplete message. Use
        this one to decide "is another pull pointless", and that one to decide
        "does the user still owe a click".
        """
        return self.is_body_unpacked() and not self._local_body_state()["body_missing_attachments"]

    def is_body_unpacked(self) -> bool:
        """True when the bundle's extracted tree persists under this message's
        record-data ``unpacked/`` dir (the staging area install reads from)."""
        if not self.id:
            return False
        from flow_sdk.fs_store.operations.flow_message import is_unpacked

        return is_unpacked(self.id)

    async def _purge_local_data(self) -> None:
        """Lifecycle cleanup of the message's OWNED local state — the staging
        dir (``download/`` + ``unpacked/``) and its MessageAttachment rows —
        so every deletion path inherits it instead of remembering to call the
        purge. Installed copies are the user's assets and are NOT touched."""
        from flow_sdk.fs_store.operations.flow_message import purge_flow_message_local_data

        try:
            await purge_flow_message_local_data(self.id)
        except Exception:  # noqa: BLE001 — cleanup must never block deletion
            logger.warning("[flow_message] staging purge failed fm=%s", self.id, exc_info=True)

    async def erase_local(self, conversation_id: Optional[str] = None) -> None:
        """Remove this machine's copy of a message that is gone: its child edge, then the row.

        The edge goes FIRST. Membership is the edge, so pruning only the conversation's jsonl
        pointer would leave the message in the projection; and after ``destroy()`` the child no
        longer resolves, so ``detach_child`` would find nothing to remove and announce nothing.
        ``destroy`` erases the DB row, its relationships and the on-disk record folder. Neither
        step may block the other, so each failure is logged and passed over."""
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

        conv_id = conversation_id or self.conversation_id
        if conv_id:
            try:
                conv = await Conversation.get_one({"id": conv_id})
                if conv is not None:
                    await conv.detach_child(self.typeid, notify=True)
            except Exception:  # noqa: BLE001
                logger.exception("[flow_message] child detach failed fm=%s conv=%s", self.id, conv_id)
        try:
            await self.destroy()
        except Exception:  # noqa: BLE001
            logger.exception("[flow_message] local destroy failed fm=%s", self.id)

    async def delete(self):
        await super().delete()
        await self._purge_local_data()

    async def destroy(self) -> None:
        await super().destroy()
        await self._purge_local_data()

    def is_body_downloaded(self) -> bool:
        """Same download state as the API, without serializing the full entity."""
        return self._local_body_state()["body_downloaded"]

    async def to_file(
        self,
        dest_dir: Path | None = None,
        *,
        transfer_mode: str = "copy",
        create_bookmark: bool = False,
    ) -> Path:
        """Pack this FlowMessage + attachments into a .flowmsg zip. Returns path to zip."""
        from flow_sdk.builtin.flow_message_bundle import pack_bundle

        return await pack_bundle(self, dest_dir, transfer_mode=transfer_mode, create_bookmark=create_bookmark)

    @classmethod
    async def from_file(cls, zip_path: Path, local_user_id: str, *, overwrite: bool = False) -> "FlowMessage":
        """Unpack .flowmsg, materialize entities, append pointer to conversation."""
        from flow_sdk.builtin.flow_message_bundle import unpack_bundle

        return await unpack_bundle(zip_path, local_user_id, overwrite=overwrite)

    # -------- Header / Body interface (principle #6) -------- #

    def has_body(self) -> bool:
        """True iff at least one attachment requires a packed body bundle.

        Body-requiring: FILE (VFS-stored bytes), PROMPT-with-file (VFS-stored
        bytes), TYPE_ID (serialized into the bundle's attachment subtree by
        pack_bundle).
        Body-free:      URL, inline PROMPT (text only).
        """
        from flow_sdk.builtin.message_template import requires_body  # noqa: PLC0415

        return requires_body(self.attachment or [])

    def has_downloadable_body(self) -> bool:
        """Receive-side: is there a body bundle to pull for this message?

        ``has_body()`` answers for the SENDER (fresh local messages start at
        ``na`` and senders call it to decide whether to upload), so it stays
        attachment-only. On a received (``remote``) message, ``na`` reliably
        means body-free: the hub stamps ``uploading`` whenever a client-sent
        message needs a body, while a message it stores directly (a helpdesk
        ticket's opening message, whose ``type_id`` session reference has no
        bundle) stays at ``na``. Such a message has no download affordance and
        is never pulled by catch-up."""
        if not self.has_body():
            return False
        return not (self.remote and self.body_status == BodyStatus.NA)

    @classmethod
    async def resolve_open(cls, entity_id: str, someone_typeid: Optional[str] = None) -> "OpenLinkSpec":
        """A message's link: pull it (bundle, conversation) and land in its conversation."""
        from flow_sdk.app.actions.flow_message_action import open_flow_message_params  # noqa: PLC0415

        return await open_flow_message_params(entity_id, someone_typeid)

    @property
    def occurred_at(self) -> Optional[datetime]:
        """WHEN THIS MESSAGE ENTERED THE CONVERSATION — its position in the
        feed, the time on its bubble, and (for the newest one) the time its
        conversation shows in the Stream Inbox.

        ``sent_at`` pins a channel-projected message (a Slack/email backfill)
        to when the human actually sent it; otherwise ``created_date`` is the
        birth time, hub-stamped for a received message and compose time for
        one of ours. ``updated_date`` is deliberately excluded: it is a
        PROCESSING clock — the hub re-saves a message on a read receipt, a
        body transfer, a status change — and a message's place is fixed when
        it is sent.
        ``project_pointers_to_entity`` documents the two-clock split and the
        incident that forced it."""
        return self.sent_at or self.created_date

    def attachments(self) -> list[Attachment]:
        """Return the underlying attachment list (not a copy).

        Method form mirrors `has_body`/`upload_body`/`download_body` and leaves
        room for future attachment-resolution side effects (e.g. lazy
        local_path hydration) without changing the call sites.
        """
        return self.attachment

    @property
    def author_label(self) -> str:
        """Who wrote this message, for display — read off the typed ``sender``, never the wire
        pair alone: an agent's reply carries the authenticated PERSON in ``sender_id`` /
        ``sender_name`` (see ``_lift_sender``), so reading those names the human."""
        sender = self.sender
        if sender is not None and sender.kind is SenderKind.AGENT:
            return sender.wire_id
        if sender is not None and sender.kind is SenderKind.EXTERNAL:
            profile = self.envelope.sender if self.envelope else None
            return (profile and (profile.name or profile.address)) or sender.address or sender.wire_id
        return self.sender_name or self.sender_id or "unknown"

    def summary(self) -> str:
        """One-line human summary: ``[<status>] <sender>: <text preview> (+N attachments)``.

        Pure render (no I/O). The attachment count excludes the two structural
        self-pointers every message carries (``conversation-<id>`` /
        ``flow_message-<id>``) so it reflects only user-meaningful attachments.
        """
        text = " ".join((self.text or "").split())
        preview = text if len(text) <= 80 else text[:77] + "..."
        sender = self.author_label
        n = len(self._user_attachments())
        suffix = f" (+{n} attachment{'s' if n != 1 else ''})" if n else ""
        return f"[{self.delivery_status}] {sender}: {preview}{suffix}"

    def asset_typeids(self) -> list[str]:
        """The entities this message carries, as typeid strings (its own two pointers excluded)."""
        return [str(a.data) for a in self._user_attachments() if a.attachment_type == AttachmentType.TYPE_ID]

    def card(self) -> Optional[dict]:
        """The value this message is drawn by -- its ``card.value.json`` as ``{spec_kind, ...}`` -- or None
        (it carries none, or its bytes are not on this machine)."""
        return self._value_file(CARD_FILE)

    def attached_value(self, kind: str) -> Optional[dict]:
        """The value of ``kind`` this message carries (its ``<kind>.value.json``), or None."""
        return self._value_file(f"{kind}.value.json")

    def _value_file(self, name: str) -> Optional[dict]:
        path = _local_file(self._embedded_storage(), f"{FILE_VFS_PREFIX}{name}")
        return json.loads(Path(path).read_text(encoding="utf-8")) if path else None

    def app_page(self) -> Path:
        """This message's ``app.html``: beside it are the value its nano-app opens on and what the app kept
        (``read_app_data``, ``save_app_data``)."""
        return Path(self._embedded_storage().get_storage_path(f"{FILE_VFS_PREFIX}{APP_FILE}"))

    def file_names(self) -> list[str]:
        """The names of the files uploaded onto this message (``FILE_VFS_PREFIX`` stripped)."""
        return [
            str(a.data)[len(FILE_VFS_PREFIX) :]
            for a in (self.attachment or [])
            if a.attachment_type == AttachmentType.FILE
        ]

    def _user_attachments(self) -> list[Attachment]:
        """The message's attachments minus the two structural self-pointers
        every message carries (``conversation-<id>`` / ``flow_message-<id>``)."""
        structural = {f"conversation-{self.conversation_id}", f"flow_message-{self.id}"}
        return [
            a
            for a in (self.attachment or [])
            if not (a.attachment_type == AttachmentType.TYPE_ID and a.data in structural)
        ]

    def read_entry(
        self, self_ids: "frozenset[str] | set[str]" = frozenset(), *, list_body: bool = False
    ) -> dict[str, Any]:
        """The unabridged read of this message — what ``flow conversation show``
        and ``flow conversation message`` print. Full text, who sent it relative
        to the reader (``you`` when ``sender_id`` is one of ``self_ids``, see
        ``User.self_ids``), and per attachment where its bytes are on THIS
        machine, or that they are not (a body not pulled yet is reported, never
        guessed at). ``list_body`` adds a shallow listing of the unpacked
        bundle. Pure local reads, no hub calls."""
        from flow_sdk.fs_store.operations.flow_message import staged_attachments_dir, unpacked_dir  # noqa: PLC0415

        atts = [a.model_dump(mode="json") for a in self._user_attachments()]
        # No attachments of its own → nothing to probe on disk.
        state = (
            self._body_download_state(atts)  # stamps local_path on FILE entries
            if atts
            else {"body_downloaded": True, "body_unpacked": False, "body_missing_attachments": []}
        )
        missing = {(m["attachment_type"], m["data"]) for m in state["body_missing_attachments"]}
        out_atts: list[dict[str, Any]] = []
        for a in atts:
            atype = a["attachment_type"]
            entry = {"type": atype, "data": a.get("data") or ""}
            if a.get("prompt_preview"):
                entry["prompt_preview"] = a["prompt_preview"]
            path = a.get("local_path")
            if atype == AttachmentType.TYPE_ID.value:
                found = _type_id_attachment_path(self.id, entry["data"])
                path = str(found) if found else None
            if path:
                entry["local_path"] = path
            entry["available"] = (atype, entry["data"]) not in missing
            out_atts.append(entry)
        unpacked = unpacked_dir(self.id) if state["body_unpacked"] else None
        ts = self.sent_at or self.created_date
        out = {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "ts": ts.isoformat() if ts else None,
            "sender": self.author_label,
            "from": "you" if self.sender_id and self.sender_id in self_ids else "them",
            "delivery_status": self.delivery_status,
            "is_read": self.is_read,
            "reply_to_id": self.reply_to_id,
            "thread_id": self.thread_id,
            "text": self.text or "",
            "link": self.origin_url,
            "attachments": out_atts,
            "body_downloaded": state["body_downloaded"],
            "unpacked_dir": str(unpacked) if unpacked else None,
        }
        if list_body and unpacked:
            # Two shallow listings, not a walk: the bundle's top level and one
            # line per attachment entry — the paths a reader opens next.
            staged = staged_attachments_dir(self.id)
            entries = [p for p in unpacked.iterdir() if p != staged]
            entries += list(staged.iterdir()) if staged.is_dir() else []
            out["unpacked_files"] = sorted(str(p.relative_to(unpacked)) + ("/" if p.is_dir() else "") for p in entries)[
                :200
            ]
        return out

    def clone_for_forward(
        self,
        *,
        conversation_id: str,
        sender_id: Optional[str],
        sender_name: str,
    ) -> "FlowMessage":
        """Clone this message for forwarding into another conversation.

        The clone is a NEW entity: fresh id (``allocate_id`` → ``mint_uuid``),
        fresh timestamps and delivery/read/body state (model defaults), the
        forwarder as sender, and ``cloned_from_id`` pointing back at this
        message. The content is copied and re-tied to the target by the one
        templating rule (``message_template.template_from`` → ``instantiate``). FILE / PROMPT-file bytes are
        NOT copied here — embedded storage is keyed by entity id, so the
        caller copies those subpaths into the clone's storage.
        """
        from flow_sdk.builtin.message_template import instantiate, template_from  # noqa: PLC0415

        fields = instantiate(
            template_from(self),
            conversation_id=conversation_id,
            sender_id=sender_id,
            sender_name=sender_name,
            message_id=FlowMessage.allocate_id({}),
        )
        return FlowMessage.model_validate(
            {**fields, "cloned_from_id": self.id, "cloned_from_sender_id": self.sender_id}
        )

    def _upload_config(
        self, transfer_mode: Optional[str], create_bookmark: Optional[bool]
    ) -> Optional[MessageShareConfig]:
        """The message's own ``share_config`` with what the caller names on top; None when neither names any."""
        named = {"transfer_mode": transfer_mode, "create_bookmark": create_bookmark}
        named = {name: value for name, value in named.items() if value is not None}
        if not named:
            return self.share_config
        return (self.share_config or MessageShareConfig()).model_copy(update=named)

    async def upload_body(
        self,
        *,
        on_progress: Optional[ProgressCallback] = None,
        transfer_mode: Optional[str] = None,
        create_bookmark: Optional[bool] = None,
    ) -> "FlowMessage":
        """Pack the body, upload it to the hub, and stamp body_status=READY.

        ``transfer_mode`` / ``create_bookmark`` left out are the message's own (``share_config``).

        Sequence:
          1. pack_bundle into a temp .flowmsg.
          2. POST multipart to flow_message/<id>/fs/upload with BODY_FILENAME.
          3. set_body_status action → body_status=READY + attachment_filename.

        The hub FM is already at body_status=UPLOADING when this runs — the
        hub's ``add_message_action`` stamps it (via ``_attachments_require_body``)
        as the message header is created, which always precedes the body
        upload. So no UPLOADING announce step is needed. A plain entity PUT to
        set it would 401 anyway: the sender holds only the ``member`` role on a
        hub conversation, and ``flow_message.update`` is denied to ``member`` —
        that PUT aborted the whole upload and stranded the body on UPLOADING.
        Every hub call below is an action, which ``member`` is allowed to invoke.

        ``on_progress`` — optional async callback fired as upload bytes go out;
        receives (bytes_done, bytes_total). Drives the sender's progress bar.

        On any step failure, the hub-side body_status remains UPLOADING and
        the exception propagates — callers decide retry. Caller is expected
        to gate on has_body() before calling.

        Concurrency: two callers may invoke this for the same FM at once (the
        auto background upload and an explicit ``upload_body`` action). The hub
        ``fs/upload`` is not concurrency-safe for one VFSPath, so concurrent
        calls are coalesced via ``_upload_body_inflight``: the first caller runs
        the real upload; a concurrent second caller awaits that same in-flight
        task's result rather than firing a second ``fs/upload``. Both callers
        then stamp their own instance READY (or, on failure, both see the same
        exception and leave body_status UPLOADING). A sequential re-call after
        completion re-uploads as before.

        Only calls with the same share settings share one upload. A call with others
        waits for the running one to end, whatever its outcome, then uploads its own.
        With no settings at all (none named, none on the message) it takes the running one.
        """
        if not self.id:
            raise ValueError("upload_body requires self.id (FM must exist on hub)")

        config = self._upload_config(transfer_mode, create_bookmark)
        inflight = _upload_body_inflight.get(self.id)
        while inflight is not None and config not in (None, inflight.config):
            await asyncio.wait([inflight.task])  # neither raises its failure nor cancels it
            inflight = _upload_body_inflight.get(self.id)
        if inflight is None:
            # We're the owner: run the real upload. No await between the last get()
            # above and this assignment, so registration is atomic under the
            # single-threaded event loop — a racing caller sees either no entry
            # (and becomes the owner) or our task (and awaits it).
            config = config or MessageShareConfig()
            task = asyncio.ensure_future(self._upload_body_once(config, on_progress=on_progress))
            upload = _upload_body_inflight[self.id] = _BodyUpload(config, task)
            try:
                await task
            finally:
                if _upload_body_inflight.get(self.id) is upload:
                    del _upload_body_inflight[self.id]
        else:
            # A concurrent upload for this FM is already running — await its
            # result instead of firing a second, blob-clobbering fs/upload.
            await inflight.task

        self.body_status = BodyStatus.READY
        self.attachment_filename = BODY_FILENAME
        return self

    async def _upload_body_once(
        self, config: MessageShareConfig, *, on_progress: Optional[ProgressCallback] = None
    ) -> None:
        """The single real body upload — pack the bundle, POST it to the hub's
        ``fs/upload``, then flip body_status=READY via ``set_body_status``. Runs
        exactly once per coalesced ``upload_body`` group (see the guard there);
        does not stamp ``self`` (each caller stamps its own instance on success).
        """
        from flow_sdk.cloud_client.hub_proxy import HubProxy
        from flow_sdk.cloud_client.shared.errors import HubError
        from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
        from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind

        logger.warning("RCAPROBE upload fm=%s transfer_mode=%s", self.id, config.transfer_mode, stack_info=True)
        zip_path = await self.to_file(transfer_mode=config.transfer_mode, create_bookmark=config.create_bookmark)
        try:
            content = zip_path.read_bytes()
            try:
                await HubProxy.upload(
                    BuiltinEntityType.FLOW_MESSAGE,
                    self.id,
                    "fs",
                    "upload",
                    files={"uploaded_file": (BODY_FILENAME, content, "application/zip")},
                    on_progress=on_progress,
                )
            except HubError as e:
                if e.kind is not HubFailureKind.NOT_CONFIGURED:
                    raise
                return  # no hub configured: nothing to upload to, as before
        finally:
            zip_path.unlink(missing_ok=True)

        # Flip READY through the ``set_body_status`` action (not a plain PUT):
        # the action fans the UPDATE to conversation participants so receivers
        # learn the body is downloadable. A plain entity PUT only notifies the
        # sender + owners, leaving receivers stuck on UPLOADING.
        # Called ON the message (``flow_message/<id>/set_body_status``): an agent answering as its own Identity is
        # authorized by its role on that message; the hub refuses an Identity a write at the type's root.
        await HubProxy.call(
            "POST",
            BuiltinEntityType.FLOW_MESSAGE,
            self.id,
            "set_body_status",
            payload={
                "flow_message_id": self.id,
                "body_status": BodyStatus.READY.value,
                "attachment_filename": BODY_FILENAME,
            },
        )

    async def save(self, owner=None, notify: bool = True):
        """A reference row never PERSISTS a body — but keeps holding one.

        ``text`` on a row carrying ``source_item_id`` is hydrated at read time
        from the SourceItem it references. Any consumer that loads a hydrated
        row and saves it back — an ``is_read`` toggle, an archive — would
        otherwise persist the hydrated body and quietly resurrect the copy
        model this field exists to end. Blanking here, at the one write
        chokepoint, is what makes hydration safe everywhere else.

        Blank-around, not blank-forever: the in-memory instance gets its text
        back the moment the write is done — ``_after_persist``, the base save's
        seam between persisting and announcing. That ORDER is the point: a
        socket frame is serialized as it is emitted, so a save that announced
        while the field was blank shipped the stored shape to every open
        viewer, and an open ticket lost its lines until a reload re-hydrated
        them. A caller that goes on to render or emit the row (materialize's
        live CREATE, a child-edge announce) holds the read shape too.
        """
        if not self.source_item_id:
            return await super().save(owner, notify=notify)
        self._hydrated_text = self.text
        self.text = ""
        try:
            return await super().save(owner, notify=notify)
        finally:
            # Belt: the base returns early — without persisting, so without
            # reaching the seam — when the row is not dirty.
            self._after_persist()

    def _after_persist(self) -> None:
        held, self._hydrated_text = self._hydrated_text, None
        if held is not None:
            self.text = held

    # ── read-time hydration — the other half of the reference model ────────
    #
    # `body_status` already made this entity one whose body may live elsewhere
    # (the hub bundle). A reference row is the third residence: its `text`
    # lives on the SourceItem, joined in batch at read time. Rows with no
    # `source_item_id` (hub-native) pass through untouched.

    @classmethod
    async def _hydrate(cls, rows) -> None:
        """Stitch each reference row's body from its SourceItem, one IN query.

        A dangling reference (item purged, or a row that arrived via share and
        points at a foreign database) hydrates to nothing — the row renders
        with an empty body rather than a stale copy, which is the honest
        answer.
        """
        wanted = sorted({str(fm.source_item_id) for fm in rows if getattr(fm, "source_item_id", None)})
        if not wanted:
            return
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        items = await SourceItem.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", wanted])))
        by_id = {str(i.id): i for i in items}
        for fm in rows:
            item = by_id.get(str(fm.source_item_id or ""))
            if item is not None:
                fm.text = item.body or item.name or ""

    @classmethod
    async def get_all(cls, entities_filter=None, source_entity=None, *, hydrate: bool = True):
        """Every list read hydrates (``Entity.get_one`` funnels through here).

        ``hydrate=False`` is for hot paths that read only membership/state —
        the unread recompute loads EVERY message and never looks at ``text``;
        joining a whole mailbox of items under the projection lock would put
        the join on every mutation's critical path.
        """
        rows = await super().get_all(entities_filter=entities_filter, source_entity=source_entity)
        if hydrate and rows:
            await cls._hydrate(rows)
        return rows

    @classmethod
    async def get_by_id(cls, eid: str):
        """The single-entity path does NOT go through ``get_all`` — the request
        middleware preloads the auth target via ``get_by_typeid`` → here — so
        it hydrates on its own or the message-preview pane reads blank."""
        row = await super().get_by_id(eid)
        if row is not None and getattr(row, "source_item_id", None):
            await cls._hydrate([row])
        return row

    async def download_body(
        self,
        *,
        overwrite: bool = False,
        on_progress: Optional[ProgressCallback] = None,
    ) -> "FlowMessage":
        """Download the body from the hub and unpack it locally.

        Refuses (BodyNotReadyError) when body_status != READY — receivers
        must wait for the hub to fan out the body_status UPDATE first.
        Reuses the standard unpack_bundle path so all attachment kinds
        (FILE, PROMPT-file, TYPE_ID, file-backed records) restore identically
        to the receive-into-stream-inbox flow. File-backed assets land in the message's
        STAGING area (record-data dir) as MessageAttachment rows — installing
        into a project or the user scope is a separate, explicit action, so no
        project mapping is required to download.

        ``overwrite`` — when a different asset already occupies a restored
        record's target path, the unpack raises ``FlowMessageExistsError``
        (surfaced so the caller can prompt "asset already exists — overwrite?").
        Re-invoking with ``overwrite=True`` replaces the on-disk asset.

        ``on_progress`` — optional async callback fired as download bytes
        land; receives (bytes_done, bytes_total). Drives the receiver's bar.
        """
        if self.body_status != BodyStatus.READY:
            raise BodyNotReadyError(f"download_body refused: body_status={self.body_status} (must be READY)")
        if not self.id:
            raise ValueError("download_body requires self.id")

        from flow_sdk.app.actions.flow_message_action import _download_and_unpack_bundle

        filename = self.attachment_filename or BODY_FILENAME
        # This is the explicit download path: a real collision propagates
        # (FlowMessageExistsError) for the caller to handle, rather than being
        # logged-and-dropped like the implicit sync callers.
        ok = await _download_and_unpack_bundle(
            self.id,
            filename,
            # User-initiated download — no hub list payload here; the row already
            # exists locally and its clocks are not rewritten by this path.
            hub_updated=None,
            body_status=self.body_status,
            overwrite=overwrite,
            raise_on_conflict=True,
            on_progress=on_progress,
        )
        if not ok:
            raise RuntimeError(f"download_body failed for fm={self.id}")
        return self
