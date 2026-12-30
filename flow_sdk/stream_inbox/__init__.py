"""Stream inbox unread projection — the ONLY publisher of ``StreamInboxManager.unread``.

The whole surface, no repository framework:

* ``touch(reason)``            — what every mutation site calls: one line,
  fire-and-forget, failure-isolated recompute+publish.
* ``recompute_unread(reason)`` — the awaited form (bootstrap/startup repair,
  accept transition): full recompute from canonical rows → save iff changed.
* ``accept_mark_preview_read(...)`` — the invitation-accept transition (mark the
  *verified* preview read + the Invitation accepted), then recompute.
* ``conversation_unread_count(...)`` / ``project_unread(...)`` / ``invitation_is_pending(...)`` —
  the pure formula (table-tested, no DB). Conversation-domain rules (pointer parsing,
  archive auto-revive) live on the ``Conversation`` entity itself
  (``message_refs()`` / ``is_archived()``), not here.

The backend owns unread, and says it twice from one rule so the two can never disagree:
each conversation's ``Conversation.is_unread`` (what a row renders — the frontend reads it,
it does not recompute it) and the badge scalar ``StreamInboxManager.unread``:

    unread = pending invitations (conversation + membership, one each)
           + conversations IN THE LOCAL USER'S STREAM INBOX (owner is the local user, or
             unowned) that are not archived and whose latest pointer-backed message is
             unread-received (one per conversation; invite-pending conversations are
             excluded — already counted via the invitation)

An Agent's stream inbox is its own: its mail never counts on the user's badge.

Never deltas — every recompute starts from scratch, so duplicate hub events,
catch-up, retries, and restarts all converge to the same value.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Callable, Iterator, Optional

from flow_sdk.stream_inbox._locks import loop_lock, new_registry

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.invitation import Invitation
    from flow_sdk.builtin.stream_inbox_manager import StreamInboxManager
    from flow_sdk.fs_store.type_id import TypeId

logger = logging.getLogger(__name__)

# Serializes compute→compare→save so two concurrent recomputes can't interleave
# a stale save over a fresher one. Process-local is enough: the backend is the
# single writer of the projection. Per running event loop — see ``_locks`` for
# why a module-global Lock breaks under per-test loops.
_recompute_locks = new_registry()


def _recompute_lock() -> asyncio.Lock:
    return loop_lock(_recompute_locks)


#: Per loop: ``{"running": bool, "again": bool}`` — a touch that lands while a
#: recompute is already scheduled marks it to run once more instead of queueing
#: its own. A recompute reads canonical rows, so one run after the last touch
#: converges; a run per touch made a burst of N projected messages cost N
#: whole-table scans (quadratic: 120 messages took ~50s to land).
_touch_states = new_registry()


def viewer_email() -> Optional[str]:
    """Normalized email of the active cloud account, or None when logged out.

    Invitations are addressed by recipient email; with no cloud account they
    cannot target this viewer and therefore never contribute.
    """
    try:
        from flow_sdk.cli.app_config import get_user  # noqa: PLC0415
        from flow_sdk.cli.auth.hub_login import is_logged_in  # noqa: PLC0415

        if not is_logged_in():
            return None
        user = get_user()
        email = (user or {}).get("email") if isinstance(user, dict) else None
        return email.strip().lower() if email else None
    except Exception:  # noqa: BLE001
        return None


# ── the formula (pure — REPL/table-testable with plain objects) ─────────────


def invitation_is_pending(inv, viewer_email: Optional[str], now: datetime) -> bool:
    """Pending = unaccepted, unexpired (vs the injected clock), addressed to
    this viewer. No cloud account → nothing is pending for us."""
    if not viewer_email:
        return False
    from flow_sdk.builtin.invitation import invitation_answered  # noqa: PLC0415

    if invitation_answered(inv):
        return False
    expiration = getattr(inv, "expiration_at", None)
    if expiration is not None:
        if expiration.tzinfo is None:
            expiration = expiration.replace(tzinfo=now.tzinfo)
        if now > expiration:
            return False
    return (getattr(inv, "recipient_email", None) or "") == viewer_email


def pending_conversation_ids(pending) -> set[str]:
    """The conversations the pending invitations point at — a membership invite too, once the hub
    threads it into a conversation: the Stream Inbox shows it there, not as its own line."""
    return {
        (inv.target_url_path or "").removeprefix("/conversation/")
        for inv in pending
        if (getattr(inv, "target_url_path", None) or "").startswith("/conversation/")
    }


def _unread_received(conv, fm_by_id: dict, self_ids: set) -> Iterator:
    """The messages of ``conv`` that wait for the user, newest first: the walk
    :func:`conversation_unread_count` counts and :func:`message_needing_you` picks from."""
    from flow_sdk.schema.data_spec.guest_message_spec import is_view_note  # noqa: PLC0415

    for ref in conv.message_refs_newest_first():
        message = fm_by_id.get(ref.id)
        if message is None or getattr(message, "is_draft", False) or message.is_read:
            return
        if not message.sender or message.sender.authored_by(self_ids):
            return
        if not is_view_note(message):
            yield message


def conversation_unread_count(conv, fm_by_id: dict, *, pending_conv_ids: set, self_ids: set) -> int:
    """THE per-conversation unread rule, as a number — what a row shows (unread = > 0), what the
    badge counts, and what a badge on the conversation itself reads.

    Newest first BY TIMESTAMP (not last-appended: an ingested mailbox hands its history back
    newest-first, so the last pointer is the OLDEST mail), every received message not yet read
    counts, up to the first one that is read, ours, a draft or not materialized yet — the
    post-materialization recompute picks that one up rather than falling back to an older message.
    Opening a conversation marks its latest message read, and replying answers what came before, so
    either brings it to 0. "Received" is the typed sender: not ours by ``MessageSender.authored_by``
    — one of our user ids, or an Agent we host (an agent's reply is OURS, whether or not its mail is
    still switched on). A message naming nobody is not unread. A pending invitation is at least 1:
    it carries an action. A note that a staffer looked at a ticket is stepped over: nobody wrote anything.
    """
    count = sum(1 for _ in _unread_received(conv, fm_by_id, self_ids))
    return max(count, 1) if conv.id in pending_conv_ids else count


def message_needing_you(
    conv, fm_by_id: dict, *, pending_conv_ids: set, self_ids: set, owner, trusts: Callable[..., bool]
) -> str:
    """THE rule of the Messages "needs you" list (``docs/needs-you.md``), narrower than unread: the id of the
    message ``conv`` waits for the user with, "" when it does not.

    A pending invitation waits. Else a conversation of the user's own stream inbox waits when its newest unread
    message is from a person they trust (``trusts(sender)``); in a room (a group, a channel) the newest one that
    tags them, however much was said after it. Never what Flowpad writes itself (automations, App access), an
    agent's message, a channel's own notice, or mail from an address nobody writes from (``is_automatic``)."""
    if conv.id in pending_conv_ids:
        newest = conv.latest_message_ref()
        return newest.id if newest is not None else conv.id
    if _written_by_flowpad(conv) or not conv.is_listed() or not in_stream_inbox_of(conv, owner):
        return ""
    for message in _unread_received(conv, fm_by_id, self_ids):
        if conv.room is None or self_ids.intersection(message.mentions or []):
            sender = message.sender
            return message.id if sender.names_someone and not sender.is_automatic and trusts(sender) else ""
    return ""


def _written_by_flowpad(conv) -> bool:
    """Whether Flowpad itself writes the conversation: an automation's, App access."""
    from flow_sdk.builtin.conversation_channel import APP_ACCESS, AUTOMATIONS  # noqa: PLC0415

    return conv.channel in (AUTOMATIONS.name, APP_ACCESS.name)


