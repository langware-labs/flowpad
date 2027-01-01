"""``Source`` — the session every source is, and ``CollectionSource`` — the read path most
sources share.

A source is constructed from one ``SourceBinding`` and does no I/O until entered. Entering
prepares access; exiting releases it, closes what it opened, and never suppresses the body's
exception. One instance holds at most one active session; sequential reopening is fine.
Every source accepts notifications: one async ``on_change`` handler per session, delivered
through ``notify`` one at a time and awaited to completion.

Traits are ``ClassVar``s the runtime reads off the class; a source never branches on its own
name and the runtime never branches on a source's.
"""

from __future__ import annotations

import asyncio
import errno
import inspect
from abc import ABC, abstractmethod
from contextvars import ContextVar
from typing import Any, AsyncGenerator, Callable, ClassVar, Mapping, Optional, Sequence, TypeVar

from flow_sdk._compat import StrEnum
from flow_sdk.sources import paging
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.config import SourceConfig
from flow_sdk.sources.credentials import ResolvedSecrets
from flow_sdk.sources.errors import AccessDenied, NotFound, SourceError, SourceUnavailable, Unsupported
from flow_sdk.sources.values.event import ChangeHandler, DataSourceEvent
from flow_sdk.sources.values.items import SourceItemSpec
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.page import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, DataPage
from flow_sdk.sources.values.query import DataQuery

T = TypeVar("T")

_dispatching: ContextVar[Optional["Source"]] = ContextVar("flow_source_dispatching", default=None)


class Altitude(StrEnum):
    """Where a source's code runs. ``HOST`` — a subprocess the runtime spawns — is the default;
    ``IN_PROCESS`` is reserved for generic local sources that read this machine's own tree."""

    HOST = "host"
    IN_PROCESS = "in_process"


class Family(StrEnum):
    """What a source's items ARE, and so where they land. Declared by the base a driver extends —
    ``ObjectSource``, ``RecordSource``, ``EventChannel`` or ``MessageChannel``
    (``flow_sdk.sources.families``) — never set by hand. Capabilities (``ByteStore``, ``Mutable``, ``Messaging``) stay discovered."""

    #: Files: reflected onto disk and indexed as assets; a page of changes is a ``SourceChange``.
    OBJECT = "object"
    #: Records: ``SourceItem`` rows, updated in place when their content changes.
    RECORD = "record"
    #: Messages: records threaded into the stream inbox, answered through the source.
    MESSAGE = "message"
    #: Calendar entries: records with a start and an end, shown on the Calendar page, never in the Stream Inbox.
    CALENDAR = "calendar"


