"""Health and error classification for data sources.

The only behavioural distinction that matters: **``config_error`` stops polling
that scope; ``transient_error`` never does.** A source whose credential expired
or whose feed URL is not XML cannot be fixed by trying again, so retrying it
every minute forever is pure waste and hides the real state behind a spinner. A
5xx or a connection reset is retried at the ordinary cadence — the cadence *is*
the retry rate, and no backoff ladder is introduced on top of it. One transient
failure ends as ``config_error``: a read its limit stopped several times in a row
(``sync._read_stopped``), which would only stop the same way again.

Unrecognised failures classify as transient. Guessing "permanent" on an error we
have not seen before would silently stop a working source.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from flow_sdk._compat import StrEnum

#: How much of a failure's detail a row keeps. The cursor row and the source
#: row hold the same kind of text and are read in the same card, so the bound
#: is stated once here, beside `classify` and `SourceError` — the rest of the
#: failure contract.
ERROR_DETAIL_MAX = 500

#: The code of a refused credential — what ``classify`` names an ``AccessDenied``. A sync and a setup check
#: both stamp it, and setup asks again for the credential of a source that carries it.
ACCESS_DENIED = "access_denied"

def stamp_error(source: Any, code: Optional[str], detail: Optional[str]) -> None:
    """The row's verdict pair, written in ONE place for every stamper: the code, and its detail cut to
    what the card can show."""
    source.error_code = code
    source.error_detail = detail[:ERROR_DETAIL_MAX] if detail else None


class SourceHealth(StrEnum):
    NEVER_SYNCED = "never_synced"
    OK = "ok"
    #: Needs a human (or a capability) — polling for this scope is SKIPPED.
    CONFIG_ERROR = "config_error"
    #: May fix itself — retried at the normal cadence.
    TRANSIENT_ERROR = "transient_error"


#: Worst-of precedence for rolling child cursor health up onto a DataSource.
#: A source with one broken feed is not "ok", and a config error outranks a
#: transient one because it is the state that needs a person.
_PRECEDENCE = {
    SourceHealth.CONFIG_ERROR: 3,
    SourceHealth.TRANSIENT_ERROR: 2,
    SourceHealth.NEVER_SYNCED: 1,
    SourceHealth.OK: 0,
}


def worst_of(healths) -> SourceHealth:
    """The health a parent should report given its children's."""
    worst = SourceHealth.OK
    seen = False
    for h in healths:
        seen = True
        value = SourceHealth(h)
        if _PRECEDENCE[value] > _PRECEDENCE[worst]:
            worst = value
    return worst if seen else SourceHealth.NEVER_SYNCED


class SourceError(Exception):
    """A classified failure raised by a driver.

    Drivers raise this instead of returning a status so an unexpected exception
    can never be mistaken for a clean empty poll.
    """

    def __init__(self, health: SourceHealth, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.health = health
        self.code = code
        self.detail = detail

    @classmethod
    def config(cls, code: str, detail: str = "") -> "SourceError":
        return cls(SourceHealth.CONFIG_ERROR, code, detail)

    @classmethod
    def transient(cls, code: str, detail: str = "") -> "SourceError":
        return cls(SourceHealth.TRANSIENT_ERROR, code, detail)


def classify(exc: BaseException) -> tuple[SourceHealth, str, str]:
    """``(health, code, detail)`` for any exception a driver may surface.

    A pre-classified ``SourceError`` answers for itself, and the contract's errors by their family;
    anything else reaching here is unrecognised, and an unrecognised failure is
    transient — guessing "permanent" would silently stop a working source.
    """
    if isinstance(exc, SourceError):
        return exc.health, exc.code, exc.detail
    family = _contract_health(exc)
    if family is not None:
        code = getattr(exc, "code", "") or re.sub(r"(?<!^)(?=[A-Z])", "_", type(exc).__name__).lower()
        return family, code, str(exc)
    return SourceHealth.TRANSIENT_ERROR, type(exc).__name__, str(exc)


def _contract_health(exc: BaseException) -> "SourceHealth | None":
    """The contract's error family (``flow_sdk.sources.errors``), by what fixes it: refused
    access, a missing resource, an unsupported operation and a rejected input need a person;
    an unavailable service, an unknown outcome and a stale cursor retry on the next tick."""
    from flow_sdk.sources import errors  # noqa: PLC0415

    if isinstance(exc, errors.NEEDS_A_PERSON):
        return SourceHealth.CONFIG_ERROR
    if isinstance(exc, errors.SourceError):
        return SourceHealth.TRANSIENT_ERROR
    return None
