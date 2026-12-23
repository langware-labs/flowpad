"""Lift the flat ingestion envelope into the contract's value: an origin and a typed payload.

Drivers emit the flat ``SourceItemSpec`` envelope (``provider``, ``external_id``,
``name``/``body`` …) until each one becomes a source class. This module is
the ONE place that shape becomes a ``CloudOrigin`` plus a ``Payload``. The ingestor lifts
every page through it, the cutover migration lifts stored rows through it, and the
projection lifts a row that was never migrated — three readers, one rule, so a row lifted on
write and a row lifted on read always agree.

The scope rule: ``kind`` is the source's channel (its provider when no channel is set, the
envelope's provider when there is no source row at all); ``namespace`` is the account the
source reads as, or the kind itself for a source with no account. A local row id never appears: an
origin travels.

Everything here reads attributes, so an envelope, a ``SourceItem`` row and a migration's
plain namespace over a stored blob all lift the same way. No I/O.
"""
from __future__ import annotations

from datetime import datetime
from email.utils import formataddr, getaddresses
from typing import Any, Optional

from flow_sdk.schema.data_spec.source_item_spec import SourceItemSpec
from flow_sdk.sources.files import kind_of as file_kind_of
from flow_sdk.sources.files import media_type_of
from flow_sdk.sources.values.items import (
    CalendarEntryData,
    EmailMessageData,
    FeedItemData,
    FileItem,
    MessageData,
    MessageFileData,
    Payload,
    ReactionData,
    ReactionMode,
    RecordData,
    UserProfile,
)
from flow_sdk.sources.values.origin import CloudOrigin

MESSAGE_KIND = "content.message"
EMAIL_KIND = "content.message.email"
CHAT_KIND = "content.message.chat"
#: An emoji on the message ``reply_to_external_id`` names: ``body`` is the emoji, the author the person.
REACTION_KIND = "content.message.reaction"
FEED_KIND = "content.feed.item"
RECORD_KIND = "content.record"
CALENDAR_KIND = "content.calendar.entry"

#: The record kind each payload family is stored under, most specific first.
_KIND_OF: tuple[tuple[type[Payload], str], ...] = (
    (EmailMessageData, EMAIL_KIND),
    (MessageData, CHAT_KIND),
    (FeedItemData, FEED_KIND),
    (CalendarEntryData, CALENDAR_KIND),
    (RecordData, RECORD_KIND),
)


def _text(obj: Any, name: str) -> str:
    return str(getattr(obj, name, None) or "").strip()


def _verbatim(obj: Any, name: str) -> Optional[str]:
    return getattr(obj, name, None) or None


def origin_kind_of(source: Any, item: Any) -> str:
    return _text(source, "channel") or _text(source, "provider") or _text(item, "provider")


def origin_of(source: Any, item: Any) -> CloudOrigin:
    """The identity of *item* as the contract names it."""
    kind = origin_kind_of(source, item)
    # A source with no account (a feed, a row-less envelope) is scoped by its channel alone.
    return CloudOrigin(kind=kind, namespace=_text(source, "account_key") or kind, key=_text(item, "external_id"))


def data_of(source: Any, item: Any, origin: CloudOrigin) -> Payload:
    """The typed payload the envelope's flat fields describe — nothing guessed, nothing added."""
    kind = _text(item, "kind")
    email = kind.startswith(EMAIL_KIND)
    people = _text(source, "account_key") or origin.namespace

    def person(address: str, name: Optional[str]) -> UserProfile:
        return UserProfile(
            origin=CloudOrigin(kind=origin.kind, namespace=people, key=address),
            name=name or None,
            address=address if email else None,
        )

    author = _text(item, "author_external_id")
    sender = person(author, _verbatim(item, "author_display")) if author else None
    if kind.startswith(RECORD_KIND):
        return RecordData(title=_verbatim(item, "name"), text=_verbatim(item, "body"), url=_verbatim(item, "permalink"))
    if kind == REACTION_KIND:
        return ReactionData(
            target=_beside(origin, _text(item, "reply_to_external_id")),
            sender=sender,
            emojis=(_text(item, "body"),),
            mode=ReactionMode.SET,
            sent_at=_when(item),
        )
    if not kind.startswith(MESSAGE_KIND):
        return FeedItemData(
            title=_verbatim(item, "name"),
            text=_verbatim(item, "body"),
            url=_verbatim(item, "permalink"),
            published_at=_when(item),
            author=sender,
            byline=_verbatim(item, "author_display"),
        )
    fields = dict(
        text=_verbatim(item, "body"),
        conversation=_beside(origin, _text(item, "thread_key")),
        sender=sender,
        sent_at=_when(item),
        in_reply_to=_beside(origin, _text(item, "reply_to_external_id")),
        recipients=tuple(person(addr, name) for name, addr in getaddresses(getattr(item, "recipients", None) or ()) if addr),
        attachments=tuple(_saved_file(origin, i, path) for i, path in enumerate(getattr(item, "files", None) or ())),
    )
    if email:
        return EmailMessageData(subject=_verbatim(item, "name"), **fields)
    return MessageData(**fields)