def _viewer_joined(conv, self_ids: set, viewer_email: Optional[str]) -> bool:
    """Whether the viewer is an approved member of ``conv`` (by user id or email)."""
    for m in getattr(conv, "members", None) or []:
        if not isinstance(m, dict) or m.get("status") != "approved":
            continue
        email = (m.get("email") or "").strip().lower()
        if m.get("user_id") in self_ids or m.get("id") in self_ids or (viewer_email and email == viewer_email):
            return True
    return False


def in_stream_inbox_of(conv, owner) -> bool:
    """Whether ``conv`` is listed in ``owner``'s stream inbox. A row written before
    ``owner`` existed is the local user's (``owner_of``'s rule), so it counts for the
    user whose typeid is passed as the local owner. A help-desk ticket is listed too, whoever owns it: an agent
    of the desk may own the ticket it answers, and the desk's owner still has to see it arrive."""
    from flow_sdk.builtin.conversation import ConversationKind  # noqa: PLC0415

    return (
        conv.owner is None
        or conv.kind == ConversationKind.HELPDESK
        or (owner is not None and str(conv.owner) == str(owner))
    )


@dataclass(frozen=True)
class UnreadProjection:
    """What one recompute says: the badge count and every conversation's flag."""

    total: int
    by_conversation: dict
    #: Each conversation's unread MESSAGE count (:func:`conversation_unread_count`).
    counts: dict
    #: What each conversation waits for the user with (:func:`message_needing_you`).
    needing_you: dict


