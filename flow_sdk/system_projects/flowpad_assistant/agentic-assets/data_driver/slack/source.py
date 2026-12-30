"""``SlackSource`` — a Slack workspace, read one of two ways.

**Everything you are in** (no ``channel`` configured): every DM, group DM and channel the signed-in
person is a member of, through their OWN Slack app — an internal app of their workspace acting as them
(a user token). New messages arrive LIVE: the app's Request URL is a hub account claim
(``hub_claim``), the hub checks the app's signature and hands each event to this row
(``events_from_webhook``); polling only fills in history on connect and catches up after the box was
offline. The person's own posts are read like anyone's — the runtime knows them as the account's user
(``sent_by_us``). Set up by Sign in with Slack (the person's grant, read and
answered as them), or by hand as their own app: ``flow source step`` public-webhook, manifest, app.

**One channel as a bot** (``channel`` configured): a channel the bot has been let into, read one page
per pass. **The rate cap shapes that mode.** Since 2025-05-29 Slack allows an app distributed outside
the Marketplace one ``conversations.history`` request a minute, at most 15 messages, so a pass reads the newest
page of the channel (``pages_per_pass = 1``) and at most one page more. When more arrived since the last pass than
a page holds, the unread stretch under that page is kept in the cursor (``|gap:<floor>,<ceiling>``) and read a
page a pass, newest first, until it is closed: a burst arrives late, never sampled. (A FIRST read is still one
page: what the channel held before it is history.) An internal app
(the person's own, above) is exempt — Slack's changelog: "internal customer-built applications are not
impacted" — so everything-mode reads ``EVERYTHING_PAGE`` a call, ``CHANNELS_PER_PASS`` conversations a pass.

**Replies in a thread are not in the channel's history** — ``conversations.history`` gives a thread's root and
its ``latest_reply``, never the replies. So a bot-mode pass that resumes lists the newest ``HISTORY_PAGE`` roots
in its one history call (the new messages are the ones past the position) and reads ``conversations.replies`` for
each root with a reply past the cursor's reply mark (``resume:<ts>|replies:<ts>``). A failed thread read costs the
replies this pass, never the channel page: the mark stays, and the next pass asks again. A first read (backfill)
and a cursor written before replies were read have no mark: what the threads hold then is marked read, not handed
over. A reply under a root OLDER than the newest ``HISTORY_PAGE`` is found by a round over the older roots, one
page a pass while nothing is unread (``|sweep:<before>,<since>,<upto>``): a round reads every reply newer than
``since`` and the next one starts from where this one began (``upto``), so a reply landing behind the round is
read by the next. A round goes ``THREAD_DAYS`` back. Polling does not read replies on a backward read
(``before``) or in everything-mode, whose live events carry them.

**Setup is a state, not a failure.** Slack will not let an app read a channel the bot was never
invited to, and a private channel needs a human to do the inviting. ``verify`` asks the channel
the cheapest question with the right answer (``conversations.history``, ``limit=1``) and names
it while it is still waiting on an invite.

**200 is not success.** Slack answers ``{"ok": false, "error": …}`` with status 200, so every
call goes through one translation into the contract's errors.

Origins: a channel is ``(slack, <account>/<channel>, <channel>)``; a message and a thread root
are ``(slack, <account>/<channel>, <ts>)``. A message's ``conversation`` is its thread root — a
top-level message is its own — and ``in_reply_to`` is never guessed from the thread. A file on a
message is ``(slack, <account>/<channel>, <file id>)``; a reaction report is keyed
``<ts>#reaction:<user>``.

**Files** go up in Slack's three steps (``files.getUploadURLExternal`` → the bytes to the URL it
hands out → ``files.completeUploadExternal``), all of a send's files and its text (as
``initial_comment``) in ONE message. Slack answers that last step with no message ``ts``, so the
send reports ``file:<first file id>`` and records nothing: the provider's echo, read on the next
pass, is the record. An upload carries no persona (``username``/``icon_emoji`` are
``chat.postMessage``'s alone). Inbound files are read through ``files.info`` → ``url_private_download``
with the bot token.

**Reactions** are read off ``conversations.history``: each message's ``reactions`` is reported as one
SET per person — everything they hold on it. Polling only sees a message while it is in the page a
pass reads, so a reaction added later, and a reaction taken back, are seen only live: Slack's
``reaction_added``/``reaction_removed`` events (ADD/REMOVE), which everything-mode receives.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, AsyncGenerator, AsyncIterator, ClassVar, Mapping, Optional, Union
from urllib.parse import quote

from pydantic import StringConstraints

from flow_sdk.builtin.source_item import ChannelMessageSpec
from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef
from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue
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
from flow_sdk.sources.config import ChoiceEntry, Sharing, SourceConfig, config_field
from flow_sdk.sources.errors import (
    AccessDenied,
    InvalidCursor,
    NotFound,
    Rejected,
    SignInRefused,
    SourceError,
    SourceUnavailable,
    Unsupported,
)
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.files import FileSupport, check_files, kind_of, read_file
from flow_sdk.sources.protocols import Verdict
from flow_sdk.sources.setup_steps import SetupShown, SourceUpdateSpec, setup_step
from flow_sdk.sources.values.event import DataSourceEvent, EventKind
from flow_sdk.sources.values.items import (
    FileItem,
    FileKind,
    MessageData,
    MessageFileData,
    MessageItem,
    ReactionData,
    ReactionItem,
    ReactionMode,
    UserProfile,
)
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.page import MAX_PAGE_SIZE, ChangePage
from flow_sdk.sources.values.query import MessageQuery

from .emojis import name_of, unicode_of

#: Slack's own base — the default when a row's ``base_url`` is empty.
SLACK_API_BASE = "https://slack.com/api"
#: Slack's ceiling per ``conversations.history`` call for an app distributed outside the Marketplace
#: (one call a minute) — the bot mode's page.
HISTORY_PAGE = 15
#: How far back a round over the older roots goes: a reply under an older root is read live or not at all.
THREAD_DAYS = 7
#: What a person's own internal app reads a call (Slack's hard ceiling is 999; 100 keeps a pass short).
EVERYTHING_PAGE = 100
#: Conversations one everything-mode pass reads (in the order ``_AllCursor.due`` gives): a first connect
#: lands the live ones within a pass or two, a quiet workspace is swept in one.
CHANNELS_PER_PASS = 20
#: How often everything-mode re-lists the person's conversations (a new DM, a joined channel).
SWEEP_SECONDS = 60  # every poll at the default cadence: the sweep is what says which conversations moved
#: Every conversation kind a person can be in.
CONVERSATION_TYPES = "public_channel,private_channel,im,mpim"
#: The everything cursor stays under ``MAX_CURSOR_LENGTH`` (4096): past this, the conversations whose
#: newest message is oldest are forgotten and re-floored at the window on their next read.
CURSOR_BUDGET = 3072
#: Senders named per pass (``users.info``): the rest are named on a later pass.
NAMES_PER_PASS = 20
#: Channel members ``users.list`` left out that the people list names, one ``users.info`` each.
UNLISTED_MAX = 50

#: The Credential whose Slack sign-in declares the scopes a source needs as the person.
CREDENTIAL_FILE = "agentic-assets/credential/slack_channel/credential.json"
#: What a source needs as the person: read every conversation kind, name people, write, files and reactions
#: both ways. Declared ONCE, by the Slack sign-in; the person's own app is created with the same list
#: (``oauth_config.scopes.user`` of its manifest).
USER_SCOPES: tuple[str, ...] = tuple(
    json.loads((Path(__file__).parent / CREDENTIAL_FILE).read_text())["signin_methods"]["signin"]["connection"][
        "scopes"
    ]
)
#: The events it subscribes to, as them (``settings.event_subscriptions.user_events``).
USER_EVENTS = ("message.channels", "message.groups", "message.im", "message.mpim", "reaction_added", "reaction_removed")
#: What the person's own app is called in their workspace when nobody is signed in to name it after.
DEFAULT_APP_NAME = "Flowpad inbox"
#: Slack's ceiling for an app's display name.
APP_NAME_MAX = 35


def app_name() -> str:
    """``"<first name>'s inbox"`` — the app is the person's, named so their workspace can tell whose it is
    (``login_block``: the signed-in person; their display name, else first name, else account name, else the
    email's local part); ``DEFAULT_APP_NAME`` when nobody is signed in."""
    try:
        from flow_sdk.cloud_client.auth_state import login_block  # noqa: PLC0415

        user = (login_block() or {}).get("user") or {}
    except Exception:  # noqa: BLE001 — a name is a nicety; setup never fails over it
        user = {}
    who = str(user.get("display_name") or user.get("first_name") or user.get("name") or "").strip()
    if not who and user.get("email"):
        who = str(user["email"]).split("@", 1)[0]
    who = who.split()[0] if who else ""
    return (f"{who[:1].upper()}{who[1:]}'s inbox" if who else DEFAULT_APP_NAME)[:APP_NAME_MAX].rstrip()


NOT_A_MEMBER = frozenset({"not_in_channel"})
NO_SUCH_CHANNEL = frozenset({"channel_not_found"})
NO_SUCH_THREAD = frozenset({"thread_not_found"})
REFUSED_CREDENTIAL = frozenset({"invalid_auth", "not_authed", "token_revoked", "account_inactive", "missing_scope"})
#: "Wait", not "you are misconfigured": the next pass is the retry.
TRANSIENT = frozenset({"ratelimited", "rate_limited", "service_unavailable", "internal_error", "fatal_error"})
#: Channel bookkeeping rather than something someone said.
NOT_A_MESSAGE = frozenset(
    {
        "channel_join",
        "channel_leave",
        "channel_topic",
        "channel_purpose",
        "channel_name",
        "channel_archive",
        "channel_unarchive",
    }
)

#: A reaction we asked for that is already there, or a take-back of one that is not: done either way.
ALREADY = frozenset({"already_reacted", "no_reaction"})
#: A file Slack lists but will not serve.
UNSERVED = {"tombstone": "deleted on Slack", "hidden_by_limit": "hidden by the workspace's plan limit"}
#: Bytes one read of a file yields at most.
CHUNK = 65536

_RESUME = "resume:"
#: What a resume cursor carries once a thread reply was read: ``resume:<ts>|replies:<ts>``.
_REPLIES = "|replies:"
#: The unread stretch a burst left under the newest page, exclusive both ends: ``|gap:<floor>,<ceiling>``.
_GAP = "|gap:"
#: The round over the older roots: ``|sweep:<before>,<since>,<upto>`` (``before`` empty: the next round starts).
_SWEEP = "|sweep:"
_PAGE = "page:"
_ALL = "all:"

#: Names of the people a workspace's messages come from, across passes (a source is opened per pass):
#: ``(base url, team, user id) -> "@handle"``. Bounded; the oldest entries go.
_NAMES: dict[tuple[str, str, str], str] = {}
_NAMES_CAP = 2000
#: The direct message with a member, by (API, workspace, member): its id never changes, and a source lives one send.
_DIRECT: dict[tuple[str, str, str], str] = {}


class SlackMessageData(MessageData):
    spec_kind: ClassVar[str] = "ingest.message.slack"
    digest_exclude: ClassVar[frozenset[str]] = frozenset({"raw", "recorded"})

    raw: Optional[dict] = None
    #: A sent message whose record is the provider's echo, not a copy made at send (an upload: Slack
    #: names no message ``ts`` for it, so a copy would be a second row once the echo lands).
    recorded: bool = False


class SlackConfig(SourceConfig):
    """What a slack source is configured with. No ``channel`` is EVERYTHING the signed-in person is in
    (their own app, a user token); a channel is one channel read as a bot."""

    retired_list = ("channels", "channel")

    channel: Optional[Union[Annotated[str, StringConstraints(pattern=r"^[CGD][A-Z0-9]{6,}$")], ChoiceEntry]] = None
    #: Who may drive the channel (member IDs; a name would match nobody); the row keeps it as ``allowed_senders``.
    allowed_senders: list[Annotated[str, StringConstraints(pattern=r"^[UWB][A-Z0-9]{6,}$")]] = []
    #: Empty is Slack itself; a test points a row at a local double. Never a secret.
    base_url: str = ""
    #: Learned by the ``app`` setup step from ``auth.test``: the workspace the person's app acts in, and who
    #: they are there. Not secrets; the hub claim is keyed by the team.
    team_id: str = ""
    user_id: str = config_field("", sharing=Sharing.PRIVATE)


class SlackSource(MessageSource):
    Config = SlackConfig
    provider = "slack"
    durable_cursor = True
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL, Arrival.PUSH}),
        history=History.BOTH,
        threads=Threads.NATIVE,
        thread_read=False,
        send_new=True,
        reply=True,
        send_into_thread=True,
        recipients_max=1,
        people=People.NONE,
        files_in=True,
        files_out=FileSupport(
            kinds=frozenset({FileKind.IMAGE, FileKind.VIDEO, FileKind.AUDIO, FileKind.DOCUMENT}), per_message=10
        ),
        reactions_in=True,
        reactions_out=True,
        reactions_per_actor=0,
        read_marking=False,
        read_state=ReadState.NONE,
        keeps_unread=True,
        edits=Seen.PUSH,
        deletes=Seen.PUSH,
        echoes_sends=True,
        permalink=Link.ITEM,
        verify=True,
        picker=True,
        calls=Calls.NONE,
        account_key="channel",
    )
    page_size = HISTORY_PAGE
    pages_per_pass = 1
    # Signed in as a person, the account is shared: what that person types is answered, only the
    # agent's own replies (``sent_by_us``) are not. See ``agent_serve.answer``.
    answers_its_account = True
    proves_sender = True
    #: While someone waits on the channel (an agent serving it, a viewer), poll it this often. Slack's
    #: ``conversations.history`` allows ~50 calls a minute; 5s is 12, or 24 (a pass makes one, two while a burst
    #: is still unread or the channel has older roots to look under), plus one ``conversations.replies`` per
    #: thread with a new reply.
    attention_poll_seconds = 5
    connection = "slack"

    @classmethod
    def own_addresses(cls, binding: SourceBinding) -> tuple[str, ...]:
        """The member id, when the token is a person's: a bot's token names its bot id (``B…``) beside the user it
        posts as (``whoami``)."""
        named = binding.account_identities
        return (
            ()
            if any(re.fullmatch(r"B[A-Z0-9]{5,}", i) for i in named)
            else tuple(i for i in named[:1] if re.fullmatch(r"[UW][A-Z0-9]{5,}", i))
        )

    @classmethod
    async def profile(cls) -> dict:
        """This way of connecting, for the Add form's card: available, and what a new source should be called —
        the one name (``app_name``) the person's Slack app gets too."""
        return {"available": True, "default_name": app_name()}

    @classmethod
    async def recent(cls, hours: float = 24.0) -> dict[str, Any]:
        """What happened lately in the channels this machine's Slack account is in (``recent.py``)."""
        from .recent import recent  # noqa: PLC0415

        return await recent(hours)

    def __init__(self, binding: SourceBinding) -> None:
        super().__init__(binding)
        self._client: Any = None

    @classmethod
    def resume_after(cls, ts: str) -> str:
        """The resume cursor that continues after message ``ts``, for messages and thread replies alike."""
        return _RESUME + ts + _REPLIES + ts

    #: ``account_part`` of an everything row: not a channel row's twin, and never found by a channel lookup.
    EVERYTHING = "everything"

    @classmethod
    def account_part(cls, config: Mapping[str, Any]) -> str:
        """A channel row is looked up by its channel (``identity_config_key``, the default part); an everything
        row is a part of its own — so one person may hold both on one workspace without either being the
        other's twin, and a connect-or-reuse by channel never lands on the everything row."""
        return "" if _channel_key(config) else cls.EVERYTHING

    @classmethod
    def room_of(cls, item: Any) -> str:
        """A channel or group DM is a room: the conversation continues there, never at whoever wrote.
        A DM (``D…``) is with its other side."""
        namespace = getattr(item, "origin_namespace", "") or getattr(getattr(item, "origin", None), "namespace", "")
        channel = str(namespace or "").rsplit("/", 1)[-1]
        return "" if not channel or channel.startswith("D") else channel

    @property
    def base_url(self) -> str:
        return str(self.config.get("base_url") or SLACK_API_BASE).rstrip("/")

    @property
    def channel(self) -> tuple[str, str]:
        """``(id, label)`` of the configured channel, keyed by id — a renamed channel is the same one.
        The entry is a bare id or ``{"id", "name"}``; ``("", "")`` when none is configured."""
        entry, key = self.config.get("channel") or "", _channel_key(self.config)
        return (key, (str(entry.get("name") or key) if isinstance(entry, dict) else key)) if key else ("", "")

    @property
    def everything(self) -> bool:
        """No channel configured: every conversation the person is in."""
        return not self.channel[0]

    def query(self) -> MessageQuery:
        key = self.channel[0]
        return MessageQuery(conversation=self.channel_origin(key) if key else None)

    def channel_origin(self, channel: str) -> CloudOrigin:
        return self.origin(channel, channel)

    # ── what the application asks ───────────────────────────────────────────
    @classmethod
    def outbound_spec(cls) -> type:
        return ChannelMessageSpec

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
        """The application's send arguments as a Slack message: ``to`` is the channel (a Slack thread
        key is a bare ``ts`` and names none), and the thread it lands in is ``thread_key``. A subject
        has no Slack equivalent. Text may be empty here — a files-only send; ``send`` refuses a
        message with neither."""
        channel = str(to or "").strip()
        if not channel:
            raise ValueError("a slack send needs the channel id in `to`")
        thread = str(thread_key or "").strip() or str(in_reply_to or "").strip()
        return MessageData(
            text=text, conversation=self.origin(thread, channel) if thread else self.channel_origin(channel)
        ), None

    # ── session ─────────────────────────────────────────────────────────────
    async def _open(self) -> None:
        self._client = http.client()

    async def _close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # ── read ────────────────────────────────────────────────────────────────
    async def fetch(
        self,
        cursor: Optional[str] = None,
        *,
        page_size: Optional[int] = None,
        narrow: Optional[Mapping[str, Any]] = None,
    ) -> ChangePage:
        self._require_open()
        query = self.effective_query(narrow)
        limit = self.effective_page_size if page_size is None else positive_int(page_size, "page_size", MAX_PAGE_SIZE)
        conversation = query.conversation
        if conversation is None:
            if self.everything:
                return await self._fetch_all(cursor, query)
            if cursor is not None:
                raise InvalidCursor("this source has no channel to continue")
            return ChangePage(items=())
        channel, thread = self._where(conversation)
        if thread is not None:
            raise Unsupported("reading a single Slack thread is not supported")

        params: dict[str, Any] = {"channel": channel, "limit": min(limit, HISTORY_PAGE), "inclusive": "false"}
        if query.before is not None:
            return await self._older(channel, query.before, params)
        if isinstance(cursor, str) and cursor.startswith(_RESUME):
            return await self._resumed(channel, _Resume.decode(cursor), params["limit"])
        oldest, newest = _start(query, cursor)
        if isinstance(cursor, str) and cursor.startswith(_PAGE):
            params["cursor"] = _page_state(cursor)["cursor"]
        if oldest:
            params["oldest"] = oldest
        body = await self._call("conversations.history", **params)
        messages = [m for m in body.get("messages") or [] if m.get("ts")]
        seen = [str(m["ts"]) for m in messages] + [ts for ts in (newest, oldest) if ts]
        newest = max(seen, key=_ts_key) if seen else None
        more = str((body.get("response_metadata") or {}).get("next_cursor") or "")
        # No reply mark yet (a first read): what the threads hold now is history, not news, so it is marked read,
        # not handed over.
        replies_read = (
            _replies_read(cursor)
            if cursor is not None
            else max([newest or "", *(str(m.get("latest_reply") or "") for m in messages)], key=_ts_key)
        )
        return ChangePage(
            items=tuple(self._items(channel, messages)),
            next_cursor=_PAGE
            + json.dumps({"cursor": more, "oldest": oldest, "newest": newest, "replies": replies_read})
            if more
            else None,
            resume_cursor=_RESUME + newest + (_REPLIES + replies_read if replies_read else "") if newest else None,
        )

    async def _resumed(self, channel: str, at: "_Resume", limit: int) -> ChangePage:
        """A pass from a position. One call lists the newest roots: the ones past the position are the new
        messages, and each carries its thread's ``latest_reply``. One call more, at most: a page of the unread
        stretch a burst left (``gap``), else a page of the round over the older roots (``sweep``)."""
        listed = await self._call("conversations.history", channel=channel, limit=limit)
        roots = [m for m in listed.get("messages") or [] if m.get("ts")]
        fresh = [m for m in roots if _ts_key(str(m["ts"])) > _ts_key(at.newest)]
        behind = bool((listed.get("response_metadata") or {}).get("next_cursor"))
        if fresh and len(fresh) == len(roots) and behind:
            # Nothing listed was read before and more lies behind: down to the position (or to the floor of a
            # stretch already open) it is unread.
            at.gap = (at.gap[0] if at.gap else at.newest, min((str(m["ts"]) for m in fresh), key=_ts_key))
        items = self._items(channel, fresh)
        since = at.replies
        if since:
            replies, at.replies = await self._new_replies(channel, roots, since)
            items.extend(replies)
        at.newest = max([at.newest, *(str(m["ts"]) for m in fresh)], key=_ts_key)
        if not since:
            # A cursor written before replies were read: what the threads hold now is marked read, not handed over.
            at.replies = max([at.newest, *(str(m.get("latest_reply") or "") for m in roots)], key=_ts_key)
        if at.gap:
            items.extend(await self._fill(channel, at, limit))
        elif behind and since:
            items.extend(await self._sweep(channel, at, roots, since, limit))
        held: set = set()  # a reply also sent to the channel is in both reads
        once = [i for i in items if (key := (type(i), i.origin.key)) not in held and not held.add(key)]
        cursor = at.encode()
        return ChangePage(items=tuple(once), next_cursor=cursor if at.gap else None, resume_cursor=cursor)

    async def _fill(self, channel: str, at: "_Resume", limit: int) -> list:
        """The newest page of the unread stretch, with the replies its roots already have. The stretch closes
        from the top; a thread that could not be read leaves it where it was, and the page is asked again."""
        floor, ceiling = at.gap
        body = await self._call(
            "conversations.history", channel=channel, limit=limit, oldest=floor, latest=ceiling, inclusive="false"
        )
        older = [
            m for m in body.get("messages") or [] if _ts_key(floor) < _ts_key(str(m.get("ts") or "")) < _ts_key(ceiling)
        ]
        items = self._items(channel, older)
        try:
            items.extend(await self._replies_under(channel, older, ""))
        except SourceError:
            return items
        more = (body.get("response_metadata") or {}).get("next_cursor")
        at.gap = (floor, min((str(m["ts"]) for m in older), key=_ts_key)) if more and older else None
        return items

    async def _sweep(self, channel: str, at: "_Resume", roots: list[dict], since: str, limit: int) -> list:
        """One page of the round over the roots older than the listed ones: the replies newer than the round's
        ``since``. A round that ends hands its start (``upto``) to the next as ``since``; a failed page stays
        where it was."""
        before, since, upto = at.sweep or ("", since, "")
        if not before:
            before, upto = min((str(m["ts"]) for m in roots), key=_ts_key), max(at.newest, at.replies, key=_ts_key)
        at.sweep = (before, since, upto)
        floor = f"{time.time() - THREAD_DAYS * 86400:.6f}"
        try:
            body = await self._call(
                "conversations.history", channel=channel, limit=limit, oldest=floor, latest=before, inclusive="false"
            )
            older = [m for m in body.get("messages") or [] if 0 < _ts_key(str(m.get("ts") or "")) < _ts_key(before)]
            items = await self._replies_under(channel, older, since)
        except SourceError:
            return []
        more = (body.get("response_metadata") or {}).get("next_cursor")
        at.sweep = (min((str(m["ts"]) for m in older), key=_ts_key), since, upto) if more and older else ("", upto, "")
        return items

    def _items(self, channel: str, messages: list[dict]) -> list:
        items: list = []
        for m in messages:
            if m.get("subtype") not in NOT_A_MESSAGE:
                items.append(self._item(channel, m))
                items.extend(self._reactions(channel, m))
        return items

    async def _new_replies(self, channel: str, roots: list[dict], read: str) -> tuple[list, str]:
        """``(items, replies read up to)``: every reply newer than ``read`` in the threads of ``roots``. The mark is
        the newest ``latest_reply`` those roots list, taken before the replies are read: a reply landing meanwhile
        is past it, and read next pass. A thread deleted since it was listed is skipped. Any other failure keeps
        the mark where it was: the channel page still lands, and the next pass reads these replies again."""
        replied = [m for m in roots if _ts_key(str(m.get("latest_reply") or "")) > _ts_key(read)]
        try:
            items = await self._replies_under(channel, replied, read)
        except SourceError:
            return [], read
        return items, max((str(m["latest_reply"]) for m in replied), key=_ts_key, default=read)

    async def _replies_under(self, channel: str, roots: list[dict], floor: str) -> list:
        """Every reply newer than ``floor`` in the threads of ``roots``; a thread deleted since is skipped."""
        items: list = []
        for root in roots:
            if _ts_key(str(root.get("latest_reply") or "")) > _ts_key(floor):
                try:
                    items.extend(await self._replies_of(channel, str(root["ts"]), floor))
                except NotFound:
                    continue
        return items

    async def _replies_of(self, channel: str, root: str, floor: str) -> list:
        """The replies in thread ``root`` newer than ``floor``, without the root (Slack answers with it)."""
        params: dict[str, Any] = {"channel": channel, "ts": root, "limit": HISTORY_PAGE}
        if floor:
            params.update(oldest=floor, inclusive="false")
        items: list = []
        while True:
            body = await self._call("conversations.replies", **params)
            for m in body.get("messages") or []:
                ts = str(m.get("ts") or "")
                if ts and ts != root and _ts_key(ts) > _ts_key(floor) and m.get("subtype") not in NOT_A_MESSAGE:
                    items.append(self._item(channel, m))
                    items.extend(self._reactions(channel, m))
            params["cursor"] = str((body.get("response_metadata") or {}).get("next_cursor") or "")
            if not params["cursor"]:
                return items

    # ── everything the person is in ─────────────────────────────────────────
    async def _fetch_all(self, cursor: Optional[str], query: MessageQuery) -> ChangePage:
        """One pass over every conversation the person is in: the list (re-swept at most every
        ``SWEEP_SECONDS``), then up to ``CHANNELS_PER_PASS`` of them — ones mid-page, then ones the sweep says
        changed since they were read, then never read, then the rest in turn (``_AllCursor.due``) — each from
        its own high-water mark (or the window floor). A conversation with more new messages than one page
        keeps Slack's page cursor and its pending high-water mark until the pages run out, so nothing in
        between is skipped. A step back in time (``before``) names no conversation here: nothing to read."""
        if query.before is not None:
            return ChangePage(items=())
        state = _AllCursor.decode(cursor)
        now = time.time()
        if not state.newest or now - state.swept > SWEEP_SECONDS:
            listed = await self._conversations()
            for conversation in listed:
                state.newest.setdefault(conversation["id"], "")
            state.swept = now
            # Slack's ``updated`` is milliseconds; most recently active first.
            updated = {c["id"]: float(c.get("updated") or 0) / 1000.0 for c in listed}
            state.updated = dict(sorted(updated.items(), key=lambda kv: -kv[1]))
        floor = f"{query.since.timestamp():.6f}" if query.since else ""
        items: list = []
        for channel in state.due(CHANNELS_PER_PASS):
            pending = state.pending.get(channel)
            params: dict[str, Any] = {"channel": channel, "limit": EVERYTHING_PAGE, "inclusive": "false"}
            oldest = state.newest.get(channel) or floor
            if oldest:
                params["oldest"] = oldest
            if pending:
                params["cursor"] = pending[1]
            try:
                body = await self._call("conversations.history", **params)
            except SignInRefused:
                raise  # the sign-in itself, not this conversation: every one of them would be forgotten over it
            except (AccessDenied, NotFound):
                # Left the channel, or it was archived between the sweep and now: forget it until re-listed.
                state.forget(channel)
                continue
            messages = [m for m in body.get("messages") or [] if m.get("ts")]
            seen = [str(m["ts"]) for m in messages]
            high = max([*seen, pending[0] if pending else ""], key=_ts_key, default="")
            more = str((body.get("response_metadata") or {}).get("next_cursor") or "")
            if more and high:
                state.pending[channel] = [high, more]
            else:
                state.pending.pop(channel, None)
                state.newest[channel] = max([high, state.newest.get(channel) or ""], key=_ts_key) or state.newest.get(
                    channel, ""
                )
                if not state.newest[channel]:
                    state.newest[channel] = oldest or f"{now:.6f}"  # nothing there: next time, only what is new
            for m in messages:
                if m.get("subtype") not in NOT_A_MESSAGE:
                    items.append(self._item(channel, m))
                    items.extend(self._reactions(channel, m))
        return ChangePage(items=tuple(await self._name_senders(items)), next_cursor=None, resume_cursor=state.encode())

    async def _conversations(self) -> list[dict]:
        """Every conversation the token's person is in — all four kinds, every page (``users.conversations``)."""
        return await self._channels("users.conversations", types=CONVERSATION_TYPES)

    async def _channels(self, method: str, *, types: str) -> list[dict]:
        listed = await self._listing(method, "channels", types=types, exclude_archived="true")
        return [c for c in listed if c.get("id")]

    async def _listing(self, method: str, key: str, *, pages: int = 5, **params: Any) -> list:
        """The ``key`` entries of a listing method, following Slack's ``next_cursor`` for up to ``pages`` pages."""
        found: list = []
        params["limit"] = "200"
        for _ in range(pages):
            body = await self._call(method, **params)
            found.extend(body.get(key) or [])
            params["cursor"] = str((body.get("response_metadata") or {}).get("next_cursor") or "")
            if not params["cursor"]:
                break
        return found

    async def _name_senders(self, items: list) -> list:
        """``items`` with a ``@handle`` on every sender that had none (``users.info``), at most
        ``NAMES_PER_PASS`` lookups a pass; the names are kept across passes (``_NAMES``)."""
        team = self.binding.account_key
        unnamed: list[str] = []
        for item in items:
            sender = getattr(getattr(item, "data", None), "sender", None)
            if isinstance(item, MessageItem) and sender is not None and not sender.name and sender.origin.key:
                key = sender.origin.key
                if key not in unnamed and (self.base_url, team, key) not in _NAMES:
                    unnamed.append(key)
        looked_up = unnamed[:NAMES_PER_PASS]
        for key, name in zip(looked_up, await asyncio.gather(*(self._handle(k) for k in looked_up))):
            if name:
                if len(_NAMES) >= _NAMES_CAP:
                    _NAMES.pop(next(iter(_NAMES)))
                _NAMES[(self.base_url, team, key)] = name
        return [self._named(item) if isinstance(item, MessageItem) else item for item in items]

    def _named(self, item: MessageItem) -> MessageItem:
        """``item`` with its sender's ``@handle`` when a pass already looked it up (``_NAMES``) — a pushed event
        carries no name and cannot wait on ``users.info``; a sender never seen is named by the next pass."""
        sender = item.data.sender
        if sender is None or sender.name or not sender.origin.key:
            return item
        name = _NAMES.get((self.base_url, self.binding.account_key, sender.origin.key))
        if not name:
            return item
        return item.model_copy(
            update={"data": item.data.model_copy(update={"sender": sender.model_copy(update={"name": name})})}
        )

    async def _user(self, user: str) -> dict:
        """The profile of member ``user``; empty when Slack does not give it."""
        try:
            return (await self._call("users.info", user=user)).get("user") or {}
        except SourceError:
            return {}

    async def _handle(self, user: str) -> str:
        info = await self._user(user)
        profile = info.get("profile") or {}
        handle = str(info.get("name") or profile.get("display_name") or profile.get("real_name") or "").strip()
        return f"@{handle}" if handle else ""

    async def _older(self, channel: str, before: datetime, params: dict[str, Any]) -> ChangePage:
        """One page of the channel's messages sent strictly before ``before``, newest first, as
        ``conversations.history`` answers ``latest`` with ``inclusive=false``. Neither reads nor moves
        the forward cursor; reactions stay with the forward read."""
        body = await self._call("conversations.history", **params, latest=f"{before.timestamp():.6f}")
        messages = [m for m in body.get("messages") or [] if m.get("ts") and m.get("subtype") not in NOT_A_MESSAGE]
        messages.sort(key=lambda m: _ts_key(str(m["ts"])), reverse=True)
        return ChangePage(
            items=tuple(self._item(channel, m) for m in messages if _ts_key(str(m["ts"])) < before.timestamp())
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

    def _item(self, channel: str, message: dict) -> MessageItem:
        ts = str(message["ts"])
        author = str(message.get("user") or message.get("bot_id") or "")
        data = SlackMessageData(
            text=str(message.get("text") or ""),
            conversation=self.origin(str(message.get("thread_ts") or "") or ts, channel),
            sender=UserProfile(origin=self.origin(author, channel), name=str(message.get("username") or "") or None)
            if author
            else None,
            sent_at=_when(ts),
            attachments=tuple(self._file(channel, f) for f in message.get("files") or () if f.get("id")),
            raw=message,
        )
        return MessageItem(origin=self._message_origin(ts, channel), data=data)

    def _file(self, channel: str, f: dict) -> FileItem:
        media_type = str(f.get("mimetype") or "") or None
        size = f.get("size")
        data = MessageFileData(
            name=str(f.get("name") or f.get("title") or "") or None,
            media_type=media_type,
            size=size if isinstance(size, int) and size >= 0 else None,
            as_=kind_of(media_type or ""),
            fetch_error=UNSERVED.get(str(f.get("mode") or "")),
        )
        origin = self.origin(str(f["id"]), channel)
        if f.get("permalink"):
            origin = origin.model_copy(update={"url": str(f["permalink"])})
        return FileItem(origin=origin, data=data)

    def _reactions(self, channel: str, message: dict) -> list[ReactionItem]:
        """One SET per person: every emoji they hold on ``message``, in Slack's order."""
        ts = str(message["ts"])
        held: dict[str, list[str]] = {}
        for reaction in message.get("reactions") or ():
            glyph = unicode_of(str(reaction.get("name") or ""))
            for user in reaction.get("users") or ():
                held.setdefault(str(user), []).append(glyph)
        target = self.origin(ts, channel)
        return [
            ReactionItem(
                origin=self.origin(f"{ts}#reaction:{user}", channel),
                data=ReactionData(
                    target=target,
                    sender=UserProfile(origin=self.origin(user, channel)),
                    emojis=tuple(emojis),
                    mode=ReactionMode.SET,
                ),
            )
            for user, emojis in held.items()
        ]

    # ── files ───────────────────────────────────────────────────────────────
    def open(self, file: FileItem, *, chunk_size: int = CHUNK) -> AbstractAsyncContextManager[AsyncIterator[bytes]]:
        """The bytes of a file a message carried: ``files.info`` names the download URL, which takes
        the same bot token."""
        if not isinstance(file, FileItem):
            raise TypeError(f"expected FileItem, got {type(file).__name__}")
        return self._reader(file.origin, positive_int(chunk_size, "chunk_size", 16 * CHUNK))

    @asynccontextmanager
    async def _reader(self, origin: CloudOrigin, chunk_size: int) -> AsyncGenerator[AsyncIterator[bytes], None]:
        self._require_open()
        _, file_id = self._where(origin)
        if file_id is None:
            raise NotFound(f"{origin!r} names no file", origin=origin)
        info = (await self._call("files.info", file=file_id)).get("file") or {}
        url = str(info.get("url_private_download") or info.get("url_private") or "")
        if not url:
            raise NotFound(f"Slack offers no download for file {file_id}", origin=origin)
        async with http.stream(self._client, url, headers=self._auth(), origin=origin, chunk_size=chunk_size) as chunks:
            yield chunks

    # ── reactions ───────────────────────────────────────────────────────────
    async def react(self, target: CloudOrigin, emoji: str) -> None:
        self._require_open()
        channel, ts = self._message(target)
        name = name_of(emoji)
        if name is None:
            raise Rejected(f"{emoji!r} is not an emoji this Slack source knows a name for")
        await self._reaction("reactions.add", channel, ts, name)

    async def unreact(self, target: CloudOrigin, emoji: str = "") -> None:
        """Take back ``emoji``, or with ``""`` every reaction the bot holds on ``target`` — read off
        ``reactions.get``, since only Slack knows which of the message's reactions are ours."""
        self._require_open()
        channel, ts = self._message(target)
        if emoji:
            name = name_of(emoji)
            if name is None:
                raise Rejected(f"{emoji!r} is not an emoji this Slack source knows a name for")
            names = [name]
        else:
            me = str((await self._call("auth.test")).get("user_id") or "")
            message = (await self._call("reactions.get", channel=channel, timestamp=ts, full="true")).get(
                "message"
            ) or {}
            names = [str(r.get("name")) for r in message.get("reactions") or () if me and me in (r.get("users") or ())]
        for name in names:
            await self._reaction("reactions.remove", channel, ts, name)

    def _message(self, target: CloudOrigin) -> tuple[str, str]:
        channel, ts = self._where(target)
        if ts is None:
            raise NotFound(f"{target!r} names no message", origin=target)
        return channel, ts

    async def _reaction(self, method: str, channel: str, ts: str, name: str) -> None:
        body = await self._api(method, {"channel": channel, "timestamp": ts, "name": name}, verb="POST")
        error = str(body.get("error") or "")
        if not body.get("ok") and error not in ALREADY:
            raise _refusal(error or "unknown_error", channel, self._through_sign_in())

    def _message_origin(self, ts: str, channel: str) -> CloudOrigin:
        # A formula, not a `chat.getPermalink` call: one request per message against a
        # one-request-per-minute budget is not affordable, and a link needs no workspace domain.
        link = f"https://slack.com/app_redirect?channel={channel}&message_ts={ts}"
        return self.origin(ts, channel).model_copy(update={"url": link})

    # ── setup ───────────────────────────────────────────────────────────────
    async def verify(self) -> Verdict:
        """The channel asked for ONE message: a missing invite is a setup state, not a failure. An
        everything row asks who the token is and for ONE of their conversations: a missing scope is named."""
        key, label = self.channel
        if not self._token():
            return Verdict(
                ready=False,
                detail="No Slack credential is available on this machine yet. Add a bot token or sign in with Slack.",
            )
        if not key:
            return await self._verify_everything()
        history = await self._api("conversations.history", {"channel": key, "limit": 1})
        error = str(history.get("error") or "")
        if error in NOT_A_MEMBER | NO_SUCH_CHANNEL:
            return Verdict(ready=False, detail=await self._how_to_join(label), pending=(key,))
        if error == "missing_scope":
            return self._missing_scope(
                history,
                "The Slack app is missing the history permission. It needs `channels:history` (and "
                "`groups:history` for private channels); an admin has to add it and everyone reconnects.",
            )
        if error:
            return Verdict(ready=False, detail=f"Slack refused the request: {error}")
        return Verdict(ready=True, detail=f"Reading #{label}.")

    async def _how_to_join(self, label: str) -> str:
        """What gets the source into channel ``label``: for a bot, the command to send there, with its own name."""
        me = await self._api("auth.test", {})
        if me.get("user") and not me.get("bot_id"):
            return f"You are not in #{label}. Join it in Slack, then try again."
        command = f": send `/invite @{me['user']}` there" if me.get("user") else ""
        return f"Invite the bot to #{label} in Slack{command}, then try again."

    async def _verify_everything(self) -> Verdict:
        me = await self._api("auth.test", {})
        error = str(me.get("error") or "")
        if error in REFUSED_CREDENTIAL:
            return Verdict(
                ready=False,
                detail=f"Slack refused the credential ({error}). Paste the User OAuth Token of your own Slack app, installed in your workspace.",
                refused=True,
            )
        if error:
            return Verdict(ready=False, detail=f"Slack refused the request: {error}")
        if not str(me.get("user_id") or ""):
            return Verdict(
                ready=False,
                detail="This token is a bot's, not a person's. Everything you are in needs your own app's User OAuth Token (xoxp-…).",
                refused=True,
            )
        listed = await self._api(
            "users.conversations", {"types": CONVERSATION_TYPES, "exclude_archived": "true", "limit": "1"}
        )
        error = str(listed.get("error") or "")
        if error == "missing_scope":
            return self._missing_scope(
                listed,
                f"Your Slack app is missing permissions. Its user scopes must include {', '.join(USER_SCOPES)}; add them and reinstall the app.",
            )
        if error:
            return Verdict(ready=False, detail=f"Slack refused the request: {error}")
        who = f"@{me.get('user')}" if me.get("user") else "you"
        live = " Live: your app sends new messages here." if self._secret("webhook_url") else ""
        return Verdict(ready=True, detail=f"Reading everything {who} is in — DMs, group DMs and channels.{live}")

    def _missing_scope(self, answer: dict, own_app: str) -> Verdict:
        """Slack refused for a permission the token lacks. A person's own app is fixed in that app
        (``own_app`` says how); a Flowpad sign-in only by signing in again, so it is told that instead."""
        if not self._through_sign_in():
            return Verdict(ready=False, detail=own_app, refused=True)
        needed = f" ({answer['needed']})" if answer.get("needed") else ""
        return Verdict(
            ready=False,
            detail=f"Your Slack sign-in does not give Flowpad a permission this source needs{needed}. Sign in to "
            "Slack again to grant it. If this message returns, Flowpad's Slack sign-in does not ask for it yet: "
            "use your own Slack app's token instead.",
            refused=True,
        )

    async def whoami(self) -> tuple[UserProfile, ...]:
        me = await self._call("auth.test")
        team = str(me.get("team_id") or "") or "slack"
        user_id, bot_id, handle = (str(me.get(k) or "").strip() for k in ("user_id", "bot_id", "user"))
        profiles = []
        if user_id:
            profiles.append(
                UserProfile(
                    origin=CloudOrigin(kind="slack", namespace=team, key=user_id), name=f"@{handle}" if handle else None
                )
            )
        if bot_id:
            profiles.append(UserProfile(origin=CloudOrigin(kind="slack", namespace=team, key=bot_id)))
        return tuple(profiles)

    async def rooms(self) -> list[dict]:
        """The configured channel, or every channel and group DM the person is in."""
        key, label = self.channel
        if key:
            return [{"id": key, "name": label}]
        return [
            {"id": str(c["id"]), "name": str(c.get("name") or c["id"])}
            for c in await self._conversations()
            if not c.get("is_im")
        ]

    async def choices(self, field: str) -> list[dict]:
        """Every channel the token can SEE, not only those the bot has joined: "not a member yet"
        is a setup state the person fixes with an invite, so hiding it would hide the channel
        they opened the form to add."""
        if field == "allowed_senders":
            return await self._people()
        if field != "channel":
            return []
        return [
            {
                "id": str(c["id"]),
                "name": str(c.get("name") or c["id"]),
                "detail": "private" if c.get("is_private") else "",
            }
            for c in await self._channels("conversations.list", types="public_channel,private_channel")
        ]

    async def _people(self) -> list[dict]:
        """Who can be allowed to write: everyone in the workspace, and whoever else is in the configured channel —
        people of another organization (Slack Connect) are its members and not the workspace's."""
        me = await self._call("auth.test")
        home = {me.get("team_id"), me.get("enterprise_id")} - {None, ""}
        users = {u["id"]: u for u in await self._listing("users.list", "members") if u.get("id")}
        channel, _ = self.channel
        if channel:
            try:
                members = await self._listing("conversations.members", "members", channel=channel)
            except (AccessDenied, NotFound):
                members = []  # the bot is not in it yet: the workspace is still worth offering
            unlisted = [m for m in members if m not in users][:UNLISTED_MAX]
            users.update({u["id"]: u for u in await asyncio.gather(*(self._user(m) for m in unlisted)) if u.get("id")})
        people = []
        for key, user in users.items():
            if user.get("deleted") or user.get("is_bot") or key == "USLACKBOT":
                continue
            handle = str(user.get("name") or "")
            theirs = {user.get("team_id"), (user.get("enterprise_user") or {}).get("enterprise_id")} - {None, ""}
            people.append(
                {
                    "id": key,
                    "name": str((user.get("profile") or {}).get("real_name") or user.get("real_name") or handle or key),
                    "detail": "external" if theirs and not theirs & home else f"@{handle}" if handle else "",
                }
            )
        return sorted(people, key=lambda p: p["name"].casefold())

    # ── send ────────────────────────────────────────────────────────────────
    async def send(self, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if (data.conversation is None) == (not data.recipients):
            raise ValueError("address exactly one of a conversation or recipients")
        if data.conversation is not None:
            channel, thread = self._where(data.conversation)
            if channel[:1] not in ("U", "W"):
                return await self._deliver(channel, thread, data, data.conversation)
            # Addressed to a person (their member id): the conversation is the direct message with them.
            channel = await self._direct_message(channel)
            return await self._deliver(
                channel, thread, data, self.origin(thread, channel) if thread else self.channel_origin(channel)
            )
        if len(data.recipients) != 1:
            raise Unsupported("a Slack direct message has exactly one recipient")
        channel = await self._direct_message(data.recipients[0].origin.key)
        return await self._deliver(channel, None, data, self.channel_origin(channel))

    async def _direct_message(self, member: str) -> str:
        """The channel id of the direct message with ``member``, opened when there is none."""
        key = (self.base_url, self.binding.account_key, member)
        if key not in _DIRECT:
            opened = await self._call("conversations.open", verb="POST", users=member)
            channel = str((opened.get("channel") or {}).get("id") or "")
            if not channel:
                return ""
            _DIRECT[key] = channel
        return _DIRECT[key]

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data)
        if data.conversation is not None or data.recipients:
            raise ValueError("a reply is routed from the message it answers; leave conversation and recipients empty")
        channel, ts = self._where(origin)
        if ts is None:
            raise NotFound(f"{origin!r} names no message", origin=origin)
        body = await self._call("conversations.history", channel=channel, latest=ts, inclusive="true", limit=1)
        answered = next((m for m in body.get("messages") or [] if str(m.get("ts")) == ts), None)
        if answered is None:  # a reply in a thread is not in the channel's history
            answered = next(
                iter(
                    (await self._call("conversations.replies", channel=channel, ts=ts, limit=1)).get("messages") or ()
                ),
                None,
            )
        if answered is None:
            raise NotFound(f"no message {ts} in {channel}", origin=origin)
        root = str(answered.get("thread_ts") or ts)
        sent = await self._deliver(channel, root, data, self.origin(root, channel))
        return MessageItem(origin=sent.origin, data=sent.data.model_copy(update={"in_reply_to": origin}))

    async def _deliver(
        self, channel: str, thread: Optional[str], data: MessageData, conversation: CloudOrigin
    ) -> MessageItem:
        if data.attachments:
            return await self._upload(channel, thread, data, conversation)
        return await self._post(channel, thread, data, conversation)

    async def _upload(
        self, channel: str, thread: Optional[str], data: MessageData, conversation: CloudOrigin
    ) -> MessageItem:
        """Every file of ``data`` and its text in one message, in Slack's three steps."""
        uploaded = []
        for f in data.attachments:
            content = await asyncio.to_thread(read_file, f)
            name = f.data.name or "file"
            slot = await self._call("files.getUploadURLExternal", filename=name, length=len(content))
            url, file_id = str(slot.get("upload_url") or ""), str(slot.get("file_id") or "")
            if not url or not file_id:
                raise SourceUnavailable("Slack handed out no upload URL")
            # A pre-signed URL: it takes the bytes and no token.
            await http.request(
                self._client, "POST", url, content=content, headers={"Content-Type": "application/octet-stream"}
            )
            uploaded.append({"id": file_id, "title": name})
        payload: dict[str, Any] = {"files": uploaded, "channel_id": channel}
        if thread:
            payload["thread_ts"] = thread
        if (data.text or "").strip():
            payload["initial_comment"] = data.text
        await self._call("files.completeUploadExternal", verb="POST", **payload)
        sent = SlackMessageData(
            text=data.text,
            conversation=conversation,
            attachments=data.attachments,
            sent_at=datetime.now(timezone.utc),
            recorded=True,
        )
        return MessageItem(origin=self.origin(f"file:{uploaded[0]['id']}", channel), data=sent)

    async def _post(
        self, channel: str, thread: Optional[str], data: MessageData, conversation: CloudOrigin
    ) -> MessageItem:
        payload: dict[str, Any] = {"channel": channel, "text": data.text}
        if thread:
            payload["thread_ts"] = thread
        # Post AS the persona this row answers for. Needs `chat:write.customize`: without it Slack
        # accepts the post and silently ignores both fields.
        if self.binding.persona.name:
            payload["username"] = self.binding.persona.name
        if self.binding.persona.icon:
            payload["icon_emoji"] = self.binding.persona.icon
        body = await self._call("chat.postMessage", verb="POST", **payload)
        ts = str(body.get("ts") or "")
        return MessageItem(
            origin=self._message_origin(ts, channel),
            data=MessageData(text=data.text, conversation=conversation, sent_at=_when(ts)),
        )

    # ── live: the person's own app posts to a hub account claim ─────────────
    @classmethod
    def hub_claim(cls, config: Mapping[str, Any], secrets: Mapping[str, str]) -> Optional[dict]:
        """An everything row as an account claim on the hub's ``webhook/@slack`` chain (the generic
        ``public-webhook`` step asks). Before the app exists the claim is PENDING — ``key`` empty — so its
        URL can go into the app's manifest; once ``auth.test`` named the workspace and the user token is
        held, the claim is proven with it (the hub hands each event to this row). A channel row is polled: no claim."""
        if _channel_key(config):
            return None
        team, token = str(config.get("team_id") or ""), secrets.get("SLACK_USER_TOKEN")
        if team and token:
            return {"provider": "slack", "key": team, "proof": {"credential": token}}
        return {"provider": "slack", "key": ""}

    def events_from_webhook(self, payload: Any) -> list[DataSourceEvent]:
        """One Slack event — the hub's ``{"team_id", "event"}``, or Slack's own ``event_callback``
        envelope — as what it does to the records: a message (new, a file, a thread broadcast, a bot's) is an
        upsert, an edit upserts the new text, a deletion deletes, a reaction added or removed is a delta on
        its message. Total: another workspace's, and anything that is not a message, yields nothing."""
        if not isinstance(payload, dict):
            return []
        event = payload.get("event") if isinstance(payload.get("event"), dict) else None
        team = str(payload.get("team_id") or (event or {}).get("team") or "")
        mine = str(self.config.get("team_id") or "")
        if event is None or (mine and team and team != mine):
            return []
        kind, subtype = str(event.get("type") or ""), str(event.get("subtype") or "")
        if kind == "message":
            channel = str(event.get("channel") or "")
            if not channel:
                return []
            if subtype == "message_deleted":
                ts = str(event.get("deleted_ts") or "")
                return (
                    [
                        DataSourceEvent(
                            id=f"{channel}:{ts}:deleted",
                            kind=EventKind.DELETE,
                            origin=self._message_origin(ts, channel),
                        )
                    ]
                    if ts
                    else []
                )
            message = (
                event.get("message")
                if subtype == "message_changed" and isinstance(event.get("message"), dict)
                else event
            )
            if (
                not message.get("ts")
                or (subtype in NOT_A_MESSAGE)
                or (subtype == "message_changed" and str(message.get("subtype") or "") in NOT_A_MESSAGE)
            ):
                return []
            item = self._named(self._item(channel, message))
            events = [
                DataSourceEvent(id=f"{channel}:{message['ts']}", kind=EventKind.UPSERT, origin=item.origin, item=item)
            ]
            events.extend(
                DataSourceEvent(
                    id=f"{channel}:{message['ts']}:{r.origin.key}", kind=EventKind.UPSERT, origin=r.origin, item=r
                )
                for r in self._reactions(channel, message)
            )
            return events
        if kind in ("reaction_added", "reaction_removed"):
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            channel, ts, user = str(item.get("channel") or ""), str(item.get("ts") or ""), str(event.get("user") or "")
            name = str(event.get("reaction") or "")
            if not (channel and ts and user and name) or item.get("type") not in (None, "message"):
                return []
            report = ReactionItem(
                origin=self.origin(f"{ts}#reaction:{user}", channel),
                data=ReactionData(
                    target=self.origin(ts, channel),
                    sender=UserProfile(origin=self.origin(user, channel)),
                    emojis=(unicode_of(name),),
                    mode=ReactionMode.ADD if kind == "reaction_added" else ReactionMode.REMOVE,
                ),
            )
            return [
                DataSourceEvent(
                    id=f"{channel}:{ts}#{kind}:{user}:{name}:{event.get('event_ts') or ''}",
                    kind=EventKind.UPSERT,
                    origin=report.origin,
                    item=report,
                )
            ]
        return []

    # ── own-app setup steps (``flow source step``) ─────────────────────────────
    @setup_step("manifest")
    async def _manifest_step(self, *, check: bool, values: Mapping[str, str]) -> ReturnedValue:
        """The link that creates the person's Slack app from a manifest — the user scopes, the events, and
        the public URL the hub already holds as its Request URL — so Slack's console is three clicks: Next,
        Create and Install, Allow. Shown, never stored."""
        if not self.everything:
            return ReturnedValue.not_applicable("one channel as a bot: no app to create")
        url = self._secret("webhook_url")
        if not url:
            return ReturnedValue.not_yet("The public URL comes first.")
        # ``name`` is what the app is called in Slack's console — the later asks name it, which also keeps them
        # at their place in the run (after the app exists) rather than asked up front with the rest.
        name = app_name()
        shown = SetupShown(name=name, link=manifest_link(url, name))
        return ReturnedValue.satisfied(
            f"Create {name} in Slack from this link", ran=not check, value=SourceUpdateSpec(shown=shown)
        )

    @setup_step("app", probes=True)
    async def _app_step(self, *, check: bool, values: Mapping[str, str], probe: bool = False) -> ReturnedValue:
        """The person's app: its User OAuth Token acts as them (``auth.test`` names the workspace and who
        they are there). Kept: the token in the credential (the ``app`` way), the workspace and user in
        config, the person as the row's one allowed sender. ``check`` asks whether the KEPT token holds;
        ``probe`` judges the TYPED token and keeps nothing (the question's Verify button)."""
        if not self.everything:
            return ReturnedValue.not_applicable("one channel as a bot: no app to connect")
        typed = str(
            values.get("user_token") or values.get("value") or ""
        ).strip()  # the wizard's bind, or the form's probe
        kept_token = str(self._secret("SLACK_USER_TOKEN") or "").strip()
        token = kept_token if check and not probe else typed or kept_token  # a check judges what is kept
        if not token:
            return ReturnedValue.not_yet("Paste the User OAuth Token (OAuth & Permissions).")
        if not token.startswith("xoxp-"):
            return ReturnedValue.not_yet(
                "That is not a User OAuth Token: it starts with xoxp-. The Bot User OAuth Token (xoxb-) acts as a bot, not as you."
            )
        me = await self._api("auth.test", {}, verb="POST", token=token)
        if not me.get("ok"):
            error = str(me.get("error") or "unknown_error")
            return ReturnedValue.not_yet(
                f"Slack refused that token ({error}). Copy it again from OAuth & Permissions after installing the app."
            )
        team, user, handle = (str(me.get(k) or "") for k in ("team_id", "user_id", "user"))
        if not (team and user):
            return ReturnedValue.not_yet("Slack did not say which workspace that token acts in.")
        named = f"Connected as @{handle or user} in {me.get('team') or team}"
        if probe:
            return ReturnedValue.satisfied(named, ran=False)
        if check:
            kept = self.config.get("team_id") == team
            return ReturnedValue.satisfied(named, ran=False) if kept else ReturnedValue.not_yet("not kept yet")
        update = SourceUpdateSpec(
            config={"team_id": team, "user_id": user},
            secrets={"SLACK_USER_TOKEN": token},
            allowed_senders=[user],
            shown=SetupShown(name=f"@{handle or user}", connected=True),
        )
        return ReturnedValue.satisfied(named, value=update)

    # ── transport ───────────────────────────────────────────────────────────
    def _where(self, origin: object) -> tuple[str, Optional[str]]:
        """``(channel, message ts)`` an origin names; the ts is ``None`` for a channel itself."""
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        account = self.binding.account_key
        if origin.kind != self._scope.kind:
            raise ValueError(f"{origin!r} is outside this source's scope")
        if origin.namespace == account:
            return origin.key, None
        prefix = f"{account}/" if account else ""
        channel = origin.namespace[len(prefix) :] if origin.namespace.startswith(prefix) else ""
        if not channel or "/" in channel:
            raise ValueError(f"{origin!r} is outside this source's scope")
        return channel, None if origin.key == channel else origin.key

    async def _api(self, method: str, payload: dict, *, verb: str = "GET", token: str = "") -> dict:
        """One Web API call, answered as Slack answered it — ``ok`` and all. ``token``: act with this one
        instead of the credential's (a token being probed before it is kept)."""
        headers = {"Authorization": f"Bearer {token}"} if token else self._auth()
        shape = {"json": payload} if verb == "POST" else {"params": payload}
        if self._client is not None:
            return await http.request_json(self._client, verb, f"{self.base_url}/{method}", headers=headers, **shape)
        async with http.client() as client:
            return await http.request_json(client, verb, f"{self.base_url}/{method}", headers=headers, **shape)

    def _through_sign_in(self) -> bool:
        """Whether the token in use is the Slack sign-in's (not a pasted app or bot token)."""
        signin = self.credentials.token.get_secret_value() if self.credentials.token is not None else ""
        return bool(signin) and self._token() == signin

    def _token(self) -> str:
        """Who the source acts as, by the credential's chosen way: the person's own app's user token
        (``app``: ``SLACK_USER_TOKEN``), the bot token (``bot``: ``SLACK_BOT_TOKEN``) or the Slack sign-in's
        token (``signin``, or a row on the older ``connector`` auth). With no way chosen, whichever is held —
        bot, then user, then sign-in."""
        choice = self.credentials.choice
        bot, user = self._secret("SLACK_BOT_TOKEN") or "", self._secret("SLACK_USER_TOKEN") or ""
        signin = self.credentials.token.get_secret_value() if self.credentials.token is not None else ""
        if choice == "app":
            return user or signin
        if choice == "signin":
            return signin
        if choice == "bot":
            return bot or signin
        return bot or user or signin

    def _secret(self, key: str) -> Optional[str]:
        """A stored value of the credential (by the manifest's ``auth.vars`` key), or None."""
        secret = self.credentials.values.get(key)
        value = secret.get_secret_value().strip() if secret is not None else ""
        return value or None

    def _auth(self) -> dict:
        token = self._token()
        if not token:
            raise AccessDenied(
                "No Slack credential on this machine. Add a bot token or sign in with Slack, then verify the source."
            )
        return {"Authorization": f"Bearer {token}"}

    async def _call(self, method: str, *, verb: str = "GET", **payload: Any) -> dict:
        body = await self._api(method, payload, verb=verb)
        if body.get("ok"):
            return body
        error = str(body.get("error") or "unknown_error")
        needed = str(body.get("needed") or "") if error == "missing_scope" else ""
        if needed and not self._through_sign_in():
            raise Rejected(f"The Slack app is missing a permission: {needed} ({error})")
        raise _refusal(error, str(payload.get("channel") or ""), self._through_sign_in(), needed)


def _refusal(error: str, channel: str, through_sign_in: bool = False, needed: str = "") -> Exception:
    if error in NOT_A_MEMBER:
        return AccessDenied(f"The bot is not in {channel}. Invite it, then press Verify. ({error})")
    if error in NO_SUCH_CHANNEL:
        return NotFound(f"Slack has no channel {channel} this app can see ({error})")
    if error in NO_SUCH_THREAD:
        return NotFound(f"Slack has no such message in {channel} ({error})")
    if error in REFUSED_CREDENTIAL and through_sign_in:
        # The Slack sign-in itself was refused: one Reconnect of Slack fixes it, so it is said as that need.
        return SignInRefused(
            f"The Slack sign-in lacks a permission: {needed}" if needed else f"Slack refused the sign-in: {error}",
            connection=ConnectionRef(provider="slack"),
            missing_scopes=tuple(s.strip() for s in needed.split(",") if s.strip()),
        )
    if error in REFUSED_CREDENTIAL:
        return AccessDenied(f"Slack refused the credential: {error}")
    if error in TRANSIENT:
        return SourceUnavailable(f"Slack: {error}")
    return Rejected(f"Slack refused the request: {error}")


def _check_outgoing(data: object) -> None:
    if not isinstance(data, MessageData):
        raise TypeError(f"expected MessageData, got {type(data).__name__}")
    if not (data.text or "").strip() and not data.attachments:
        raise ValueError("a Slack message needs text or a file")
    if data.sender is not None or data.in_reply_to is not None or data.sent_at is not None:
        raise ValueError("sender, in_reply_to and sent_at are assigned by the provider")
    check_files(data.attachments, SlackSource.files, title="Slack", text=data.text)


def manifest(request_url: str, name: str = DEFAULT_APP_NAME) -> dict:
    """The Slack app manifest for a person's own app: acts as them (user scopes only), subscribes to what
    they are in, posts events to ``request_url``. No bot user, no Socket Mode, one workspace."""
    return {
        "display_information": {
            "name": name,
            "description": "Your Slack, in Flowpad: every conversation you are in, answered from there.",
            "background_color": "#1f2937",
        },
        "oauth_config": {"scopes": {"user": list(USER_SCOPES)}},
        "settings": {
            "event_subscriptions": {"request_url": request_url, "user_events": list(USER_EVENTS)},
            "org_deploy_enabled": False,
            "socket_mode_enabled": False,
            "token_rotation_enabled": False,
        },
    }


def manifest_link(request_url: str, name: str = DEFAULT_APP_NAME) -> str:
    """Slack's create-an-app page with the manifest filled in: pick a workspace, Create."""
    return "https://api.slack.com/apps?new_app=1&manifest_json=" + quote(
        json.dumps(manifest(request_url, name), separators=(",", ":")), safe=""
    )


def _channel_key(config: Mapping[str, Any]) -> str:
    entry = config.get("channel") or ""
    return str((entry.get("id") if isinstance(entry, Mapping) else entry) or "").strip()


class _AllCursor:
    """Where an everything-mode row is in each conversation: ``all:{"s": <swept at>, "o": <rotation offset>,
    "c": {<channel>: <newest ts read, "" = never>}, "p": {<channel>: [<pending high-water ts>, <Slack page
    cursor>]}}``.
    Encoded under ``CURSOR_BUDGET``: the conversations whose newest message is oldest are forgotten first
    (their next read re-floors at the window — a bounded re-read, never a loss of position for the rest)."""

    def __init__(self) -> None:
        self.swept = 0.0
        self.newest: dict[str, str] = {}
        self.pending: dict[str, list[str]] = {}
        #: When Slack last saw activity in each conversation, most recent first — the sweep that just ran
        #: (not kept across passes).
        self.updated: dict[str, float] = {}
        #: Where the rotation over the quiet conversations stands (``o``), so every one gets its turn.
        self.offset = 0

    @classmethod
    def decode(cls, cursor: Optional[str]) -> "_AllCursor":
        state = cls()
        if cursor is None:
            return state
        if not isinstance(cursor, str):
            raise TypeError(f"cursor must be a string, got {type(cursor).__name__}")
        if not cursor.startswith(_ALL):
            raise InvalidCursor("not a Slack cursor")
        try:
            raw = json.loads(cursor[len(_ALL) :])
        except ValueError as exc:
            raise InvalidCursor("malformed Slack cursor") from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("c"), dict):
            raise InvalidCursor("malformed Slack cursor")
        state.swept = float(raw.get("s") or 0)
        state.offset = int(raw.get("o") or 0)
        state.newest = {str(k): str(v or "") for k, v in raw["c"].items()}
        pending = raw.get("p") if isinstance(raw.get("p"), dict) else {}
        state.pending = {
            str(k): [str(v[0]), str(v[1])] for k, v in pending.items() if isinstance(v, list) and len(v) == 2 and v[1]
        }
        return state

    def encode(self) -> str:
        """The cursor under ``CURSOR_BUDGET``: over it, the longest-unread conversations are forgotten first
        (read again from the window's start next time), then any other."""
        victims = sorted(
            (c for c, ts in self.newest.items() if ts and c not in self.pending), key=lambda c: _ts_key(self.newest[c])
        )
        while True:
            body = {
                "s": int(self.swept),
                "o": self.offset,
                "c": self.newest,
                **({"p": self.pending} if self.pending else {}),
            }
            text = _ALL + json.dumps(body, separators=(",", ":"), sort_keys=True)
            if len(text) <= CURSOR_BUDGET or not self.newest:
                return text
            self.forget(victims.pop(0) if victims else next(iter(self.newest)))

    def due(self, count: int) -> list[str]:
        """The conversations this pass reads: ones mid-page first, then ones that moved since they were read
        (the sweep's word), then never read (most recently active first), then the rest in turn — a rotation
        that advances by what it took, so a quiet conversation is never starved by busier ones."""
        order = {c: i for i, c in enumerate(self.updated)}
        active = [
            c
            for c, at in self.updated.items()
            if self.newest.get(c) and c not in self.pending and at > _ts_key(self.newest[c])
        ]
        never = sorted(
            (c for c, ts in self.newest.items() if not ts and c not in self.pending),
            key=lambda c: order.get(c, len(order)),
        )
        head = [*self.pending, *active, *never]
        rest = sorted(self.newest.keys() - set(head))
        start = self.offset % len(rest) if rest else 0
        chosen = [*head, *rest[start:], *rest[:start]][:count]
        self.offset = (start + max(0, len(chosen) - len(head))) % len(rest) if rest else 0
        return chosen

    def forget(self, channel: str) -> None:
        self.newest.pop(channel, None)
        self.pending.pop(channel, None)


