"""``AgentSource`` — a channel reached through a local agent harness, whose fetch is a model.

Every other source reaches its provider over a protocol. This one hands the work to a harness
worker that uses the connectors the user already authorised — how Gmail and Slack are read when
there is no first-class integration. Generic on purpose: ``config.connector`` names the channel,
and a second connector is a row of ``CONNECTOR_PROFILES``, not a new source.

**The worker reads; the engine saves.** The worker leaves what it read in its run's batch, and a
fetch returns those messages like any source's page — so a run the engine stops saves nothing. The
receipt's high-water moves the cursor. The worker is a ``WorkerTransport`` the application supplies:
launching and prompts are the application's; how long a run may take and how many run at once are
the manifest's ``limits``, enforced by the engine.

A send's receipt may say the connector could only DRAFT (``sends_may_draft``): a draft is a real
outcome, and it comes back with no ``sent_at``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape
from typing import Annotated, Any, AsyncGenerator, Callable, ClassVar, Mapping, Optional, Protocol, Sequence, Union

from pydantic import StringConstraints, field_validator

from flow_sdk.sources.base import positive_int, reads_as
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.capabilities import Arrival, Calls, ChannelCapabilitiesSpec, History, Link, People, Seen, Threads
from flow_sdk.sources.config import ChoiceEntry, SourceConfig, choice_id
from flow_sdk.sources.errors import (
    AccessDenied,
    AccountChanged,
    BrowserRefused,
    BrowserUnavailable,
    InvalidCursor,
    Rejected,
    SourceUnavailable,
    Unsupported,
)
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.files import FileKind, FileSupport, check_files
from flow_sdk.sources.values.items import EmailMessageData, MessageData, MessageItem
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.page import MAX_PAGE_SIZE, ChangePage
from flow_sdk.sources.values.query import MessageQuery

_RESUME = "resume:"
#: Messages one worker run records when neither the caller (``page_size``) nor ``config.max_items`` says.
RUN_ITEMS = 25


def gmail_rows(answered: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, str]]:
    """The messages the Gmail connector returned, as rows. An opened message (its full text) outranks a
    search's first lines of the same one, whichever came last."""
    rows: dict[str, dict[str, str]] = {}
    for message in sorted((m for m in answered if m.get("id") and m.get("sender")), key=lambda m: "plaintextBody" in m):
        sender = message["sender"]
        names = {n.get("emailAddress"): n.get("displayName") for n in message.get("addressDisplayNames") or ()}
        row = {
            "name": message.get("subject"),
            "body": message.get("plaintextBody") or unescape(message.get("snippet") or ""),
            "author_external_id": sender,
            "author_display": names.get(sender) or sender,
            "occurred_at": message.get("date"),
            "thread_key": message.get("threadId"),
        }
        rows[message["id"]] = {**rows.get(message["id"], {}), **{field: value for field, value in row.items() if value}}
    return rows


@dataclass(frozen=True)
class ConnectorProfile:
    """Everything about this transport that varies BY CONNECTOR, in one row: the kind its items
    carry, the personas that fetch and send (the fetch/send split exists because the send persona's
    prose forbids reading), what the mailbox is called, and whether one can be assumed."""

    kind: str
    mailbox_noun: str
    #: Assumed when config names no mailbox. Empty = the mailbox is REQUIRED.
    default_mailbox: str
    agent: str
    subagent: str
    #: Empty: the connector is read only, and a send is refused before a worker is spent.
    send_agent: str = ""
    send_subagent: str = ""
    #: Read through a browser rather than a connector: the source's config names the browser driver.
    browser: bool = False
    #: How the channel's own account is named (``ACCOUNT_FORMS``): ``"phone"`` = its number, digits only;
    #: ``"member"`` = its Slack member id. A reader prints one account many ways (a profile name, "You", an
    #: address, the number); only this one is the same on every read.
    account_form: str = ""
    #: The files its sender attaches; ``None``: it sends text only, and a file is refused before a worker.
    send_files: Optional[FileSupport] = None
    #: A thread lives in the mailbox (a Slack channel): a reply goes there, not to the author as a private message.
    threads_in_mailbox: bool = False
    #: A browser channel's page: where its one tab (``BrowserTab``) is opened, and the site that tab stays on.
    page: str = ""
    #: The messages in the connector's own answers as batch rows, by id: what the mailbox has, exactly. The worker
    #: then writes ids alone (``returned_rows``). ``None``: it writes whole rows.
    rows_of: Optional[Callable[[Sequence[Mapping[str, Any]]], dict[str, dict[str, str]]]] = None


