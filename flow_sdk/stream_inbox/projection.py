"""The stream inbox projection — ingested cloud records become stream inbox conversations.

``SourceItem`` is the CACHE of a mutable cloud object; ``FlowMessage`` is how it
is rendered in a conversation. This module is the one-way projection between
them, and nothing else in the system knows both halves.

**Identity is looked up, so everything is idempotent.**

    thread        resolved by (channel, thread_key)   — MessageThread.find_existing
    conversation  thread.conversation_id              — authoritative once born
    message       resolved by source_item_id          — the reference column

Ids are ordinary uuid4s, minted only on first sight; re-projecting the whole
corpus converges on the same rows by lookup, which is what lets the reconcile
sweep below be a blunt instrument. ``materialize_flow_message`` already upserts
on a pre-populated id.

**A projected FlowMessage is a REFERENCE row, not a copy.** It carries
membership (thread, conversation), attribution (sender, origin) and the
person's state (``is_read``); its ``text`` stays empty on disk and is hydrated
at read time from the SourceItem it references — so an item edit changes
nothing here, and there is no snapshot-refresh machinery to keep in step.

**Two lanes, and both are load-bearing.** The per-item lane is the steady
state. The reconcile lane exists because ``ingest_items`` emits item tags ONLY
in ``IngestMode.INCREMENTAL``, and ``IngestMode.for_run`` picks BACKFILL on the
first run or when a cycle carries more than ``STORM_CAP_PER_MINUTE`` (30)
items — so a first sync of a real mailbox announces *nothing*. The sweep also
deliberately ignores ``changed_ids``: the agent transport's worker writes
through ``flow record create``, a separate ``ingest_items`` call, so the
driver's own report is empty.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.contact_profile_spec import fold_address
from flow_sdk.schema.data_spec.message_sender_spec import MessageSender
from flow_sdk.sources.families import channel_class
from flow_sdk.sources.values.subject import normalize_subject
from flow_sdk.stream_inbox._locks import keyed_loop_lock, loop_lock, new_registry, single_flight
from flow_sdk.utils.serialization import iso_to_utc

if TYPE_CHECKING:
    import asyncio
    import weakref

    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.tags.envelope import FlowEvent

logger = logging.getLogger(__name__)

# Serializes thread CREATION (the resolve is double-checked outside it). The
# old derived id made concurrent item events converge on one row for free; a
# lookup-then-create races, and two events on a new thread would fork it.
_thread_locks = new_registry()


def _thread_lock():
    return loop_lock(_thread_locks)


async def find_thread(channel: str, key: str, owner, data_source_id: str):
    """The thread on this natural key, read-only: the source's own row, else the
    row a pre-account install wrote (`resolve_thread` adopts that one; a reader
    just answers from it)."""
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415

    thread = await MessageThread.find_existing(channel, key, owner, data_source_id)
    return thread if thread is not None else await MessageThread.find_unclaimed(channel, key, owner)


async def resolve_thread(
    channel: str,
    key: str,
    owner,
    *,
    data_source_id: str,
    title: str,
    conversation_id: str = "",
    timeout_seconds: Optional[int] = None,
    at: Optional[datetime] = None,
):
    """The thread for ``(owner, channel, key)`` read by ``data_source_id`` — found, adopted, or minted.

    Resolve-or-create, double-checked: a lookup does not absorb the race a derived id
    did — two concurrent events on a brand-new thread would each miss and fork it. The
    lock is taken only on a miss, so the ~100% common already-exists case never
    serializes on it.

    Between the lookup and the mint sits the migration: a thread written before
    ``owner`` or ``data_source_id`` existed has neither, and it must become THIS
    source's row rather than be forked by a fresh one — the conversation it points at
    is the one the user has been reading. Scoped to rows with no source and this owner
    (or none), never "any row on the key", so a second account mints its own thread.

    ``conversation_id`` ADOPTS an existing conversation at birth instead of
    minting one — a channel whose threads already exist locally as hub-mirrored
    rows (the help desk) hands it over so both writers converge on one row.

    ``timeout_seconds`` (the source's ``thread_timeout_seconds``) ends a thread that was quiet
    that long before ``at``: it stays as it is, and a new one is minted on the same key — a new
    conversation, on top of the driver's own split (a chat, a topic, a call). The key's newest
    thread is its current one (``MessageThread.find_existing``).

    The birth is decided under the database writer lock as well as this process's: a deployment's
    loop process projects the same messages as the app, and a check-then-mint that only this
    process serialized let both mint a thread for one key.
    """
    from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415

    thread = await MessageThread.find_existing(channel, key, owner, data_source_id)
    if thread is not None and not await timed_out(thread, timeout_seconds, at):
        return thread
    from flow_sdk.db import get_db_driver  # noqa: PLC0415

    retired, last = None, None
    async with _thread_lock(), get_db_driver().write_transaction():
        thread = await find_thread(channel, key, owner, data_source_id)
        last = await last_message_at(thread) if thread is not None and timeout_seconds and at is not None else None
        if thread is not None and quiet_past(last, timeout_seconds, at):
            retired = thread
            thread = None  # quiet past the timeout: it stays as it is, and the next thread begins
        if thread is not None:
            if not thread.owner or not thread.data_source_id:
                thread.owner = thread.owner or owner
                thread.data_source_id = data_source_id
                await thread.save(notify=False)
            return thread  # no retirement on this path: the thread found is current
        # Both ids are ordinary uuid4s, minted here at birth and looked up ever
        # after. `conversation_id` is authoritative from this moment: a merge
        # repoints it, which is the whole reason nothing re-derives it from the
        # key. A mail thread titles by subject. A chat message has none, and
        # falling back to the KEY put raw Slack ts digits in the stream inbox; the
        # root message's opening is what Slack itself titles a thread by.
        # Stamped at birth only, so it never churns.
        thread = MessageThread(
            id=mint_uuid(),
            channel=channel,
            thread_key=key,
            owner=owner,
            data_source_id=data_source_id,
            conversation_id=conversation_id or mint_uuid(),
            title=title,
            name=title,
        )
        await thread.save(notify=False)
    if retired is not None:
        # Outside the writer lock: the retired thread's conversation ended with its last message.
        await end_conversation(retired.conversation_id, last, notify=False)
    return thread


def quiet_past(last: Optional[datetime], timeout_seconds: Optional[int], at: datetime) -> bool:
    """THE thread-timeout rule: the thread's newest message (*last*) is more than the timeout before
    *at*. Also what the deployment page reads a thread as ended by."""
    return bool(timeout_seconds) and last is not None and at - last > timedelta(seconds=timeout_seconds)


async def timed_out(thread, timeout_seconds: Optional[int], at: Optional[datetime]) -> bool:
    """Whether *thread* was quiet longer than ``timeout_seconds`` before ``at``. A message older than
    the thread's newest (a backfill) never ends it. Judged on message time only: the thread row's
    own creation is ingest time, another clock (a backfilled message is older than its row)."""
    if not timeout_seconds or at is None:
        return False
    return quiet_past(await last_message_at(thread), timeout_seconds, at)


async def last_message_at(thread) -> Optional[datetime]:
    """The thread's newest message time — message time, never the row's ingest clock."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    rows = await FlowMessage.get_all(
        {"match": {"thread_id": str(thread.id)}, "order_by": {"sent_at": "desc"}, "limit": 1}
    )
    return iso_to_utc(rows[0].occurred_at) if rows else None