class Source:
    # ── traits ──────────────────────────────────────────────────────────────
    #: The family, from the base the driver extends. Unset on ``Source`` itself: a driver must pick one.
    family: ClassVar[Family]
    #: Registry key and manifest ``name``.
    provider: ClassVar[str] = ""
    #: The origin ``kind`` this source stamps; defaults to ``provider``.
    origin_kind: ClassVar[str] = ""
    altitude: ClassVar[Altitude] = Altitude.HOST
    page_size: ClassVar[int] = DEFAULT_PAGE_SIZE
    #: The source hands back a ``resume_cursor`` the application may persist across sessions.
    durable_cursor: ClassVar[bool] = False
    #: The source reads BACKWARDS on demand: its query takes a ``before`` narrow and answers the page just
    #: older than it, newest first — what a list paged past its oldest held row asks for. One page per ask (the
    #: next ask moves ``before`` to the oldest it got; ``next_cursor`` may be None), never a backfill, and it never
    #: moves the forward cursor. Undeclared, a ``before`` narrow is ``Unsupported``.
    pages_backward: ClassVar[bool] = False
    #: Sub-tick poll cadence while someone is watching; ``None`` means the provider does not tolerate it.
    attention_poll_seconds: ClassVar[Optional[int]] = None
    #: A pass read from the start to the end lists the WHOLE collection (a table, a CRM object): a
    #: record it no longer lists is GONE in the outside system, and the application drops its copy.
    #: False for a source that lists a window (a feed's recent entries, a mailbox since last week),
    #: where absence proves nothing.
    lists_everything: ClassVar[bool] = False
    #: A first read (no cursor) starts at the row's window floor (``window_days`` back). False for a
    #: source whose whole current set is small and live however old (open pull requests): it lists all of it.
    windowed: ClassVar[bool] = True
    #: A source of this driver may be saved in a project; False for one that is always its person's own.
    supports_projects: ClassVar[bool] = True
    #: Pages one pass may read; ``None`` reads a traversal to its end. A provider whose rate cap
    #: allows one request per interval declares 1.
    pages_per_pass: ClassVar[Optional[int]] = None
    #: The config field naming WHICH remote account a row serves.
    identity_config_key: ClassVar[str] = "address"
    #: The machine-level connection this source reads with, when the credential is not in the row.
    connection: ClassVar[Optional[str]] = None
    #: The typed config this driver takes (``flow_sdk.sources.config.SourceConfig``). The manifest's
    #: ``config`` catalog holds only the form hints for these fields; the loader checks they agree.
    Config: ClassVar[Optional[type["SourceConfig"]]] = None

    # ── what the application asks the class ─────────────────────────────────
    # Everything the application needs to know about ONE source, the source says itself — so no
    # table outside its asset folder ever names it. A hook a class may have is declared below as ``None``
    # and machinery asks ``is not None``; nothing is found by probing for a name.

    #: The bus topics that ask this driver for a pass (``ingest.bus_sources``).
    bus_topics: ClassVar[tuple[str, ...]] = ()
    #: The driver carries its bus topic's events as one channel per principal: how machinery finds it by topic.
    principal_channel: ClassVar[bool] = False
    #: ``wants(tag, data) -> bool``: whether a bus event on its topics concerns it.
    wants: ClassVar[Optional[Callable[..., bool]]] = None
    #: ``async choices_for(row, field) -> list``: a field whose options are application state (no session).
    choices_for: ClassVar[Optional[Callable[..., Any]]] = None
    #: ``webhook_challenge(params, configs) -> str | None``: the provider's one-time handshake.
    webhook_challenge: ClassVar[Optional[Callable[..., Any]]] = None
    #: ``webhook_account(payload) -> str``: the account a delivery is for.
    webhook_account: ClassVar[Optional[Callable[..., Any]]] = None
    #: ``webhook_targets(payload) -> list[WebhookTargetSpec]``: one delivery split by the account it is for.
    webhook_targets: ClassVar[Optional[Callable[..., Any]]] = None
    #: ``webhook_authentic(headers, body, credentials, url) -> bool``: the provider's signature over a delivery's
    #: raw body (and, for a provider that signs it, the address it called); declared, it is required.
    webhook_authentic: ClassVar[Optional[Callable[..., bool]]] = None
    #: ``webhook_reply(payload, config) -> (body, media_type) | None``: what the provider is answered with.
    webhook_reply: ClassVar[Optional[Callable[..., Any]]] = None
    #: ``hub_claim(config, secrets) -> dict | None``: the address the hub holds for it.
    hub_claim: ClassVar[Optional[Callable[..., Any]]] = None

    @classmethod
    def build(cls, binding: SourceBinding) -> "Source":
        """The configured source. A class that runs over an application transport (a hub, a mailbox,
        a harness worker) builds it here, where the application — never a test — constructs it."""
        return cls(binding)

    @classmethod
    def configure(cls, row: Any) -> Mapping[str, Any]:
        """Config the application derives for a row beyond what it stores (the agent a mailbox serves)."""
        return {}

    def __init__(self, binding: SourceBinding) -> None:
        if not isinstance(binding, SourceBinding):
            raise TypeError(f"expected SourceBinding, got {type(binding).__name__}")
        cls = type(self)
        self.binding = binding
        self._scope = Scope(cls.origin_kind_for(binding.config), cls.namespace_for(binding))
        self._session: Optional[object] = None
        self._handler: Optional[ChangeHandler] = None
        self._notify_lock: Optional[asyncio.Lock] = None

    # ── the one stream this source reads ────────────────────────────────────
    def query(self) -> Optional[DataQuery]:
        """What this source lists, from its config: a channel's history, a feed, a prefix. ``None`` for
        a source whose listing needs no parameters."""
        return None

    def effective_query(self, narrow: Optional[Mapping[str, Any]] = None) -> Optional[DataQuery]:
        """``query()`` with ``narrow`` applied for one read (``since``, ``prefix``). A narrowing names a
        field the query has; a source with no query cannot be narrowed."""
        query = self.query()
        if not narrow:
            return query
        if "before" in narrow and not type(self).pages_backward:
            raise Unsupported(f"{type(self).__name__} cannot read backwards")
        if query is None:
            raise ValueError(f"{type(self).__name__} lists without a query; nothing to narrow")
        unknown = sorted(set(narrow) - set(type(query).model_fields))
        if unknown:
            raise ValueError(f"{type(query).__name__} has no field {unknown[0]!r} to narrow")
        return query.model_copy(update=dict(narrow))

    # ── what a subclass says about a configuration ──────────────────────────
    @classmethod
    def origin_kind_for(cls, config: Mapping[str, Any]) -> str:
        return cls.origin_kind or cls.provider

    @classmethod
    def connection_probe_url(cls, config: Mapping[str, Any]) -> Optional[str]:
        """Where this configuration's connection is verified, when it reads a host other than the
        provider's own (a configured API base); ``None`` keeps the provider's probe URL."""
        return None

    @classmethod
    def set_up_by_config(cls, config: Mapping[str, Any]) -> bool:
        """Whether *config* alone already completes this driver's setup, so a new source starts ACTIVE rather than
        waiting in SETUP for a person to verify it (a source no person sets up, e.g. on an agent's machine)."""
        return False

    @classmethod
    def account_part(cls, config: Mapping[str, Any]) -> str:
        """What narrows a source to PART of its account (one group of a number), or ``""`` for a source
        that is its whole account. Two sources on one account are twins only when this agrees."""
        return ""

    @classmethod
    def takes_turns_on(cls, config: Mapping[str, Any]) -> str:
        """What this configuration's reads and sends share and only one may use at a time (a channel's
        browser tab), by a name; ``""`` when they share nothing. The engine runs the ones of one name
        one at a time."""
        return ""

    @classmethod
    def namespace_for(cls, binding: SourceBinding) -> str:
        """The per-row scope prefix of every origin this source produces: the account it reads
        as. A source whose ids repeat across containers (a Slack ``ts`` per channel) joins the
        container on per origin (``origin(key, channel)``)."""
        return binding.account_key

    @property
    def config(self) -> Mapping[str, Any]:
        return self.binding.config

    @property
    def credentials(self) -> ResolvedSecrets:
        return self.binding.credentials

    @property
    def effective_page_size(self) -> int:
        return self.binding.page_size or type(self).page_size

    def origin(self, key: str, *within: str) -> CloudOrigin:
        """The identity of ``key`` within this source's scope, narrowed by ``within`` (the container
        a provider's ids are unique in: a channel, a feed). No I/O."""
        return self._scope.origin(key, *within)

    def _key_of(self, origin: object) -> str:
        """The key of an origin this source would produce — exactly what ``origin(key)`` gives,
        so a source that narrows its scope by default is answered like any other."""
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        if origin != self.origin(origin.key):
            raise ValueError(f"{origin!r} is outside this source's scope")
        return origin.key

    async def iterate(
        self, *, page_size: Optional[int] = None, narrow: Optional[Mapping[str, Any]] = None
    ) -> AsyncGenerator[SourceItemSpec, None]:
        """Every item of ``fetch``, page after page. Only a source that has ``fetch`` is listable."""
        cursor: Optional[str] = None
        while True:
            page = await self.fetch(cursor, page_size=page_size, narrow=narrow)
            for item in page.items:
                yield item
            if (cursor := page.next_cursor) is None:
                return

    # ── session ─────────────────────────────────────────────────────────────
    async def __aenter__(self) -> "Source":
        if self._session is not None:
            raise RuntimeError(f"{type(self).__name__} session is already active")
        self._session = object()
        self._notify_lock = asyncio.Lock()
        try:
            await self._open()
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        if isinstance(exc, SourceError) and not exc.provider:
            exc.provider = self.provider    # whatever a session raised says which data source said it
        self._session = None
        self._handler = None
        await self._close()

    async def _open(self) -> None:
        """Acquire session resources."""

    async def _close(self) -> None:
        """Release session resources, including anything still open."""

    def _require_open(self) -> object:
        if self._session is None:
            raise RuntimeError(f"{type(self).__name__} session is not active")
        return self._session

    def _require_writable(self) -> None:
        """Refuse a write to the remote before any I/O when the row is pull-only (``binding.read_only``)."""
        if self.binding.read_only:
            from flow_sdk.sources.errors import AccessDenied  # noqa: PLC0415

            raise AccessDenied(f"{self.binding.name or type(self).__name__} source is read-only: it never writes back")

    # ── notifications ───────────────────────────────────────────────────────
    async def teardown(self) -> str:
        """Undo what this source set up at its provider -- a webhook it registered, a subscription it made --
        before the source (or the machine it runs on) goes. Open; its credentials are loaded. Returns a short
        report ("" = nothing to undo). Must leave everything it did not set up alone. Default: nothing."""
        return ""

    def on_change(self, handler: ChangeHandler) -> None:
        self._require_open()
        if not _is_async_callable(handler):
            raise TypeError("handler must be an async function")
        if self._handler is not None:
            raise RuntimeError("a change handler is already registered for this session")
        self._handler = handler

    async def notify(self, event: DataSourceEvent) -> None:
        if not isinstance(event, DataSourceEvent):
            raise TypeError(f"expected DataSourceEvent, got {type(event).__name__}")
        session = self._require_open()
        if _dispatching.get() is self:
            raise RuntimeError("a change handler cannot notify its own source; it would wait on itself")
        assert self._notify_lock is not None
        async with self._notify_lock:
            if self._session is not session:
                raise RuntimeError("the session ended before this notification was handled")
            if self._handler is None:
                raise RuntimeError("no change handler is registered")
            token = _dispatching.set(self)
            try:
                await self._handler(event)
            finally:
                _dispatching.reset(token)

    # ── blocking I/O ────────────────────────────────────────────────────────
    async def _blocking(
        self,
        fn: Callable[..., T],
        /,
        *args: object,
        origin: Optional[CloudOrigin] = None,
        undo: Optional[Callable[[T], object]] = None,
    ) -> T:
        """Run a blocking call in a worker thread and translate OS failures.

        A thread cannot be interrupted. On cancellation the call is allowed to finish, its
        result is handed to ``undo`` so nothing stays half-done, and only then does
        ``CancelledError`` propagate — a cancelled operation never changes anything after it
        raises.

        Unless the engine STOPPED the read this call is part of (its limit, or a person): then what
        the call registered with ``on_stop`` frees it first (a socket shut, so the blocked read
        returns), and a call with no ``undo`` is abandoned rather than waited for — a read that
        hangs must not hold its source for as long as the outside system stays silent.
        """
        closers: list[Callable[[], object]] = []
        token = _closers.set(closers)
        try:
            # The task copies this context now: the thread's ``on_stop`` appends to ``closers``.
            future = asyncio.ensure_future(asyncio.to_thread(fn, *args))
        finally:
            _closers.reset(token)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            run = read_context.get()
            if run is not None and getattr(run, "stopping", False):
                for close in closers:
                    try:
                        close()
                    except Exception:  # noqa: BLE001 — freeing is best effort; the stop goes on
                        pass
                if undo is None:
                    future.add_done_callback(_drop_result)
                    raise
            await _settle(future, undo)
            raise
        except SourceError:
            raise
        except OSError as exc:
            translated = self._translate(exc, origin)
            if translated is exc:
                raise
            raise translated from exc

    def _translate(self, exc: OSError, origin: Optional[CloudOrigin]) -> Exception:
        """Map an OS failure to the family. A provider overrides for its own client's errors."""
        if isinstance(exc, IsADirectoryError):
            return exc
        if exc.errno == errno.ENAMETOOLONG:
            return ValueError(f"name is too long: {exc.filename}")
        if isinstance(exc, PermissionError):
            return AccessDenied(str(exc), origin=origin)
        if isinstance(exc, FileNotFoundError):
            return NotFound(str(exc), origin=origin)
        return SourceUnavailable(str(exc), origin=origin)


