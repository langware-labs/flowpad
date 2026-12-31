"""The Gmail REST API: how a source signed in with Google reads, marks and sends.

The sign-in grants ``gmail.modify`` (read, compose, send, change labels; never a permanent delete), which
Google's IMAP and SMTP servers do not accept: they want full mailbox access. A source with an app password
stays on IMAP. Both ways name a message by its RFC Message-ID and a thread by the same number (IMAP's
``X-GM-THRID`` is the API's thread id written in decimal), so a source can change its way without a second copy
of its mail.

**The cursor is the history id.** The mailbox numbers its changes; a read asks for what changed after the last
number, then for each changed message as it is now. Google keeps the numbers for a week or more: an older one is
``InvalidCursor``, and the mailbox is read again from the source's window.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from typing import Any, Iterable, Optional, Sequence

import httpx

from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef
from flow_sdk.sources import http
from flow_sdk.sources.errors import InvalidCursor, NotFound, Rejected, SourceError, SourceUnavailable

API_BASE = "https://gmail.googleapis.com"
SIGN_IN = ConnectionRef(provider="google", group="gmail")

INBOX, UNREAD, TRASH, DRAFT, SENT = "INBOX", "UNREAD", "TRASH", "DRAFT", "SENT"
#: The headers a reply is routed by.
ROUTING = ("Message-ID", "From", "To", "Reply-To", "Subject", "In-Reply-To")
#: Calls in flight at once: Google refuses a mailbox that is asked too much at the same time.
AT_ONCE = 8
#: What Google calls a mailbox asked too fast, on a 403 as on a 429.
_TOO_FAST = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
_CURSOR = "history:"


@dataclass(frozen=True)
class Mail:
    """One message as the mailbox has it: its RFC 822 bytes, or only the headers that were asked for."""

    id: str
    #: Gmail's thread number, in decimal, as IMAP spells it.
    thread_id: str
    labels: frozenset[str]
    raw: bytes

    @property
    def seen(self) -> bool:
        return UNREAD not in self.labels

    @property
    def only_sent(self) -> bool:
        """Our own mail, never in the inbox: being outside it says nothing."""
        return SENT in self.labels and not self.labels & {INBOX, TRASH}


@dataclass(frozen=True)
class Changes:
    """What one read found: new inbox mail whole, and the headers of mail whose state changed."""

    messages: tuple[Mail, ...]
    changed: tuple[Mail, ...]
    resume: str
    more: bool = False


class GmailApi:
    """The mailbox of one Google sign-in. ``client`` is the session's; without one each call opens its own."""

    def __init__(self, token: str, *, base: str = "", client: Optional[httpx.AsyncClient] = None):
        self._token, self._base, self._client = token, (base or API_BASE).rstrip("/"), client

    # ── read ────────────────────────────────────────────────────────────────
    async def profile(self) -> dict:
        return await self._call("GET", "profile")

    async def changes(self, cursor: Optional[str], since: Optional[datetime], limit: int) -> Changes:
        """One page: the inbox from ``since`` on (no cursor), or what changed after ``cursor``."""
        start, token, query = _decode(cursor)
        if start and not token:
            return await self._changed_after(start, limit)
        gone: tuple[Mail, ...] = ()
        if not start:
            # Read before the list: mail that arrives in between is a change after this number.
            start = str((await self.profile()).get("historyId") or "")
            query = f"after:{math.floor(since.timestamp())}" if since is not None else ""
            # A mailbox read again after its position expired: what left the inbox meanwhile is in no list of changes.
            left, _ = await self._list(query=f"{query} -in:inbox -in:sent -in:drafts".strip(), limit=2 * limit, trash=True)
            gone = await self._headers(left, ("Message-ID",))
        try:
            ids, token = await self._list(labels=(INBOX,), query=query, limit=limit, token=token)
        except Rejected as exc:
            if not token:
                raise
            raise InvalidCursor("Gmail no longer has the rest of that list") from exc
        return Changes(await self._whole(ids), gone, _encode(start, token, query), more=bool(token))

    async def _changed_after(self, start: str, limit: int) -> Changes:
        try:
            body = await self._call("GET", "history", params={
                "startHistoryId": start, "maxResults": "500", "historyTypes": ["messageAdded", "labelAdded", "labelRemoved"],
            })
        except NotFound as exc:
            raise InvalidCursor("Gmail no longer has the changes since the last read") from exc
        records = body.get("history") or []
        arrived: dict[str, None] = {}
        changed: dict[str, None] = {}
        for position, record in enumerate(records):
            for id_, added in _touched(record):
                (arrived if added else changed)[id_] = None
            start = str(record.get("id") or start)
            # Each message is a call of its own, and Google counts them per minute: the next read goes on from here.
            if len(arrived) >= limit or len(changed) >= 2 * limit:
                more = position + 1 < len(records) or bool(body.get("nextPageToken"))
                break
        else:
            more = bool(body.get("nextPageToken"))
            start = start if more else str(body.get("historyId") or start)
        # As each message is NOW: one that arrived and was archived since is a change, not new mail.
        new = await self._whole(arrived)
        kept = tuple(mail for mail in new if INBOX in mail.labels)
        states = (
            *await self._headers([id_ for id_ in changed if id_ not in arrived], ("Message-ID",)),
            *(mail for mail in new if INBOX not in mail.labels or mail.id in changed),
        )
        return Changes(kept, tuple(mail for mail in states if not mail.only_sent), _encode(start), more=more)

    async def before(self, when: datetime, limit: int) -> tuple[Mail, ...]:
        """At least the newest ``limit`` inbox messages sent before ``when``, and a few around it: Gmail goes by when
        it received a message, some seconds after the date the message carries. The caller cuts on that date."""
        ids, _ = await self._list(labels=(INBOX,), query=f"before:{math.ceil(when.timestamp()) + 60}", limit=limit + 10)
        return await self._whole(ids)

    # ── one message ─────────────────────────────────────────────────────────
    async def find(self, key: str) -> Optional[Mail]:
        """The routing headers of the message ``key`` names (its Message-ID, or ``gmail:<id>``)."""
        if key.startswith("gmail:"):
            return next(iter(await self._headers([key[len("gmail:"):]], ROUTING)), None)
        ids, _ = await self._list(query=f"rfc822msgid:{key.strip('<> ')}", limit=1)
        if found := await self._headers(ids, ROUTING):
            return found[0]
        # Gmail's search learns of a message some seconds after it arrives, and an answer can be faster.
        ids, _ = await self._list(limit=20)
        wanted = key.strip().casefold()
        return next((mail for mail in await self._headers(ids, ROUTING) if _named(mail.raw).casefold() == wanted), None)

    async def whole(self, key: str) -> Optional[Mail]:
        found = await self.find(key)
        return next(iter(await self._whole([found.id])), None) if found is not None else None

    async def thread(self, thread_id: str) -> tuple[Mail, ...]:
        """The routing headers of a thread's messages, oldest first; none when the mailbox has no such thread."""
        try:
            body = await self._call("GET", f"threads/{int(thread_id):x}", params={"format": "metadata", "metadataHeaders": list(ROUTING)})
        except NotFound:
            return ()
        mails = [_headers_of(m) for m in sorted(body.get("messages") or [], key=lambda m: int(m.get("internalDate") or 0))]
        return tuple(mail for mail in mails if not mail.labels & {TRASH, DRAFT})

    async def store_seen(self, key: str, read: bool) -> bool:
        """Mark the message read or unread; ``False`` when the mailbox holds no such message."""
        found = await self.find(key)
        if found is None:
            return False
        await self._call("POST", f"messages/{found.id}/modify", json={"removeLabelIds" if read else "addLabelIds": [UNREAD]})
        return True

    # ── send ────────────────────────────────────────────────────────────────
    async def send(self, message: bytes, thread_id: str = "") -> Mail:
        """Send ``message`` (RFC 822), into ``thread_id`` when it continues one. Answers it as Gmail filed it:
        Gmail may give a message a Message-ID of its own."""
        boundary = f"flowpad-{uuid.uuid4().hex}"
        thread = {"threadId": f"{int(thread_id):x}"} if thread_id else {}
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(thread)}\r\n"
            f"--{boundary}\r\nContent-Type: message/rfc822\r\n\r\n"
        ).encode() + message + f"\r\n--{boundary}--\r\n".encode()
        sent = await self._call(
            "POST", "messages/send", upload=True, params={"uploadType": "multipart"},
            content=body, headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        )
        try:
            filed = await self._headers([str(sent.get("id") or "")], ROUTING)
        except SourceError:
            filed = ()  # it was sent: a failed look at it is not a failed send
        if filed:
            return filed[0]
        return Mail(str(sent.get("id") or ""), _decimal(sent.get("threadId")), frozenset({SENT}), message)

    # ── transport ───────────────────────────────────────────────────────────
    async def _list(
        self, *, labels: Sequence[str] = (), query: str = "", limit: int, token: str = "", trash: bool = False
    ) -> tuple[list[str], str]:
        params: dict[str, Any] = {"maxResults": str(min(limit, 500))}
        if labels:
            params["labelIds"] = list(labels)
        if query:
            params["q"] = query
        if token:
            params["pageToken"] = token
        if trash:
            params["includeSpamTrash"] = "true"
        body = await self._call("GET", "messages", params=params)
        return [str(m["id"]) for m in body.get("messages") or [] if m.get("id")], str(body.get("nextPageToken") or "")

    async def _whole(self, ids: Iterable[str]) -> tuple[Mail, ...]:
        found = await self._each(ids, {"format": "raw"})
        return tuple(
            Mail(str(m["id"]), _decimal(m.get("threadId")), frozenset(m.get("labelIds") or ()), _unpadded(m.get("raw")))
            for m in found
        )

    async def _headers(self, ids: Iterable[str], names: Sequence[str]) -> tuple[Mail, ...]:
        found = await self._each(ids, {"format": "metadata", "metadataHeaders": list(names)})
        return tuple(_headers_of(m) for m in found)

    async def _each(self, ids: Iterable[str], params: dict) -> list[dict]:
        """Each message, in the order given; one deleted since it was listed is left out."""
        gate = asyncio.Semaphore(AT_ONCE)

        async def one(id_: str) -> Optional[dict]:
            async with gate:
                try:
                    return await self._call("GET", f"messages/{id_}", params=params)
                except NotFound:
                    return None

        return [m for m in await asyncio.gather(*(one(id_) for id_ in ids if id_)) if m is not None]

    async def _call(self, method: str, path: str, *, upload: bool = False, headers: Optional[dict] = None, **kwargs: Any) -> dict:
        """One call; Google's own sentence rides the error, and a refused sign-in names the Gmail sign-in."""
        url = f"{self._base}{'/upload' if upload else ''}/gmail/v1/users/me/{path}"
        sent = {"Authorization": f"Bearer {self._token}", **(headers or {})}
        async with (nullcontext(self._client) if self._client is not None else http.client()) as client:
            response = await http.request(client, method, url, headers=sent, ok_statuses=tuple(range(400, 600)), **kwargs)
        try:
            body: Any = response.json() if response.content else {}
        except ValueError:
            body = None
        if response.status_code >= 400:
            error = body.get("error") if isinstance(body, dict) else None
            error = error if isinstance(error, dict) else {}
            too_fast = any(e.get("reason") in _TOO_FAST for e in error.get("errors") or [] if isinstance(e, dict))
            raise http.error_for_status(
                429 if too_fast else response.status_code, reason=str(error.get("message") or "")[:200],
                headers=response.headers, connection=SIGN_IN,
            )
        if not isinstance(body, dict):
            raise SourceUnavailable(f"Gmail answered {method} {path} with something other than an object")
        return body


