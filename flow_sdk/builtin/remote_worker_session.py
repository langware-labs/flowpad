"""RemoteWorkerSession — a host/guest remote-execution session.

Lives **inside** a CollaborationRoom (alongside the room's files and assets): a
guest sends Prompts and the host's worker runs them and returns PromptCompletions. The
session is asymmetric — the **host** runs the actual worker (its local reused
headless AgenticProcess), the **guest** requests and watches. Both sides open the
same shared session id inside the room; the Prompt/PromptCompletion exchange rides the
bound conversation's FlowMessages as attachments (see execute_prompt.py).

Host-only fields (``host_process_id``, ``project_id``) are meaningful only on the
host's instance — the guest holds the shared identity + the coarse ``status``
projection and reconstructs the turn stream from the exchange.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, ClassVar, Optional

from flow_sdk._compat import StrEnum
from flow_sdk.api.api_types.api_field import APIField, Sharing
from flow_sdk.core import Entity, action
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse

logger = logging.getLogger(__name__)


class RemoteWorkerSessionStatus(StrEnum):
    """Host-authoritative status projection (mirrors ProcessStatus's StrEnum convention).

    Live-session lifecycle: DRAFT (guest-local, nothing shared) → PENDING
    (first prompt sent, awaiting host approval) → IDLE⇄RUNNING (active turns)
    → ENDED / DECLINED (terminal).
    """

    DRAFT = "draft"
    PENDING = "pending"
    IDLE = "idle"
    RUNNING = "running"
    ERROR = "error"
    ENDED = "ended"
    DECLINED = "declined"


class ReplyPolicy(StrEnum):
    """What happens to a captured reply. Proposed by the guest on the opening
    prompt, host-authoritative afterwards, editable in the session view."""

    AUTO = "auto"  # send as soon as captured
    REVIEW = "review"  # save as a host draft inside the session


class TurnKind(StrEnum):
    """What one turn of a session runs on the host. The guest asks for kinds, the
    host approves some of them, and a turn of any other kind is refused."""

    PROMPT = "prompt"  # the host's worker answers (spends the host's LLM tokens)
    COMMAND = "command"  # a shell command in the session's folder (no LLM)
    CONTROL = "control"  # a script in the host's open Flowpad tab, with the SDK (no LLM)


ALL_TURN_KINDS: tuple[str, ...] = tuple(k.value for k in TurnKind)


def clean_turn_kinds(value: Any) -> list[str]:
    """The known kinds named in ``value``, once each, in ``TurnKind`` order. Anything
    else — a kind this build does not know, a non-list — is dropped, never run."""
    named = set(value) if isinstance(value, (list, tuple, set)) else set()
    return [k for k in ALL_TURN_KINDS if k in named]


def _instance_scratch(name: str) -> "Path":
    """A fixed folder under the instance's own data folder (never machine-wide).
    It is a protected path, so running there never mints a Project for it."""
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    folder = get_instance_settings().instance_dir / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def scratch_workdir() -> "Path":
    """The folder a "No project" live session runs in — one per instance, always the same."""
    return _instance_scratch("live-session-scratch")


def chat_scratch_workdir() -> "Path":
    """The folder a project-less CHAT runs in (e.g. chat about a message
    attachment) — one per instance, separate from the live-session scratch so a
    guest's files and the user's own chats never mix."""
    return _instance_scratch("chat-scratch")


async def project_folder(project_id: str | None) -> str | None:
    """The folder a project has on THIS machine, or None: no such project, no path
    saved for it (a project that only exists on the hub), or a path that is gone."""
    if not project_id:
        return None
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    project = await Project.get_one({"id": project_id})
    folder = getattr(project, "fs_storage_mount_path", None) if project else None
    return folder if folder and Path(folder).is_dir() else None


class ApprovedVia(StrEnum):
    MANUAL = "manual"  # the host clicked Approve — the only way a session is approved


class InboundDecision(StrEnum):
    """What the host does with an inbound prompt, given the session's state."""

    IGNORE = "ignore"  # terminal session — nothing runs, marker untouched
    EXPIRE = "expire"  # past MAX_SESSION_LENGTH — the host closes it
    PARK_PENDING = "park"  # no consent yet — stays queued until approve
    RUN = "run"  # active — run the turn


# The two active sub-states a turn cycles between once the host approved.
ACTIVE_STATUSES = frozenset({RemoteWorkerSessionStatus.IDLE, RemoteWorkerSessionStatus.RUNNING})
# States a turn may run in: ACTIVE plus ERROR (the next turn is the retry).
RUNNABLE_STATUSES = ACTIVE_STATUSES | {RemoteWorkerSessionStatus.ERROR}
# Absorbing states — no transition leaves them.
TERMINAL_STATUSES = frozenset({RemoteWorkerSessionStatus.ENDED, RemoteWorkerSessionStatus.DECLINED})
# Every state a session can still be in before it ends.
LIVE_STATUSES = frozenset(RemoteWorkerSessionStatus) - TERMINAL_STATUSES

# Legal lifecycle moves. Anything → ENDED (disconnect wins from every live
# state); terminals absorb. PENDING leaves only by the host's Approve (→ IDLE),
# a Decline or an end — never straight into a running turn.
_TRANSITIONS: dict[str, frozenset] = {
    RemoteWorkerSessionStatus.DRAFT: frozenset(
        {
            RemoteWorkerSessionStatus.PENDING,
            RemoteWorkerSessionStatus.ENDED,
        }
    ),
    RemoteWorkerSessionStatus.PENDING: frozenset(
        {
            RemoteWorkerSessionStatus.IDLE,
            RemoteWorkerSessionStatus.DECLINED,
            RemoteWorkerSessionStatus.ENDED,
        }
    ),
    RemoteWorkerSessionStatus.IDLE: frozenset(
        {
            RemoteWorkerSessionStatus.RUNNING,
            RemoteWorkerSessionStatus.ERROR,
            RemoteWorkerSessionStatus.ENDED,
        }
    ),
    RemoteWorkerSessionStatus.RUNNING: frozenset(
        {
            RemoteWorkerSessionStatus.IDLE,
            RemoteWorkerSessionStatus.ERROR,
            RemoteWorkerSessionStatus.ENDED,
        }
    ),
    RemoteWorkerSessionStatus.ERROR: frozenset(
        {
            RemoteWorkerSessionStatus.IDLE,
            RemoteWorkerSessionStatus.RUNNING,
            RemoteWorkerSessionStatus.ENDED,
        }
    ),
    RemoteWorkerSessionStatus.ENDED: frozenset(),
    RemoteWorkerSessionStatus.DECLINED: frozenset(),
}


# Hard cap on a live session's length, counted from approval (the card's clock).
# Past it the host closes the session (and tells the guest); the guest stops
# sending into it on its own, so the cap holds even with the host offline.
MAX_SESSION_LENGTH = timedelta(hours=4)


def is_terminal(status: str | None) -> bool:
    """True for the absorbing states (ENDED/DECLINED)."""
    return status in TERMINAL_STATUSES


def can_transition(current: str | None, new: str) -> bool:
    """Pure FSM validator. Unknown/empty ``current`` may adopt any state
    (materializing a snapshot for a session we've never seen)."""
    if current == new:
        return True
    if not current or current not in _TRANSITIONS:
        return True
    return new in _TRANSITIONS[current]


def decide_inbound_prompt(*, status: str | None, expired: bool = False) -> InboundDecision:
    """THE inbound gate, as a pure function of session state.

    terminal → IGNORE; past the length cap → EXPIRE; IDLE/RUNNING/ERROR → RUN;
    PENDING/DRAFT/unknown → PARK until the host approves. Nothing approves a
    session for the host. No message-level concern lives here — draft / own-send
    / already-consumed guards belong to the async wrapper that has the DB.
    """
    if is_terminal(status):
        return InboundDecision.IGNORE
    if expired:
        return InboundDecision.EXPIRE
    if status in RUNNABLE_STATUSES:
        return InboundDecision.RUN
    return InboundDecision.PARK_PENDING


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RemoteWorkerSession(Entity):
    """A host/guest remote-execution session inside a CollaborationRoom."""

    type: str = APIField(default="remote_worker_session")

    conversation_id: Optional[str] = APIField(
        default=None, description="Conversation whose messages carry the Prompt/PromptCompletion exchange."
    )
    collaboration_room_id: Optional[str] = APIField(
        default=None, description="CollaborationRoom this session lives inside."
    )

    # Host/guest asymmetry. Roles are authoritative here; the room roster still
    # governs who may open the session (like Conversation).
    host_user_id: Optional[str] = APIField(
        default=None, description="User whose machine runs the worker (the executor)."
    )
    guest_user_id: Optional[str] = APIField(default=None, description="User who requests runs (the caller).")
    # Denormalized display names (mirrors CollaborationRoom.host_name): host_user_id
    # is a LOCAL user id while guest_user_id is the sender's HUB id — different id
    # spaces — so stamping the names at write time lets any viewer render them
    # without reconstructing from two rosters.
    host_name: Optional[str] = APIField(default=None, description="Display name of the host.")
    guest_name: Optional[str] = APIField(default=None, description="Display name of the guest.")

    # Host-only (null on the guest's mirror).
    host_process_id: Optional[str] = APIField(
        default=None, description="Host-side AgenticProcess that executes prompts (host only)."
    )
    project_id: Optional[str] = APIField(
        sharing=Sharing.PRIVATE, default=None, description="Host project/workdir the worker runs in (host only)."
    )
    # "No project" at approval: the session runs in this folder instead — the
    # instance's one live-session temp folder (``scratch_workdir``). Host only.
    workdir: Optional[str] = APIField(
        sharing=Sharing.PRIVATE,
        default=None,
        description="Folder the worker runs in when the host chose no project (host only).",
    )

    # The main-thread prompt that OPENED this session. The thread renders the
    # session card under it and hides every other message stamped with this
    # session id. Guest stamps it at send; host fill-merges it from the carrier.
    starting_message_id: Optional[str] = APIField(
        default=None, description="FlowMessage that opened the session (the card's anchor)."
    )
    # Session settings. ``reply_policy`` None = auto. Host-authoritative once
    # the session exists; the guest's proposal rides the start marker.
    reply_policy: Optional[str] = APIField(
        default=None, description="ReplyPolicy: auto (send replies) | review (host drafts)."
    )
    approved_at: Optional[str] = APIField(default=None, description="ISO-UTC when the host approved.")
    # The guest's preference when it sent the request. None (a prompt request, an older
    # peer) = the invitation waits ``MAX_SESSION_LENGTH``.
    invite_valid_hours: Optional[int] = APIField(default=None, description="Hours the request waits for Approve.")
    # How many prompts this session may run: 1 for a session a plain prompt
    # opened (a "prompt request"), None for a live session (no limit). The
    # guest proposes it on the start marker; the host fills it once. The host
    # counts answered turns in ``prompts_used`` and ends the session when the
    # limit is reached, so approving one prompt never approves the next.
    prompt_limit: Optional[int] = APIField(
        default=None, description="Prompts this session may run; None = unlimited (a live session)."
    )
    prompts_used: int = APIField(default=0, description="Turns answered so far (host-authoritative).")
    # The kinds of turn (``TurnKind``). ``requested_turn_kinds`` is the guest's ask, on
    # the start marker; ``turn_kinds`` is what the host left ticked at Approve, and the
    # only list a turn is checked against. None on either = prompts only (an older row
    # or peer). The ask never becomes the approval by itself.
    requested_turn_kinds: Optional[list[str]] = APIField(
        default=None, description="TurnKinds the guest asked for; None = prompts only."
    )
    turn_kinds: Optional[list[str]] = APIField(
        default=None, description="TurnKinds the host approved (host-authoritative); None = prompts only."
    )
    approved_via: Optional[str] = APIField(default=None, description="ApprovedVia: manual.")
    # The approval itself, on the one machine it was clicked on. ``status`` is synced, so every
    # participant's row reads approved; this is in no snapshot, and no turn runs without it.
    approved_here: bool = APIField(
        sharing=Sharing.PRIVATE, default=False, description="The host approved this session on THIS machine."
    )
    # The host's Flowpad version, stamped at Approve. None on an approved session = a host
    # that predates it (and turn kinds): it approves prompts only, whatever was asked.
    host_version: Optional[str] = APIField(default=None, description="The host's Flowpad version at Approve.")

    # Host-authoritative, synced projection so the guest can render live state.
    status: str = APIField(default=RemoteWorkerSessionStatus.IDLE)
    last_activity_at: Optional[str] = APIField(default=None)
    started_at: Optional[str] = APIField(default=None)

    def __init__(self, **data: Any) -> None:
        if not data.get("started_at"):
            data["started_at"] = _now_iso()
        super().__init__(**data)

    def is_host(self, user_id: str | None) -> bool:
        """True when ``user_id`` is this session's host (the executor)."""
        return bool(self.host_user_id) and user_id == self.host_user_id

    async def hosted_by_me(self) -> bool:
        """Whether the person on this machine is the one the session was sent to."""
        from flow_sdk.builtin.user import User  # noqa: PLC0415

        return bool(self.host_user_id) and self.host_user_id in await User.self_ids()

    async def mine(self) -> bool:
        """Whether the person on this machine is one of the session's two sides, not a bystander."""
        from flow_sdk.builtin.user import User  # noqa: PLC0415

        return await self.hosted_by_me() or self.guest_user_id in await User.self_ids()

    @property
    def is_prompt_request(self) -> bool:
        """Opened by a plain prompt: a limited session, never joined by the next prompt."""
        return self.prompt_limit is not None

    @property
    def limit_reached(self) -> bool:
        """A prompt request that already answered its prompt(s) — the host ends it."""
        return self.is_prompt_request and self.prompts_used >= self.prompt_limit

    @property
    def askable_turn_kinds(self) -> list[str]:
        """What the host may approve: what the guest asked for. A prompt request is its one prompt."""
        if self.is_prompt_request:
            return [TurnKind.PROMPT.value]
        return clean_turn_kinds(self.requested_turn_kinds) or [TurnKind.PROMPT.value]

    @property
    def effective_turn_kinds(self) -> list[str]:
        """What a turn of this session may be: the approved kinds, never more than was asked."""
        approved = clean_turn_kinds(self.turn_kinds) or [TurnKind.PROMPT.value]
        return [k for k in approved if k in self.askable_turn_kinds]

    def allows(self, kind: str | None) -> bool:
        return kind in self.effective_turn_kinds

    @property
    def effective_reply_policy(self) -> ReplyPolicy:
        try:
            return ReplyPolicy(self.reply_policy) if self.reply_policy else ReplyPolicy.AUTO
        except ValueError:
            return ReplyPolicy.AUTO

    # Message-borne snapshot fields — the hub-optional wire contract. This is
    # the pack whitelist (flow_message_bundle) AND the merge surface below.
    # ``host_process_id`` / ``project_id`` are deliberately absent: host-local,
    # path-leaking, and never another machine's to write.
    SNAPSHOT_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "id",
            "type",
            "conversation_id",
            "collaboration_room_id",
            "host_user_id",
            "guest_user_id",
            "host_name",
            "guest_name",
            "status",
            "last_activity_at",
            "started_at",
            "starting_message_id",
            "reply_policy",
            "approved_at",
            "approved_via",
            "prompt_limit",
            "prompts_used",
            "requested_turn_kinds",
            "turn_kinds",
            "host_version",
            "invite_valid_hours",
        }
    )
    # Host-authoritative subset: adopted from a snapshot only on the guest,
    # and only when the snapshot's activity clock is fresher.
    _HOST_AUTHORITATIVE_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "status",
            "last_activity_at",
            "host_user_id",
            "host_name",
            "collaboration_room_id",
            "reply_policy",
            "approved_at",
            "approved_via",
            "prompts_used",
            "turn_kinds",
            "host_version",
        }
    )
    # Identity the host row may be MISSING when it materialized from a guest
    # carrier packed before the guest's roster resolved — filled once, never
    # overwritten. ``starting_message_id`` / ``reply_policy`` are the guest's
    # opening proposal, adopted the same fill-only way.
    _HOST_FILL_FIELDS: ClassVar[tuple[str, ...]] = (
        "guest_user_id",
        "guest_name",
        "conversation_id",
        "host_user_id",
        "host_name",
        "starting_message_id",
        "reply_policy",
        "prompt_limit",
        "requested_turn_kinds",
        "invite_valid_hours",
    )

    @classmethod
    def apply_snapshot(
        cls,
        local: Optional["RemoteWorkerSession"],
        snap: dict[str, Any],
        *,
        local_is_host: bool,
    ) -> "RemoteWorkerSession":
        """Merge a message-borne session snapshot into the local row.

        Merge discipline (unit-pinned):
        - No local row → materialize one from the snapshot fields verbatim.
        - Local is the HOST → the host is authoritative; only fill-merge
          identity fields the host row is missing (guest_name/guest_user_id
          from a guest-minted DRAFT). Never adopt status/clock from a snapshot —
          except ENDED: either side may end the session, and ENDED absorbs.
        - Local is the GUEST → adopt the host-authoritative fields only when
          the snapshot's ``last_activity_at`` is strictly newer (ISO-UTC
          strings compare lexicographically); an older/equal snapshot never
          regresses local state. Fill-merge the rest.
        - ``host_process_id`` / ``project_id`` are never touched (not in
          ``SNAPSHOT_FIELDS``).
        """
        data = {k: v for k, v in (snap or {}).items() if k in cls.SNAPSHOT_FIELDS and v is not None}
        if local is None:
            if local_is_host:
                data.pop("turn_kinds", None)  # only the host's own Approve writes what is approved
            return cls.model_validate({**data, "type": cls.get_type()})

        if local_is_host:
            # Either side may end a session, and ENDED absorbs: the guest leaving
            # is the one state the host takes from a guest's snapshot.
            if (
                data.get("status") == RemoteWorkerSessionStatus.ENDED
                and local.status != RemoteWorkerSessionStatus.ENDED
            ):
                local.mark_activity(RemoteWorkerSessionStatus.ENDED)
                local._stop_running_command()  # the guest left: nothing keeps running for it
            # host_user_id/host_name included: a first carrier packed before the
            # guest's roster resolved the peer stamps host_user_id=None, and the
            # host row materialized from it could otherwise never acquire its own
            # identity (isHost stays false, the Approve bar never renders). Fill
            # only when missing — the host row is never overwritten.
            for field in cls._HOST_FILL_FIELDS:
                if not getattr(local, field, None) and data.get(field):
                    setattr(local, field, data[field])
            return local

        snap_clock = data.get("last_activity_at") or ""
        local_clock = local.last_activity_at or ""
        # The two clocks are two machines'. A snapshot that moves a row still waiting for the host
        # (PENDING, or not sent yet) on to any other state is the host's answer and never stale --
        # nothing comes before waiting -- so it is adopted whatever the clocks say. Compared by clock,
        # a host a fraction of a second behind the guest lost every approval it gave quickly (the
        # Windows rig, 2026-11-26); one minutes behind would lose them all.
        waiting = (RemoteWorkerSessionStatus.PENDING, RemoteWorkerSessionStatus.DRAFT)
        answered = local.status in waiting and data.get("status") not in (None, *waiting)
        adopt_authoritative = answered or (bool(snap_clock) and snap_clock > local_clock)
        for field, value in data.items():
            if field in ("id", "type"):
                continue
            if field in cls._HOST_AUTHORITATIVE_FIELDS:
                if adopt_authoritative:
                    setattr(local, field, value)
            elif not getattr(local, field, None):
                setattr(local, field, value)
        return local

    @classmethod
    async def adopt_snapshot(
        cls,
        snap: dict[str, Any],
        *,
        someone_typeid: str | None = None,
    ) -> Optional["RemoteWorkerSession"]:
        """Materialize/refresh the local row from a message-borne snapshot —
        the ONE receive-side adopt path (bundle header AND carrier-preview fast
        path). Host/guest is decided here: the local side is the host when it
        already runs the worker or when the snapshot's ``host_user_id`` is our
        cloud identity; ``apply_snapshot`` then enforces the merge discipline."""
        from flow_sdk.cli.app_config import get_user as _get_cloud_user  # noqa: PLC0415

        sid = snap.get("id")
        if not sid:
            return None
        existing = await cls.get_one({"id": sid})
        cloud_uid = (_get_cloud_user() or {}).get("id")
        # What this machine already knows decides, before what the snapshot says: a guest's that leaves the host out
        # would otherwise be taken for the host's own word, and widen or reopen what was approved here.
        local_is_host = bool(
            (existing is not None and (existing.host_process_id or existing.approved_here))
            or (cloud_uid and cloud_uid in (existing and existing.host_user_id, snap.get("host_user_id")))
        )
        before = None if existing is None else existing.snapshot()
        rws = cls.apply_snapshot(existing, {**snap, "id": sid}, local_is_host=local_is_host)
        # The header fast path and the bundle both adopt the same snapshot:
        # the second pass must not write (and broadcast) an unchanged row.
        if before is None or rws.snapshot() != before:
            # Merge onto the row as it is NOW, not as it was read above: the host's own Approve may
            # have saved in between, and saving this older copy whole reverted it to pending with
            # nothing approved (the rig, 2026-11-25: every turn of that session parked forever).
            current = await cls.get_one({"id": sid}) if existing is not None else None
            if current is not None:
                unchanged = current.snapshot()  # apply_snapshot merges INTO the row it is given
                rws = cls.apply_snapshot(current, {**snap, "id": sid}, local_is_host=local_is_host)
                if rws.snapshot() == unchanged:
                    return rws
            await rws.save(someone_typeid)
        return rws

    def snapshot(self) -> dict[str, Any]:
        """The wire snapshot (``SNAPSHOT_FIELDS`` only — never host-local paths).
        ``skip_api_serializer``: the API serializer would add its ``expand``
        envelope, which is not session state."""
        return self.model_dump(
            mode="json",
            include=set(self.SNAPSHOT_FIELDS),
            context={"skip_api_serializer": True},
        )

    @classmethod
    async def resolve_state(cls, session_id: str) -> Optional["RemoteWorkerSession"]:
        """Current session state — THE seam gates and views read through.

        Today this is simply the local entity row: both the message-borne
        snapshot materializer and the host's own writes land there. When the
        optional hub real-time channel (``child_updated`` fanout) exists, it
        plugs in behind this method — callers never ``get_one`` directly.
        """
        if not session_id:
            return None
        return await cls.get_one({"id": session_id})

    def admits(self, sender_id: str | None) -> bool:
        """Whether a prompt from ``sender_id`` is this session's turn: its guest's or its
        host's. The host's approval of one person covers no one else."""
        return not self.guest_user_id or (bool(sender_id) and sender_id in (self.guest_user_id, self.host_user_id))

    @classmethod
    async def open_for_conversation(
        cls, conversation_id: str | None, guest_user_id: str | None
    ) -> Optional["RemoteWorkerSession"]:
        """``guest_user_id``'s open live session in the conversation — its newest one
        not ENDED/DECLINED and not past its length cap (a prompt after the cap opens a
        new session).

        A conversation holds ONE open live session PER GUEST: every prompt that guest
        sends joins it (queued while PENDING, re-run after an ERROR) until either side
        ends it; only then does their next prompt open another. Another member's prompt
        never joins it — the host's approval of one person covers no one else. A prompt
        request (``prompt_limit`` set) is never joined — it runs the prompt that
        opened it and ends — so it is not "the open session". A lookup on the
        natural key, never a derived id.
        """
        if not conversation_id or not guest_user_id:
            return None
        rows = await cls.get_all({"conversation_id": conversation_id, "guest_user_id": guest_user_id})
        open_rows = [r for r in rows if r.is_open and not r.is_prompt_request]
        if not open_rows:
            return None
        return max(open_rows, key=lambda r: r.started_at or r.last_activity_at or "")

    def expires_at(self) -> Optional[datetime]:
        """Approved: ``MAX_SESSION_LENGTH`` from approval. Still waiting: the invitation's validity from start."""
        from flow_sdk.builtin.agentic_process.cli_drivers.session_paths import parse_iso_datetime  # noqa: PLC0415

        began = parse_iso_datetime(self.approved_at or self.started_at)
        length = MAX_SESSION_LENGTH
        if not self.approved_at and self.invite_valid_hours:
            length = timedelta(hours=self.invite_valid_hours)
        return began + length if began else None

    def is_expired(self, now: Optional[datetime] = None) -> bool:
        """A live (non-terminal) session past its length cap."""
        if is_terminal(self.status):
            return False
        ends = self.expires_at()
        return ends is not None and (now or datetime.now(timezone.utc)) >= ends

    @property
    def is_open(self) -> bool:
        """Still takes prompts and settings: neither ended nor past its length cap."""
        return not is_terminal(self.status) and not self.is_expired()

    async def end(
        self,
        event: str,
        *,
        announce: bool,
        text: str | None = None,
        someone_typeid: str | None = None,
    ) -> None:
        """THE end path (disconnect, length cap): mark ENDED, save, stop the
        host worker (a no-op on the guest, which has none), and — when
        ``announce`` — post the ``event`` line that ends the other side's mirror.
        Idempotent: an already-ended session only re-stops the worker."""
        already_ended = self.status == RemoteWorkerSessionStatus.ENDED
        if not already_ended:
            self.mark_activity(RemoteWorkerSessionStatus.ENDED)
            await self.save()
        self._stop_running_command()
        await self._stop_host_worker()
        if announce and not already_ended:
            await self._emit_event(event, text=text, someone_typeid=someone_typeid)

    async def expire(self, *, local_is_host: bool, someone_typeid: str | None = None) -> None:
        """The hard stop at the length cap, on either side. Only the HOST posts
        the ``expired`` line — it is the guest's indication and carries the
        ENDED snapshot — so a guest-side close stays silent rather than doubling it."""
        # An unapproved request never reached the session cap: say what did run out.
        text = None if self.approved_at else "The live session invitation expired without approval"
        await self.end("expired", announce=local_is_host, text=text, someone_typeid=someone_typeid)

    def _stop_running_command(self) -> None:
        """A command still running for this session is ended with it (a no-op when there is none)."""
        from flow_sdk.app.actions.execute_prompt import stop_running_command  # noqa: PLC0415

        stop_running_command(self.id)

    async def _stop_host_worker(self) -> None:
        """Best-effort: stop the host-side worker so queued/future remote prompts
        can't keep running on the host's machine once the session is over."""
        if not self.host_process_id:
            return
        try:
            from flow_sdk.builtin.agentic_process import AgenticProcess

            ap = await AgenticProcess.get_one({"id": self.host_process_id})
            if ap is not None and getattr(ap, "shell_id", None):
                await ap.exit()
        except Exception as e:  # noqa: BLE001
            logger.warning("[remote_worker_session] host worker stop failed: %s", e)

    def mark_activity(self, status: str | None = None) -> None:
        """Stamp host-authoritative activity; caller saves."""
        self.last_activity_at = _now_iso()
        if status is not None:
            self.status = status

    async def _emit_event(self, event: str, *, text: str | None = None, someone_typeid: str | None = None) -> None:
        """Best-effort SESSION_EVENT system line into the bound conversation
        (which also ships a fresh snapshot to the other side — see
        ``emit_session_event``). Never fails the action. Outside a request
        (the inbound gate) the caller passes the local user's typeid."""
        try:
            from flow_sdk.app.actions.execute_prompt import emit_session_event  # noqa: PLC0415
            from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

            someone = someone_typeid
            if not someone:
                ri = get_current_request_info()
                someone = (getattr(ri, "someone_typeid", None) or "") if ri else ""
            if not someone:
                from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

                local = await get_or_create_local_user()
                someone = str(local.typeid) if local else ""
            await emit_session_event(self, event, someone, text=text)
        except Exception as e:  # noqa: BLE001
            logger.warning("[remote_worker_session] %s event emit failed: %s", event, e)

    async def approve(self, *, via: str = ApprovedVia.MANUAL, someone_typeid: str | None = None) -> bool:
        """Consent: PENDING/DRAFT → IDLE with the approval stamped. Returns
        False when the move is illegal (already terminal). Idempotent on an
        already-active session. Announces with an ``approved`` line so the
        guest's mirror flips. Called only by the host's Approve."""
        if self.status in ACTIVE_STATUSES:
            return True
        if not can_transition(self.status, RemoteWorkerSessionStatus.IDLE):
            return False
        self.approved_at = _now_iso()
        self.approved_via = str(via)
        self.approved_here = True
        from flow_sdk._version import __version__  # noqa: PLC0415

        self.host_version = __version__
        self.mark_activity(RemoteWorkerSessionStatus.IDLE)
        await self.save()
        await self._emit_event("approved", someone_typeid=someone_typeid)
        return True

    async def _approve_and_run(self, *, someone_typeid: str | None = None) -> None:
        """The host's yes: approve, then run the prompts that wait — detached, so the click returns."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.app.actions.execute_prompt import redrive_session_prompts  # noqa: PLC0415

        await self.approve(via=ApprovedVia.MANUAL, someone_typeid=someone_typeid)
        asyncio.create_task(redrive_session_prompts(self))

    async def place_to_run(self, conversation: Any = None) -> tuple[str | None, str]:
        """Where this session's turns run on the host: ``(project id, folder)``.

        There is ALWAYS a folder — a session never fails for want of one. It is the
        "No project" folder when that was chosen; else the folder of the session's
        project, else of its conversation's — a project counts only when it has a
        folder on this machine; else the instance's temp folder (``scratch_workdir``).
        The choice is kept on the row (the caller saves), so every turn of the
        session runs in the same place.
        """
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

        if conversation is None and self.conversation_id:
            conversation = await Conversation.get_one({"id": self.conversation_id})
        if not self.workdir:
            for project_id in (self.project_id, getattr(conversation, "project_id", None)):
                folder = await project_folder(project_id)
                if folder:
                    self.project_id = project_id
                    return project_id, folder
            self.workdir = str(scratch_workdir())
        return None, self.workdir

    @action.post(action_name="approve")
    async def _http_approve(self) -> ApiResponse:
        """Host approves a PENDING live session and re-drives the prompts that
        queued while awaiting approval — detached, so the click returns
        immediately; ``prompt_auto_handled``-before-run keeps the re-drive
        idempotent against concurrently arriving prompts.

        Body: ``{project_id?, scratch?, turn_kinds?}``. ``turn_kinds`` is what the host
        left ticked: a non-empty subset of what the guest asked for, else 400. Absent =
        everything asked for. It approves this session only —
        nothing is remembered for the guest's next one. ``project_id`` is the
        project the host picked to run in; ``scratch: true`` is the host's "No
        project", the instance's one temp folder (``scratch_workdir``). With
        neither: ``place_to_run``."""
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        if not await self.hosted_by_me():
            return ApiFailResponse(message="only the host can approve a live session", status_code=403)
        ri = get_current_request_info()
        body = (await ri.get_post_data() or {}) if ri else {}
        if body.get("remember"):
            return ApiFailResponse(
                message="approve covers this session only; nothing can be remembered", status_code=400
            )
        if "turn_kinds" in body and body["turn_kinds"] is not None:
            named = body["turn_kinds"] if isinstance(body["turn_kinds"], list) else [None]
            ticked = clean_turn_kinds(named)
            # Every NAMED kind must be one that was asked for: an unknown one is refused, not dropped.
            if not ticked or any(k not in self.askable_turn_kinds for k in named):
                return ApiFailResponse(
                    message="turn_kinds must be one or more of what was asked for: "
                    + ", ".join(self.askable_turn_kinds),
                    status_code=400,
                )
            self.turn_kinds = ticked
        elif not clean_turn_kinds(self.turn_kinds):
            self.turn_kinds = self.askable_turn_kinds
        requested = str(body.get("project_id") or "").strip() or None
        if body.get("scratch") in (True, "true", "1"):
            self.workdir = str(scratch_workdir())
        elif requested:
            if await project_folder(requested) is None:
                return ApiFailResponse(message="that project has no folder to run in", status_code=400)
            self.project_id = requested
        else:
            await self.place_to_run()
        if self.status not in ACTIVE_STATUSES and not can_transition(self.status, RemoteWorkerSessionStatus.IDLE):
            return ApiFailResponse(message=f"illegal live-session transition: {self.status} → idle")
        await self._approve_and_run()
        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    @action.post(action_name="settings")
    async def _http_settings(self) -> ApiResponse:
        """Edit session settings. Body: ``{reply_policy: "auto" | "review"}``.
        Host-authoritative: the change ships to the guest on the next carrier
        (a ``settings_changed`` line is emitted so it ships now)."""
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        if not await self.mine():
            return ApiFailResponse(message="only the session's host or guest can change it", status_code=403)
        ri = get_current_request_info()
        body = (await ri.get_post_data() or {}) if ri else {}
        raw = body.get("reply_policy")
        try:
            policy = ReplyPolicy(str(raw))
        except ValueError:
            return ApiFailResponse(message="reply_policy must be 'auto' or 'review'", status_code=400)
        if not self.is_open:
            return ApiFailResponse(message="session has ended", status_code=409)
        if self.reply_policy != policy.value:
            self.reply_policy = policy.value
            self.mark_activity()
            await self.save()
            label = "auto-send" if policy is ReplyPolicy.AUTO else "review before sending"
            await self._emit_event("settings_changed", text=f"Replies: {label}")
        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    @action.post(action_name="decline")
    async def _http_decline(self) -> ApiResponse:
        """Host declines a PENDING live session (terminal). Declining twice is
        an idempotent no-op (no duplicate line)."""
        if not await self.hosted_by_me():
            return ApiFailResponse(message="only the host can decline a live session", status_code=403)
        declined = RemoteWorkerSessionStatus.DECLINED
        if self.status == declined:
            return ApiSuccessResponse(data=self.model_dump(mode="json"))
        if not can_transition(self.status, declined):
            return ApiFailResponse(message=f"illegal live-session transition: {self.status} → {declined}")
        self.mark_activity(declined)
        await self.save()
        await self._emit_event("declined")
        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    async def _opening_prompt_text(self) -> str:
        """The typed prompt of the message that opened this session ("" when it had none)."""
        from flow_sdk.app.actions.notification_action import _is_prompt_attachment  # noqa: PLC0415
        from flow_sdk.builtin.flow_message import PROMPT_FILE_VFS_PREFIX, AttachmentType, FlowMessage  # noqa: PLC0415

        fm = await FlowMessage.get_one({"id": self.starting_message_id}) if self.starting_message_id else None
        texts = []
        for a in (getattr(fm, "attachment", None) or []) if fm else []:
            if not _is_prompt_attachment(a):
                continue
            inline = a.attachment_type == AttachmentType.PROMPT and not str(a.data or "").startswith(
                PROMPT_FILE_VFS_PREFIX
            )
            text = a.prompt_preview or (str(a.data or "") if inline else "")
            if text.strip():
                texts.append(text.strip())
        return "\n\n".join(texts)

    @action.post(action_name="run_again")
    async def _http_run_again(self) -> ApiResponse:
        """Host runs a finished prompt request's prompt once more, at once.

        The host already approved this exact prompt, so nothing is asked again: a NEW
        prompt request is opened for the same guest, place to run and reply policy, the same
        prompt is posted into it as the host's own message, and it is approved and run
        here in the same breath. The finished request is left as it is.
        """
        from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
        from flow_sdk.app.actions.execute_prompt import _local_actor  # noqa: PLC0415
        from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
        from flow_sdk.builtin.user import User  # noqa: PLC0415

        me = (await User.current_sender_participant()).get("user_id")
        if not self.is_host(me):
            return ApiFailResponse(message="only the host can run a prompt request again", status_code=403)
        if not (self.is_prompt_request and self.status == RemoteWorkerSessionStatus.ENDED and self.prompts_used > 0):
            return ApiFailResponse(message="only a prompt request that already ran can run again", status_code=409)
        prompt_text = await self._opening_prompt_text()
        if not prompt_text:
            return ApiFailResponse(message="this request's prompt is no longer available", status_code=409)

        _local_id, someone_typeid = await _local_actor()
        again = RemoteWorkerSession(
            id=mint_uuid(),
            conversation_id=self.conversation_id,
            collaboration_room_id=self.collaboration_room_id,
            host_user_id=self.host_user_id,
            host_name=self.host_name,
            guest_user_id=self.guest_user_id,
            guest_name=self.guest_name,
            project_id=self.project_id,
            workdir=self.workdir,
            reply_policy=self.reply_policy,
            prompt_limit=self.prompt_limit,
            status=RemoteWorkerSessionStatus.PENDING,
        )
        again.mark_activity()
        await again.save(someone_typeid)
        # The prompt goes out while the request still waits, so nothing runs before the row
        # names the message that opened it; the approval below is what starts the run.
        sent = await handle_add_message(
            {
                "conversation_id": self.conversation_id,
                "prompt_text": prompt_text,
                "remote_worker_session_id": again.id,
            },
            someone_typeid,
        )
        if not isinstance(sent, ApiSuccessResponse):
            await again.end("ended", announce=False)
            return sent
        again.starting_message_id = (sent.data or {}).get("id")
        await again._approve_and_run(someone_typeid=someone_typeid)
        return ApiSuccessResponse(data=again.model_dump(mode="json"))

    @action.post(action_name="disconnect")
    async def _http_disconnect(self) -> ApiResponse:
        """End this shared session — either side may: the host cutting off remote
        access to their machine, or the guest leaving. Marks the session ENDED
        (the other side adopts it from the line's snapshot) and best-effort stops
        the host worker so no further guest prompts run. Idempotent."""
        # Either side may end it: the line names whoever did (this machine's user).
        from flow_sdk.builtin.user import User  # noqa: PLC0415

        if not await self.mine():
            return ApiFailResponse(message="only the session's host or guest can end it", status_code=403)
        who = (await User.current_sender_participant()).get("name") or None
        await self.end("ended", announce=True, text=f"{who} ended the live session" if who else None)
        return ApiSuccessResponse(data=self.model_dump(mode="json"))