async def end_conversation(conversation_id: str, at: Optional[datetime] = None, *, notify: bool = True) -> None:
    """Mark a conversation ended at *at* (a call hung up, a chat retired by the timeout). Once. An open page is told,
    unless ``notify`` is off: a sweep that retires many."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    if not conversation_id:
        return
    async with Conversation.held(conversation_id) as conversation:
        if conversation is None or conversation.ended_at is not None:
            return
        conversation.ended_at = at or datetime.now(timezone.utc)
        await conversation.save(notify=notify)


def _follow_ending(conversation, item, *, new: bool) -> bool:
    """A message that ends its conversation (``MessageData.ends_conversation``: a merged or closed
    pull request) ends it at the message's time, once; a *new* later message that does not reopens it. A
    message older than the end (a backfill), or one that was here when it ended (our last words, read back
    by the provider's clock), leaves it as it is. Answers whether anything changed (the caller saves)."""
    data = getattr(item, "data", None)
    at = getattr(data, "sent_at", None) or (iso_to_utc(item.occurred_at) if item.occurred_at else None)
    if getattr(data, "ends_conversation", False):
        if conversation.ended_at is None:
            conversation.ended_at = at or datetime.now(timezone.utc)
            return True
    elif new and conversation.ended_at is not None and at is not None and at > iso_to_utc(conversation.ended_at):
        conversation.ended_at = None
        return True
    return False


def _follow_marks(conversation, item, source) -> bool:
    """The conversation wears the chips its newest message names (``MessageData.conversation_marks``);
    a message that names none (``None``) leaves them. Answers whether anything changed (the caller saves)."""
    named = getattr(_payload_of(item, source), "conversation_marks", None)
    if named is None or (marks := list(named)) == list(conversation.marks or ()):
        return False
    conversation.marks = marks
    return True


#: How many un-projected items one reconcile pass will catch up. A first Gmail
#: sync is a few hundred; this bounds the work per `sync.completed` without a
#: cursor, because the next sync's sweep picks up whatever is left.
RECONCILE_BATCH = 500


def thread_key_for(item, subject: str) -> str:
    """The item's grouping key: the driver's handle, else the subject."""
    native = (item.thread_key or "").strip()
    return native or normalize_subject(subject)


#: The ontology subtree this projection accepts. `SourceItem.kind` is what
#: separates a MESSAGE from a document: `content.message.email` and
#: `content.message.chat` belong in a stream inbox, `content.feed.item` (an RSS entry,
#: a Hacker News story) emphatically does not — it is an article, and projecting
#: it produced a 300-row stream inbox of news headlines the first time this ran.
MESSAGE_KIND_ROOT = "content.message"


def is_message(item) -> bool:
    """Whether an ingested record belongs in the stream inbox at all.

    Hierarchy match, not a prefix compare — `tag_is_within` is the shared
    dot-taxonomy owner and is lenient about case/whitespace, so an untrusted
    provider string can't slip through on formatting.
    """
    from flow_sdk.tags.grammar import tag_is_within  # noqa: PLC0415

    return tag_is_within(item.kind or "", MESSAGE_KIND_ROOT)


def _thread_title(item) -> str:
    """A chat thread's display title: the root message's opening line."""
    return opening_title(getattr(item, "body", "") or "")


def opening_title(body: str) -> str:
    """A thread's title from its root message: the opening line.

    First line only, bounded, ellipsized on a word where possible. Empty when
    there is no text — the caller then falls back. Channel and native threads
    title alike through here.
    """
    opening = (body or "").strip().splitlines()[0:1]
    text = opening[0].strip() if opening else ""
    if len(text) <= 60:
        return text
    cut = text[:60].rsplit(" ", 1)[0] or text[:60]
    return f"{cut}…"


def channel_of(source) -> str:
    """The user-facing channel for a DataSource.

    Falls back to ``provider`` for rows written before ``channel`` existed —
    wrong-looking for the agent transport (whose provider is literally
    ``"agent"``), but stable, which is what identity needs. Configure
    ``channel`` on the source to fix the badge and the thread key together.
    """
    from flow_sdk.builtin.data_source import channel_from_driver  # noqa: PLC0415

    stamped = (getattr(source, "channel", "") or "").strip()
    return stamped or channel_from_driver(source) or (getattr(source, "provider", "") or "").strip()


async def conversation_of(item, *, source=None) -> Optional[str]:
    """Project *item* and answer the id of the conversation it landed in, or ``None`` when it placed nowhere."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    placed = await project_source_item(item, source=source)
    message = await FlowMessage.get_by_id(placed[0]) if placed is not None else None
    return str(message.conversation_id) if message is not None and message.conversation_id else None


async def conversation_of_sent(source_id: str, outcome, *, source=None) -> Optional[str]:
    """Place the message a send just recorded (*outcome*) and answer its conversation's id, as ``conversation_of``."""
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

    if not outcome.external_id:
        return None
    item = await SourceItem.get_one({"data_source_id": source_id, "external_id": outcome.external_id})
    return await conversation_of(item, source=source) if item is not None else None


async def project_source_item(
    item,
    *,
    source=None,
    notify: bool = True,
    recount: bool = True,
    announce: bool = True,
    known_unplaced: bool = False,
    item_changed: bool = False,
) -> Optional[tuple[str, str]]:
    """Project one SourceItem into its conversation.

    Returns ``(flow_message_id, thread_id)``, or None when the item cannot be
    placed (no source, not a message) rather than raising — one bad record
    must not stall a sync. Idempotent: identity is resolved by lookup (thread
    by natural key, message by ``source_item_id``), so a second call converges
    on the same rows.

    ``recount=False`` defers the thread recount to the caller. A sweep sets it:
    recounting per item is quadratic in thread depth, because each recount
    reloads the whole thread.

    ``item_changed=True`` says the item itself was edited since it was placed (an
    ``.updated`` tag). The row's body is hydrated from the item at read time, so no
    stored field changes — the projection pushes the re-read row itself, or an open
    conversation keeps the old text until a reload.

    ``announce=False`` suppresses the projected tag. A sweep sets it when the
    batch itself would be a storm, for the reason `IngestMode` encodes one layer
    down: the caps are 30/min and raising them is not an option. Announcing each
    of a 500-item import would put 500 events into that cap — and on an agent
    mailbox each surviving one spends a real turn answering months-old mail.

    The announcement still fires from HERE rather than from a lane, because the
    two lanes race and either may do the write; the incremental lane calls this
    function whether or not the sweep got there first, and only the call that
    CREATED the row announces (``_place_message``), so the announcement lands
    exactly once without a lane having to know who won.
    """
    from flow_sdk.app.actions.materialize_flow_message import ensure_conversation_entity  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    if not is_message(item):
        return None  # a feed article is not stream inbox material — see MESSAGE_KIND_ROOT
    if source is None:
        source = await DataSource.get_one({"id": item.data_source_id})
    if source is None:
        logger.debug("[stream-inbox] item %s has no DataSource — skipped", item.id)
        return None

    if not (source.channel or "").strip():
        # The channel names the thread: load the driver, so ``channel_of`` answers what every other
        # process answers instead of the provider fallback (one email, two threads otherwise).
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

        await DataDriver.find(source.provider or "")
    channel = channel_of(source)
    subject = item.name or ""
    key = thread_key_for(item, subject)
    owner = await owner_of(source)

    # A placed message stays in the thread it was placed in: a re-projection never moves it into
    # the thread its key names NOW, which after a timeout is a newer one.
    existing_fm = None if known_unplaced else await _placed_message(item)
    if existing_fm is None and await _is_gone(item):
        return None
    thread = await _thread_of(existing_fm)
    # One hub message, several owners (a desk's two agents and its staff on one machine): the row is shared and
    # stays where it was placed; each other owner gets a thread of its own -- or only the first to place it would
    # ever be asked to answer.
    shared = _anothers(thread, owner)
    if shared:
        thread = None
    if thread is None:
        thread = await resolve_thread(
            channel,
            key,
            owner,
            data_source_id=str(source.id),
            title=subject or _thread_title(item) or key,
            conversation_id=str(getattr(item, "conversation_id", "") or ""),
            # Our own message (the agent's answer, a reply sent from here) answers the thread it is in,
            # however long the turn took: only the other side's message after a quiet spell ends one.
            timeout_seconds=None if item.sent_by_us else source.thread_timeout_seconds,
            at=iso_to_utc(item.occurred_at),
        )
    thread_id = str(thread.id)
    conversation_id = thread.conversation_id

    # Defensive reads end here: `item` and `source` are typed entities.

    await ensure_conversation_entity(
        conversation_id,
        parent_typeid=None,
        someone_typeid=None,
        title=thread.title or subject or key,
        owner=thread.owner,
    )
    ours = item.is_ours(source)
    async with Conversation.held(conversation_id) as conversation:
        if conversation is None:
            return None  # deleted while this message was being placed
        unroomed = conversation.room is None
        new = existing_fm is None
        if await _follow_message(conversation, item, source, thread, channel, subject, ours=ours, new=new):
            await conversation.save(notify=False)
    if unroomed and conversation.room is not None:  # asked once, when the room is first seen; the provider answers it
        room = await source.named_room(conversation.room)
        async with Conversation.held(conversation_id) as conversation:
            if conversation is not None and room != conversation.room:
                conversation.room = room
                await conversation.save(notify=False)

    sender, sender_name = await _sender_for(item, source, channel, ours=ours)
    # The message row is resolved by its reference column. FIRST placement
    # runs under the shared lock: two lanes (sync ingest + the projected-tag
    # handler) can otherwise both prove "no row" before either inserts — that
    # TOCTOU produced a duplicated message live (one item, two FlowMessages,
    # 0.4s apart). The already-placed path re-projects without the lock, so
    # the steady-state re-poll never serializes; `known_unplaced` (the
    # reconcile sweep's bulk proof) skips only the unlocked pre-check —
    # inside the lock the row is always re-asked, because any proof taken
    # before the lock is stale by definition.
    if shared:
        return str(existing_fm.id), thread_id
    if existing_fm is None:
        async with _thread_lock():
            existing_fm = await _placed_message(item)
            if existing_fm is None:
                # First placement stays UNDER the lock — the birth is the race.
                placed = await _place_message(
                    item,
                    source,
                    channel,
                    subject,
                    key,
                    thread,
                    thread_id,
                    conversation_id,
                    sender,
                    sender_name,
                    None,
                    notify=notify,
                    recount=recount,
                    announce=announce,
                    item_changed=False,
                )
        if existing_fm is None:
            # A removal deletes the item first and looks for its message after. So one of the two always sees the
            # other, in any process, when the item is asked about again once its message is written.
            if not await _is_gone(item):
                return placed
            await remove_projection_for_items([item.id], notify=notify)
            return None
        # Placed already: by the other lane just now, or long ago for a sweep that skipped the first look. Another
        # owner's row stays where it is.
        if _anothers(await _thread_of(existing_fm), owner):
            return str(existing_fm.id), thread_id
    # Already placed: idempotent re-projection, no lock needed.
    return await _place_message(
        item,
        source,
        channel,
        subject,
        key,
        thread,
        thread_id,
        conversation_id,
        sender,
        sender_name,
        existing_fm,
        notify=notify,
        recount=recount,
        announce=announce,
        item_changed=item_changed,
    )


async def _follow_message(
    conversation, item, source, thread, channel: str, subject: str, *, ours: bool, new: bool
) -> bool:
    """What *item* and its *source* say about the conversation it lands in. Answers whether anything changed
    (the caller saves)."""
    from flow_sdk.builtin.message_channel_routes import answered_by  # noqa: PLC0415

    # A born-`flowpad` conversation (a help desk ticket) takes the source's channel here;
    # a source channel is never overwritten (`Conversation.adopt_channel`).
    changed = _claims_conversation(source) and conversation.adopt_channel(
        channel, str(source.id), str(getattr(source, "provider", "") or "")
    )
    if _adopt_kind(source, conversation):
        changed = True
    if await _follow_subject(source, thread, conversation, subject):
        changed = True
    answered = answered_by(source) != "nobody"
    if str(conversation.channel_source_id or "") == str(source.id) and conversation.channel_answered is not answered:
        conversation.channel_answered = answered
        changed = True
    if stamp_conversation(conversation, item, ours=ours):
        changed = True
    if _follow_ending(conversation, item, new=new):
        changed = True
    if _follow_marks(conversation, item, source):
        changed = True
    return changed


def _anothers(thread, owner) -> bool:
    """Whether a placed row's *thread* belongs to an owner other than *owner*."""
    return thread is not None and str(thread.owner or "") != str(owner or "")


def _claims_conversation(source) -> bool:
    """Whether the source's channel becomes its conversation's own (``MessageSource.native_conversations``)."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    driver = DataDriver.loaded(str(getattr(source, "provider", "") or ""))
    return not getattr(getattr(driver, "cls", None), "native_conversations", False)


def _adopt_kind(source, conversation) -> bool:
    """Give the conversation the kind the source's threads are (``conversation_kind``), so a help-desk
    ticket that only ever arrived through its source is still a ticket. A ticket is the hub's own
    conversation (its id is the hub's), so it is marked ``remote`` too: left as a local row it reads as
    written on this machine, the viewer is taken for the person who asked, and a staff member is offered
    no pickup. Answers whether it changed."""
    from flow_sdk.builtin.conversation import ConversationKind  # noqa: PLC0415
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    driver = DataDriver.loaded(str(getattr(source, "provider", "") or ""))
    channel = channel_class(driver.cls if driver is not None else None)
    kind = channel.conversation_kind if channel is not None else None
    if not kind:
        return False
    changed = conversation.kind != kind
    conversation.kind = kind
    if kind == ConversationKind.HELPDESK.value and not conversation.remote:
        conversation.remote = True
        changed = True
    return changed


async def _follow_subject(source, thread, conversation, subject: str) -> bool:
    """A channel whose threads are named by what they are about (``subject_tracks_item``: a task's
    thread is named by the task) retitles the thread — and its conversation, unless a person renamed it —
    when the subject moves. Answers whether the conversation changed (the caller saves it)."""
    if not subject or subject == (thread.title or ""):
        return False
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    driver = DataDriver.loaded(str(getattr(source, "provider", "") or ""))
    channel = channel_class(driver.cls if driver is not None else None)
    if channel is None or not channel.subject_tracks_item:
        return False
    previous = thread.title or ""
    thread.title = thread.name = subject
    await thread.save(notify=False)
    if (conversation.title or "") not in ("", previous):
        return False  # a person's own name for the conversation wins
    conversation.title = subject
    return True


def stamp_conversation(conversation, item, *, ours: bool) -> bool:
    """What a message tells its conversation about itself: when it began, and who it is with.

    ``started_at`` is the first message's time (message time, not ingest). ``address`` is who the
    conversation is with as the channel addresses them: each other side's sender joins it; a message
    WE wrote first names them through its recipients — so a conversation we started can be continued.
    A message posted in a room (``room_of``: a group) names the room instead — never the member who wrote:
    the room is ``conversation.room``, and its ``participants`` are the people who wrote there.
    Answers whether anything changed (the caller saves)."""
    from email.utils import getaddresses  # noqa: PLC0415

    changed = False
    when = iso_to_utc(item.occurred_at) if item.occurred_at else None
    if when is not None and (conversation.started_at is None or when < conversation.started_at):
        conversation.started_at, changed = when, True
    room = _room_of(item)
    if room:
        who = [(room, "")]
        if conversation.room is None:
            from flow_sdk.schema.data_spec.chat_room_spec import ChatRoom  # noqa: PLC0415

            conversation.room, changed = ChatRoom(channel=conversation.channel, address=room), True
            # A conversation stamped before rooms listed its room as a person: it is the room now.
            conversation.participants = [p for p in conversation.participants if _fold(p.address) != _fold(room)]
    elif not ours:
        address = str(item.author_external_id or "").strip()
        who = [(address, display_name_of(item.author_display or "", ""))] if address else []
    elif not conversation.address:
        who = [(addr, name) for name, addr in getaddresses(list(item.recipients or [])) if addr]
    else:
        who = []
    known = {_fold(a) for a in conversation.address or []}
    joined = [(w, name) for w, name in who if _fold(w) not in known]
    if joined:
        conversation.address, changed = [*(conversation.address or []), *(w for w, _name in joined)], True
    # Who is drawn on the participants line: the people the conversation is with — in a room, those who wrote there.
    writer = str(item.author_external_id or "").strip()
    people = joined if not room else [] if ours or not writer else [(writer, display_name_of(item.author_display or "", ""))]
    drawn = {_fold(p.address) for p in conversation.participants}
    people = [(w, name) for w, name in people if _fold(w) not in drawn]
    if people:
        from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile  # noqa: PLC0415

        conversation.participants = [*conversation.participants, *(
            ContactProfile(channel=conversation.channel, address=w, name=name.strip() or None) for w, name in people)]
        changed = True
    return changed


def _channel_of(item):
    """The message channel class ``item`` came in by, or None."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    driver = DataDriver.loaded(str(getattr(item, "provider", "") or ""))
    return channel_class(driver.cls if driver is not None else None)


def _room_of(item) -> str:
    """The room ``item`` was posted in, as its channel addresses it (the driver says), or ``""``."""
    channel = _channel_of(item)
    return str(channel.room_of(item) or "").strip() if channel is not None else ""


def _origins(item, source, channel: str, key: str):
    """The two halves of a projected message's provenance. `origin` travels
    with the message (the channel chip, "open in Gmail") and is the row's own
    origin; `origin_local` is PRIVATE and carries the row ids that only resolve
    here."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.fs_store.origin.cloud_origin import CloudOriginLocal  # noqa: PLC0415

    # The connector's link when it gives one; otherwise the channel's own address
    # formula (the channel's source class says it), so "Open in Gmail" works for records
    # whose provider never supplied a URL. None when neither has one.
    channel_type = None if item.permalink else DataDriver.loaded(channel)
    url = item.permalink or (channel_type.permalink(item.external_id or "", key) if channel_type else "") or None
    origin = _origin_of(item, source).model_copy(update={"url": url})
    origin_local = CloudOriginLocal(data_source_id=item.data_source_id or "", source_item_id=item.id or "")
    return origin, origin_local


def _origin_of(item, source):
    """The row's origin — lifted on read for a row the cutover migration has not reached."""
    from flow_sdk.ingest.envelope_lift import origin_of  # noqa: PLC0415

    return getattr(item, "origin", None) or origin_of(source, item)


def _payload_of(item, source):
    """The row's typed payload — lifted on read for a row the cutover migration has not reached."""
    from flow_sdk.ingest.envelope_lift import data_of  # noqa: PLC0415

    return getattr(item, "data", None) or data_of(source, item, _origin_of(item, source))


def _refs_of(item, source) -> list:
    """The entities a message says it is about (``MessageData.refs``), as TypeIds — its shared context."""
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    out = []
    for ref in getattr(_payload_of(item, source), "refs", None) or ():
        try:
            out.append(TypeId(str(ref)))
        except ValueError:
            logger.debug("[stream-inbox] %s names a ref that is not a TypeId: %r", item.id, ref)
    return out


def _envelope_of(item, source):
    """The header a message-shaped payload carries, or None for anything else."""
    from flow_sdk.builtin.flow_message import MessageEnvelope  # noqa: PLC0415
    from flow_sdk.sources.values.items import MessageData  # noqa: PLC0415

    data = _payload_of(item, source)
    if not isinstance(data, MessageData):
        return None
    return MessageEnvelope(
        subject=getattr(data, "subject", None), sender=data.sender, recipients=data.recipients, sent_at=data.sent_at
    )


def _mark_of(item, source):
    """What a message-shaped payload says it did (``MessageData.mark``), or None."""
    return getattr(_payload_of(item, source), "mark", None)


async def _thread_of(message):
    """The thread a placed message is in, or None (not placed, or placed before threads)."""
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415

    thread_id = str(getattr(message, "thread_id", "") or "") if message is not None else ""
    return await MessageThread.get_one({"id": thread_id}) if thread_id else None


async def _is_gone(item) -> bool:
    """Whether the item was removed since the caller read it (mail deleted in its mailbox)."""
    return not await type(item).get_all_rows((), [str(item.id)])


async def _placed_message(item):
    """The row this item already landed on, if any. A record carrying a
    `message_id` hint can only ever be on the row of that id — `_place_message`
    mints with it, and the hub mirror may have written it first — so that is
    the one query; anything else is found by its reference column. Either way
    the caller re-projects onto it; a mirrored row is CLAIMED below
    (`_place_message` heals the projection-owned fields it lacks)."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    hinted = str(getattr(item, "message_id", "") or "")
    return await FlowMessage.get_one({"id": hinted} if hinted else {"source_item_id": str(item.id)})


def message_file_path(fm_id: str, rel: str) -> Path:
    """Where a message row keeps one of its FILE attachments (``data/<name>``) on disk."""
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
    from flow_sdk.storage import get_entity_embedded_storage  # noqa: PLC0415

    storage = get_entity_embedded_storage(TypeId(f"flow_message{TypeId.TYPEID_DELIMITER}{fm_id}"))
    return Path(storage.get_storage_path(rel))


def _message_files(item, fm_id: str, *, have: Optional[list] = None) -> list:
    """The files a channel message carried, as the message row's FILE attachments — the bytes the
    runtime staged, hard-linked into the row's own storage (``data/<name>``) so they are served the
    way a native chat file is. A file whose bytes never came keeps its attachment with nothing on
    disk: a surface shows it as not downloaded rather than pretending it never existed. ``have`` is
    the row's current FILE list: when it already names these files, nothing on disk is touched."""
    from flow_sdk.builtin.flow_message import FILE_VFS_PREFIX, Attachment, AttachmentType  # noqa: PLC0415
    from flow_sdk.ingest.driver_runtime import link_or_copy  # noqa: PLC0415
    from flow_sdk.sources.files import safe_name  # noqa: PLC0415
    from flow_sdk.sources.values.items import MessageFileData  # noqa: PLC0415

    files = [
        f.data
        for f in (getattr(getattr(item, "data", None), "attachments", None) or ())
        if isinstance(f.data, MessageFileData)
    ]
    names, used = [], set()
    for f in files:
        name = safe_name(f.name or (Path(f.path).name if f.path else None))
        stem, dot, ext = name.rpartition(".")
        n = 1
        while name in used:
            n += 1
            name = f"{stem} ({n}).{ext}" if dot else f"{ext} ({n})"
        used.add(name)
        names.append(f"{FILE_VFS_PREFIX}{name}")
    if have is not None and names == have:
        return [Attachment(attachment_type=AttachmentType.FILE, data=rel) for rel in names]
    for f, rel in zip(files, names):
        if f.path and Path(f.path).is_file():
            link_or_copy(Path(f.path), message_file_path(fm_id, rel))
    return [Attachment(attachment_type=AttachmentType.FILE, data=rel) for rel in names]


async def _mentions_of(item, source) -> list[str]:
    """Who a room's message tags, as ``FlowMessage.mentions`` names people: us, or nobody we can name."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    if not _room_of(item):
        return []
    body, tag_of = _fold(item.body), _channel_of(item).tag_of
    if not any(re.search(re.escape(_fold(tag_of(name))) + r"(?!\w)", body) for name in self_addresses(source)):
        return []
    local = await User.get_local()
    return [str(local.id)] if local is not None else []


async def _write_new_message(
    payload: dict, conversation_id: str, *, bundle_ts: Optional[str], notify: bool, classify_message: bool
) -> Optional[FlowMessage]:
    """``materialize_flow_message`` for a row that does not exist yet, in ONE write transaction: its message, edge,
    pointer and conversation counts are otherwise a transaction each, and a burst of arrivals queues them all on the
    writer lock. None when the conversation was deleted meanwhile.

    Only for a payload whose write awaits no network and no record guard beyond the conversation's. That one is taken
    BEFORE the writer, the order every save uses: the other way round, a save of the conversation holding the guard and
    this write would wait for each other. What the write announces is said once it is committed: a listener reads the
    row back, and its task would inherit this session."""
    from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415
    from flow_sdk.fs_store.operations.conversation import message_pointers, write_pointers  # noqa: PLC0415
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

    placed: Optional[FlowMessage] = None
    committed = False

    async def announce() -> None:
        if notify and placed is not None:
            await _announce_new_message(placed)

    async with Conversation.held(conversation_id) as conversation:
        if conversation is None:
            return None
        driver = get_db_driver()
        try:
            async with driver.write_transaction():
                # Queued first, so a client hears of the message before the saves below that count it.
                await driver.after_commit(announce)
                placed = await materialize_flow_message(
                    payload,
                    conversation_id,
                    someone_typeid=None,
                    bundle_ts=bundle_ts,
                    notify=False,
                    classify_message=classify_message,
                )
            committed = True
        finally:
            if not committed:  # the pointer is a line in a file: a rollback does not take it back
                rec = FSRecord(type=RecordType.CONVERSATION, id=conversation_id)
                write_pointers(rec, [p for p in message_pointers(rec) if p.id != payload["id"]])
    return placed


async def _announce_new_message(message: FlowMessage) -> None:
    """What ``materialize_flow_message`` announces of a new message, in its order: the message, then its conversation."""
    from flow_sdk.api.api_types.messages import DataOpMessage, OperationType  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.core.network.resource_tracker import handle_entity_op  # noqa: PLC0415

    await handle_entity_op(DataOpMessage(data=message, op=OperationType.CREATE, to_entity=message.typeid))
    conversation = await Conversation.get_one({"id": message.conversation_id})
    if conversation is not None:
        await conversation.emit_child_op(message, OperationType.CHILD_CREATED)
        await conversation.notify_updated()


async def _place_message(
    item,
    source,
    channel,
    subject,
    key,
    thread,
    thread_id,
    conversation_id,
    sender,
    sender_name,
    existing_fm,
    *,
    notify,
    recount,
    announce,
    item_changed,
):
    """Write the message row + pointers for one resolved message.

    Split from ``project_source_item`` so first placement can run under the
    dedupe lock, and THE convergence point for ``sent_at``: an existing row
    whose stamp differs from the item's ``occurred_at`` is corrected here,
    because ``materialize_flow_message`` deliberately no-op-upserts an
    existing local row and the payload alone would never reach it. The
    projection is the one writer of ``sent_at``; nothing else may touch it.
    """
    from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
    from flow_sdk.utils.serialization import iso_to_utc  # noqa: PLC0415

    # A BIRTH, not a write, and the announcement below keys off it. Both lanes
    # (the reconcile sweep and the `.created` handler) reach here for the same
    # item, and whichever loses finds the row and re-projects — announcing on
    # every pass put two `projected` events on the bus per message, and an agent
    # mailbox answered each one. This is the lane-neutral "I placed it" fact, so
    # the announcement lands exactly once without either lane knowing who won.
    first_placement = existing_fm is None
    envelope = _envelope_of(item, source)
    mentions = await _mentions_of(item, source)
    dirty = False
    if existing_fm is not None:
        fm_id = str(existing_fm.id)
        want = iso_to_utc(item.occurred_at) if item.occurred_at else None
        have = iso_to_utc(existing_fm.sent_at) if existing_fm.sent_at else None
        if want is not None and have != want:
            existing_fm.sent_at = want
            dirty = True
        # CLAIM: a row the hub mirror wrote first (or refreshed since) carries
        # none of the projection-owned fields — no source reference, no origin,
        # no thread. The projection is the one writer of those, so it stamps
        # them here; without this the composer never sees a channel to reply
        # through and the row re-projects on every pass.
        if str(existing_fm.source_item_id or "") != str(item.id):
            existing_fm.source_item_id = str(item.id)
            dirty = True
        if existing_fm.thread_id != thread_id:
            existing_fm.thread_id = thread_id
            dirty = True
        # The typed author is projection-owned too: the hub's copy of an agent's reply
        # names the authenticated person, and only this machine knows it was the agent.
        if existing_fm.sender != sender:
            existing_fm.sender, existing_fm.sender_id = sender, sender.wire_id
            dirty = True
        if existing_fm.origin is None:
            existing_fm.origin, existing_fm.origin_local = _origins(item, source, channel, key)
            dirty = True
        if existing_fm.envelope != envelope:
            existing_fm.envelope = envelope
            dirty = True
        if existing_fm.mark != (mark := _mark_of(item, source)):
            existing_fm.mark = mark
            dirty = True
        # Files and reactions are projection-owned: a row placed before either arrived heals here.
        have = [a.data for a in (existing_fm.attachment or []) if a.attachment_type == "file"]
        files = _message_files(item, fm_id, have=have)
        if files and [a.data for a in files] != have:
            existing_fm.attachment = [a for a in (existing_fm.attachment or []) if a.attachment_type != "file"] + files
            dirty = True
        if list(existing_fm.reactions or []) != list(getattr(item, "reactions", None) or []):
            existing_fm.reactions = list(getattr(item, "reactions", None) or [])
            dirty = True
        if existing_fm.rsvp != (rsvp := str(getattr(item, "rsvp", "") or "")):
            existing_fm.rsvp = rsvp
            dirty = True
        if mentions and list(existing_fm.mentions or []) != mentions:
            existing_fm.mentions = mentions
            dirty = True
        # What the message is about is projection-owned too: a row placed before its item named it heals.
        refs = _refs_of(item, source)
        if refs and [str(r) for r in (existing_fm.shared_context_entities or [])] != [str(r) for r in refs]:
            existing_fm.shared_context_entities = refs
            dirty = True
        if dirty:
            try:
                await existing_fm.save(notify=False)
            except Exception:  # noqa: BLE001 — healing must not break placement
                logger.exception("[stream-inbox] projection heal failed for %s", fm_id)
    else:
        # A record that names the hub's own message id lands on it, so the
        # mirror's later copy of the same message updates this row.
        fm_id = str(getattr(item, "message_id", "") or "") or mint_uuid()
    from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

    origin, origin_local = _origins(item, source, channel, key)
    payload: dict[str, Any] = {
        "id": fm_id,
        # The HYDRATED body: the in-memory row (and therefore every live emit
        # made from it) carries what a reader sees, while `FlowMessage.save()`
        # blanks `text` around persistence — the STORED row stays a reference.
        "text": item.body or subject,
        "source_item_id": str(item.id),
        # EVENT time — the projection is the one writer of this field. Present
        # on every (re)projection, so a legacy row heals the moment anything
        # re-projects its item (a sync's reconcile sweep, an .updated tag, a
        # replay): reindex fixes the data "as is", by design.
        "sent_at": item.occurred_at or None,
        "sender": sender.model_dump(mode="json"),
        "sender_id": sender.wire_id,
        "sender_name": sender_name,
        "thread_id": thread_id,
        "origin": origin.model_dump(),
        "origin_local": origin_local.model_dump(),
        "envelope": envelope.model_dump(mode="json") if envelope else None,
        "mark": m.model_dump(mode="json") if (m := _mark_of(item, source)) else None,
        "attachment": [a.model_dump(mode="json") for a in _message_files(item, fm_id)],
        "reactions": [r.model_dump(mode="json") for r in (getattr(item, "reactions", None) or [])],
        "rsvp": str(getattr(item, "rsvp", "") or ""),
        # Born as the provider has it (``stream_inbox.reads``); an existing message keeps its own.
        "is_read": bool(getattr(item, "read", False)),
    }
    if mentions:
        payload["mentions"] = mentions
    if refs := _refs_of(item, source):
        payload["shared_context_entities"] = [str(r) for r in refs]
    # A hub message's typed metadata (a ticket event's) rides along, so the row is derived the way the mirror's is.
    if isinstance(raw := getattr(item, "raw", None), dict) and isinstance(raw.get("metadata"), dict):
        payload["metadata"] = raw["metadata"]
    if item.reply_to_external_id:
        # Two lookups, no derivation: the parent item by its natural key, then
        # its message row by the reference column. A parent that has not
        # arrived — or arrived but is not yet projected — yields no
        # `reply_to_id` here; `_heal_replies_to` links it when the parent lands.
        own = _origin_of(item, source)
        parent = await SourceItem.find_existing(
            item.data_source_id, own.model_copy(update={"key": item.reply_to_external_id, "url": None})
        )
        if parent is not None:
            parent_fm = await FlowMessage.get_one({"source_item_id": str(parent.id)})
            if parent_fm is not None:
                payload["reply_to_id"] = str(parent_fm.id)

    # `bundle_ts` becomes the conversation pointer's timestamp, which is what
    # orders the feed — so a backfill lands in message time, not arrival order.
    # One transaction for a new message, except where its write could wait on something while holding the writer: the hub
    # mirror may be saving a hub message's id right now, under its guard; enrolling an agent's mail may ask the hub for
    # the mailbox's allowlist.
    if first_placement and not getattr(item, "message_id", None) and not is_agent_owner(thread.owner):
        placed = await _write_new_message(
            payload, conversation_id, bundle_ts=(item.occurred_at or None), notify=notify, classify_message=announce
        )
        if placed is None:
            return None
    else:
        placed = await materialize_flow_message(
            payload,
            conversation_id,
            someone_typeid=None,
            bundle_ts=(item.occurred_at or None),
            notify=notify,
            classify_message=announce and first_placement,
        )
    if notify and not first_placement and (dirty or item_changed):
        # `materialize_flow_message` leaves an existing local row untouched and
        # silent, and the heal above saved silently: push the re-read (hydrated) row.
        fresh = await FlowMessage.get_one({"id": fm_id})
        if fresh is not None:
            await fresh.notify_updated()
    if first_placement and item.external_id:
        await _heal_replies_to(item, fm_id, notify=notify)
    if recount:
        await recompute_thread_projection(thread_id, thread=thread, notify=notify)
    from flow_sdk.stream_inbox.trust import held  # noqa: PLC0415

    if announce and first_placement and not held(placed):   # a held message is announced on its release
        from flow_sdk.stream_inbox.stream_inbox_on_tag import emit_projected_tag  # noqa: PLC0415

        emit_projected_tag(item)
    return fm_id, thread_id


async def _heal_replies_to(item, fm_id: str, *, notify: bool) -> None:
    """Link the replies that were projected BEFORE this message (it arrived late — a backfill
    page out of order, a webhook that beat the poll) to it: the quote their projection could not
    resolve then. Starts from the replies' items — on this source, answering this message — so
    the usual case (nothing answered it yet) is one query and no message is read."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    replies = await SourceItem.get_all(
        {"match": {"data_source_id": item.data_source_id, "reply_to_external_id": item.external_id}}
    )
    if not replies:
        return
    unlinked = await FlowMessage.get_all(
        QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["source_item_id", [str(r.id) for r in replies]]))
    )
    for fm in unlinked:
        if not fm.reply_to_id and fm.id != fm_id:
            fm.reply_to_id = fm_id
            await fm.save(notify=notify)