class _Resume:
    """A channel row's position: ``resume:<newest ts>[|replies:<ts>][|gap:<floor>,<ceiling>][|sweep:<before>,<since>,<upto>]``."""

    def __init__(self, newest: str) -> None:
        self.newest = newest
        self.replies = ""
        self.gap: Optional[tuple[str, str]] = None
        self.sweep: Optional[tuple[str, str, str]] = None

    @classmethod
    def decode(cls, cursor: str) -> "_Resume":
        newest, *parts = cursor[len(_RESUME) :].split("|")
        if not newest:
            raise InvalidCursor("not a Slack cursor")
        at = cls(newest)
        for part in parts:
            name, _, value = part.partition(":")
            values = tuple(value.split(","))
            if name == "replies":
                at.replies = value
            elif name == "gap" and len(values) == 2 and all(values):
                at.gap = values
            elif name == "sweep" and len(values) == 3:
                at.sweep = values
            else:
                raise InvalidCursor("malformed Slack cursor")
        return at

    def encode(self) -> str:
        return (
            _RESUME
            + self.newest
            + (_REPLIES + self.replies if self.replies else "")
            + (_GAP + ",".join(self.gap) if self.gap else "")
            + (_SWEEP + ",".join(self.sweep) if self.sweep else "")
        )