class CollectionSource(Source, ABC):
    """Implement ``_lookup``, ``_scan`` and ``_item``; ``get``, ``fetch`` and ``iterate`` follow."""

    supported_queries: ClassVar[tuple[type[DataQuery], ...]] = ()
    page_type: ClassVar[type[DataPage]] = DataPage
    #: The listing the current traversal pages: ``(session, query token, entries)``; None between sessions.
    _listing: Optional[tuple[object, str, Sequence[tuple[str, Any]]]] = None

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        self._listing = None        # a listing is a session's: never pinned past it
        await super().__aexit__(exc_type, exc, traceback)

    async def get(self, origin: CloudOrigin) -> Optional[SourceItemSpec]:
        self._require_open()
        key = self._key_of(origin)
        raw = await self._lookup(key)
        return None if raw is None else self._item(key, raw)

    async def fetch(
        self,
        cursor: Optional[str] = None,
        *,
        page_size: Optional[int] = None,
        narrow: Optional[Mapping[str, Any]] = None,
    ) -> DataPage:
        """One page. A fetch with no cursor SCANS the collection; a fetch that continues a cursor pages
        the scan that cursor came from (kept for the session, per query) -- one listing per traversal,
        whatever the page size, and every page of it from one consistent snapshot. A new traversal
        (no cursor), a new session or another query scans again."""
        session = self._require_open()
        query = self.effective_query(narrow)
        self._check_query(query)
        limit = self.effective_page_size if page_size is None else positive_int(page_size, "page_size", MAX_PAGE_SIZE)
        token = paging.query_token(query)
        after = None if cursor is None else paging.decode(cursor, token)
        listing = self._listing
        if after is None or listing is None or listing[0] is not session or listing[1] != token:
            listing = (session, token, await self._scan(query))
            self._listing = listing
        entries, last = paging.slice_after(listing[2], after, limit)
        return self.page_type(
            items=tuple(self._item(key, raw) for key, raw in entries),
            next_cursor=None if last is None else paging.encode(last, token),
        )

    def _check_query(self, query: object) -> None:
        if query is None:
            return
        if not isinstance(query, DataQuery):
            raise TypeError(f"expected DataQuery, got {type(query).__name__}")
        if not isinstance(query, self.supported_queries):
            raise Unsupported(f"{type(self).__name__} does not support {type(query).__name__}")

    @abstractmethod
    async def _lookup(self, key: str) -> Any:
        """The raw state at ``key``, or ``None`` when the source establishes absence."""

    @abstractmethod
    async def _scan(self, query: Optional[DataQuery]) -> Sequence[tuple[str, Any]]:
        """``(key, raw)`` pairs matching ``query`` (this source's ``query()``, possibly narrowed), sorted by key."""

    @abstractmethod
    def _item(self, key: str, raw: Any) -> SourceItemSpec:
        """The concrete item for one raw entry."""