def self_addresses(source) -> set[str]:
    """Every address that means "me" on this source, casefolded.

    `account_identities` is the field for it; `account_key` is included only
    because it is what a source configured before that field existed had —
    for a mailbox it is often the address anyway.
    """
    values = list(getattr(source, "account_identities", None) or [])
    values.append(str(getattr(source, "account_key", "") or ""))
    return {_fold(v) for v in values if v and v.strip()}


def _fold(value: str) -> str:
    """Compare-form for an address or handle.

    `normalize_email` is the documented funnel for every email entering the
    system ("strip + lowercase"), so use it — a parallel `casefold()` here
    would diverge on non-ASCII (`ß` → `ss`) and silently fail to recognise our
    own mail, which is the exact failure `_sender_for` exists to prevent. Non-
    email handles (a Slack user id) fall through its passthrough unchanged.
    """
    return fold_address(value)


def display_name_of(raw: str, address: str) -> str:
    """A human name from whatever the provider handed us.

    Providers are inconsistent here: some give `"Ada Lovelace" <ada@x.io>`,
    some a bare name, some the address twice. `parseaddr` is the stdlib's
    RFC 5322 reader — it unescapes quoted names and tolerates trailing junk
    (`"Ada" <a@x.io> (via list)`), both of which a hand-rolled split gets
    wrong. Falls back to the address so a byline is never empty.
    """
    from email.utils import parseaddr  # noqa: PLC0415

    text = (raw or "").strip()
    name = parseaddr(text)[0].strip() if text else ""
    return name or text or address


