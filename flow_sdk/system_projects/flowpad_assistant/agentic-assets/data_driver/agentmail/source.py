"""``AgentMailSource`` — a mailbox the agent owns, over AgentMail's REST API.

The transport that can SEND: the harness's Gmail connector exposes drafts and no send verb, so a
reply through it stops as a draft. Everything above this source — the digest, identity, the inbox
projection, threading — is shared with every other mail channel.

Email continues a thread by replying to a message in it, so a conversation-addressed send replies
to the thread's latest message; a recipient-addressed send starts a new thread. The sent copy
comes back through the same listing, so it is never recorded here.

**Files.** Outgoing files ride the send/reply body base64-encoded (``attachments``). An inbound
attachment is ``<message_id>#<attachment_id>``, mapped only from what the listing reports; ``open``
asks AgentMail for a signed download URL and reads the bytes from it.
"""
from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses, parseaddr
from typing import Annotated, Any, AsyncGenerator, AsyncIterator, Iterable, Mapping, Optional
from urllib.parse import quote

from pydantic import StringConstraints

from flow_sdk.sources import http
from flow_sdk.sources.base import positive_int
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.capabilities import (
    Arrival,
    Calls,
    ChannelCapabilitiesSpec,
    History,
    Link,
    People,
    ReadState,
    Seen,
    Threads,
)
from flow_sdk.sources.config import SourceConfig
from flow_sdk.sources.email import EmailAddressing
from flow_sdk.sources.errors import AccessDenied, InvalidCursor, NotFound, OutcomeUnknown, Rejected, Unsupported
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.files import FileSupport, check_files, kind_of, read_file
from flow_sdk.sources.values.items import (
    EmailMessageData,
    FileItem,
    FileKind,
    MessageData,
    MessageFileData,
    MessageItem,
    UserProfile,
)
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.page import MAX_PAGE_SIZE, ChangePage
from flow_sdk.sources.values.query import MessageQuery

DEFAULT_BASE_URL = "https://api.agentmail.to/v0"
#: Messages per page; the resume cursor does the rest.
PAGE_LIMIT = 25
#: Listing pages one backward read walks at most (each ``MAX_PAGE_SIZE`` long): the listing has no
#: date filter, so older mail is found by reading newest-first pages and keeping what predates the bound.
OLDER_PAGES = 5
#: How far below the newest arrival already read a pass still looks. The listing is ordered by each
#: mail's own ``Date`` (``timestamp``, set by the sender) and has no order or filter by receive time,
#: so mail that arrives late sits BELOW mail read before it; a pass re-walks this much of the listing
#: and takes what it has not seen. Mail dated further back than this when it arrives is not read.
LATE_ARRIVAL_WINDOW = timedelta(hours=1)
#: AgentMail's own ceiling for one round-trip — never a retry budget.
REQUEST_TIMEOUT_SECONDS = 30
#: Where the application keeps the key: a MACHINE secret, because the inbox is account-bound and an
#: ingest source has no project to hold a project-scoped credential.
SECRET_NAME = "ingest_api.agentmail"

_RESUME = "resume:"
_PAGE = "page:"


class AgentMailConfig(SourceConfig):
    """What a agentmail source is configured with."""

    inbox: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    base_url: str = ""