class Scope:
    """Maps a source's keys to origins and back; refuses origins from another scope."""

    __slots__ = ("kind", "namespace")

    def __init__(self, kind: str, namespace: str) -> None:
        CloudOrigin(kind=kind, namespace="-", key="-")  # validate the kind eagerly
        self.kind = kind
        self.namespace = namespace

    def origin(self, key: str, *within: str) -> CloudOrigin:
        """``namespace`` joined with ``within`` — ``<account>/<container>``, or whichever exists.

        The origin also carries its account-free ``scope_of(*within)`` (in-process), which is what
        a stored item's identity is built from: the account never joins identity."""
        namespace = "/".join(part for part in (self.namespace, *within) if part)
        origin = CloudOrigin(kind=self.kind, namespace=namespace, key=key)
        origin._scope = scope_of(*within)
        return origin

    def key(self, origin: object) -> str:
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        if origin.kind != self.kind or origin.namespace != self.namespace:
            raise ValueError(f"{origin!r} is outside this source's scope")
        return origin.key


def _escape_part(part: str) -> str:
    return part.replace("%", "%25").replace("/", "%2F")


def scope_of(*within: str) -> str:
    """THE scope of an item: the container parts a source narrows its ids by (a channel, a feed
    url, ``tasks``/<task id>), each percent-escaped for ``%`` and ``/`` and joined with ``/`` — a
    feed url keeps its slashes inside its own part. The account is not a part: an item's identity
    is ``(data_source_id, scope, key)``, so a source whose account changes keeps its rows."""
    return "/".join(_escape_part(str(part)) for part in within if part)


