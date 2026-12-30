"""``OutlookSource`` — an Outlook mailbox (Outlook.com, Hotmail, Microsoft 365) over Microsoft Graph.

Four facts about Graph decide the shape:

* **The inbox has a change feed.** ``mailFolders/inbox/messages/delta`` pages with ``@odata.nextLink``
  and ends with an ``@odata.deltaLink`` that returns only what changed since. Either link is the
  resume cursor, so a pass that stops mid-sync continues where it stopped. A changed message (read in
  Outlook) comes back whole, and its ``isRead`` rides the item.
* **A message is named by its RFC ``Message-ID``** (``internetMessageId``), the identity every mail
  transport shares, so the same mail reached through Gmail and Outlook is one message. Graph's own id
  is a lookup away and is kept in ``raw``; mail without a Message-ID falls back to ``graph:<id>``.
* **A conversation is ``conversationId``.** Sending into one replies to its newest message, because
  email continues a thread by replying.
* **Mail that leaves the inbox arrives somewhere.** Deleted mail lands in ``deleteditems`` and
  archived mail in ``archive``, and each folder has the same change feed. One page of each is read per
  pass: mail new to the first is reported deleted, mail new to the second archived. A mailbox without
  one of the folders is not asked about it again in that pass.
* **Sending goes draft → send,** so the sent message's Message-ID and conversation are known: Graph's
  ``sendMail`` answers 202 with no body.

The token is the machine's Microsoft connection (the same app Teams uses); this source asks it for the
mail scopes only, which a personal Microsoft account grants.
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, AsyncIterator, ClassVar, Mapping, Optional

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
from flow_sdk.sources.config import Sharing, SourceConfig, config_field
from flow_sdk.sources.email import EmailAddressing, addresses
from flow_sdk.sources.errors import (
    AccessDenied,
    InvalidCursor,
    NotFound,
    OutcomeUnknown,
    Rejected,
    SourceUnavailable,
    Unsupported,
)
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.files import FileSupport, check_files, chunked, kind_of, read_file
from flow_sdk.sources.protocols import Verdict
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

#: Graph's own base. Overridable only so a test can point at a local double.
GRAPH_API_BASE = "https://graph.microsoft.com/v1.0"
INBOX = "inbox"
#: Messages per page.
PAGE_LIMIT = 50
#: Graph takes an attachment inline in a message only up to 3 MB; larger needs an upload session.
INLINE_ATTACHMENT_BYTES = 3_000_000
_FIELDS = "id,internetMessageId,conversationId,subject,from,toRecipients,ccRecipients,receivedDateTime,isRead,hasAttachments,body,webLink"
_NEXT = "next:"
_DELTA = "delta:"
#: Where mail that leaves the inbox goes, by Graph's own folder names: deleted, and put away. Each has
#: a change feed of its own; its position rides the cursor on a line after the inbox's.
_DELETED, _ARCHIVE = "deleteditems", "archive"
#: Mail in those folders is only named, so a page of it is large.
_DEPARTED_PAGE = 200
#: Ask Graph for bodies as text, not the HTML a client composed.
_TEXT_BODY = {"Prefer": 'outlook.body-content-type="text"'}


class OutlookMessageData(EmailMessageData):
    spec_kind: ClassVar[str] = "ingest.message.email.outlook"
    digest_exclude: ClassVar[frozenset[str]] = frozenset({"raw"})

    raw: Optional[dict] = None


class OutlookConfig(SourceConfig):
    """What an outlook source is configured with."""

    address: str = config_field("", sharing=Sharing.PRIVATE)
    #: Write a read / unread made in Flowpad to the mailbox. Off: Flowpad only follows Outlook.
    mark_read_in_outlook: bool = False
    #: Where Graph is. Empty means Microsoft's own host; a test names a loopback double. Never a secret.
    base_url: str = ""


class OutlookSource(EmailAddressing, MessageSource):

    Config = OutlookConfig
    provider = "outlook"
    durable_cursor = True
    page_size = PAGE_LIMIT
    pages_per_pass = 1
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL}),
        history=History.BOTH,
        threads=Threads.NATIVE,
        thread_read=False,
        send_new=True,
        reply=True,
        send_into_thread=True,
        recipients_max=0,
        people=People.RECIPIENTS,
        files_in=True,
        files_out=FileSupport(kinds=frozenset(FileKind), per_message=20, max_message_bytes=INLINE_ATTACHMENT_BYTES),
        reactions_in=False,
        reactions_out=False,
        reactions_per_actor=0,
        read_marking=True,
        read_state=ReadState.ARRIVAL,
        keeps_unread=True,
        edits=Seen.NEVER,
        deletes=Seen.POLL,
        echoes_sends=False,
        permalink=Link.FORMULA,
        verify=True,
        picker=False,
        calls=Calls.NONE,
        account_key="address",
    )
    connection = "microsoft"
    _client: Optional[Any] = None

    @classmethod
    def own_addresses(cls, binding: SourceBinding) -> tuple[str, ...]:
        return tuple(i for i in binding.account_identities[:1] if "@" in i)  # ``whoami``: the mailbox's address

    async def _open(self) -> None:
        self._client = http.client()

    async def _close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    @property
    def address(self) -> str:
        return str(self.config.get("address") or "").strip()

    def origin(self, key: str, *within: str) -> CloudOrigin:
        return super().origin(key, *(within or (INBOX,)))

    def thread_origin(self, conversation_id: str) -> CloudOrigin:
        return self.origin(f"conversation:{conversation_id}")

    @classmethod
    def connection_probe_url(cls, config):
        """A configured Graph base is verified there (its ``/me``), not on Microsoft's own host."""
        base = str((config or {}).get("base_url") or "").rstrip("/")
        return f"{base}/me" if base else None

    @classmethod
    def permalink(cls, external_id: str, thread_key: str = "") -> str:
        """Outlook on the web opens a message by its Graph id, which the key is not; the inbox is the link."""
        return "https://outlook.live.com/mail/0/inbox" if (external_id or thread_key) else ""

    # ── read ────────────────────────────────────────────────────────────────
    def query(self) -> MessageQuery:
        """The inbox, whole."""
        return MessageQuery()

    async def fetch(
        self, cursor: Optional[str] = None, *, page_size: Optional[int] = None, narrow: Optional[Mapping[str, Any]] = None
    ) -> ChangePage:
        self._require_open()
        query = self.effective_query(narrow)
        if query.conversation is not None:
            raise Unsupported("Outlook lists the inbox; it does not read one conversation")
        limit = self.effective_page_size if page_size is None else positive_int(page_size, "page_size", MAX_PAGE_SIZE)
        if query.before is not None:
            return await self._older(query.before, limit)
        page_header = {"Prefer": f'{_TEXT_BODY["Prefer"]}, odata.maxpagesize={limit}'}
        inbox, at_deleted, at_archived = (cursor.split("\n") + ["", ""])[:3] if isinstance(cursor, str) else (None, "", "")
        if inbox is None:
            params = {"$select": _FIELDS}
            if query.since is not None:
                params["$filter"] = f"receivedDateTime ge {_iso(query.since)}"
            body = await self._graph("GET", f"me/mailFolders/{INBOX}/messages/delta", params=params, headers=page_header)
        else:
            body = await self._graph("GET", _link(inbox), headers=page_header)
        items = [self._item(m) for m in await self._with_attachments(body.get("value") or [])]
        items.sort(key=lambda item: item.data.sent_at or datetime.min.replace(tzinfo=timezone.utc))
        token = _position(body)
        # The two folders are independent of each other: asked together.
        (deleted, at_deleted), (archived, at_archived) = await asyncio.gather(
            self._departed(_DELETED, at_deleted), self._departed(_ARCHIVE, at_archived)
        )
        resume = f"{token}\n{at_deleted}\n{at_archived}" if token and (at_deleted or at_archived) else token or None
        return ChangePage(
            items=(*items, *(self.archive_report(key, archived=True) for key in archived)),
            removed=tuple(self.origin(key) for key in deleted),
            next_cursor=resume if token.startswith(_NEXT) else None,
            resume_cursor=resume,
        )

    async def _departed(self, folder: str, position: str) -> tuple[list[str], str]:
        """One page of ``folder``'s change feed from ``position``: the Message-IDs of the mail that
        arrived in it, and where the next read of it starts. A mailbox with no such folder, or a feed
        position Graph has dropped, starts that folder over on a later pass — it never fails the inbox."""
        prefer = {"Prefer": f"odata.maxpagesize={_DEPARTED_PAGE}"}
        try:
            if position:
                body = await self._graph("GET", _link(position), headers=prefer)
            else:
                params = {"$select": "internetMessageId"}
                body = await self._graph("GET", f"me/mailFolders/{folder}/messages/delta", params=params, headers=prefer)
        except (NotFound, InvalidCursor):
            return [], ""
        arrived = [
            key for m in body.get("value") or []
            if not m.get("@removed") and (key := str(m.get("internetMessageId") or "").strip())
        ]
        return arrived, _position(body) or position

    async def _older(self, before: datetime, limit: int) -> ChangePage:
        """One page of inbox messages received strictly before ``before``, newest first. Neither reads
        nor moves the forward cursor."""
        body = await self._graph(
            "GET",
            f"me/mailFolders/{INBOX}/messages",
            params={
                "$select": _FIELDS,
                "$filter": f"receivedDateTime lt {_iso(before)}",
                "$orderby": "receivedDateTime desc",
                "$top": str(min(limit, 1000)),
            },
            headers=_TEXT_BODY,
        )
        return ChangePage(items=tuple(self._item(m) for m in await self._with_attachments(body.get("value") or [])))

    async def _with_attachments(self, messages: list[dict]) -> list[dict]:
        """The live ``messages`` (not removed, with an id), each one's attachment list filled in: Graph's
        change feed says only ``hasAttachments``, and cannot expand them. At most four listings run at
        once, Graph's per-mailbox concurrency."""
        gate = asyncio.Semaphore(4)

        async def listed(message: dict) -> dict:
            if not message.get("hasAttachments"):
                return message
            async with gate:
                found = await self._graph("GET", f"me/messages/{message['id']}/attachments", params={"$select": "id,name,contentType,size"})
            return {**message, "attachments": found.get("value") or []}

        live = [m for m in messages if not m.get("@removed") and m.get("id")]
        return list(await asyncio.gather(*(listed(m) for m in live)))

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
        key = _key(message)
        sender = (message.get("from") or {}).get("emailAddress") or {}
        address = str(sender.get("address") or "").strip()
        recipients = tuple(
            UserProfile(origin=self.origin(a), name=str(r.get("name") or "") or None, address=a)
            for r in (
                (entry.get("emailAddress") or {})
                for entry in (*(message.get("toRecipients") or []), *(message.get("ccRecipients") or []))
            )
            if (a := str(r.get("address") or "").strip())
        )
        attachments = tuple(
            FileItem(origin=self.origin(f"{key}#{index}"), data=MessageFileData(
                name=str(a.get("name") or f"attachment-{index}"),
                media_type=str(a.get("contentType") or "application/octet-stream"),
                size=a.get("size"),
                as_=kind_of(str(a.get("contentType") or "")),
            ))
            for index, a in enumerate(message.get("attachments") or [])
        )
        conversation = str(message.get("conversationId") or "")
        text = str((message.get("body") or {}).get("content") or "")
        data = OutlookMessageData(
            subject=str(message.get("subject") or "") or None,
            text=text if text.strip() else None,
            conversation=self.thread_origin(conversation) if conversation else None,
            sender=UserProfile(origin=self.origin(address), name=str(sender.get("name") or "") or address or None, address=address) if address else None,
            sent_at=_when(message.get("receivedDateTime")),
            recipients=recipients,
            attachments=attachments,
            read=message.get("isRead") if isinstance(message.get("isRead"), bool) else None,
            raw={"graph_id": message.get("id"), "has_attachments": bool(message.get("hasAttachments"))},
        )
        link = str(message.get("webLink") or "")
        origin = self.origin(key)
        return MessageItem(origin=origin.model_copy(update={"url": link}) if link else origin, data=data)

    # ── read state ──────────────────────────────────────────────────────────
    def writes_read_state(self) -> bool:
        return self.config.get("mark_read_in_outlook") is True

    async def mark_read(self, target: CloudOrigin, read: bool = True) -> None:
        self._require_writable()
        graph_id = await self._graph_id(self._key_of(target))
        if graph_id is None:
            raise NotFound("no such message in this mailbox", origin=target)
        await self._graph("PATCH", f"me/messages/{graph_id}", json={"isRead": read})

    # ── files ───────────────────────────────────────────────────────────────
    def open(self, file: FileItem, *, chunk_size: int = 65536):
        self._require_open()
        return self._stream(file, chunk_size)

    @asynccontextmanager
    async def _stream(self, file: FileItem, chunk_size: int) -> AsyncIterator[AsyncIterator[bytes]]:
        message_key, _, index = self._key_of(file.origin).rpartition("#")
        if not message_key or not index.isdigit():
            raise NotFound("not an Outlook attachment", origin=file.origin)
        graph_id = await self._graph_id(message_key)
        listed = (await self._graph("GET", f"me/messages/{graph_id}/attachments", params={"$select": "id,name"})).get("value") if graph_id else None
        if not listed or int(index) >= len(listed):
            raise NotFound(f"message {message_key} has no attachment {index}", origin=file.origin)
        attachment = await self._graph("GET", f"me/messages/{graph_id}/attachments/{listed[int(index)]['id']}")
        yield chunked(base64.b64decode(str(attachment.get("contentBytes") or "")), chunk_size)

    # ── setup ───────────────────────────────────────────────────────────────
    async def verify(self) -> Verdict:
        if self.credentials.token is None:
            return Verdict(ready=False, detail="No Microsoft connection on this machine yet. Connect Microsoft first.")
        try:
            me, _ = await asyncio.gather(
                self._graph("GET", "me"),
                self._graph("GET", f"me/mailFolders/{INBOX}/messages", params={"$top": "1", "$select": "id"}),
            )
        except AccessDenied:
            return Verdict(ready=False, detail="Microsoft refused to read the mailbox: the connection is missing the mail permissions. Connect Microsoft again from this source.")
        except (NotFound, Rejected, SourceUnavailable) as exc:
            return Verdict(ready=False, detail=f"Microsoft refused the request: {exc}")
        signed_in = {str(me.get(f) or "").casefold() for f in ("mail", "userPrincipalName")} - {""}
        if self.address and signed_in and self.address.casefold() not in signed_in:
            return Verdict(ready=False, detail=f"Microsoft is connected as {sorted(signed_in)[0]}, not {self.address}. Connect the right account, or change the address.")
        return Verdict(ready=True, detail=f"Reading the inbox of {self.address or sorted(signed_in or {'this account'})[0]}.")

    async def whoami(self) -> tuple[UserProfile, ...]:
        me = await self._graph("GET", "me")
        address = str(me.get("mail") or me.get("userPrincipalName") or "").strip()
        return (UserProfile(origin=self.origin(address), name=str(me.get("displayName") or "") or address or None, address=address),) if address else ()

    # ── send ────────────────────────────────────────────────────────────────
    async def send(self, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if (data.conversation is None) == (not data.recipients):
            raise ValueError("address exactly one of a conversation or recipients")
        if data.conversation is not None:
            latest = await self._latest_in(self._conversation_of(data.conversation))
            if latest is None:
                raise NotFound("no message in that Outlook conversation to continue")
            return await self._reply_to(latest, data, None)
        draft = await self._graph("POST", "me/messages", json={
            "subject": getattr(data, "subject", None) or "",
            "toRecipients": _recipients(data.recipients),
            **_copied(data),
            **_content(data),
        })
        return await self._send_draft(draft, data, None)

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if data.conversation is not None or data.recipients:
            raise ValueError("a reply is routed from the message it answers; leave conversation and recipients empty")
        graph_id = await self._graph_id(self._key_of(origin))
        if graph_id is None:
            raise NotFound(f"no message {origin.key} in this mailbox", origin=origin)
        return await self._reply_to(graph_id, data, origin)

    async def _reply_to(self, graph_id: str, data: MessageData, answered: Optional[CloudOrigin]) -> MessageItem:
        draft = await self._graph("POST", f"me/messages/{graph_id}/createReply", json={"message": {**_copied(data), **_content(data)}})
        return await self._send_draft(draft, data, answered)

    async def _send_draft(self, draft: dict, data: MessageData, answered: Optional[CloudOrigin]) -> MessageItem:
        draft_id = str(draft.get("id") or "")
        if not draft_id:
            raise OutcomeUnknown("Microsoft created no draft to send")
        await self._graph("POST", f"me/messages/{draft_id}/send")
        conversation = str(draft.get("conversationId") or "")
        sent = OutlookMessageData(
            text=data.text,
            subject=str(draft.get("subject") or "") or getattr(data, "subject", None),
            conversation=self.thread_origin(conversation) if conversation else data.conversation,
            recipients=data.recipients,
            in_reply_to=answered,
            sent_at=datetime.now(timezone.utc),
        )
        return MessageItem(origin=self.origin(_key(draft)), data=sent)

    async def _latest_in(self, conversation_id: str) -> Optional[str]:
        """The Graph id of a conversation's newest message. Graph refuses ``$orderby`` beside this filter,
        so the order is decided here."""
        body = await self._graph("GET", "me/messages", params={
            "$filter": f"conversationId eq '{_quoted(conversation_id)}'", "$select": "id,receivedDateTime", "$top": "50",
        })
        found = [m for m in body.get("value") or [] if m.get("id")]
        return str(max(found, key=lambda m: str(m.get("receivedDateTime") or ""))["id"]) if found else None

    async def _graph_id(self, key: str) -> Optional[str]:
        """Graph's id of the message ``key`` names (its Message-ID, or ``graph:<id>``)."""
        if key.startswith("graph:"):
            return key[len("graph:"):] or None
        body = await self._graph("GET", "me/messages", params={
            "$filter": f"internetMessageId eq '{_quoted(key)}'", "$select": "id", "$top": "1",
        })
        found = body.get("value") or []
        return str(found[0]["id"]) if found and found[0].get("id") else None

    # ── transport ───────────────────────────────────────────────────────────
    def _key_of(self, origin: object) -> str:
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        if origin.kind != self._scope.kind:
            raise ValueError(f"{origin!r} is outside this source's scope")
        return origin.key

    def _conversation_of(self, conversation: object) -> str:
        key = self._key_of(conversation)
        if not key.startswith("conversation:"):
            raise NotFound(f"{conversation!r} names no Outlook conversation", origin=conversation)
        return key[len("conversation:"):]

    async def _graph(self, verb: str, path: str, *, headers: Optional[dict] = None, **kwargs: Any) -> dict:
        """One Graph call; Graph's own sentence rides the error."""
        if self.credentials.token is None:
            raise AccessDenied("No Microsoft connection on this machine. Connect Microsoft, then verify the source.")
        base = str(self.config.get("base_url") or GRAPH_API_BASE).rstrip("/")
        url = path if path.startswith("http") else f"{base}/{path}"
        sent = {"Authorization": f"Bearer {self.credentials.token.get_secret_value()}", **(headers or {})}
        refused = (400, 401, 403, 404, 410)
        async with (nullcontext(self._client) if self._client is not None else http.client()) as client:
            response = await http.request(client, verb, url, headers=sent, ok_statuses=refused, **kwargs)
        try:
            body = response.json() if response.content else {}
        except ValueError as exc:
            raise SourceUnavailable(f"Microsoft answered {verb} {path} with undecodable JSON") from exc
        if response.status_code >= 400:
            error = (body.get("error") or {}) if isinstance(body, dict) else {}
            message = str(error.get("message") or "").strip() or f"HTTP {response.status_code}"
            if response.status_code == 410 or str(error.get("code") or "") in {"SyncStateNotFound", "SyncStateInvalid"}:
                raise InvalidCursor(f"Microsoft: the mailbox sync expired ({message})")
            raise http.error_for_status(response.status_code, reason=f"Microsoft: {message}", headers=response.headers)
        return body if isinstance(body, dict) else {}


def _key(message: dict) -> str:
    """What names a message here: its RFC Message-ID, else its Graph id."""
    return str(message.get("internetMessageId") or "").strip() or f"graph:{message.get('id') or ''}"


def _position(body: dict) -> str:
    """Where a change feed's answer says its next read starts: the rest of this sync, else the next one."""
    more, done = str(body.get("@odata.nextLink") or ""), str(body.get("@odata.deltaLink") or "")
    return _NEXT + more if more else (_DELTA + done if done else "")


def _link(cursor: object) -> str:
    if not isinstance(cursor, str):
        raise TypeError(f"cursor must be a string, got {type(cursor).__name__}")
    for prefix in (_NEXT, _DELTA):
        if cursor.startswith(prefix) and cursor[len(prefix):].startswith("http"):
            return cursor[len(prefix):]
    raise InvalidCursor("not an Outlook cursor")


def _attachments(data: MessageData) -> list[dict]:
    out = []
    for file in data.attachments:
        payload = read_file(file)
        if len(payload) > INLINE_ATTACHMENT_BYTES:
            raise Unsupported(f"{file.data.name} is over 3 MB; Outlook takes larger files only by upload, which this source does not do yet")
        out.append({
            "@odata.type": "#microsoft.graph.fileAttachment",
            "name": file.data.name,
            "contentType": file.data.media_type or "application/octet-stream",
            "contentBytes": base64.b64encode(payload).decode(),
        })
    return out


def _check_outgoing(data: object) -> None:
    if not isinstance(data, MessageData):
        raise TypeError(f"expected MessageData, got {type(data).__name__}")
    if not (data.text or "").strip() and not data.attachments:
        raise ValueError("an Outlook message needs text or a file")
    if data.sender is not None or data.in_reply_to is not None or data.sent_at is not None:
        raise ValueError("sender, in_reply_to and sent_at are assigned by the provider")
    check_files(data.attachments, OutlookSource.files, title="Outlook", text=data.text)


def _quoted(value: str) -> str:
    """A value inside an OData string literal: a single quote doubles."""
    return value.replace("'", "''")


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


__all__ = ["GRAPH_API_BASE", "INBOX", "OutlookConfig", "OutlookMessageData", "OutlookSource"]


def _recipients(people) -> list[dict[str, Any]]:
    """``people`` as Graph takes a To or Cc line."""
    return [{"emailAddress": {"address": a}} for a in addresses(people)]


def _copied(data: MessageData) -> dict[str, Any]:
    """The Cc line of an outgoing message; nothing when nobody is copied."""
    return {"ccRecipients": cc} if (cc := _recipients(getattr(data, "cc", ()) or ())) else {}


def _content(data: MessageData) -> dict[str, Any]:
    """The body (and attachments) of an outgoing message, as Graph takes them."""
    return {"body": {"contentType": "Text", "content": data.text or ""}, **({"attachments": _attachments(data)} if data.attachments else {})}