class AgentMailSource(EmailAddressing, MessageSource):

    Config = AgentMailConfig
    provider = "agentmail"
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL}),
        history=History.BOTH,
        threads=Threads.NATIVE,
        thread_read=False,
        send_new=True,
        reply=True,
        send_into_thread=True,
        recipients_max=1,
        people=People.NONE,
        files_in=True,
        files_out=FileSupport(kinds=frozenset(FileKind), per_message=50, max_message_bytes=6_000_000),
        reactions_in=False,
        reactions_out=False,
        reactions_per_actor=0,
        read_marking=False,
        read_state=ReadState.NONE,
        keeps_unread=True,
        edits=Seen.NEVER,
        deletes=Seen.NEVER,
        echoes_sends=True,
        permalink=Link.NONE,
        verify=False,
        picker=False,
        calls=Calls.NONE,
        account_key="inbox",
    )
    durable_cursor = True
    page_size = PAGE_LIMIT
    pages_per_pass = 1

    def __init__(self, binding: SourceBinding) -> None:
        super().__init__(binding)
        self._client: Any = None

    @classmethod
    def resume_after(cls, arrived: str, ids: Iterable[str] = ()) -> str:
        """Where the next read starts: mail AgentMail received after ``arrived``, and not the ``ids``
        already read at or after it."""
        return _Mark(arrived, ids).encode()

    @property
    def inbox(self) -> str:
        inbox = str(self.config.get("inbox") or "").strip()
        if not inbox:
            raise Rejected("This AgentMail source needs its inbox (config.inbox).")
        return inbox

    @property
    def base_url(self) -> str:
        return str(self.config.get("base_url") or DEFAULT_BASE_URL).rstrip("/")

    def origin(self, key: str, *within: str) -> CloudOrigin:
        return super().origin(key, *(within or (self.inbox,)))

    async def _open(self) -> None:
        self._client = http.client(REQUEST_TIMEOUT_SECONDS)

    async def _close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # ── read ────────────────────────────────────────────────────────────────
    def query(self) -> MessageQuery:
        """The inbox, whole: the inbox itself is the source's scope, not a query field."""
        return MessageQuery()

    async def fetch(
        self, cursor: Optional[str] = None, *, page_size: Optional[int] = None, narrow: Optional[Mapping[str, Any]] = None
    ) -> ChangePage:
        self._require_open()
        query = self.effective_query(narrow)
        if query.conversation is not None:
            raise Unsupported("AgentMail lists an inbox; it does not read one thread")
        limit = self.effective_page_size if page_size is None else positive_int(page_size, "page_size", MAX_PAGE_SIZE)
        if query.before is not None:
            return await self._older(query.before, limit)
        seen, newest, stop, token = _start(query, cursor)
        items: list[MessageItem] = []
        while True:
            params: dict[str, Any] = {"limit": limit, **({"page_token": token} if token else {})}
            body = await self._api("GET", f"/inboxes/{self.inbox}/messages", params=params)
            first, reached = not token, False
            for message in body.get("messages") or []:
                stamp, message_id = str(message.get("timestamp") or ""), str(message.get("message_id") or "")
                if stop is not None and (when := _when(stamp)) is not None and when < stop:
                    reached = True  # newest Date first: the listing holds only older mail below this
                    continue
                # The listing is ordered by the mail's Date, but mail ARRIVES in `created_at` order: a
                # late one lands below mail read before it, so what is new is decided by arrival.
                arrived = str(message.get("created_at") or stamp)
                if message_id and not seen.covers(stamp if seen.legacy else arrived, message_id):
                    items.append(self._item(message))
                newest.take(arrived, message_id, rise=first)
            token = "" if reached else str(body.get("next_page_token") or "")
            if items or not token:
                break  # a page with nothing new is walked past here; one with mail is a page of the read
        if token:
            # Not down to the stop: the next page is where this read goes on, in this pass or the next
            # one. Resuming at the newest arrival instead skips every message in between.
            onward = _PAGE + json.dumps({"token": token, "stop": stop.isoformat() if stop else "", "seen": seen.state(), "newest": newest.state()})
            return ChangePage(items=tuple(items), next_cursor=onward, resume_cursor=onward)
        return ChangePage(
            items=tuple(items),
            resume_cursor=newest.encode() if newest.stamp else (cursor if isinstance(cursor, str) and cursor.startswith(_RESUME) else None),
        )

    async def _older(self, before: datetime, limit: int) -> ChangePage:
        """One page of the inbox's mail sent strictly before ``before``, newest first, at most ``limit``.
        Walks at most ``OLDER_PAGES`` listing pages, and stops early once ``limit`` older messages
        are held (the listing comes newest first, so later pages hold only older mail). Neither
        reads nor moves the forward cursor."""
        older: list[tuple[datetime, dict]] = []
        token = ""
        for _ in range(OLDER_PAGES):
            params: dict[str, Any] = {"limit": MAX_PAGE_SIZE, **({"page_token": token} if token else {})}
            body = await self._api("GET", f"/inboxes/{self.inbox}/messages", params=params)
            for message in body.get("messages") or []:
                when = _when(message.get("timestamp"))
                if message.get("message_id") and when is not None and when < before:
                    older.append((when, message))
            if len(older) >= limit or not (token := str(body.get("next_page_token") or "")):
                break
        older.sort(key=lambda pair: pair[0], reverse=True)
        return ChangePage(items=tuple(self._item(m) for _w, m in older[:limit]))

    async def iterate(
        self, *, page_size: Optional[int] = None, narrow: Optional[Mapping[str, Any]] = None
    ) -> AsyncGenerator[MessageItem, None]:
        cursor: Optional[str] = None
        while True:
            page = await self.fetch(cursor, page_size=page_size, narrow=narrow)
            for item in page.items:
                yield item
            if (cursor := page.next_cursor) is None:
                return

    def _item(self, message: dict) -> MessageItem:
        """``message_id`` is the RFC 5322 id — AgentMail's own key — so identity is stable across
        re-fetches and across any other transport that sees the same mail."""
        sender = str(message.get("from") or "")
        address = address_of(sender)
        thread = str(message.get("thread_id") or "")
        recipients = [str(r) for field in ("to", "cc") for r in message.get(field) or [] if r]
        message_id = str(message["message_id"])
        replied = str(message.get("in_reply_to") or "").strip()
        attachments = tuple(
            FileItem(
                origin=self.origin(f"{message_id}#{a['attachment_id']}"),
                data=MessageFileData(
                    name=str(a.get("filename") or "") or None,
                    media_type=str(a.get("content_type") or "") or None,
                    size=a.get("size") if isinstance(a.get("size"), int) else None,
                    as_=kind_of(str(a.get("content_type") or "")),
                ),
            )
            for a in message.get("attachments") or []
            if isinstance(a, dict) and a.get("attachment_id")
        )
        data = EmailMessageData(
            subject=str(message.get("subject") or "") or None,
            text=str(message.get("preview") or "") or None,
            conversation=self.origin(thread) if thread else None,
            # The header as the provider reported it; the address is the identity.
            sender=UserProfile(origin=self.origin(address), name=sender or None, address=address) if address else None,
            sent_at=_when(message.get("timestamp")),
            recipients=tuple(UserProfile(origin=self.origin(addr), name=name or None, address=addr) for name, addr in getaddresses(recipients) if addr),
            in_reply_to=self.origin(replied) if replied else None,
            attachments=attachments,
        )
        return MessageItem(origin=self.origin(message_id), data=data)

    # ── files ───────────────────────────────────────────────────────────────
    def open(self, file: FileItem, *, chunk_size: int = 65536):
        self._require_open()
        return self._stream(file, chunk_size)

    @asynccontextmanager
    async def _stream(self, file: FileItem, chunk_size: int) -> AsyncIterator[AsyncIterator[bytes]]:
        message_id, _, attachment_id = self._key_of(file.origin).rpartition("#")
        if not message_id or not attachment_id:
            raise NotFound("not an AgentMail attachment", origin=file.origin)
        path = f"/inboxes/{self.inbox}/messages/{quote(message_id, safe='')}/attachments/{quote(attachment_id, safe='')}"
        url = str((await self._api("GET", path)).get("download_url") or "")
        if not url:
            raise NotFound("AgentMail named no download URL for the attachment", origin=file.origin)
        # A signed URL: our key never rides along to wherever it points.
        if self._client is not None:
            async with http.stream(self._client, url, hint="attachment download", origin=file.origin, chunk_size=chunk_size) as chunks:
                yield chunks
        else:
            async with http.client(REQUEST_TIMEOUT_SECONDS) as client:
                async with http.stream(client, url, hint="attachment download", origin=file.origin, chunk_size=chunk_size) as chunks:
                    yield chunks

    # ── send ────────────────────────────────────────────────────────────────
    async def send(self, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if (data.conversation is None) == (not data.recipients):
            raise ValueError("address exactly one of a conversation or recipients")
        if data.conversation is not None:
            latest = await self._latest_in(self._key_of(data.conversation))
            return await self._reply_to(self.origin(latest), data, data.conversation)
        if len(data.recipients) != 1:
            raise Unsupported("an AgentMail send has exactly one recipient")
        to = data.recipients[0].address or data.recipients[0].origin.key
        body: dict[str, Any] = {"to": [to], **await asyncio.to_thread(_content, data)}
        return self._sent(await self._api("POST", f"/inboxes/{self.inbox}/messages/send", json=body), data, None)

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if data.conversation is not None or data.recipients:
            raise ValueError("a reply is routed from the message it answers; leave conversation and recipients empty")
        return await self._reply_to(origin, data, None)

    async def _reply_to(self, answered: CloudOrigin, data: MessageData, conversation: Optional[CloudOrigin]) -> MessageItem:
        # The RFC 5322 id rides in the PATH and holds `<`, `>` and `@`: raw, it is a 400 that reads
        # like a bad body.
        path = f"/inboxes/{self.inbox}/messages/{quote(self._key_of(answered), safe='')}/reply"
        sent = self._sent(await self._api("POST", path, json=await asyncio.to_thread(_content, data)), data, conversation)
        return MessageItem(origin=sent.origin, data=sent.data.model_copy(update={"in_reply_to": answered}))

    def _sent(self, body: dict, data: MessageData, conversation: Optional[CloudOrigin]) -> MessageItem:
        message_id, thread = str(body.get("message_id") or ""), str(body.get("thread_id") or "")
        if not message_id:
            raise OutcomeUnknown("AgentMail accepted the message but returned no id for it")
        sent = EmailMessageData(
            text=data.text, subject=getattr(data, "subject", None), conversation=conversation or (self.origin(thread) if thread else None),
            attachments=data.attachments,
        )
        return MessageItem(origin=self.origin(message_id), data=sent)

    async def _latest_in(self, thread: str) -> str:
        """The thread's newest message. The listing is newest first, so the first page that holds the
        thread holds its newest; a quiet thread in a busy inbox is pages down, not gone."""
        token = ""
        while True:
            params: dict[str, Any] = {"limit": MAX_PAGE_SIZE, **({"page_token": token} if token else {})}
            listing = await self._api("GET", f"/inboxes/{self.inbox}/messages", params=params)
            in_thread = [m for m in listing.get("messages") or [] if str(m.get("thread_id") or "") == thread and m.get("message_id")]
            if in_thread:
                return str(max(in_thread, key=lambda m: str(m.get("timestamp") or ""))["message_id"])
            if not (token := str(listing.get("next_page_token") or "")):
                raise NotFound(f"no message in thread {thread} to continue")

    # ── transport ───────────────────────────────────────────────────────────
    def _key_of(self, origin: object) -> str:
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        if origin != self.origin(origin.key):
            raise ValueError(f"{origin!r} is outside this source's scope")
        return origin.key

    async def _api(self, verb: str, path: str, **kwargs: Any) -> dict:
        secret = self.credentials.values.get("api_key")
        if secret is None or not secret.get_secret_value():
            raise AccessDenied(
                f"No AgentMail key. Store it in the machine secret '{SECRET_NAME}' "
                "(the inbox is account-bound; the key is not a per-source form field)."
            )
        headers = {"Authorization": f"Bearer {secret.get_secret_value()}"}
        url = f"{self.base_url}{path}"
        if self._client is not None:
            response = await http.request(self._client, verb, url, headers=headers, ok_statuses=(401, 403), hint=f"{verb} {path}", **kwargs)
        else:
            async with http.client(REQUEST_TIMEOUT_SECONDS) as client:
                response = await http.request(client, verb, url, headers=headers, ok_statuses=(401, 403), hint=f"{verb} {path}", **kwargs)
        if response.status_code in (401, 403):
            raise AccessDenied(f"AgentMail refused the key: {verb} {path} answered {response.status_code}")
        try:
            return response.json() or {}
        except ValueError as exc:
            raise Rejected(f"AgentMail answered {verb} {path} with undecodable JSON") from exc


def address_of(sender: str) -> str:
    """``Joe <joe@x.to>`` → ``joe@x.to``."""
    return parseaddr(sender or "")[1] or (sender or "").strip()


def _check_outgoing(data: object) -> None:
    if not isinstance(data, MessageData):
        raise TypeError(f"expected MessageData, got {type(data).__name__}")
    if not (data.text or "").strip() and not data.attachments:
        raise ValueError("an AgentMail message needs text or a file")
    if data.sender is not None or data.in_reply_to is not None or data.sent_at is not None:
        raise ValueError("sender, in_reply_to and sent_at are assigned by the provider")
    check_files(data.attachments, AgentMailSource.files, title="AgentMail", text=data.text)


def _content(data: MessageData) -> dict[str, Any]:
    """The body and files of a send or reply, as AgentMail's JSON takes them. Reads the files: run it off the loop."""
    content: dict[str, Any] = {"text": data.text or ""}
    if getattr(data, "subject", None):
        content["subject"] = data.subject
    if data.attachments:
        content["attachments"] = [
            {
                "filename": f.data.name or "file",
                "content_type": f.data.media_type or "application/octet-stream",
                "content": base64.b64encode(read_file(f)).decode("ascii"),
            }
            for f in data.attachments
        ]
    return content


class _Mark:
    """What was read, by ARRIVAL: everything AgentMail received before ``stamp`` (a ``created_at``),
    and the ``ids`` read at or after it. The ids are the messages that share the newest instant, plus
    any met on a later page of a walk — the stamp is fixed by the walk's first page, so mail that
    arrives while the walk is on its way down stays newer than the mark.

    ``legacy`` is a cursor saved when the mark was a ``timestamp`` (the mail's Date): it is compared
    against Dates for the one pass that replaces it."""

    def __init__(self, stamp: str = "", ids: Iterable[str] = (), *, legacy: bool = False) -> None:
        self.stamp, self.ids, self.legacy = stamp, set(ids), legacy

    @classmethod
    def of(cls, state: Any) -> "_Mark":
        key = "arrived" if isinstance(state, dict) and "arrived" in state else "at"
        if not isinstance(state, dict) or not isinstance(state.get(key), str) or not isinstance(state.get("ids"), list):
            raise InvalidCursor("not an AgentMail cursor")
        return cls(state[key], (str(i) for i in state["ids"]), legacy=key == "at")

    def covers(self, stamp: str, message_id: str) -> bool:
        """Read before: older than the mark, or one of the messages read at or after it."""
        if not (stamp and self.stamp):
            return False
        return stamp < self.stamp or message_id in self.ids

    def take(self, stamp: str, message_id: str, *, rise: bool) -> None:
        if (rise or not self.stamp) and stamp > self.stamp:
            self.stamp, self.ids = stamp, {message_id}
        elif stamp and stamp >= self.stamp:
            self.ids.add(message_id)

    def state(self) -> dict:
        return {"at" if self.legacy else "arrived": self.stamp, "ids": sorted(self.ids)}

    def encode(self) -> str:
        return _RESUME + json.dumps(self.state())


def _start(query: Optional[MessageQuery], cursor: Optional[str]) -> tuple[_Mark, _Mark, Optional[datetime], str]:
    """``(what was read before, what this walk has seen so far, the Date the walk stops below, page token)``."""
    if cursor is None:
        since = query.since if query is not None else None
        # A window floor names no message: everything at it is new, and nothing before it is read.
        return _Mark(), _Mark(), _when(since.isoformat()) if since else None, ""
    if not isinstance(cursor, str):
        raise TypeError(f"cursor must be a string, got {type(cursor).__name__}")
    try:
        if cursor.startswith(_PAGE):
            state = json.loads(cursor[len(_PAGE):])
            if isinstance(state, dict) and isinstance(state.get("token"), str) and state["token"]:
                if "seen" in state:
                    return _Mark.of(state["seen"]), _Mark.of(state.get("newest")), _when(state.get("stop")), state["token"]
                seen = _Mark.of(state.get("floor"))  # a walk begun before arrivals were tracked
                return seen, _Mark(), _stop(seen), state["token"]
        elif cursor.startswith(_RESUME) and len(cursor) > len(_RESUME):
            body = cursor[len(_RESUME):]
            # A bare stamp is a cursor saved before the ids were kept: its own second is read again, and de-duplicated.
            seen = _Mark.of(json.loads(body)) if body.startswith("{") else _Mark(body, legacy=True)
            return seen, _Mark() if seen.legacy else _Mark(seen.stamp, seen.ids), _stop(seen), ""
    except ValueError as exc:
        raise InvalidCursor("not an AgentMail cursor") from exc
    raise InvalidCursor("not an AgentMail cursor")


def _stop(seen: _Mark) -> Optional[datetime]:
    when = _when(seen.stamp)
    return when - LATE_ARRIVAL_WINDOW if when else None


def _when(value: Any) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return when.replace(tzinfo=timezone.utc) if when is not None and when.tzinfo is None else when


__all__ = ["DEFAULT_BASE_URL", "PAGE_LIMIT", "SECRET_NAME", "AgentMailSource", "address_of"]