def scope_parts(scope: str) -> list[str]:
    """``scope_of`` undone: the container parts a scope joins."""
    return [part.replace("%2F", "/").replace("%25", "%") for part in scope.split("/") if part]


def scope_in(origin: CloudOrigin, account: str = "") -> str:
    """The scope ``origin`` was built in. Exact for an origin a ``Scope`` minted (it carries it);
    otherwise recovered from ``namespace`` by stripping the ``account`` prefix — the remainder is
    taken as ONE part, which is exact for every single-container source and for a lifted flat
    envelope (namespace = account, or the kind for an account-less source → ``""``)."""
    known = origin._scope
    if known is not None:
        return known
    namespace = origin.namespace
    if namespace in (account, origin.kind):
        return ""
    if account and namespace.startswith(account + "/"):
        namespace = namespace[len(account) + 1:]
    return scope_of(namespace)


def positive_int(value: object, name: str, maximum: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}")
    return value


def _is_async_callable(obj: object) -> bool:
    return inspect.iscoroutinefunction(obj) or (callable(obj) and inspect.iscoroutinefunction(obj.__call__))


#: What frees the ``_blocking`` call running in this thread when its read is stopped (``on_stop``).
_closers: ContextVar[Optional[list[Callable[[], object]]]] = ContextVar("flow_blocking_closers", default=None)

