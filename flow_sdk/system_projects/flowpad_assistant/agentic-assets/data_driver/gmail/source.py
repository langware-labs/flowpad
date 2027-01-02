"""``GmailSource`` — a Gmail mailbox, by one of two ways in, both given by the ``gmail`` credential and never
stored on the row: a Google sign-in reads and sends through the Gmail API (``api.py``), an address with an app
password (``GMAIL_APP_PASSWORD``) through IMAP and SMTP, here. A message and a thread have the same names both
ways, so a source can change its way and keep its mail. IMAP is blocking, so every mailbox call runs in a worker
thread and a cancellation settles before it propagates.

**The IMAP cursor is the UID pair.** IMAP UIDs are monotonic within one UIDVALIDITY, so the resume
cursor is ``(uid_validity, last_uid)``; a changed UIDVALIDITY starts the mailbox over. RFC
Message-ID stays the record's identity (shared with every other mail transport); the UID pair is
only the stable fallback for mail without one.

**Replies route from the answered message.** Its sender, subject and thread come from All Mail —
where our own sent mail also lives, so a reply to a message we sent routes too. A conversation
send continues the thread's latest message, because email continues a thread by replying.

**Files ride the message.** Outgoing files are MIME attachments of the one message (up to Gmail's
25 MB); inbound attachments are named ``<message key>#<n>`` in the order the message lists them.
The traversal already holds the whole RFC822, so ``open`` serves this session's copy, and re-fetches
the message from All Mail by its key when handed an attachment the session never read.
"""
from __future__ import annotations

import imaplib
import re
import smtplib
import socket
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from email.utils import formatdate, getaddresses, make_msgid, parseaddr, parsedate_to_datetime
from functools import partial
from typing import Any, AsyncGenerator, AsyncIterator, ClassVar, Iterator, Mapping, Optional, Sequence

import httpx

from flow_sdk.sources import http
from flow_sdk.sources.base import on_stop, positive_int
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
from flow_sdk.sources.charsets import body_text, header_text
from flow_sdk.sources.config import Sharing, SourceConfig, config_field
from flow_sdk.sources.email import EmailAddressing, add_calendar_reply, addresses, calendar_part, sender_vouched
from flow_sdk.sources.errors import (
    AccessDenied,
    InvalidCursor,
    NotFound,
    Rejected,
    SourceUnavailable,
    Unsupported,
)
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.files import FileSupport, check_files, chunked, kind_of, read_file
from flow_sdk.sources.protocols import InviteAnswering, Verdict
from flow_sdk.sources.values.items import (
    EmailMessageData,
    FileItem,
    FileKind,
    MessageData,
    MessageFileData,
    MessageItem,
    ReadData,
    ReadItem,
    UserProfile,
)
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.page import MAX_PAGE_SIZE, ChangePage
from flow_sdk.sources.values.query import MessageQuery

from .api import INBOX as INBOX_LABEL
from .api import TRASH, GmailApi, Mail

IMAP_HOST = "imap.gmail.com"
IMAP_SSL_PORT = 993
SMTP_HOST = "smtp.gmail.com"
SMTP_SSL_PORT = 465
#: A host here is reached in the clear: a test double on this machine, never Google.
INBOX = "INBOX"
ALL_MAIL = "[Gmail]/All Mail"
#: One bounded prefix per page; the UID cursor resumes at the next message.
PAGE_LIMIT = 50

_RESUME = "uid:"
_FULL = "(UID X-GM-THRID FLAGS RFC822)"
#: What a flag change is read with: the flags, and the Message-ID that names the message here.
_FLAGGED = "(UID FLAGS BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"
_SEEN = rb"\Seen"
#: What mail that left the inbox is read with: the Message-ID that names it here, and (in All Mail) its labels.
_NAMED = "(UID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"
_LABELLED = "(UID X-GM-LABELS BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"
#: Gmail's own label of mail in the inbox, as a FETCH response spells it (quoted or not).
_IN_INBOX = rb"\inbox"
_FOLDER_RE = re.compile(rb'^\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$')
_DATED = "(UID BODY.PEEK[HEADER.FIELDS (DATE)])"
_ROUTING = "(UID X-GM-THRID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM TO REPLY-TO SUBJECT)])"
_UID_RE = re.compile(rb"\bUID\s+(\d+)\b", re.IGNORECASE)
_THREAD_RE = re.compile(rb"\bX-GM-THRID\s+(\d+)\b", re.IGNORECASE)
_FLAGS_RE = re.compile(rb"\bFLAGS\s+\(([^)]*)\)", re.IGNORECASE)
_MODSEQ_RE = re.compile(rb"(\d+)")
_UID_VALIDITY_RE = re.compile(rb"(?:UIDVALIDITY\s+)?(\d+)", re.IGNORECASE)


class GmailMessageData(EmailMessageData):
    spec_kind: ClassVar[str] = "ingest.message.email.gmail"
    digest_exclude: ClassVar[frozenset[str]] = frozenset({"raw"})

    raw: Optional[dict] = None


@dataclass(frozen=True)
class FetchedMessage:
    uid: int
    thread_id: str
    raw: bytes
    #: Whether the owner has read it (``\Seen``); ``None`` when the fetch did not ask for flags.
    seen: Optional[bool] = None


@dataclass(frozen=True)
class Snapshot:
    uid_validity: str
    messages: tuple[FetchedMessage, ...]
    more: bool = False
    #: The mailbox's change counter at this read (CONDSTORE ``HIGHESTMODSEQ``); 0 when the server keeps none.
    modseq: int = 0
    #: Messages whose flags changed since the counter the read was given: headers and ``seen`` only.
    flagged: tuple[FetchedMessage, ...] = ()
    #: Message-IDs of the mail moved to Trash since ``trash`` was last read: deleted, as far as an inbox goes.
    trashed: tuple[str, ...] = ()
    #: ``(Message-ID, still in the inbox)`` of the mail whose labels changed since the counter.
    labelled: tuple[tuple[str, bool], ...] = ()
    #: Where the Trash folder is read up to (``<UIDVALIDITY>.<last UID>``).
    trash: str = ""


class LoginRefused(Exception):
    """An IMAP login refusal, told apart from protocol and network failures."""