async def _sender_for(item, source, channel: str, *, ours: Optional[bool] = None) -> tuple[MessageSender, str]:
    """``(sender, sender_name)`` — who wrote this item, typed, and what to call them.

    Load-bearing, not cosmetic. The unread rule gates on the sender
    (``stream_inbox.conversation_unread_count``), so an item WE authored — every
    message in a Sent folder, and every reply we send — would otherwise count as
    unread mail from a stranger. Our own address is the local user; on an agent's
    own source it is that Agent; anyone else is EXTERNAL on this channel.
    """
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    address = (item.author_external_id or "").strip()
    display = display_name_of(item.author_display or "", address)
    if item.is_ours(source) if ours is None else ours:
        # An AGENT's mailbox is not the user's. Attributing its sent copies to
        # the human would put words in their mouth — the owner would appear to
        # have written replies they never saw. Same reasoning as
        # `ConversationKind.HELPDESK`, where a reply carries one non-human
        # identity rather than the individual who happened to send it.
        agent_sender = await _agent_sender_for(source)
        if agent_sender:
            # The host that tells the agent from a person also says what it is called there (a desk's "X's assistant").
            channel = channel_class(getattr(DataDriver.loaded(str(source.provider or "")), "cls", None))
            named = display if channel is not None and channel.speaks_as_agent and item.author_display else ""
            return agent_sender[0], named or agent_sender[1] or display or "Agent"
        local = await User.get_local()
        if local and local.id:
            return MessageSender.user(str(local.id)), display or "You"
    return MessageSender.external(channel, address), display or channel