def _addressed(name: str, address: str) -> str:
    """An addressee as the provider printed it. ``formataddr`` encodes a name that is not ASCII (RFC 2047),
    which no search by that name finds: such a name is quoted in its own letters instead."""
    if name.isascii():
        return formataddr((name, address))
    return '"{}" <{}>'.format(name.replace("\\", "\\\\").replace('"', '\\"'), address)


def lift(source: Any, item: Any) -> Any:
    """The envelope with ``origin`` and ``data`` filled. What it already carries is kept."""
    if item.origin is not None and item.data is not None:
        return item
    origin = item.origin or origin_of(source, item)
    return item.model_copy(update={"origin": origin, "data": item.data or data_of(source, item, origin)})


def kind_of(data: Payload) -> str:
    for family, kind in _KIND_OF:
        if isinstance(data, family):
            return kind
    raise TypeError(f"{type(data).__name__} has no record kind; a record source emits a message or record payload")


def envelope_of(item: Any, *, data_source_id: str, provider: str) -> SourceItemSpec:
    """The inverse of ``lift``: a contract item as the flat envelope the ingestor stores.

    ``origin`` and ``data`` ride along, so lifting the result is the identity — the header is
    only the flat, queryable copy of what the payload already says.
    """
    data = item.data
    return SourceItemSpec(
        data_source_id=data_source_id,
        provider=provider,
        kind=kind_of(data),
        external_id=item.origin.key,
        name=data.item_title,
        body=data.item_text,
        occurred_at=data.item_at,
        author_external_id=data.item_author_id,
        author_display=data.item_author_name,
        permalink=item.origin.url or data.item_permalink,
        thread_key=data.item_thread,
        reply_to_external_id=data.item_reply_to,
        recipients=[_addressed(p.name or "", p.address or p.origin.key) for p in getattr(data, "recipients", ())],
        files=[f.data.path for f in getattr(data, "attachments", ()) if _rides(f, item.origin) and getattr(f.data, "path", None)],
        raw=getattr(data, "raw", None),
        # Adoption hints: a record that already exists locally as a hub-mirrored row (a help-desk
        # ticket) names the hub's own ids, so the projection lands on that row instead of a twin.
        conversation_id=getattr(data, "hub_conversation_id", None),
        message_id=getattr(data, "hub_message_id", None),
        origin=item.origin,
        data=data,
    )


def _saved_file(origin: CloudOrigin, index: int, path: str) -> FileItem:
    """A file the caller already saved, named beside its message (``<message key>#<n>``) — never by
    the machine path, which would differ on the next machine. Read off the path alone: no disk is
    touched, so a lift made while the file exists and one made after it is gone are the same value."""
    media_type = media_type_of(path)
    data = MessageFileData(name=path.replace("\\", "/").rsplit("/", 1)[-1], path=path, media_type=media_type, as_=file_kind_of(media_type))
    return FileItem(origin=_beside(origin, f"{origin.key}#{index}"), data=data)


def _rides(file: FileItem, message: CloudOrigin) -> bool:
    """Whether ``file`` is named beside ``message`` — the mark of a file its caller saved."""
    return file.origin.kind == message.kind and file.origin.key.startswith(f"{message.key}#")


def _beside(origin: CloudOrigin, key: str) -> Optional[CloudOrigin]:
    """Another resource in the same scope — a thread, a replied-to message."""
    return CloudOrigin(kind=origin.kind, namespace=origin.namespace, key=key) if key else None


def _when(item: Any) -> Optional[datetime]:
    from flow_sdk.utils.serialization import iso_to_utc  # noqa: PLC0415

    value = getattr(item, "occurred_at", None)
    return iso_to_utc(value) if value else None


__all__ = ["CHAT_KIND", "EMAIL_KIND", "FEED_KIND", "MESSAGE_KIND", "REACTION_KIND", "data_of", "envelope_of", "kind_of", "lift", "origin_kind_of", "origin_of"]