def project_unread(
    *,
    conversations,
    fm_by_id: dict,
    invitations,
    self_ids: set,
    viewer_email: Optional[str],
    now: datetime,
    stream_inbox_owner=None,
    private_unread: Optional[dict] = None,
    trusts: Callable[..., bool] = lambda sender: False,
) -> UnreadProjection:
    """The unread formula — pure, over rows or entities (the fetch lives in ``_load_rows``).

    The COUNT covers ``stream_inbox_owner``'s stream inbox — conversations it owns, and unowned
    ones (rows written before ``owner`` existed are the local user's); the flags are
    computed for every conversation regardless. ``None`` (an instance that has not
    bootstrapped its local user) counts the unowned rows only, never another owner's.
    ``private_unread`` (``{conversation id: n}``) are the private messages not read yet: they are in
    no conversation's pointers, so they are counted beside the rule. ``trusts`` answers whether the user trusts
    a message's sender.
    """
    def target(inv) -> str:
        return (getattr(inv, "target_url_path", None) or "").removeprefix("/conversation/")

    pending = [inv for inv in invitations if invitation_is_pending(inv, viewer_email, now)]
    # An invite to a conversation the viewer already joined was used, even if the hub never
    # flipped ``accepted`` — it carries no action, so it must not hold the row unread.
    invited = {target(inv) for inv in pending}
    joined = {conv.id for conv in conversations if conv.id in invited and _viewer_joined(conv, self_ids, viewer_email)}
    pending = [inv for inv in pending if target(inv) not in joined]
    # Every pending invitation is one actionable unread item, counted DIRECTLY —
    # never through its conversation row. A conversation invite's placeholder
    # conversation may not be materialized (or has no pointer projection yet),
    # and gating on that state made a brand-new invitation invisible.
    pending_ids = pending_conversation_ids(pending)
    total = len(pending)
    flags: dict = {}
    counts: dict = {}
    for conv in conversations:
        count = conversation_unread_count(conv, fm_by_id, pending_conv_ids=pending_ids, self_ids=self_ids)
        count += (private_unread or {}).get(conv.id, 0)
        unread = count > 0
        flags[conv.id] = unread
        counts[conv.id] = count
        if not unread or conv.id in pending_ids or not conv.is_listed():
            continue  # a pending invite is already counted; an archived or blocked row counts nothing
        if not in_stream_inbox_of(conv, stream_inbox_owner):
            continue
        total += 1
    needing_you = {
        conv.id: message_needing_you(
            conv, fm_by_id, pending_conv_ids=pending_ids, self_ids=self_ids, owner=stream_inbox_owner, trusts=trusts
        )
        for conv in conversations
    }
    return UnreadProjection(total=total, by_conversation=flags, counts=counts, needing_you=needing_you)