#: WhatsApp Web's attach menu: one file per message, the text as its caption.
WHATSAPP_WEB_FILES = FileSupport(
    kinds=frozenset({FileKind.DOCUMENT, FileKind.IMAGE, FileKind.VIDEO}),
    per_message=1,
    max_bytes={FileKind.DOCUMENT: 100_000_000, FileKind.IMAGE: 16_000_000, FileKind.VIDEO: 16_000_000},
    caption_max=1024,
)


CONNECTOR_PROFILES: dict[str, ConnectorProfile] = {
    "gmail": ConnectorProfile(
        kind="content.message.email",
        mailbox_noun="mailbox",
        default_mailbox="INBOX",
        agent="email-summarizer",
        subagent="email_analyzer",
        send_agent="emailer",
        send_subagent="email_sender",
        rows_of=gmail_rows,
    ),
    "slack": ConnectorProfile(
        kind="content.message.chat",
        mailbox_noun="channel",
        default_mailbox="",
        agent="slack-summarizer",
        subagent="slack_analyzer",
        send_agent="slack-poster",
        send_subagent="slack_sender",
        threads_in_mailbox=True,
        account_form="member",
    ),
    "linkedin": ConnectorProfile(
        kind="content.message.chat",
        mailbox_noun="inbox",
        default_mailbox="inbox",
        agent="linkedin-reader",
        subagent="linkedin_analyzer",
        send_agent="linkedin-poster",
        send_subagent="linkedin_sender",
        browser=True,
        page="https://www.linkedin.com/messaging/",
    ),
    # Sends one-to-one text through the signed-in browser, as Telegram does. Files and groups are
    # not addressable on this browser channel (text only, a person is their phone number) — they
    # belong to the Meta Cloud-API WhatsApp source.
    "whatsapp": ConnectorProfile(
        kind="content.message.chat",
        mailbox_noun="chat list",
        default_mailbox="chats",
        agent="whatsapp-reader",
        subagent="whatsapp_analyzer",
        send_agent="whatsapp-poster",
        send_subagent="whatsapp_sender",
        browser=True,
        account_form="phone",
        send_files=WHATSAPP_WEB_FILES,
        page="https://web.whatsapp.com/",
    ),
    "telegram": ConnectorProfile(
        kind="content.message.chat",
        mailbox_noun="chat list",
        default_mailbox="chats",
        agent="telegram-reader",
        subagent="telegram_analyzer",
        send_agent="telegram-poster",
        send_subagent="telegram_sender",
        browser=True,
        page="https://web.telegram.org/",
    ),
}


def _any_send_files() -> FileSupport:
    """The widest file support any connector's sender has: what the application checks against before
    it knows the connector; ``AgentSource.send`` then holds the send to its own connector's."""
    own = [p.send_files for p in CONNECTOR_PROFILES.values() if p.send_files is not None]
    if not own:
        return FileSupport()
    sizes: dict[FileKind, int] = {}
    for support in own:
        for kind, cap in support.max_bytes.items():
            sizes[kind] = max(sizes.get(kind, 0), cap)
    return FileSupport(
        kinds=frozenset().union(*(o.kinds for o in own)),
        per_message=max(o.per_message for o in own),
        max_bytes=sizes,
        caption_max=max(o.caption_max for o in own),
    )


#: What a worker's receipt reports when a person must act — the one table a fetch (parks the source)
#: and a send (not authenticated) both read.
PERSON_FIXES = {
    "no_connector": "the harness has no connector for this channel in this session",
    "no_browser": "the worker's browser is not connected",
    "signed_out": "the browser is not signed in to this channel",
    "no_account": "the reader could not read this account's own number on the page",
}
#: Of those, the ones that pass on their own — the browser comes back with Chrome, the next run reads
#: the number — so a fetch retries on the next pass instead of parking the source.
PASSING = {"no_browser", "no_account"}