def _touched(record: dict) -> Iterable[tuple[str, bool]]:
    """``(message id, is it new inbox mail)`` of one history record. Labels that say nothing here (a star, a
    category) are passed over."""
    for entry in record.get("messagesAdded") or []:
        message = entry.get("message") or {}
        labels = message.get("labelIds")
        if message.get("id") and (labels is None or INBOX in labels):
            yield str(message["id"]), True
    for kind in ("labelsAdded", "labelsRemoved"):
        for entry in record.get(kind) or []:
            id_, labels = (entry.get("message") or {}).get("id"), set(entry.get("labelIds") or ())
            if id_ and labels & {INBOX, UNREAD, TRASH}:
                yield str(id_), False
                if kind == "labelsAdded" and INBOX in labels:
                    # Moved to the inbox (out of the archive, a snooze): mail this source may never have read.
                    yield str(id_), True


def _headers_of(message: dict) -> Mail:
    """A ``metadata`` answer as header bytes, so one parser reads both ways' mail."""
    built = EmailMessage(policy=policy.default)
    for header in (message.get("payload") or {}).get("headers") or []:
        name, value = str(header.get("name") or ""), " ".join(str(header.get("value") or "").split())
        if name and name not in built:
            built[name] = value
    return Mail(str(message.get("id") or ""), _decimal(message.get("threadId")), frozenset(message.get("labelIds") or ()), built.as_bytes())


def _named(raw: bytes) -> str:
    return str(BytesParser(policy=policy.default).parsebytes(raw, headersonly=True).get("Message-ID") or "").strip()


def _decimal(thread_id: Any) -> str:
    return str(int(str(thread_id), 16)) if thread_id else ""


def _unpadded(raw: Any) -> bytes:
    text = str(raw or "")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _encode(start: str, token: str = "", query: str = "") -> str:
    """Where the next read starts: after change ``start``, or first at page ``token`` of the opening list."""
    return _CURSOR + ("\n".join((start, token, query)) if token else start)


def _decode(cursor: Optional[str]) -> tuple[str, str, str]:
    if cursor is None:
        return "", "", ""
    if not isinstance(cursor, str):
        raise TypeError(f"cursor must be a string, got {type(cursor).__name__}")
    start, token, query = (cursor[len(_CURSOR):].split("\n") + ["", ""])[:3]
    if not cursor.startswith(_CURSOR) or not start.isdigit():
        raise InvalidCursor("not a Gmail API cursor")
    return start, token, query


__all__ = ["API_BASE", "SIGN_IN", "Changes", "GmailApi", "Mail"]