def unclassified_ids(
    *, conversations, fm_by_id: dict, root: str, pending_conv_ids=(), stream_inbox_owner=None
) -> list[str]:
    """The conversations that wait for a tag, newest first -- pure, over the rows :func:`project_unread` reads.
    One rule: a conversation of the stream inbox (not archived, not a pending invitation, not one Flowpad writes
    itself: an automation's, App access) whose newest message carries no tag from the tree under ``root``."""
    from flow_sdk.schema.data_spec.stream_inbox_classification_spec import tags_under  # noqa: PLC0415

    waiting = []
    for conv in conversations:
        if _written_by_flowpad(conv) or conv.id in pending_conv_ids or not conv.is_listed():
            continue
        if not in_stream_inbox_of(conv, stream_inbox_owner):
            continue
        ref = conv.latest_message_ref()
        message = fm_by_id.get(ref.id) if ref is not None else None
        if message is None or tags_under(message.tags or [], root):
            continue
        waiting.append((ref.landed_at.timestamp() if ref.landed_at else 0.0, conv.id))
    return [conv_id for _, conv_id in sorted(waiting, reverse=True)]


def _waiting_for_a_tag(rows: dict) -> list[str]:
    """:func:`unclassified_ids` over the rows ``_load_rows`` read, with this instance's classification root."""
    from flow_sdk.stream_inbox.message_tags import settings  # noqa: PLC0415

    pending = [inv for inv in rows["invitations"] if invitation_is_pending(inv, rows["viewer_email"], rows["now"])]
    return unclassified_ids(
        conversations=rows["conversations"],
        fm_by_id=rows["fm_by_id"],
        root=settings().root,
        pending_conv_ids=pending_conversation_ids(pending),
        stream_inbox_owner=rows["stream_inbox_owner"],
    )


async def unclassified() -> list[str]:
    """The conversations waiting for a tag now, newest first."""
    return _waiting_for_a_tag((await _load_rows())[1])


def count_unread(**rows) -> int:
    """The badge count alone — :func:`project_unread` for callers that need only the number."""
    return project_unread(**rows).total


#: Ids per message read: well under SQLite's bound-parameter limit.
_MESSAGE_READ_CHUNK = 500


class _ReadProbe(dict):
    """The messages read so far, as the formula's ``fm_by_id``. A lookup of an id not read yet
    is a miss: the formula stops there (as at a message that is not materialized), so it says
    only "this conversation needs more of its messages" — never a wrong count."""

    def __init__(self, read: dict, fetched: set):
        super().__init__(read)
        self.fetched = fetched
        self.missed = False

    def get(self, key, default=None):
        if key not in self.fetched:
            self.missed = True
        return super().get(key, default)


async def _messages_the_formula_reads(conversations: list, self_ids: set, fetch) -> dict:
    """The messages :func:`conversation_unread_count` reads — not every message in the database.

    The rule walks each conversation newest first and stops at its first read, sent-by-us, draft
    or missing message, so it reads one message of a quiet conversation and a few of an unread
    one. Read them window by window: the next 1, 2, 4… refs of every conversation whose walk is
    still going (``_ReadProbe`` tells), one ``IN`` query per window. The rule itself decides when
    a walk ends, so this holds whatever the rule becomes. ``fetch(ids)`` reads messages by id."""
    read: dict = {}
    fetched: set = set()
    refs = {conv.id: [ref.id for ref in conv.message_refs_newest_first()] for conv in conversations}
    ahead = {conv.id: 0 for conv in conversations}
    walking = [conv for conv in conversations if refs[conv.id]]
    window = 1
    while walking:
        wanted: list = []
        for conv in walking:
            ids = refs[conv.id][ahead[conv.id] : ahead[conv.id] + window]
            ahead[conv.id] += window
            wanted.extend(i for i in ids if i and i not in fetched)
        wanted = list(dict.fromkeys(wanted))
        for start in range(0, len(wanted), _MESSAGE_READ_CHUNK):
            for message in await fetch(wanted[start : start + _MESSAGE_READ_CHUNK]):
                read[message.id] = message
        fetched.update(wanted)
        probe = _ReadProbe(read, fetched)
        still: list = []
        for conv in walking:
            probe.missed = False
            conversation_unread_count(conv, probe, pending_conv_ids=set(), self_ids=self_ids)
            if probe.missed and ahead[conv.id] < len(refs[conv.id]):
                still.append(conv)
        walking = still
        window *= 2
    return read