def phone_of(value: Any) -> str:
    """A phone number as its digits (``+972 50-123-4567`` is ``972501234567``), or "" for anything that
    is not one: a name, "You", a number too short or too long to be a phone's."""
    text = str(value or "").strip()
    digits = re.sub(r"\D", "", text)
    return digits if 7 <= len(digits) <= 15 and not any(c.isalpha() for c in text) else ""


def member_of(value: Any) -> str:
    """The Slack member id in ``dana@acme.com (U0456EFGH)``, or "" when none is named."""
    found = re.search(r"\b[UW][A-Z0-9]{7,}\b", str(value or ""))
    return found.group() if found else ""


#: Each ``ConnectorProfile.account_form``: how that name is read out of what a receipt says.
ACCOUNT_FORMS = {"phone": phone_of, "member": member_of}


def account_named(config: Mapping[str, Any], reported: Any) -> str:
    """The account a worker's receipt names, in the one form this connector's account is known by. A
    receipt that does not name it that way is a read that did not find out who it is, never another
    account: in a browser, where anyone may have signed in, it is retried and the channel is not parked;
    through a connection it is used, its account unchecked ("")."""
    profile = profile_of(config)
    form = ACCOUNT_FORMS.get(profile.account_form)
    if form is None:
        return str(reported or "")
    if not (named := form(reported)) and profile.browser:
        raise SourceUnavailable(PERSON_FIXES["no_account"])
    return named


def account_read(binding: SourceBinding) -> str:
    """What a worker is told this channel reads: the account in its connector's one form ("" until a read
    stamped it -- a browser channel's ``account_key`` is the connector's name, which is nobody's account),
    else the account key."""
    form = ACCOUNT_FORMS.get(profile_of(binding.config).account_form)
    if form is None:
        return binding.account_key
    return next((n for n in map(form, binding.account_identities) if n), "")


def profile_of(config: Mapping[str, Any]) -> ConnectorProfile:
    """The connector's profile. ``connector`` is REQUIRED: the old fallback ("assume gmail") forked
    every thread in a source permanently, so refusing parks the source with the fix in the message."""
    connector = str((config or {}).get("connector") or "").strip().lower()
    if not connector:
        raise Rejected(f"config.connector is required ({' | '.join(sorted(CONNECTOR_PROFILES))})")
    profile = CONNECTOR_PROFILES.get(connector)
    if profile is None:
        raise Rejected(f"connector {connector!r} has no profile; supported: {' | '.join(sorted(CONNECTOR_PROFILES))}")
    return profile


#: What ``config.browser`` holds for "the browser selected on this computer" -- the default.
DEFAULT_BROWSER = "default"


@dataclass(frozen=True)
class MachineBrowsers:
    """This computer's browsers and the one selected on it, read once and asked about every channel."""

    found: tuple = ()
    selected: str = ""

    @classmethod
    def read(cls) -> "MachineBrowsers":
        """Blocking (the browser scan, the preferences): call it off the event loop."""
        from flow_sdk.builtin.agentic_process.browser_choice import machine_view, selected_browser  # noqa: PLC0415

        return cls(found=tuple(machine_view()), selected=selected_browser() or "")


#: Why a read has no browser: none selected and the channel pinned to none.
NOT_SELECTED = "no browser is selected on this computer: pick one in the footer's browser menu"


def pinned_browser(config: Mapping[str, Any], machine: Optional[MachineBrowsers] = None) -> str:
    """The browser a browser-read connector is pinned to, by its id; "" when it follows the default
    (the browser selected on this computer) or the connector needs none. Read, never migrated: an
    empty value and ``default`` are the default; an old driver name (``chrome_debug``) is the one browser
    of that driver when this computer has exactly one, else the default."""
    if not profile_of(config).browser:
        return ""
    from flow_sdk.schema.data_spec.browser_driver_spec import browser_id_of  # noqa: PLC0415

    value = choice_id((config or {}).get("browser"))
    if not value or value == DEFAULT_BROWSER:
        return ""
    if browser := browser_id_of(value):
        return browser
    found = (machine or MachineBrowsers.read()).found
    same = [b.id for b in found if b.driver == value and b.pickable]
    return same[0] if len(same) == 1 else ""