def agent_id_of(source) -> str:
    """The agent whose mailbox this source is, or ``""``.

    `config.agent_id` is the cloud-mailbox driver's one load-bearing key — the
    address is allocated and may change, the agent id cannot — so every reader
    of it comes here rather than re-spelling the lookup. `config` really is an
    untyped dict, which is why the defensive read is justified here and nowhere
    else in this file.

    An agent-owned source answers the same question without that key: a channel
    is not allocated to an agent, it is OWNED by one (``create_source(owner=agent)``),
    and that is the ``owner``. Reading it here is what lets one rule serve
    both — otherwise every reader (the turn, the attribution, the outbound
    persona) would have to learn a second spelling of "whose agent is this".
    Config still wins, so a mailbox row is untouched.
    """
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    configured = str((getattr(source, "config", None) or {}).get("agent_id") or "").strip()
    if configured:
        return configured
    owner = getattr(source, "owner", None)
    if owner is not None and getattr(owner, "type", None) == EntityType.AGENT.value:
        return str(getattr(owner, "id", "") or "").strip()
    return ""


async def default_owner() -> "TypeId | None":
    """The owner a row gets when nothing said otherwise: the local user.

    ``None`` only on an instance that has not bootstrapped its local user row
    yet — callers treat that as "unowned", never as "owned by nobody".
    """
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    local = await User.get_local()
    if local is None or not local.id:
        return None
    return TypeId(type=EntityType.USER.value, id=str(local.id))