async def _trusted_people() -> Callable[..., bool]:
    """``User.sender_trusted`` for a whole recount, from one read of the contacts the user trusts."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.contacts.identity import sender_key  # noqa: PLC0415

    trusted = [*(await User.get_all({"trusted": True}) or []), await User.get_local()]
    by_key = {key: contact for contact in trusted if contact is not None for key in contact.person_keys}

    def trusts(sender) -> bool:
        contact = by_key.get(sender_key(sender))
        return contact is not None and contact.trusts(sender)

    return trusts


async def _load_rows() -> tuple[list, dict]:
    """The canonical rows the formula reads: every conversation, and the keyword
    arguments :func:`project_unread` takes (the local user's stream inbox as the count scope).
    Conversations and messages come as stored fields (``_rows``), never as entities."""
    from datetime import timezone  # noqa: PLC0415

    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.invitation import Invitation  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415
    from flow_sdk.stream_inbox._rows import ConversationRow, MessageRow  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import default_owner  # noqa: PLC0415

    email = viewer_email()
    conversations = await ConversationRow.read()
    self_ids = await User.self_ids()

    return conversations, dict(
        conversations=conversations,
        fm_by_id=await _messages_the_formula_reads(conversations, self_ids, MessageRow.read),
        invitations=(await Invitation.get_all(QueryFilter(type=EntityType.INVITATION.value)) if email else []),
        self_ids=self_ids,
        viewer_email=email,
        now=datetime.now(timezone.utc),
        stream_inbox_owner=await default_owner(),
        private_unread=await FlowMessage.private_unread(),
        trusts=await _trusted_people(),
    )


_STREAM_INBOX_STARTED = False


def start_stream_inbox() -> None:
    """Arm the stream inbox: ingested messages are projected into conversations.

    Answering is not armed here. An agent answers its channels from its placement's
    serve loop (``builtin/agent_serve``, started by the app beside this), which
    drains the sources itself — it does not wait on the projection's tags.

    Idempotent: a second call is a no-op.
    """
    global _STREAM_INBOX_STARTED
    if _STREAM_INBOX_STARTED:
        return
    _STREAM_INBOX_STARTED = True

    from flow_sdk.stream_inbox.projection import start_stream_inbox_projection  # noqa: PLC0415

    start_stream_inbox_projection()


# ── public surface ───────────────────────────────────────────────────────────


def touch(reason: str) -> None:
    """THE one call a mutation site makes after changing read-state.

    Fire-and-forget: schedules :func:`recompute_unread` as a detached task,
    fully failure-isolated — a projection hiccup can never fail or slow the
    mutation that triggered it. Call sites need exactly this one line (no
    await, no try/except, no local import ceremony):

        stream_inbox.touch("stream-inbox-update")

    Use the awaited :func:`recompute_unread` directly only where the caller
    must observe the fresh value before proceeding (bootstrap/startup repair).
    """
    try:
        state = _touch_states.setdefault(asyncio.get_running_loop(), {"running": False, "again": False})
    except RuntimeError:
        logger.debug("[stream-inbox] touch(%s) skipped — no running event loop", reason)
        return
    if state["running"]:
        state["again"] = True
        return

    async def _run() -> None:
        try:
            while True:
                state["again"] = False
                try:
                    await recompute_unread(reason)
                except Exception:  # noqa: BLE001
                    logger.warning("[stream-inbox] recompute failed (%s)", reason, exc_info=True)
                if not state["again"]:
                    break
        finally:
            state["running"] = False

    from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

    state["running"] = True
    try:
        # Detached: held until it finishes (never collected mid-write), and outside the caller's
        # request transaction — a touch inside a request must not write into a session that closes.
        create_detached_task(_run(), name=f"stream-inbox:{reason}")
    except RuntimeError:
        # No running loop (sync/startup context) — the bootstrap/startup
        # repair recompute converges the projection.
        state["running"] = False
        logger.debug("[stream-inbox] touch(%s) skipped — no running event loop", reason)


def _stamped(conv) -> tuple[bool, int, bool, str]:
    """What the recompute last stamped on ``conv``: ``(is_unread, unread_count, archived, needs_you_message)``."""
    return bool(conv.is_unread), int(conv.unread_count or 0), bool(conv.archived), conv.needs_you_message or ""


async def recompute_unread(reason: str, owner: "TypeId | None" = None) -> "StreamInboxManager":
    """Recompute unread (and the stored ``archived``) from canonical rows and publish what changed: each
    conversation whose ``is_unread``, ``unread_count``, ``archived`` or ``needs_you_message`` moved, and ``StreamInboxManager.unread`` /
    ``.unclassified`` iff a count moved.
    Cheap when nothing changed — no save, no broadcast. Mutation call sites should use
    :func:`touch` instead — this awaited form is for callers that need the fresh value."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.stream_inbox_manager import StreamInboxManager  # noqa: PLC0415

    async with _recompute_lock():
        manager = await StreamInboxManager.get_local()
        conversations, rows = await _load_rows()
        projection = project_unread(**rows)
        for conv in conversations:
            flag = projection.by_conversation[conv.id]
            count = projection.counts[conv.id]
            needing = projection.needing_you[conv.id]
            if _stamped(conv) == (flag, count, conv.is_archived(), needing):
                continue
            # Stamp a FRESH read, never the snapshot the count was taken from, and write these
            # fields only: another writer may archive, repoint or delete the row at any point
            # before this write, and saving a whole copy would undo the first two and resurrect the third.
            # ``get_one`` reads as a list does: a row that no longer loads is None, not an error that would end
            # the recount here every time.
            fresh = await Conversation.get_one({"id": conv.id})
            if fresh is None:
                continue
            archived = fresh.is_archived()
            if _stamped(fresh) == (flag, count, archived, needing):
                continue
            await fresh.save_fields(
                {"is_unread": flag, "unread_count": count, "archived": archived, "needs_you_message": needing}
            )
        waiting = len(_waiting_for_a_tag(rows))
        if (manager.unread, manager.unclassified) != (projection.total, waiting):
            logger.info(
                "[stream-inbox] unread %d -> %d, unclassified %d -> %d (%s)",
                manager.unread,
                projection.total,
                manager.unclassified,
                waiting,
                reason,
            )
            manager.unread, manager.unclassified = projection.total, waiting
            await manager.save(owner, notify=True)
        return manager


async def accept_mark_preview_read(
    invitation: "Invitation",
    *,
    conversation_id: Optional[str] = None,
    linked_fm_id: Optional[str] = None,
    owner: "TypeId | None" = None,
) -> None:
    """The invitation-accept read transition. Idempotent (repeat / 409 accepts).

    Marks the invitation's preview FlowMessage read ONLY when verified — the
    candidate must be ``kind=invitation`` AND reference ``invitation-<id>`` in
    its context entities. Never marks by ordering alone: if nothing verifies,
    mark nothing and let the next recompute repair the projection. Membership
    invitations have no preview — only the accepted flag applies.
    """
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage, FlowMessageKind  # noqa: PLC0415

    inv_ref = f"invitation-{invitation.id}"

    def _verified(fm) -> bool:
        if fm is None or fm.kind != FlowMessageKind.INVITATION:
            return False
        contexts = (getattr(fm, "shared_context_entities", None) or []) + (getattr(fm, "context_entities", None) or [])
        return any(inv_ref in str(c) for c in contexts)

    preview = None
    if linked_fm_id:
        candidate = await FlowMessage.get_by_id(linked_fm_id)
        if _verified(candidate):
            preview = candidate
    if preview is None and conversation_id:
        conv = await Conversation.get_by_id(conversation_id)
        refs = conv.message_refs() if conv is not None else []
        if refs:
            candidate = await FlowMessage.get_by_id(refs[0].id)
            if _verified(candidate):
                preview = candidate

    if preview is not None and not preview.is_read:
        preview.is_read = True
        await preview.save(owner, notify=True)
    elif preview is None and (linked_fm_id or conversation_id):
        logger.info(
            "[stream-inbox] accept %s: no verified preview (fm=%s conv=%s) — leaving read state untouched",
            invitation.id,
            linked_fm_id,
            conversation_id,
        )

    await invitation.resolve("accepted", owner)

    await recompute_unread(f"invitation-accept:{invitation.id}", owner)
