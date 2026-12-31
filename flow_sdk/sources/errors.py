"""What a source or its provider reports. Caller mistakes stay built-in exceptions
(``TypeError``, ``ValueError``, ``RuntimeError``, pydantic ``ValidationError``); everything a
source reports derives from ``SourceError`` and ALSO from the closest built-in, so an
``except PermissionError`` written before this family keeps working.

``origin`` names the one resource affected, when there is one. ``provider`` names the data source
that said it, so the message a person reads starts "Data source error: <provider>". A source retries
a rate limit only when its row's ``rate_limit_retries`` is above 0 (default 0); otherwise the
application decides. ``OutcomeUnknown`` is the only "may have happened"
signal — a caller must never read it as "nothing changed".
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.sources.values.origin import CloudOrigin


class SourceError(Exception):
    #: A finer name for what went wrong than the class gives (``browser_not_found``); "" = the class's own.
    code: str = ""

    def __init__(self, message: str = "", *, origin: Optional["CloudOrigin"] = None, provider: str = "") -> None:
        super().__init__(message)
        self.origin = origin
        self.provider = provider

    @property
    def message(self) -> str:
        """The source's own words, without the "Data source error" label."""
        return str(self.args[0]) if self.args else ""

    def __str__(self) -> str:
        said = self.message
        return f"Data source error: {self.provider} — {said}" if self.provider else f"Data source error: {said}"

    def __reduce__(self):  # errors cross a process boundary intact
        return type(self), (self.message,), dict(self.__dict__)


_SAID_BY = re.compile(r"Data source error: ([\w-]+) — ")


def provider_named_in(text: str) -> str:
    """The data source driver whose failure ``text`` reports (``SourceError.__str__``), wherever in it that stands: a
    command's last line, a traceback, a run's log entry. ``""`` when it reports none."""
    said = _SAID_BY.search(text or "")
    return said.group(1) if said else ""


class AccessDenied(SourceError, PermissionError):
    """The source refused access to the resource or operation."""


class SignInRefused(AccessDenied):
    """The sign-in itself is refused — revoked, expired past refresh, short of a scope — so only reconnecting
    fixes it. Not "no access to this item" (:class:`AccessDenied`). Names what to reconnect: the connection
    (with the scopes it lacks) or the Credential."""

    code = "sign_in_refused"

    def __init__(
        self, message: str = "", *, connection: Any = None, credential: str = "", missing_scopes: tuple = (), **kw
    ) -> None:
        super().__init__(message, **kw)
        self.connection = connection  # a ConnectionRef
        self.credential = credential
        self.missing_scopes = tuple(missing_scopes)


class SourceUnavailable(SourceError, ConnectionError):
    """Transport, storage or rate-limit failure."""


class NotFound(SourceError, LookupError):
    """A resource the operation requires does not exist. ``get`` returns ``None`` instead."""


class Unsupported(SourceError, NotImplementedError):
    """The source cannot perform this operation, query family or addressing mode."""


class InvalidCursor(SourceError, ValueError):
    """A continuation is malformed, expired or belongs to another query."""


class Rejected(SourceError):
    """The provider refused a write for its own reasons: an invariant, uniqueness, policy."""


class Conflict(Rejected):
    """A conditional write found the resource at another version than the one it was told to expect."""


class OutcomeUnknown(SourceError):
    """A write or send may have been applied; its result is unknown."""


class BrowserUnavailable(SourceUnavailable):
    """The browser a channel reads through is not answering now (``browser_not_connected``). It passes on its
    own -- the window comes back -- so the next check reads again."""

    code = "browser_not_connected"

    def __init__(self, message: str = "", *, browser: str = "", **kw) -> None:
        super().__init__(message, **kw)
        self.browser = browser


class BrowserRefused(Rejected):
    """The browser a channel reads through cannot be used until a person acts. ``code`` says why:
    ``browser_not_selected`` | ``browser_not_found`` | ``browser_setup_required`` |
    ``browser_worker_cannot_use`` | ``browser_signed_out`` | ``browser_shared``."""

    def __init__(self, message: str = "", *, code: str = "browser_not_found", browser: str = "", **kw) -> None:
        super().__init__(message, **kw)
        self.code = code
        self.browser = browser


class AccountChanged(Rejected):
    """The channel is now signed in as another account than the one it reads: nothing is read, so two
    accounts never mix in one channel."""

    code = "account_changed"

    def __init__(self, message: str = "", *, expected: str = "", found: str = "", **kw) -> None:
        super().__init__(message or f"signed in as {found}; this channel reads {expected}", **kw)
        self.expected = expected
        self.found = found


class AccountShared(Rejected):
    """Another channel of the same owner already reads this account: nothing this one read is used, so no
    message is ingested twice."""

    code = "account_shared"

    def __init__(self, message: str = "", *, account: str = "", **kw) -> None:
        super().__init__(message or f"another channel already reads {account}", **kw)
        self.account = account


#: The family members a person must act on: refused access, a missing resource, an unsupported operation, a rejected
#: input. Every other member (unavailable, outcome unknown, a stale cursor) is retried on the next tick.
NEEDS_A_PERSON: tuple[type[SourceError], ...] = (AccessDenied, NotFound, Unsupported, Rejected)


def is_transient(exc: BaseException) -> bool:
    """A failure that says nothing about the setup — the provider did not answer, or not yet. A ``verify`` re-raises
    one rather than reporting "not set up"."""
    return isinstance(exc, SourceError) and not isinstance(exc, NEEDS_A_PERSON)


#: Every class a boundary (RPC, REST) may re-raise by name.
FAMILY: tuple[type[BaseException], ...] = (
    AccessDenied,
    SourceUnavailable,
    NotFound,
    Unsupported,
    InvalidCursor,
    Rejected,
    OutcomeUnknown,
    BrowserUnavailable,
    BrowserRefused,
    AccountChanged,
)

__all__ = [
    "FAMILY",
    "AccessDenied",
    "AccountChanged",
    "BrowserRefused",
    "BrowserUnavailable",
    "InvalidCursor",
    "NEEDS_A_PERSON",
    "NotFound",
    "OutcomeUnknown",
    "Rejected",
    "SourceError",
    "SourceUnavailable",
    "Unsupported",
    "is_transient",
    "provider_named_in",
]