async def owner_of(entity, *, local_owner: "TypeId | None" = None) -> "TypeId | None":
    """Whose row this is — THE reader of ownership, for every caller.

    Precedence is the migration in one place: an explicit ``owner`` wins; a
    legacy source that only carries ``config.agent_id`` is that agent's; and
    anything else is the local user's. A caller checking several rows can pass
    the local owner it already resolved. Because every reader comes here,
    correctness never depends on the backfill having run — a row written
    before ``owner`` existed answers exactly as it will after.
    """
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    explicit = getattr(entity, "owner", None)
    if explicit:
        return explicit if isinstance(explicit, TypeId) else TypeId(str(explicit))
    agent_id = agent_id_of(entity)
    if agent_id:
        return TypeId(type=EntityType.AGENT.value, id=agent_id)
    return local_owner if local_owner is not None else await default_owner()


def is_agent_owner(owner) -> bool:
    """Whether an owner typeid names an Agent (vs a user)."""
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    return owner is not None and str(getattr(owner, "type", "")) == EntityType.AGENT.value


async def owning_agent(entity):
    """The Agent that owns ``entity``, or None when its owner is a user."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

    owner = await owner_of(entity)
    return await Agent.get_by_id(owner.id) if is_agent_owner(owner) else None


def is_self_address(source, address: str) -> bool:
    """Is this address one of OUR account's on that source?

    The one place the folding rule is applied. `self_addresses` is public but
    `_fold` is not, and a second caller reaching for the private half is how the
    normalization funnel starts to diverge.
    """
    folded = (address or "").strip()
    return bool(folded) and _fold(folded) in self_addresses(source)


async def _agent_sender_for(source) -> "tuple[MessageSender, str] | None":
    """``(sender, display)`` when this source is an agent's own mailbox."""
    owner = await owner_of(source)
    if not is_agent_owner(owner):
        return None
    agent_id = owner.id
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

    agent = await Agent.get_by_id(agent_id)
    return MessageSender.agent(agent_id), str(getattr(agent, "name", "") or "")