class GmailConfig(SourceConfig):
    """What a gmail source is configured with. The hosts are ``host[:port]``; empty is Google's own
    server over SSL, a loopback host is a local double reached without TLS."""

    address: str = config_field("", sharing=Sharing.PRIVATE)
    imap_host: str = ""
    smtp_host: str = ""
    #: Write a read / unread made in Flowpad to the mailbox. Off: Flowpad only follows Gmail.
    mark_read_in_gmail: bool = False
    #: Where the Gmail API is. Empty means Google's own host; a test names a loopback double. Never a secret.
    base_url: str = ""


class GmailSource(EmailAddressing, MessageSource, InviteAnswering):

    Config = GmailConfig
    provider = "gmail"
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
        files_out=FileSupport(kinds=frozenset(FileKind), per_message=50, max_message_bytes=25_000_000),
        reactions_in=False,
        reactions_out=False,
        reactions_per_actor=0,
        read_marking=True,
        read_state=ReadState.FOLLOWED,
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

    @classmethod
    def own_addresses(cls, binding: SourceBinding) -> tuple[str, ...]:
        named = str(binding.config.get("address") or "").strip()
        return (named,) if named else tuple(i for i in binding.account_identities[:1] if "@" in i)  # ``whoami``

    async def _open(self) -> None:
        await super()._open()
        #: Attachment bytes of the messages this session read — ``open`` serves them without a round trip.
        self._blobs: dict[CloudOrigin, bytes] = {}
        self._http: Optional[httpx.AsyncClient] = http.client() if self.credentials.token is not None else None

    async def _close(self) -> None:
        self._blobs = {}
        if self._http is not None:
            await self._http.aclose()
            self._http = None
        await super()._close()

    # ── setup ───────────────────────────────────────────────────────────────
    async def verify(self) -> Verdict:
        """One look at the mailbox by the way in the person set up: none yet, or one Google refuses, is a setup still owed."""
        api = self._api()
        try:
            address, mailbox = self.address, self._mailbox() if api is None else None
        except (AccessDenied, Rejected) as exc:
            return Verdict(ready=False, detail=exc.message)
        try:
            if api is None:
                await self._imap(check_login, mailbox)
            elif not _same_mailbox(address, theirs := str((await api.profile()).get("emailAddress") or "")):
                return Verdict(ready=False, detail=f"The Google sign-in is {theirs}, and this source reads {address}.")
        except AccessDenied as exc:
            return Verdict(ready=False, detail=exc.message, refused=True)
        return Verdict(ready=True, detail=f"Reading {address}.")

    async def whoami(self) -> tuple[UserProfile, ...]:
        """The mailbox's address as this source names it, and as Google does where that is another spelling of it."""
        api, names = self._api(), [self.address]
        if api is not None and (theirs := str((await api.profile()).get("emailAddress") or "")):
            names = [names[0], theirs] if _same_mailbox(names[0], theirs) else [theirs]
        return tuple(UserProfile(origin=self.origin(name), name=name, address=name) for name in dict.fromkeys(names))

    @classmethod
    def resume_at(cls, uid_validity: str, last_uid: int, modseq: int = 0, trash: str = "") -> str:
        """Where the next read starts: after ``last_uid``, and — when the server counts changes —
        with the flag and label changes made since ``modseq`` and the mail trashed after ``trash``."""
        fields = [uid_validity, str(int(last_uid))]
        if modseq:
            fields.append(str(int(modseq)))
            if trash:
                fields.append(trash)
        return _RESUME + ":".join(fields)

    # ── what the application asks ───────────────────────────────────────────
    @classmethod
    def permalink(cls, external_id: str, thread_key: str = "") -> str:
        """Gmail's own UI, by thread (else the message). A formula, never a model-composed string:
        the link is digested, so a URL formatted differently on the next poll would rewrite the corpus."""
        if not (external_id or thread_key):
            return ""
        return f"https://mail.google.com/mail/u/0/#all/{thread_key or external_id}"

    @property
    def address(self) -> str:
        """The row's own address (so aliases are explicit), else the operator's ``GMAIL_ADDRESS``, else
        the Google account that signed in."""
        fallback = self.credentials.values.get("GMAIL_ADDRESS")
        address = str(
            self.config.get("address") or (fallback.get_secret_value() if fallback else "") or self.credentials.identity
        ).strip()
        if not address:
            raise Rejected("config.address or GMAIL_ADDRESS is required")
        return address

    def origin(self, key: str, *within: str) -> CloudOrigin:
        return super().origin(key, *(within or (INBOX,)))

    def thread_origin(self, thread_id: str) -> CloudOrigin:
        return self.origin(f"{self.address.casefold()}:{thread_id}")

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
            raise Unsupported("Gmail lists the inbox; it does not read one thread")
        limit = self.effective_page_size if page_size is None else positive_int(page_size, "page_size", MAX_PAGE_SIZE)
        if (api := self._api()) is not None:
            return await self._fetch_api(api, cursor, query, limit)
        if query.before is not None:
            # One page of history, newest first: no cursor read or written, no `since` window.
            snapshot = await self._imap(list_before, self._mailbox(), query.before, limit)
            return ChangePage(items=tuple(self._item(snapshot.uid_validity, message) for message in snapshot.messages))
        validity, floor, modseq, trash = _decode(cursor)
        since = query.since if cursor is None else None
        snapshot = await self._imap(list_inbox, self._mailbox(), validity, floor, since, limit, modseq, trash)
        floor = floor if validity == snapshot.uid_validity else 0
        last = max((message.uid for message in snapshot.messages), default=floor)
        token = self.resume_at(snapshot.uid_validity, last, snapshot.modseq, snapshot.trash) if last else None
        return ChangePage(
            items=(
                *(self._item(snapshot.uid_validity, message) for message in snapshot.messages),
                *(self._read_item(snapshot.uid_validity, message) for message in snapshot.flagged),
                *(self.archive_report(key, archived=not kept) for key, kept in snapshot.labelled),
            ),
            removed=tuple(self.origin(key) for key in snapshot.trashed),
            next_cursor=token if snapshot.more and token else None,
            resume_cursor=token,
        )

    async def _fetch_api(self, api: GmailApi, cursor: Optional[str], query: MessageQuery, limit: int) -> ChangePage:
        if query.before is not None:
            dated = [(item.data.sent_at, item) for item in (self._item("", mail) for mail in await api.before(query.before, limit))]
            older = sorted((d for d in dated if d[0] is not None and d[0] < query.before), key=lambda d: d[0], reverse=True)
            return ChangePage(items=tuple(item for _, item in older[:limit]))
        found = await api.changes(cursor, query.since if cursor is None else None, limit)
        changed = [(_key("", mail, _header(mail.raw, "Message-ID")), mail) for mail in found.changed]
        kept = [(key, mail) for key, mail in changed if TRASH not in mail.labels]
        return ChangePage(
            items=(
                *(self._item("", mail) for mail in found.messages),
                *(self._read_item("", mail) for _, mail in kept),
                *(self.archive_report(key, archived=INBOX_LABEL not in mail.labels) for key, mail in kept),
            ),
            removed=tuple(self.origin(key) for key, mail in changed if TRASH in mail.labels),
            next_cursor=found.resume if found.more else None,
            resume_cursor=found.resume,
        )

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

    async def find_reply(self, message_id: str) -> Optional[MessageItem]:
        """The newest inbox message whose ``In-Reply-To`` names ``message_id``, or ``None``."""
        if (api := self._api()) is not None:
            sent = await api.find(message_id)
            wanted = message_id.strip().casefold()
            replies = [m for m in (await api.thread(sent.thread_id) if sent else ()) if INBOX_LABEL in m.labels and wanted in _in_reply_to_ids(m.raw)]
            found = await api.whole(_key("", replies[-1], _header(replies[-1].raw, "Message-ID"))) if replies else None
            return self._item("", found) if found is not None else None
        snapshot = await self._imap(find_reply_inbox, self._mailbox(), message_id)
        return self._item(snapshot.uid_validity, snapshot.messages[-1]) if snapshot.messages else None

    def _read_item(self, uid_validity: str, fetched: "FetchedMessage | Mail") -> ReadItem:
        """A flag change as a read-state report on the message ``_item`` made of it (the same key)."""
        message = BytesParser(policy=policy.default).parsebytes(fetched.raw, headersonly=True)
        key = _key(uid_validity, fetched, str(message.get("Message-ID") or "").strip())
        return ReadItem(origin=self.origin(f"{key}#read"), data=ReadData(target=self.origin(key), read=bool(fetched.seen)))

    def writes_read_state(self) -> bool:
        return self.config.get("mark_read_in_gmail") is True

    async def mark_read(self, target: CloudOrigin, read: bool = True) -> None:
        """Mark the message read or unread in the mailbox."""
        self._require_writable()
        key, api = self._key_of(target), self._api()
        if not (await self._imap(store_seen, self._mailbox(), key, read) if api is None else await api.store_seen(key, read)):
            raise NotFound("no such message in this mailbox", origin=target)

    def _item(self, uid_validity: str, fetched: "FetchedMessage | Mail") -> MessageItem:
        message = BytesParser(policy=policy.default).parsebytes(fetched.raw)
        sender_header, to_header, subject = (header_text(message, h) for h in ("From", "To", "Subject"))
        name, sender = parseaddr(sender_header)
        if not sender_vouched(message, sender):
            # Mail that only claims its sender names none: it is nobody's on an allowlist or a contact card.
            # What it claimed stays in ``raw["from"]``.
            name = sender = ""
        message_id = str(message.get("Message-ID") or "").strip()
        replied = str(message.get("In-Reply-To") or "").strip()
        thread = fetched.thread_id.strip()
        key = _key(uid_validity, fetched, message_id)
        attachments, blobs = [], getattr(self, "_blobs", None)
        for index, (file_name, media_type, payload) in enumerate(message_attachments(message)):
            origin = self.origin(f"{key}#{index}")
            if blobs is not None:
                blobs[origin] = payload
            file = MessageFileData(name=file_name, media_type=media_type, size=len(payload), as_=kind_of(media_type))
            attachments.append(FileItem(origin=origin, data=file))
        pairs = getaddresses([to_header, header_text(message, "Cc")])
        data = GmailMessageData(
            subject=subject or None,
            text=body if (body := message_body(message)).strip() else None,
            conversation=self.thread_origin(thread) if thread else None,
            sender=UserProfile(origin=self.origin(sender), name=name or sender or None, address=sender) if sender else None,
            sent_at=message_date(message),
            in_reply_to=self.origin(replied) if replied else None,
            recipients=tuple(UserProfile(origin=self.origin(addr), name=n or None, address=addr) for n, addr in pairs if addr),
            attachments=tuple(attachments),
            read=fetched.seen,
            raw={
                **({"gmail_id": fetched.id} if isinstance(fetched, Mail) else {"imap_uid": fetched.uid, "uid_validity": uid_validity}),
                "gmail_thread_id": thread, "message_id": message_id,
                "in_reply_to": replied, "from": sender_header, "to": to_header,
                "subject": subject,
            },
        )
        return MessageItem(origin=self.origin(key), data=data)

    # ── files ───────────────────────────────────────────────────────────────
    def open(self, file: FileItem, *, chunk_size: int = 65536):
        self._require_open()
        return self._stream(file, chunk_size)

    @asynccontextmanager
    async def _stream(self, file: FileItem, chunk_size: int) -> AsyncIterator[AsyncIterator[bytes]]:
        blob = self._blobs.get(file.origin)
        if blob is None:
            message_key, _, index = self._key_of(file.origin).rpartition("#")
            if not message_key or not index.isdigit():
                raise NotFound("not a Gmail attachment", origin=file.origin)
            if (api := self._api()) is not None:
                fetched = ("", mail) if (mail := await api.whole(message_key)) is not None else None
            else:
                fetched = await self._imap(fetch_full, self._mailbox(), message_key)
            if fetched is None:
                raise NotFound(f"no message {message_key} in this mailbox", origin=file.origin)
            self._item(fetched[0], fetched[1])
            blob = self._blobs.get(file.origin)
            if blob is None:
                raise NotFound(f"message {message_key} has no attachment {index}", origin=file.origin)
        yield chunked(blob, chunk_size)

    # ── send ────────────────────────────────────────────────────────────────
    async def send(self, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if (data.conversation is None) == (not data.recipients):
            raise ValueError("address exactly one of a conversation or recipients")
        if data.conversation is not None:
            thread, api = self._thread_of(data.conversation), self._api()
            if api is None:
                latest = await self._imap(latest_in_thread, self._mailbox(), thread)
            else:
                latest = next(reversed(await api.thread(thread)), None)
            if latest is None:
                raise NotFound("no message in that Gmail thread to continue")
            return await self._reply_to(latest, data, None, conversation=data.conversation)
        recipient = ", ".join(addresses(data.recipients))
        sent = await self._deliver(recipient, data, subject=getattr(data, "subject", None) or "", in_reply_to="")
        if sent.data.conversation is not None:
            return sent
        found = await self._imap(find_message, self._mailbox(), sent.origin.key)
        thread = found.thread_id if found is not None else ""
        return MessageItem(origin=sent.origin, data=sent.data.model_copy(update={"conversation": self.thread_origin(thread) if thread else None}))

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if data.conversation is not None or data.recipients:
            raise ValueError("a reply is routed from the message it answers; leave conversation and recipients empty")
        answered = await self._find(self._key_of(origin))
        if answered is None:
            raise NotFound(f"no message {origin.key} in this mailbox", origin=origin)
        return await self._reply_to(answered, data, origin)

    async def answer_invite(self, target: CloudOrigin, ics: str, subject: str, organizer: str) -> MessageItem:
        """Mail ``ics`` (a ``METHOD:REPLY``) to the invite's ``organizer``, threaded under the invite."""
        self._require_open()
        answered = await self._find(self._key_of(target))
        if answered is None:
            raise NotFound(f"no message {target.key} in this mailbox", origin=target)
        data = EmailMessageData(text=subject, subject=subject)
        return await self._reply_to(answered, data, target, recipient=organizer, calendar=ics)

    async def _find(self, key: str) -> "FetchedMessage | Mail | None":
        """The routing headers of one message in this mailbox."""
        api = self._api()
        return await self._imap(find_message, self._mailbox(), key) if api is None else await api.find(key)

    async def _reply_to(
        self, answered: "FetchedMessage | Mail", data: MessageData, answered_origin: Optional[CloudOrigin], *,
        conversation: Optional[CloudOrigin] = None, recipient: str = "", calendar: str = "",
    ) -> MessageItem:
        headers = BytesParser(policy=policy.default).parsebytes(answered.raw, headersonly=True)
        message_id = str(headers.get("Message-ID") or "").strip()
        author = parseaddr(str(headers.get("Reply-To") or headers.get("From") or ""))[1]
        author = recipient or author
        if not recipient and author.casefold() == self.address.casefold():
            # Answering our own message continues with whoever it was addressed to.
            author = next((addr for _, addr in getaddresses([str(headers.get("To") or "")]) if addr), author)
        subject = getattr(data, "subject", None) or _reply_subject(header_text(headers, "Subject"))
        sent = await self._deliver(
            author, data, subject=subject, in_reply_to=message_id, calendar=calendar, thread=answered.thread_id
        )
        thread = conversation or (self.thread_origin(answered.thread_id) if answered.thread_id else None)
        update = {"conversation": thread, "in_reply_to": answered_origin or self.origin(message_id)}
        return MessageItem(origin=sent.origin, data=sent.data.model_copy(update=update))

    async def _deliver(
        self, recipient: str, data: MessageData, *, subject: str, in_reply_to: str, calendar: str = "", thread: str = ""
    ) -> MessageItem:
        """Send one message; its ``conversation`` is set when the send itself says which thread it is in."""
        # Again here: an answered mail's Reply-To may have changed who it goes to.
        copied = self.copies(", ".join(addresses(getattr(data, "cc", ()) or ())), to=recipient)
        # Built in a worker thread: the attachments are read from disk.
        message = await self._blocking(partial(
            smtp_message, sender=self.address, recipient=recipient, text=data.text or "", subject=subject, in_reply_to=in_reply_to, files=data.attachments,
            calendar=calendar, cc=addresses(copied),
        ))
        sent = EmailMessageData(text=data.text, subject=subject or None, sent_at=datetime.now(timezone.utc), attachments=data.attachments)
        if (api := self._api()) is not None:
            filed = await api.send(await self._blocking(partial(message.as_bytes, policy=policy.SMTP)), thread)
            sent = sent.model_copy(update={"conversation": self.thread_origin(filed.thread_id) if filed.thread_id else None})
            return MessageItem(origin=self.origin(_header(filed.raw, "Message-ID") or str(message["Message-ID"])), data=sent)
        try:
            await self._blocking(send_smtp, self._mailbox(self.config.get("smtp_host")), message)
        except smtplib.SMTPAuthenticationError as exc:
            raise AccessDenied(f"Gmail refused the SMTP login: {exc}") from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise Rejected(f"Gmail refused the recipient: {exc}") from exc
        except smtplib.SMTPException as exc:
            raise SourceUnavailable(f"SMTP: {exc}") from exc
        return MessageItem(origin=self.origin(str(message["Message-ID"])), data=sent)

    # ── transport ───────────────────────────────────────────────────────────
    def _api(self) -> Optional[GmailApi]:
        """The mailbox through the Google sign-in; ``None`` for a source with an app password, which uses IMAP."""
        if self.credentials.token is None:
            return None
        return GmailApi(
            self.credentials.token.get_secret_value(), base=str(self.config.get("base_url") or ""), client=getattr(self, "_http", None)
        )

    def _mailbox(self, host: Any = None) -> "Mailbox":
        """The account and its app password. ``host`` is the server (default: the IMAP one)."""
        host = str((self.config.get("imap_host") if host is None else host) or "")
        return Mailbox(self.address, self._password(), host)

    def _password(self) -> str:
        """``GMAIL_APP_PASSWORD``, with presentation whitespace dropped — Google shows an app password
        in four spaced groups."""
        secret = self.credentials.values.get("GMAIL_APP_PASSWORD")
        password = "".join(secret.get_secret_value().split()) if secret is not None else ""
        if not password:
            raise AccessDenied("Add an app password")
        return password

    async def _imap(self, fn: Any, *args: Any) -> Any:
        try:
            return await self._blocking(fn, *args)
        except LoginRefused as exc:
            raise AccessDenied(f"Gmail refused the login: {exc}") from exc
        except (imaplib.IMAP4.error, EOFError) as exc:
            raise SourceUnavailable(f"IMAP: {exc}") from exc

    def _key_of(self, origin: object) -> str:
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        if origin != self.origin(origin.key):
            raise ValueError(f"{origin!r} is outside this source's scope")
        return origin.key

    def _thread_of(self, conversation: object) -> str:
        prefix, _, thread = self._key_of(conversation).rpartition(":")
        if prefix != self.address.casefold() or not thread.isdigit():
            raise NotFound(f"{conversation!r} is not a Gmail thread in this mailbox")
        return thread


# ── blocking IMAP / SMTP, run in a worker thread ────────────────────────────


@dataclass(frozen=True)
class Mailbox:
    """One login: the account, its app password, and where its server is (``""`` is Google's)."""

    address: str
    password: str
    host: str = ""


def endpoint(spec: str, default_host: str, default_port: int) -> tuple[str, int, bool]:
    """``[scheme://]host[:port]`` → ``(host, port, tls)``. TLS unless the scheme says plain
    (``imap://`` / ``smtp://``); empty parts take the defaults. The value decides the transport —
    never the hostname, so a tunnelled mailbox on localhost still speaks TLS unless told otherwise."""
    scheme, _, rest = str(spec or "").strip().rpartition("://")
    host, _, port = rest.rpartition(":")
    if not host:
        host, port = port, ""
    return host or default_host, int(port) if port.isdigit() else default_port, scheme.lower() not in ("imap", "smtp")


def _free_on_stop(sock: socket.socket) -> socket.socket:
    """Let the engine free this connection when it stops the read or send it is part of (its limit, a
    person's Stop): shutting the socket returns a call blocked on it -- the TLS handshake, the greeting, a
    FETCH the server never answers. The read limit is the one deadline; the socket gets none of its own."""

    def shut() -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    on_stop(shut)
    return sock


class IMAP_PLAIN(imaplib.IMAP4):
    def _create_socket(self, timeout):
        return _free_on_stop(super()._create_socket(timeout))


class IMAP_TLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        # Registered BEFORE the handshake: a server that accepts and never answers blocks right there.
        sock = _free_on_stop(imaplib.IMAP4._create_socket(self, timeout))
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


class SMTP_PLAIN(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _free_on_stop(super()._get_socket(host, port, timeout))


class SMTP_TLS(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        sock = _free_on_stop(smtplib.SMTP._get_socket(self, host, port, timeout))
        return self.context.wrap_socket(sock, server_hostname=self._host)


def imap_client(host_spec: str = "") -> imaplib.IMAP4:
    host, port, tls = endpoint(host_spec, IMAP_HOST, IMAP_SSL_PORT)
    return IMAP_TLS(host, port) if tls else IMAP_PLAIN(host, port)


def smtp_client(host_spec: str = "") -> smtplib.SMTP:
    host, port, tls = endpoint(host_spec, SMTP_HOST, SMTP_SSL_PORT)
    return SMTP_TLS(host, port) if tls else SMTP_PLAIN(host, port)


def list_inbox(
    mailbox: Mailbox, saved_validity: str, floor: int, since: Optional[datetime], limit: int, modseq: int = 0, trash: str = ""
) -> Snapshot:
    """One page of new INBOX messages, and — given the change counter of the last read — what changed
    since: the messages whose flags changed (read in Gmail, marked unread there), and the mail that
    left the inbox (``_departed``). A mailbox where nothing changed is asked for the new mail only."""
    client, uid_validity = open_inbox(mailbox)
    try:
        floor = floor if saved_validity == uid_validity else 0
        current = _highest_modseq(client)
        flagged: tuple[FetchedMessage, ...] = ()
        changed = bool(modseq) and current > modseq
        if changed and saved_validity == uid_validity:
            status, parts = client.uid("FETCH", "1:*", f"{_FLAGGED} (CHANGEDSINCE {modseq})")
            _require_ok(status, "fetch changed flags")
            flagged = _parse_fetched(parts)
        if floor:
            status, data = client.uid("SEARCH", None, f"UID {floor + 1}:*")
        elif since is not None:
            status, data = client.uid("SEARCH", None, "SINCE", since.strftime("%d-%b-%Y"))
        else:
            status, data = client.uid("SEARCH", None, "ALL")
        _require_ok(status, "search INBOX")
        # `UID n:*` answers the highest UID even when nothing is newer: filter, never trust.
        uids = [uid for uid in _uids(data) if uid > floor]
        messages = _fetch_messages(client, uids[:limit])
        # Last: these select other folders. The first read with a change counter only records where
        # Trash stands; mail archived before it stays as it is.
        trashed: tuple[str, ...] = ()
        labelled: tuple[tuple[str, bool], ...] = ()
        if current and (changed or not trash):
            trashed, labelled, trash = _departed(client, modseq, trash)
        return Snapshot(
            uid_validity, messages, more=len(uids) > limit, modseq=current, flagged=flagged,
            trashed=trashed, labelled=labelled, trash=trash,
        )
    finally:
        close_inbox(client)


def _departed(client: imaplib.IMAP4, modseq: int, trash: str) -> tuple[tuple[str, ...], tuple[tuple[str, bool], ...], str]:
    """The mail that left the inbox since the last read, by Message-ID: ``(trashed, labelled, where
    Trash was read up to)``. Gmail keeps one copy of a message: deleting moves it to Trash under a new,
    higher UID, and archiving leaves it in All Mail with its inbox label gone and its change counter
    raised. Neither folder is asked about a message that did not change. The first read of Trash
    (``trash`` empty) names everything in it — Gmail empties it after 30 days."""
    folders = _special_folders(client)
    labelled: tuple[tuple[str, bool], ...] = ()
    if modseq and (name := folders.get(rb"\all")):
        _require_ok(client.select(name, readonly=True)[0], "select All Mail")
        status, parts = client.uid("FETCH", "1:*", f"{_LABELLED} (CHANGEDSINCE {modseq})")
        _require_ok(status, "fetch changed labels")
        labelled = tuple(
            (key, _IN_INBOX in metadata.lower()) for metadata, raw in _fetch_units(parts) if (key := _header(raw, "Message-ID"))
        )
    trashed: tuple[str, ...] = ()
    # No Trash folder to follow: said once, so an idle mailbox is not asked for its folders on every read.
    position = trash or "-"
    if name := folders.get(rb"\trash"):
        status, _ = client.select(name, readonly=True)
        _require_ok(status, "select Trash")
        validity = _uid_validity(client, name.strip('"'))
        saved, _, last = trash.partition(".")
        floor = int(last) if saved == validity and last.isdigit() else 0
        status, data = client.uid("SEARCH", None, f"UID {floor + 1}:*" if floor else "ALL")
        _require_ok(status, "search Trash")
        uids = [uid for uid in _uids(data) if uid > floor]
        trashed = tuple(key for message in _fetch_message_parts(client, uids, _NAMED) if (key := _header(message.raw, "Message-ID")))
        position = f"{validity}.{max(uids, default=floor)}"
    return trashed, labelled, position


def _special_folders(client: imaplib.IMAP4) -> dict[bytes, str]:
    """The account's folders by special-use flag (``\\all``, ``\\trash``), each as the quoted name
    ``SELECT`` takes: Gmail shows these names in the account's language."""
    status, lines = client.list()
    _require_ok(status, "list folders")
    found: dict[bytes, str] = {}
    for line in lines or []:
        match = _FOLDER_RE.match(line) if isinstance(line, bytes) else None
        if match:
            name = match.group("name").decode("utf-8", "replace").strip()
            for flag in match.group("flags").lower().split():
                found[flag] = name if name.startswith('"') else mailbox_arg(name)
    return found


def _header(raw: bytes, name: str) -> str:
    return str(BytesParser(policy=policy.default).parsebytes(raw, headersonly=True).get(name) or "").strip()


def find_reply_inbox(mailbox: Mailbox, message_id: str) -> Snapshot:
    client, uid_validity = open_inbox(mailbox)
    try:
        return Snapshot(uid_validity, _find_reply_messages(client, message_id))
    finally:
        close_inbox(client)


def find_message(mailbox: Mailbox, message_id: str) -> Optional[FetchedMessage]:
    """The routing headers of one message in All Mail. The tail first — a message being answered is
    almost always recent, and Gmail's server-side HEADER search scans the whole mailbox (45s on a
    12k-message account) — then that search as the fallback."""
    client, _ = open_inbox(mailbox, ALL_MAIL)
    try:
        return _locate(client, message_id)
    finally:
        close_inbox(client)


def _locate(client: imaplib.IMAP4, message_id: str) -> Optional[FetchedMessage]:
    status, data = client.uid("SEARCH", None, "ALL")
    _require_ok(status, "list All Mail")
    wanted = message_id.strip().casefold()
    tail = [m for m in _fetch_message_parts(client, _uids(data)[-PAGE_LIMIT:], _ROUTING) if _message_id_of(m.raw) == wanted]
    if tail:
        return tail[-1]
    status, data = client.uid("SEARCH", None, "HEADER", "Message-ID", message_id)
    _require_ok(status, "search Message-ID")
    found = _fetch_message_parts(client, _uids(data)[-1:], _ROUTING)
    return found[-1] if found else None


def store_seen(mailbox: Mailbox, message_key: str, read: bool) -> bool:
    """Set (or clear) ``\\Seen`` on one message, named by the key ``_item`` gave it — the one write
    this driver makes to a mailbox. ``False`` when the mailbox holds no such message."""
    by_uid = message_key.startswith("imap:")
    client, current = open_inbox(mailbox, INBOX if by_uid else ALL_MAIL, readonly=False)
    try:
        if by_uid:
            validity, _, uid = message_key[len("imap:"):].rpartition(":")
            uid = uid if validity == current and uid.isdigit() else ""
        else:
            found = _locate(client, message_key)
            uid = str(found.uid) if found else ""
        if not uid:
            return False
        status, _ = client.uid("STORE", uid, "+FLAGS" if read else "-FLAGS", "(\\Seen)")
        _require_ok(status, "store the read flag")
        return True
    finally:
        close_inbox(client)


def latest_in_thread(mailbox: Mailbox, thread_id: str) -> Optional[FetchedMessage]:
    client, _ = open_inbox(mailbox, ALL_MAIL)
    try:
        status, data = client.uid("SEARCH", None, "X-GM-THRID", thread_id)
        _require_ok(status, "search thread")
        found = _fetch_message_parts(client, _uids(data)[-1:], _ROUTING)
        return found[-1] if found else None
    finally:
        close_inbox(client)


def fetch_full(mailbox: Mailbox, message_key: str) -> Optional[tuple[str, FetchedMessage]]:
    """One whole message by the key ``_item`` gave it: an ``imap:<validity>:<uid>`` key is an INBOX
    UID (gone if the mailbox's UIDVALIDITY moved on), anything else a Message-ID searched in All Mail."""
    if message_key.startswith("imap:"):
        validity, _, uid = message_key[len("imap:"):].rpartition(":")
        client, current = open_inbox(mailbox)
        try:
            found = _fetch_messages(client, [int(uid)]) if validity == current and uid.isdigit() else ()
            return (current, found[-1]) if found else None
        finally:
            close_inbox(client)
    client, current = open_inbox(mailbox, ALL_MAIL)
    try:
        status, data = client.uid("SEARCH", None, "HEADER", "Message-ID", message_key)
        _require_ok(status, "search Message-ID")
        found = _fetch_messages(client, _uids(data)[-1:])
        return (current, found[-1]) if found else None
    finally:
        close_inbox(client)


def mailbox_arg(name: str) -> str:
    """A mailbox name as an IMAP quoted string (RFC 3501): `[Gmail]/All Mail` unquoted is "Could not
    parse command", and a quote or backslash inside a name must be escaped."""
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def login(client: imaplib.IMAP4, account: Mailbox) -> None:
    try:
        client.login(account.address, account.password)
    except imaplib.IMAP4.abort:
        raise
    except imaplib.IMAP4.error as exc:
        # imaplib carries the server's words as bytes: Google's own sentence, not ``b'…'``.
        said = exc.args[0] if exc.args else ""
        raise LoginRefused(said.decode(errors="replace") if isinstance(said, bytes) else str(exc)) from exc


def open_inbox(account: Mailbox, mailbox: str = INBOX, *, readonly: bool = True) -> tuple[imaplib.IMAP4, str]:
    """Authenticate and select ``mailbox`` — read-only unless a flag is to be stored — cleaning up a
    partial open."""
    client = imap_client(account.host)
    try:
        login(client, account)
        status, _ = client.select(mailbox_arg(mailbox), readonly=readonly)
        _require_ok(status, f"select {mailbox}")
        return client, _uid_validity(client, mailbox)
    except Exception:
        close_inbox(client)
        raise


def close_inbox(client: imaplib.IMAP4) -> None:
    # Nothing here deletes, so CLOSE has nothing to expunge (a stored flag is already kept); Gmail sometimes
    # stalls on it, and LOGOUT leaves the selected state and the connection in one round trip.
    try:
        client.logout()
    except (imaplib.IMAP4.error, OSError, EOFError):
        pass


def _find_reply_messages(client: imaplib.IMAP4, message_id: str) -> tuple[FetchedMessage, ...]:
    """A response to a message just sent is at the tail: list UIDs, fetch one page of tiny
    ``In-Reply-To`` headers, compare locally, then hydrate the single newest match."""
    status, data = client.uid("SEARCH", None, "ALL")
    _require_ok(status, "list reply candidates")
    headers = _fetch_message_parts(client, _uids(data)[-PAGE_LIMIT:], "(UID X-GM-THRID BODY.PEEK[HEADER.FIELDS (IN-REPLY-TO)])")
    wanted = str(message_id or "").strip().casefold()
    matches = [fetched.uid for fetched in headers if wanted in _in_reply_to_ids(fetched.raw)]
    return _fetch_messages(client, matches[-1:])


def list_before(mailbox: Mailbox, before: datetime, limit: int) -> Snapshot:
    """The newest ``limit`` INBOX messages sent strictly before ``before``, newest first. IMAP's
    ``BEFORE`` is day-granular, so the server narrows to the day after the bound and the exact cut
    is made here on each message's Date header, walking down from the highest UID."""
    client, uid_validity = open_inbox(mailbox)
    try:
        bound = before.astimezone(timezone.utc)
        day_after = (bound + timedelta(days=1)).strftime("%d-%b-%Y")
        status, data = client.uid("SEARCH", None, "BEFORE", day_after)
        _require_ok(status, "search INBOX")
        uids = sorted(set(_uids(data)), reverse=True)
        chosen: list[tuple[datetime, int]] = []
        step = max(limit * 2, 20)
        for start in range(0, len(uids), step):
            for header in _fetch_message_parts(client, uids[start:start + step], _DATED):
                sent = message_date(BytesParser(policy=policy.default).parsebytes(header.raw, headersonly=True))
                if sent is not None and sent < bound:
                    chosen.append((sent, header.uid))
            if len(chosen) >= limit:
                break
        chosen = sorted(chosen, reverse=True)[:limit]
        by_uid = {message.uid: message for message in _fetch_messages(client, [uid for _, uid in chosen])}
        return Snapshot(uid_validity, tuple(by_uid[uid] for _, uid in chosen))
    finally:
        close_inbox(client)


def _fetch_messages(client: imaplib.IMAP4, uids: list[int]) -> tuple[FetchedMessage, ...]:
    """Fetch one UID page in one round trip."""
    return _fetch_message_parts(client, uids, _FULL)


def _fetch_message_parts(client: imaplib.IMAP4, uids: list[int], query: str) -> tuple[FetchedMessage, ...]:
    if not uids:
        return ()
    uid_set = ",".join(str(uid) for uid in uids)
    status, parts = client.uid("FETCH", uid_set, query)
    _require_ok(status, f"fetch UIDs {uid_set}")
    messages = _parse_fetched(parts)
    if len(messages) != len(uids):
        raise imaplib.IMAP4.error(f"fetch requested {len(uids)} message(s), returned {len(messages)}")
    return messages


def _fetch_units(parts: Any) -> Iterator[tuple[bytes, bytes]]:
    """``(metadata, literal)`` of each message in a FETCH response. A server may name an attribute
    before the literal or after it, so the metadata is the opening line plus what follows the literal."""
    parts = list(parts or [])
    for index, part in enumerate(parts):
        if not isinstance(part, tuple) or len(part) < 2 or not isinstance(part[1], bytes):
            continue
        metadata = part[0] if isinstance(part[0], bytes) else str(part[0]).encode()
        after = parts[index + 1] if index + 1 < len(parts) else b""
        yield metadata + (b" " + after if isinstance(after, bytes) else b""), part[1]


def _parse_fetched(parts: Any) -> tuple[FetchedMessage, ...]:
    """The messages of one FETCH response, by UID."""
    messages: list[FetchedMessage] = []
    for metadata, raw in _fetch_units(parts):
        uid_match, thread_match, flags = _UID_RE.search(metadata), _THREAD_RE.search(metadata), _FLAGS_RE.search(metadata)
        if not uid_match:
            raise imaplib.IMAP4.error("fetch response carried no UID")
        messages.append(FetchedMessage(
            int(uid_match.group(1)), thread_match.group(1).decode("ascii") if thread_match else "", raw,
            seen=_SEEN.lower() in flags.group(1).lower().split() if flags else None,
        ))
    return tuple(sorted(messages, key=lambda message: message.uid))


def _key(uid_validity: str, fetched: "FetchedMessage | Mail", message_id: str) -> str:
    """What names a message here: its Message-ID, else its Gmail id, or its place in this INBOX over IMAP."""
    return message_id or (f"gmail:{fetched.id}" if isinstance(fetched, Mail) else f"imap:{uid_validity}:{fetched.uid}")


def _same_mailbox(mine: str, theirs: str) -> bool:
    """Whether two addresses are one Gmail mailbox: a ``gmail.com`` address reads the same with or without dots, and any
    address with a ``+tag``."""

    def plain(address: str) -> tuple[str, str]:
        user, _, domain = address.strip().casefold().rpartition("@")
        user, domain = user.partition("+")[0], "gmail.com" if domain == "googlemail.com" else domain
        return (user.replace(".", "") if domain == "gmail.com" else user), domain

    return plain(mine) == plain(theirs)


def _highest_modseq(client: imaplib.IMAP4) -> int:
    """The selected mailbox's change counter (CONDSTORE), 0 from a server that keeps none."""
    _, values = client.response("HIGHESTMODSEQ")
    match = _MODSEQ_RE.search(b" ".join(v for v in (values or []) if isinstance(v, bytes)))
    return int(match.group(1)) if match else 0


def check_login(account: Mailbox) -> None:
    """Log in and out, nothing selected — what ``verify`` asks of the mailbox."""
    client = imap_client(account.host)
    try:
        login(client, account)
    finally:
        close_inbox(client)


def send_smtp(account: Mailbox, message: EmailMessage) -> None:
    with smtp_client(account.host) as client:
        client.login(account.address, account.password)
        client.send_message(message)


def smtp_message(
    *, sender: str, recipient: str, text: str, subject: str, in_reply_to: str, files: Sequence[FileItem] = (), calendar: str = "",
    cc: Sequence[str] = (),
) -> EmailMessage:
    """An outbound message to ``recipient`` (one address, or several comma-separated) carrying the
    cross-transport reply headers, ``files`` as its attachments, and
    ``calendar`` (an iTIP ``METHOD:REPLY`` body) as its calendar alternative. ``cc`` are copied openly."""
    if not str(recipient or "").strip():
        raise ValueError("a Gmail send needs a recipient")
    message = EmailMessage(policy=policy.default)
    message["From"] = sender
    message["To"] = recipient
    if cc:
        message["Cc"] = ", ".join(cc)
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1] if "@" in sender else None)
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        message["References"] = in_reply_to
    message.set_content(text)
    if calendar:
        add_calendar_reply(message, calendar)
    for file in files:
        maintype, _, subtype = (file.data.media_type or "application/octet-stream").partition("/")
        message.add_attachment(read_file(file), maintype=maintype, subtype=subtype or "octet-stream", filename=file.data.name or "file")
    return message


def message_attachments(message: Message) -> list[tuple[str, str, bytes]]:
    """``(name, media type, bytes)`` of each attachment, in the order the message lists them."""
    if not isinstance(message, EmailMessage) or not message.is_multipart():
        return []
    out = []
    for index, part in enumerate(message.iter_attachments()):
        payload = part.get_payload(decode=True)
        out.append((part.get_filename() or f"attachment-{index}", part.get_content_type(), payload if isinstance(payload, bytes) else b""))
    # An invite usually rides inline (text/calendar beside text/html), where iter_attachments never looks.
    # Kept as a file, LAST, so the indexes the other files are addressed by do not move.
    if not any(media in ("text/calendar", "application/ics") for _, media, _ in out) and (invite := calendar_part(message)):
        out.append(("invite.ics", "text/calendar", invite))
    return out


def message_body(message: Message) -> str:
    part = message.get_body(preferencelist=("plain", "html")) if message.is_multipart() else message
    if part is None:
        return ""
    return body_text(part)


def message_date(message: Message) -> Optional[datetime]:
    raw = str(message.get("Date") or "").strip()
    try:
        value = parsedate_to_datetime(raw) if raw else None
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def _uid_validity(client: imaplib.IMAP4, mailbox: str) -> str:
    _, values = client.response("UIDVALIDITY")
    match = _UID_VALIDITY_RE.search(b" ".join(v for v in (values or []) if isinstance(v, bytes)))
    if match:
        return match.group(1).decode("ascii")
    status, values = client.status(mailbox_arg(mailbox), "(UIDVALIDITY)")
    _require_ok(status, "read UIDVALIDITY")
    match = re.search(rb"UIDVALIDITY\s+(\d+)", b" ".join(v for v in (values or []) if isinstance(v, bytes)), re.IGNORECASE)
    if not match:
        raise imaplib.IMAP4.error(f"{mailbox} did not report UIDVALIDITY")
    return match.group(1).decode("ascii")


def _uids(data: Any) -> list[int]:
    raw = b" ".join(value for value in (data or []) if isinstance(value, bytes))
    return sorted({int(value) for value in raw.split() if value.isdigit()} - {0})


def _in_reply_to_ids(raw: bytes) -> set[str]:
    value = _header(raw, "In-Reply-To").casefold()
    return set(re.findall(r"<[^>]+>", value) or ([value] if value else []))


def _message_id_of(raw: bytes) -> str:
    return _header(raw, "Message-ID").casefold()


def _reply_subject(subject: str) -> str:
    return subject if not subject or subject.lower().startswith("re:") else f"Re: {subject}"


def _require_ok(status: Any, operation: str) -> None:
    if str(status or "").upper() != "OK":
        raise imaplib.IMAP4.error(f"{operation} failed: {status}")


def _decode(cursor: object) -> tuple[str, int, int, str]:
    """``(uid_validity, last_uid, modseq, trash)`` — ``modseq`` 0 for a cursor written before flags
    were followed, ``trash`` empty for one written before deleted mail was."""
    if cursor is None:
        return "", 0, 0, ""
    if not isinstance(cursor, str):
        raise TypeError(f"cursor must be a string, got {type(cursor).__name__}")
    fields = cursor[len(_RESUME):].split(":") if cursor.startswith(_RESUME) else []
    if not 2 <= len(fields) <= 4:
        raise InvalidCursor("not a Gmail cursor")
    validity, last, *later = fields
    modseq = later[0] if later else "0"
    trash = later[1] if len(later) > 1 else ""
    if not validity or not last.isdigit() or not modseq.isdigit():
        raise InvalidCursor("not a Gmail cursor")
    return validity, int(last), int(modseq), trash


def _check_outgoing(data: object) -> None:
    if not isinstance(data, MessageData):
        raise TypeError(f"expected MessageData, got {type(data).__name__}")
    if not (data.text or "").strip() and not data.attachments:
        raise ValueError("a Gmail message needs text or a file")
    if data.sender is not None or data.in_reply_to is not None or data.sent_at is not None:
        raise ValueError("sender, in_reply_to and sent_at are assigned by the provider")
    check_files(data.attachments, GmailSource.files, title="Gmail", text=data.text)


__all__ = ["ALL_MAIL", "INBOX", "PAGE_LIMIT", "GmailMessageData", "GmailSource", "Mailbox", "endpoint", "message_attachments", "message_body", "message_date", "smtp_message"]