def _start(query: Optional[MessageQuery], cursor: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """``(oldest, newest so far)`` a first traversal continues from."""
    if cursor is None:
        since = query.since if query is not None else None
        return (f"{since.timestamp():.6f}" if since else None), None
    if not isinstance(cursor, str):
        raise TypeError(f"cursor must be a string, got {type(cursor).__name__}")
    if cursor.startswith(_PAGE):
        state = _page_state(cursor)
        return state.get("oldest"), state.get("newest")
    raise InvalidCursor("not a Slack cursor")


def _replies_read(cursor: str) -> str:
    """How far a page cursor says thread replies were read; ``""`` when none has been."""
    return str(_page_state(cursor).get("replies") or "")


def _page_state(cursor: str) -> dict:
    try:
        state = json.loads(cursor[len(_PAGE) :])
    except ValueError as exc:
        raise InvalidCursor("malformed Slack page cursor") from exc
    if not isinstance(state, dict) or not state.get("cursor"):
        raise InvalidCursor("malformed Slack page cursor")
    return state


def _ts_key(ts: str) -> float:
    """A ``ts`` ordered numerically — "10.5" must not sort below "9.5"."""
    try:
        return float(ts)
    except (TypeError, ValueError):
        return 0.0


def _when(ts: str) -> Optional[datetime]:
    seconds = _ts_key(ts)
    return datetime.fromtimestamp(seconds, tz=timezone.utc) if seconds else None


__all__ = [
    "EVERYTHING_PAGE",
    "HISTORY_PAGE",
    "SLACK_API_BASE",
    "USER_EVENTS",
    "USER_SCOPES",
    "SlackMessageData",
    "SlackSource",
    "app_name",
    "manifest",
    "manifest_link",
]