#: The engine's handle on the read (or send) a call is part of: an object with ``stopping`` (bool) and
#: ``update(**fields)``. The engine sets it (``flow_sdk/ingest/read_run.py``); the contract only reads it.
read_context: ContextVar[Optional[Any]] = ContextVar("flow_read_context", default=None)


def on_stop(close: Callable[[], object]) -> None:
    """From code running inside ``_blocking``: how to free this call when its read is stopped -- shut
    the socket it blocks on, so the read returns. A no-op outside a ``_blocking`` call. A driver uses
    this instead of a deadline of its own: the engine decides when a read is over."""
    holder = _closers.get()
    if holder is not None:
        holder.append(close)


def report_progress(**fields: Any) -> None:
    """A driver adds to the read it is part of (``worker_id=...``, ``checked=...``); a no-op outside one."""
    run = read_context.get()
    if run is not None:
        run.update(**fields)


#: The account check of the read a call is part of: an async callable taking the identities the
#: outside system says it is signed in as. The engine sets it when a read starts (``DriverRuntime.identify``).
account_check: ContextVar[Optional[Callable[[Sequence[str]], Any]]] = ContextVar("flow_account_check", default=None)


async def reads_as(*identities: str) -> None:
    """From a read whose "who am I" comes with the read itself (a worker that looks at the page): the
    account the outside system is signed in as. Raises ``AccountChanged`` when it is not the account this
    channel reads, before anything the read brought is used; a no-op outside a read."""
    check = account_check.get()
    found = [i for i in identities if i]
    if check is not None and found:
        await check(found)


def _drop_result(future: "asyncio.Future[Any]") -> None:
    """An abandoned call's ending, read so asyncio does not warn; nothing uses it."""
    if not future.cancelled():
        future.exception()


async def _settle(future: "asyncio.Future[T]", undo: Optional[Callable[[T], object]]) -> None:
    """Wait for ``future`` despite further cancellation, then undo a successful result."""
    while not future.done():
        try:
            await asyncio.wait({future})
        except asyncio.CancelledError:
            continue
    if undo is not None and not future.cancelled() and future.exception() is None:
        undo(future.result())


__all__ = [
    "Altitude",
    "CollectionSource",
    "Family",
    "Scope",
    "Source",
    "account_check",
    "on_stop",
    "positive_int",
    "read_context",
    "reads_as",
    "report_progress",
    "scope_in",
    "scope_of",
    "scope_parts",
]