async def recompute_thread_projection(thread_id: str, *, thread=None, notify: bool = True) -> None:
    """Recount a thread from its messages and publish iff something changed.

    The count lives here rather than on each message because the conversation
    view fetches a bounded window (``CONVERSATION_MESSAGES_WINDOW``, 500) with
    no pagination — a client-side count is silently wrong for a real mailbox,
    and the packed row needs the count without loading the thread.
    """
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415
    from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryOp  # noqa: PLC0415

    if thread is None:
        thread = await MessageThread.get_one({"id": thread_id})
    if thread is None:
        return
    # The ids, counted in SQL: building every message of the thread to count it froze the loop
    # on each placed message (FLOWPAD-2438).
    in_thread = ExpressionNode(op=QueryOp.EQ, operands=["thread_id", thread_id])
    count = len(await get_db_driver().field_values([FlowMessage.get_type()], "id", in_thread))
    if not count or thread.message_count == count:
        return  # idempotent early-out — no save, no broadcast
    thread._set_projection("message_count", count, PROJECTION_SENTINEL)
    await thread.save(notify=notify)


#: Item beside another owner's message (``_placed_beside``) → that message's last change when a sweep of this
#: process projected the item.
_swept_beside: dict[str, datetime] = {}


async def _placed_beside(items, source) -> dict[str, datetime]:
    """The *items* that are placed although no message references them, each with its message's last change.

    One hub message read for two owners has ONE row, which stays where its first owner placed it
    (``_anothers``). The other owner's item is placed once that owner has a thread of its own, and nothing
    on the row says so: without this, every sweep re-projects the item and reports it as new.
    """
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryOp  # noqa: PLC0415

    hinted = [(str(i.id), str(i.message_id), thread_key_for(i, i.name or "")) for i in items if i.message_id]
    if not hinted:
        return {}
    owner = str(await owner_of(source) or "")
    rows = await FlowMessage.get_all_rows(["thread_id"], [message for _, message, _ in hinted])
    messages = {row["id"]: row for row in rows if row["thread_id"]}
    threads = await MessageThread.get_all_rows(["owner"], sorted({row["thread_id"] for row in messages.values()}))
    anothers = {row["id"] for row in threads if (row["owner"] or "") != owner}
    beside = [
        (item, messages[message]["updated_date"], key)
        for item, message, key in hinted
        if message in messages and messages[message]["thread_id"] in anothers
    ]
    if not beside:
        return {}
    match = ExpressionNode(
        op=QueryOp.AND,
        operands=[
            ExpressionNode(op=QueryOp.EQ, operands=["channel", channel_of(source)]),
            ExpressionNode(op=QueryOp.EQ, operands=["owner", owner]),
            ExpressionNode(op=QueryOp.EQ, operands=["data_source_id", str(source.id)]),
            ExpressionNode(op=QueryOp.IN, operands=["thread_key", sorted({key for *_, key in beside})]),
        ],
    )
    own = await get_db_driver().field_values([MessageThread.get_type()], "thread_key", match)
    return {item: changed for item, changed, key in beside if key in own}


async def reconcile_source(data_source_id: str, *, limit: int = RECONCILE_BATCH) -> int:
    """Project every SourceItem of one source that has no message yet.

    The catch-up lane. Cheap because a projected message carries its
    ``source_item_id``: "has this been projected?" is one bulk IN query over
    the indexed reference column, not a join or a per-item probe.
    """
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    source = await DataSource.get_one({"id": data_source_id})
    if source is None:
        return 0
    # The kind gate belongs in the QUERY, not after it: a source that mixes
    # articles with mail would otherwise spend the whole `limit` budget on rows
    # it then drops, and re-fetch the same ones on every sweep forever.
    items = await SourceItem.get_all(
        QueryFilter(
            match=ExpressionNode(
                op=QueryOp.AND,
                operands=[
                    ExpressionNode(op=QueryOp.EQ, operands=["data_source_id", data_source_id]),
                    ExpressionNode(op=QueryOp.LIKE, operands=["kind", f"{MESSAGE_KIND_ROOT}.%"]),
                ],
            ),
            limit=limit,
            order_by={"occurred_at": "asc"},
        )
    )
    if not items:
        return 0
    # The placement check reads two stored fields in SQL, never a message: building every placed
    # message of the batch froze the loop on each sweep (FLOWPAD-2438).
    driver = get_db_driver()
    of_batch = ExpressionNode(op=QueryOp.IN, operands=["source_item_id", [str(i.id) for i in items]])
    placed = {str(v) for v in await driver.field_values([FlowMessage.get_type()], "source_item_id", of_batch)}
    # Placed but missing EVENT time — legacy rows from before ``sent_at``
    # existed (or a drifted stamp cleared by hand). Re-projecting them runs
    # the convergent heal, which is what makes a plain reindex fix mis-dated
    # data "as is" — no bespoke migration, this sweep runs after every sync.
    no_sent_at = ExpressionNode(op=QueryOp.IS_NULL, operands=["sent_at"])
    unstamped_batch = ExpressionNode(op=QueryOp.AND, operands=[of_batch, no_sent_at])
    unstamped = {
        str(v) for v in await driver.field_values([FlowMessage.get_type()], "source_item_id", unstamped_batch) if str(v)
    }
    beside = await _placed_beside([i for i in items if str(i.id) not in placed], source)
    placed.update(beside)
    # Such an item is projected once more per change of its message: the conversation does not know who wrote it when
    # no arrival projected it (the server was down, or the page was a storm), or when it was deleted and came back.
    again = {item for item, changed in beside.items() if _swept_beside.get(item) != changed}
    missing = [i for i in items if str(i.id) not in placed]
    heal = [i for i in items if (str(i.id) in unstamped and i.occurred_at) or str(i.id) in again]
    if not missing and not heal:
        return 0

    # Announce per item only when this sweep is not itself a storm. The cap is
    # the real condition — NOT "is this the first sync". A mailbox's first poll
    # is always a backfill by `IngestMode`, and gating on that would mean an
    # agent never answers the first mail it ever receives, while a genuine
    # 500-message import would still need silencing. Size answers both.
    from flow_sdk.ingest.models import STORM_CAP_PER_MINUTE  # noqa: PLC0415

    announce = len(missing) <= STORM_CAP_PER_MINUTE
    if not announce:
        # Said out loud: a silent cap reads downstream as "nothing arrived".
        logger.info(
            "[stream-inbox] %d items exceed the %d/min cap — projecting %s without per-item events",
            len(missing),
            STORM_CAP_PER_MINUTE,
            data_source_id,
        )

    projected = 0
    touched: set[str] = set()
    # One loop, two legs. `missing` items are first placements
    # (`known_unplaced=True`, announced per the storm decision above);
    # `heal` items already have a row — re-resolving runs the sent_at heal
    # through the same idempotent upsert, and is never announced because
    # nothing "arrived", a stamp converged. Recounts are deferred either way:
    # per-item recounting reloads the whole thread each time, quadratic in
    # thread depth over a backfill.
    legs = [*((i, True, announce) for i in missing), *((i, False, False) for i in heal)]
    # Oldest first over both, so conversation pointers land in message order even though
    # a provider hands them back newest-first, and a thread is named by its first message.
    legs.sort(key=lambda leg: leg[0].occurred_at or "")
    for item, unplaced, announce_it in legs:
        try:
            result = await project_source_item(
                item,
                source=source,
                recount=False,
                announce=announce_it,
                known_unplaced=unplaced,
            )
            if result:
                projected += unplaced
                touched.add(result[1])
                if str(item.id) in again:
                    _swept_beside[str(item.id)] = beside[str(item.id)]
        except Exception:  # noqa: BLE001 — one bad record must not stall the sweep
            logger.exception("[stream-inbox] reconcile failed for source_item %s", item.id)
    for thread_id in touched:
        await recompute_thread_projection(thread_id)
    logger.info("[stream-inbox] reconciled %d/%d items for source %s", projected, len(missing), data_source_id)
    return projected