def browser_of(config: Mapping[str, Any], machine: Optional[MachineBrowsers] = None) -> str:
    """The browser a browser-read connector runs on now, by its id; "" for a connector that needs none.
    The default is the browser selected on this computer; with none selected the read is refused
    before a worker is spent (a worker on whatever browser it happens to get could read another
    account)."""
    if not profile_of(config).browser:
        return ""
    if pinned := pinned_browser(config, machine):
        return pinned
    if machine is None:
        from flow_sdk.builtin.agentic_process.browser_choice import selected_browser  # noqa: PLC0415

        selected = selected_browser()
    else:
        selected = machine.selected
    if selected:
        return selected
    raise BrowserRefused(NOT_SELECTED, code="browser_not_selected")


class WorkerTransport(Protocol):
    """A harness worker, as the application launches one."""

    async def fetch(
        self,
        *,
        source_id: str,
        name: str,
        config: Mapping[str, Any],
        mailbox: str,
        since: str,
        account: str = "",
        reads: Optional[str] = None,
        limit: int = RUN_ITEMS,
        forward: bool = False,
    ) -> dict:
        """Run one fetch; the worker's receipt (``high_water``, ``error``) with ``items``: the messages it
        read, as ``MessageItem``s. ``account``: what the source knows its own account by, for a worker
        that must mark our own messages. ``reads``: the account the worker is told this channel reads
        ("" = not known yet; ``None`` = ``account``). ``limit``: the most messages the run records —
        the newest ones, or with ``forward`` (``since`` is where the last read stopped) the ones right
        after ``since``, oldest first, so a run that stops at the limit leaves nothing behind it."""
        ...

    async def send(
        self,
        *,
        source_id: str,
        config: Mapping[str, Any],
        channel: str,
        thread_key: str,
        to: str,
        text: str,
        subject: str,
        conversation_id: str,
        account: str = "",
        reads: str = "",
        files: tuple[str, ...] = (),
    ) -> dict:
        """Run one send (``files``: local paths the sender attaches, the text as their caption); the confirmed outcome (``external_id``, ``drafted``, ``item``: the sent copy as a
        ``MessageItem`` with the id the reader gives it, when the worker wrote one)."""
        ...


class AgentSendData(EmailMessageData):
    """What a harness send is addressed by: the thread to reply into and the address to reach, plus
    the local conversation the reply belongs to (provenance for the run, never sent)."""

    spec_kind: ClassVar[str] = "ingest.message.agent.send"

    thread_key: str = ""
    to: str = ""
    conversation_id: str = ""


class AgentSentData(EmailMessageData):
    """A harness send's outcome when the worker wrote no copy of it (a draft, or a copy it could not
    write): ``sent_at`` is ``None`` for a draft."""

    spec_kind: ClassVar[str] = "ingest.message.agent.sent"


class AgentConfig(SourceConfig):
    """What a agent source is configured with."""

    connector: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    #: The worker CLI that runs the fetch. Claude Code unless the user picks another.
    harness: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = "claude"
    retired_list = ("segments", "mailbox")

    #: The ONE mailbox (gmail label) or channel id (slack) this source walks. Empty = the
    #: connector's default; a connector without one requires it.
    mailbox: str = ""
    #: The browser a browser-read connector (linkedin) runs on: ``default`` (the browser selected on
    #: this computer) or a browser's id; unused by the others.
    browser: Union[str, ChoiceEntry] = DEFAULT_BROWSER
    agent: str = ""
    subagent: str = ""
    max_items: Optional[int] = None
    send_agent: str = ""
    send_subagent: str = ""

    @field_validator("connector")
    @classmethod
    def _a_known_connector(cls, value: str) -> str:
        """A connector with no profile cannot be read: refused when the source is made, not at its first pass."""
        if value not in CONNECTOR_PROFILES:
            raise ValueError(f"connector {value!r} has no profile; supported: {' | '.join(sorted(CONNECTOR_PROFILES))}")
        return value


class AgentSource(MessageSource):
    Config = AgentConfig
    provider = "agent"
    #: The receipt's high-water is the only thing that says where the worker stopped.
    durable_cursor = True
    #: One worker run a pass: a run that stopped at its limit is continued by the next pass.
    pages_per_pass = 1
    sends_may_draft: ClassVar[bool] = True
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL}),
        history=History.FORWARD,
        threads=Threads.CONVERSATION,
        thread_read=False,
        send_new=True,
        reply=False,
        send_into_thread=True,
        recipients_max=1,
        people=People.NONE,
        files_in=False,
        files_out=_any_send_files(),
        reactions_in=True,
        reactions_out=False,
        reactions_per_actor=0,
        read_marking=False,
        edits=Seen.NEVER,
        deletes=Seen.NEVER,
        echoes_sends=True,
        permalink=Link.NONE,
        verify=False,
        picker=True,
        calls=Calls.NONE,
        account_key="",
    )

    def __init__(self, binding: SourceBinding, worker: Optional[WorkerTransport] = None) -> None:
        super().__init__(binding)
        self._worker = worker

    # ── what the application asks ───────────────────────────────────────────
    @classmethod
    def build(cls, binding: SourceBinding) -> "AgentSource":
        from .transport import HarnessWorker  # noqa: PLC0415

        return cls(binding, worker=HarnessWorker())

    def message_for(
        self,
        *,
        thread_key: str,
        to: str,
        text: str,
        subject: str = "",
        in_reply_to: str = "",
        conversation_id: str = "",
    ):
        """The worker is handed the application's arguments as they are: it addresses the connector."""
        return AgentSendData(
            text=text, subject=subject or None, thread_key=thread_key, to=to, conversation_id=conversation_id
        ), None

    @classmethod
    def outbound_spec_for(cls, config: Mapping[str, Any]) -> Optional[type]:
        """Email's rule (answer the author), except where threads live in the mailbox: there a reply goes to the
        mailbox. It is named from the config because an item read by a worker does not name its channel."""
        if not profile_of(config).threads_in_mailbox:
            return cls.outbound_spec()
        from flow_sdk.builtin.source_item import ChannelMessageSpec  # noqa: PLC0415

        mailbox = str(config.get("mailbox") or "").strip()

        class InMailbox(ChannelMessageSpec):
            @classmethod
            def reply_to(cls, m, *, body: str, files=()) -> "InMailbox":
                return super().reply_to(m, body=body, files=files).model_copy(update={"to": [mailbox]})

        return InMailbox

    @classmethod
    async def choices_for(cls, row: Any, field: str) -> list:
        """The browser a channel reads through: Default (the browser selected on this computer, by its
        name) first, then this machine's browsers that can be used now -- the footer menu's list. One
        that is not set up is not offered. Application state, so it is read from the application."""
        import asyncio  # noqa: PLC0415

        from flow_sdk import browsers  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.browser_choice import selected_browser  # noqa: PLC0415
        from flow_sdk.schema.data_spec.choice_spec import Choice  # noqa: PLC0415

        if field != "browser":
            return []
        found, selected = await asyncio.gather(
            asyncio.to_thread(browsers.list_browsers), asyncio.to_thread(selected_browser)
        )
        usable = [b for b in found if b.pickable and not b.hidden]  # as the channel row offers them
        named = next((b.name for b in found if b.id == selected and b.pickable), "")
        state = lambda b: b.state.value.replace("_", " ")  # noqa: E731
        default = Choice(
            id=DEFAULT_BROWSER,
            name=f"Default · {named}" if named else "Default",
            detail="selected on this computer" if named else "no browser selected on this computer",
        )
        return [default, *(Choice(id=b.id, name=b.name, detail=state(b)) for b in usable)]

    @classmethod
    def takes_turns_on(cls, config: Mapping[str, Any]) -> str:
        """A browser channel keeps ONE tab (its ``BrowserTab``: a browser, on the channel's site), which its
        readers and senders reuse: one of them at a time."""
        connector = str((config or {}).get("connector") or "").strip().lower()
        profile = CONNECTOR_PROFILES.get(connector)
        if profile is None or not profile.browser:
            return ""
        from urllib.parse import urlsplit  # noqa: PLC0415

        return f"{choice_id((config or {}).get('browser')) or DEFAULT_BROWSER} tab on {urlsplit(profile.page).netloc}"

    @classmethod
    def origin_kind_for(cls, config: Mapping[str, Any]) -> str:
        """The connector IS the channel — otherwise every thread badges and keys as "agent"."""
        return str((config or {}).get("connector") or "").strip() or cls.provider

    @classmethod
    def own_addresses(cls, binding: SourceBinding) -> tuple[str, ...]:
        """The signed-in account, on a connector that names it in the form its messages do (``account_form``); a
        display name is anybody's."""
        named = account_read(binding) if profile_of(binding.config).account_form else ""
        return (named,) if named else ()

    @classmethod
    def namespace_for(cls, binding: SourceBinding) -> str:
        """A harness session is nobody's account: without one, the row is what scopes its threads."""
        return binding.account_key or binding.source_id or cls.provider

    @classmethod
    def resume_after(cls, high_water: str) -> str:
        return _RESUME + high_water

    @property
    def worker(self) -> WorkerTransport:
        if self._worker is None:
            raise SourceUnavailable("no harness worker reaches this source")
        return self._worker

    @property
    def mailbox(self) -> str:
        """The mailbox this source walks: ``config.mailbox``, else the connector's default."""
        profile = profile_of(self.config)
        mailbox = str(self.config.get("mailbox") or "").strip() or profile.default_mailbox
        if not mailbox:
            raise Rejected(f"config.mailbox is required: name the {profile.mailbox_noun}")
        return mailbox

    def query(self) -> MessageQuery:
        """The mailbox's history. The mailbox is the container every item's origin joins."""
        return MessageQuery(conversation=self.origin(self.mailbox, self.mailbox))

    async def fetch(
        self,
        cursor: Optional[str] = None,
        *,
        page_size: Optional[int] = None,
        narrow: Optional[Mapping[str, Any]] = None,
    ) -> ChangePage:
        """One worker run. With no cursor it samples the newest messages (a first read is not a backfill);
        from a cursor it reads forward from where the last run stopped, oldest first, and a run that
        stopped at its limit says so (``next_cursor``): nothing between two runs is skipped."""
        self._require_open()
        limit = (
            int(self.config.get("max_items") or RUN_ITEMS)
            if page_size is None
            else positive_int(page_size, "page_size", MAX_PAGE_SIZE)
        )
        if cursor is not None and (
            not isinstance(cursor, str) or not cursor.startswith(_RESUME) or len(cursor) == len(_RESUME)
        ):
            raise InvalidCursor("not an agent-transport cursor")
        browser_of(self.config)  # refused before a worker is spent
        query = self.effective_query(narrow)
        floor = query.since.isoformat() if query.since else ""
        since = cursor[len(_RESUME) :] if cursor else floor
        receipt = await self.worker.fetch(
            source_id=self.binding.source_id,
            name=self.binding.name,
            config=self.config,
            mailbox=query.conversation.key,
            since=since,
            account=self.binding.account_key,
            reads=account_read(self.binding),
            limit=limit,
            forward=cursor is not None,
        )
        reported = str(receipt.get("error") or "")
        browser = str(receipt.get("browser") or "")
        if reported == "no_browser":
            raise BrowserUnavailable(PERSON_FIXES[reported], browser=browser)
        if reported == "signed_out":
            raise BrowserRefused(PERSON_FIXES[reported], code="browser_signed_out", browser=browser)
        if reported == "account_changed":
            # The worker's word is checked like any account it names: one it could not name is retried.
            found = account_named(self.config, receipt.get("account")) or "another account"
            expected = account_read(self.binding) or self.binding.account_key
            if found == expected:
                raise SourceUnavailable("the reader refused the account this channel reads")
            raise AccountChanged(expected=expected, found=found)
        if reported:
            if fix := PERSON_FIXES.get(reported):
                raise (SourceUnavailable if reported in PASSING else AccessDenied)(fix)
            raise SourceUnavailable(f"the ingest agent reported: {reported}")
        # Who the page is signed in as, checked before a single message is used: two accounts never mix.
        account, profile = account_named(self.config, receipt.get("account")), profile_of(self.config)
        if account and profile.browser and profile.account_form:
            from .transport import refuse_same_account  # noqa: PLC0415 -- the application's rows

            await refuse_same_account(self.binding.source_id, self.config, account)
        # An address beside a member id is the same account: a channel stamped with that alone stays its own.
        address = (
            re.search(r"[^\s()<>]+@[^\s()<>]+", str(receipt.get("account")))
            if account and profile.account_form == "member"
            else None
        )
        await reads_as(address.group() if address else "", account)
        items = tuple(receipt.get("items") or ())
        stamps = [
            item.data.sent_at for item in items if isinstance(item, MessageItem) and item.data.sent_at is not None
        ]
        # A forward run that filled its limit stopped mid-way: the next one starts at the last message it
        # RECORDED, whatever newer ones the worker saw.
        full = cursor is not None and len(stamps) >= limit
        high_water = (max(stamps).isoformat() if full else str(receipt.get("high_water") or "")) or (
            max(stamps).isoformat() if stamps else ""
        )
        # A first read that found nothing newer than its floor has read up to it: the next one reads
        # forward from there, so whatever arrives before it is read whole and not sampled.
        resume = _RESUME + high_water if high_water else cursor or (_RESUME + floor if floor else None)
        return ChangePage(items=items, next_cursor=resume if full and resume != cursor else None, resume_cursor=resume)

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

    async def send(self, data: MessageData) -> MessageItem:
        """One harness send. A refused or unconfirmed send is the APPLICATION's launch error and
        propagates as such: one failed reply must never become source health."""
        self._require_open()
        browser_of(self.config)  # refused before a worker is spent
        profile, channel = profile_of(self.config), self.origin_kind_for(self.config)
        if not profile.send_agent:
            raise Unsupported("this channel is read only here: answer it in the app it belongs to")
        if not isinstance(data, MessageData):
            raise TypeError(f"expected MessageData, got {type(data).__name__}")
        if data.attachments:
            check_files(data.attachments, profile.send_files or FileSupport(), title=channel, text=data.text)
        elif not (data.text or "").strip():
            raise ValueError("a harness send needs text or a file")
        # ``plan_parts`` moves the body into the first file's caption; the sender types it there.
        text = data.text or next((f.data.caption for f in data.attachments if f.data.caption), "")
        thread_key = getattr(data, "thread_key", "") or (data.conversation.key if data.conversation is not None else "")
        to = getattr(data, "to", "") or (
            data.recipients[0].address or data.recipients[0].origin.key if data.recipients else ""
        )
        outcome = await self.worker.send(
            source_id=self.binding.source_id,
            config=self.config,
            channel=channel,
            thread_key=thread_key,
            to=to,
            text=text,
            subject=getattr(data, "subject", None) or "",
            conversation_id=getattr(data, "conversation_id", ""),
            account=self.binding.account_key,
            reads=account_read(self.binding),
            files=tuple(f.data.path for f in data.attachments),
        )
        drafted = bool(outcome.get("drafted"))
        if not drafted and isinstance(copy := outcome.get("item"), MessageItem):
            return copy  # the worker's copy, keyed as the reader keys it: the engine records it once
        external_id = str(outcome.get("external_id") or "")
        sent = AgentSentData(
            text=data.text,
            subject=getattr(data, "subject", None),
            conversation=data.conversation,
            attachments=data.attachments,
            sent_at=None if drafted else datetime.now(timezone.utc),
        )
        return MessageItem(origin=self.origin(external_id or "unconfirmed", thread_key or "sent"), data=sent)

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        raise Unsupported("the agent transport replies into a thread; send to the conversation instead")


__all__ = [
    "CONNECTOR_PROFILES",
    "DEFAULT_BROWSER",
    "RUN_ITEMS",
    "MachineBrowsers",
    "NOT_SELECTED",
    "PERSON_FIXES",
    "account_named",
    "account_read",
    "browser_of",
    "phone_of",
    "pinned_browser",
    "AgentSendData",
    "AgentSentData",
    "AgentSource",
    "ConnectorProfile",
    "WorkerTransport",
    "profile_of",
]