async def remove_projection_for_items(item_ids, *, notify: bool = True) -> int:
    """Delete the reference rows for purged SourceItems and heal their containers.

    Mandatory under the reference model, where it was merely hygiene under the
    copy: an orphaned reference renders BLANK, not stale-but-readable, so a
    purge that left the messages behind would fill the stream inbox with empty rows.

    Per doomed message: destroy the row, prune its conversation pointer. Then
    per touched thread: recount, or delete it when nothing remains; a
    conversation with no messages and no threads left goes with it. Hub-native
    messages never carry ``source_item_id``, so a mixed conversation only ever
    loses its channel half.
    """
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
    from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415
    from flow_sdk.fs_store.operations.conversation import prune_message_pointers  # noqa: PLC0415
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

    ids = [str(i) for i in item_ids if i]
    if not ids:
        return 0
    doomed = await FlowMessage.get_all(
        QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["source_item_id", ids])),
        hydrate=False,
    )
    if not doomed:
        return 0

    touched_threads = {str(fm.thread_id) for fm in doomed if fm.thread_id}
    touched_convs = {str(fm.conversation_id) for fm in doomed if fm.conversation_id}
    destroyed: dict[str, list[str]] = {}
    for fm in doomed:
        try:
            await fm.destroy()
        except Exception:  # noqa: BLE001 — one stuck row must not stall the purge
            logger.exception("[stream-inbox] purge: destroy failed for flow_message %s", fm.id)
            continue
        if fm.conversation_id:
            destroyed.setdefault(str(fm.conversation_id), []).append(str(fm.id))
    # Per conversation, not per message: each prune re-reads the whole conversation.
    for conv_id, gone in destroyed.items():
        try:
            rec = FSRecord(type=RecordType.CONVERSATION, id=conv_id)
            await prune_message_pointers(rec, gone, notify=notify)
        except Exception:  # noqa: BLE001
            logger.exception("[stream-inbox] purge: pointer prune failed conv=%s", conv_id)

    # Grouped, not per-row: a whole-source purge touches hundreds of threads,
    # and 2-3 point queries each turns one purge into a query storm. One IN
    # query answers "which touched threads still hold messages" for all of
    # them; same shape for conversations below.
    thread_rows = await MessageThread.get_all(
        QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", sorted(touched_threads)]))
    )
    in_threads = ExpressionNode(op=QueryOp.IN, operands=["thread_id", sorted(touched_threads)])
    live_threads = await get_db_driver().field_values([FlowMessage.get_type()], "thread_id", in_threads)
    for thread in thread_rows:
        if str(thread.id) in live_threads:
            await recompute_thread_projection(str(thread.id), thread=thread, notify=notify)
        else:
            await thread.destroy()

    # After the thread destroys, so a reaped thread cannot keep its
    # conversation alive.
    conv_ids = sorted(touched_convs)
    in_convs = ExpressionNode(op=QueryOp.IN, operands=["conversation_id", conv_ids])
    alive = await get_db_driver().field_values([FlowMessage.get_type(), MessageThread.get_type()], "conversation_id", in_convs)
    for conv_id in conv_ids:
        if conv_id in alive:
            continue
        conv = await Conversation.get_one({"id": conv_id})
        if conv is not None:
            await conv.destroy()

    _touch()
    return len(doomed)


# ── bus wiring ───────────────────────────────────────────────────────────────

_started = False


def start_stream_inbox_projection() -> None:
    """Arm both lanes. Idempotent; called at server startup."""
    global _started
    if _started:
        return
    _started = True
    from flow_sdk.tags import on_tag  # noqa: PLC0415

    on_tag("ingest.*.item.created", _on_item)
    on_tag("ingest.*.item.updated", _on_item)
    on_tag("ingest.*.sync.completed", _on_sync)
    logger.info("[stream-inbox] projection armed (item + reconcile lanes)")


#: The longest a burst holds back the unread recount: past it the recount runs even with items still in flight,
#: so a steady stream, or a count that never returns to 0, cannot leave the badge stale.
_ITEM_BURST_TTL_S = 3.0


@dataclass
class _ItemBurst:
    """One event loop's ``_on_item`` burst: how many items are mid-projection, and whether any was projected."""

    in_flight: int = 0
    dirty: bool = False
    #: The TTL timer, armed by the burst's first projected item; it runs ``_flush_item_burst`` at the TTL.
    ttl: asyncio.TimerHandle | None = None


#: Per loop: the in-flight ``_on_item`` burst, so ``_touch()`` runs once when it drains, not once per item.
_item_bursts: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _ItemBurst] = new_registry()


def _flush_item_burst(burst: _ItemBurst) -> None:
    """The burst's one unread recount: when it drains, or when its TTL fires first. Starts the next window."""
    if burst.ttl is not None:
        burst.ttl.cancel()
        burst.ttl = None
    if burst.dirty:
        burst.dirty = False
        _touch()


#: Per loop: a data source's turn. Its items are projected one at a time, in the order they were announced. By source,
#: so one waiting on its provider (a room's name) holds back its own channel only; the message writes of all sources
#: take turns under ``_thread_lock``.
_source_turns = new_registry()


async def _on_item(event: FlowEvent) -> None:
    import asyncio  # noqa: PLC0415

    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

    entity_id = str((event.data or {}).get("entity_id") or "")
    if not entity_id:
        return
    burst = _item_bursts.setdefault(asyncio.get_running_loop(), _ItemBurst())
    burst.in_flight += 1
    try:
        async with keyed_loop_lock(_source_turns, str(event.data.get("source_id") or "")):
            item = await SourceItem.get_one({"id": entity_id})
            if item is None:
                return
            # Announce ARRIVAL, not every write. This lane is armed for `.created`
            # AND `.updated`, and `project_source_item` is an idempotent upsert — so
            # announcing on an update re-announces a message that is already placed,
            # and a consumer that acts on the announcement acts twice. For the agent
            # runner that means a second billable turn answering mail it already
            # answered. The ingest lane draws the same line one level down, where
            # `emit_item_tag` returns early on `unchanged`.
            first_placement = event.tag.rsplit(".", 1)[-1] == "created"
            await project_source_item(item, announce=first_placement, item_changed=not first_placement)
        burst.dirty = True
        if burst.ttl is None:
            burst.ttl = asyncio.get_running_loop().call_later(_ITEM_BURST_TTL_S, _flush_item_burst, burst)
    except Exception:  # noqa: BLE001 — never fail the ingest that triggered us
        logger.exception("[stream-inbox] projection failed for source_item %s", entity_id)
    finally:
        burst.in_flight -= 1
        if burst.in_flight == 0:
            _flush_item_burst(burst)


#: Per loop: source id → "a sync completed while its sweep was running".
_sweeps = new_registry()


async def _on_sync(event) -> None:
    """One sweep per source at a time; a sync that completes during it buys ONE more round.

    Every pass ends in a `sync.completed`, and a backfill takes longer than the next pass: run
    concurrently, each sweep re-walked the same unplaced backlog oldest-first. A desk's first pass
    of 53 messages piled up 20 sweeps that each re-projected the whole backlog, which took 3.5
    minutes to settle, and the newest ticket was placed last. The extra round still covers an item
    that lands after the running sweep read its batch.
    """
    source_id = str((event.data or {}).get("source_id") or "")
    if source_id:
        await single_flight(
            _sweeps, source_id, lambda: _reconcile(source_id), "[stream-inbox] reconcile failed for source %s"
        )


async def _reconcile(source_id: str) -> None:
    if await reconcile_source(source_id):
        _touch()


def _touch() -> None:
    """Republish the unread badge.

    ``stream_inbox.touch`` and NOT ``recompute_unread``: the awaited form is for
    callers that must observe the fresh value, and a full recompute is a
    whole-table scan under a global lock. Awaiting one per item event would
    put up to STORM_CAP_PER_MINUTE of those on the ingest handler's critical
    path; the fire-and-forget form is what every other mutation site uses.
    """
    from flow_sdk import stream_inbox  # noqa: PLC0415

    stream_inbox.touch("stream-inbox-projection")
