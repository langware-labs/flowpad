"""The grant a browser holds at one of this box's doors — minted here, from a ticket the hub signed.

A door is a listener a browser enters: the box's own UI (``system``, port 9007) and the two
audience proxies (``admin`` / ``app``, ``AUDIENCE_PORTS``). The hub decides who may enter which
(``admit`` on the hub) and hands the browser a TICKET — the grant subject signed with this box's
gate secret, good for a minute. The door verifies it with the secret it already holds and trades
it for a GRANT cookie: the same subject, signed with a key only this process knows
(``secret`` × a boot nonce), good for hours. The secret itself never rides a URL or a cookie.

Why the boot nonce: a restart invalidates every grant, so a box that comes back serves nobody
on a stale credential — every browser bounces through the hub once and is re-admitted or not.
That is also why the denylist (:func:`revoke`) need not persist: it only has to outlive the
grants it refuses, and those die with the process.

Three facts a door checks, in order: the signature (this box's), the audience (this door's), the
denylist (what the hub revoked since). The one exchange every door runs is :func:`exchange`. A
WebSocket is checked once and stays open, so every door runs it in :func:`hold_socket`, and the
revocation itself closes it.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import hmac
import secrets
import time
from typing import Iterable, NamedTuple, Optional
from urllib.parse import quote, unquote

from starlette.requests import HTTPConnection
from starlette.responses import RedirectResponse, Response
from starlette.status import WS_1008_POLICY_VIOLATION
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from flow_sdk.instance_settings import cookie_gate
from flow_sdk.server import gate_trace
from flow_sdk.server.service_proxy import (
    GRANT_MAX_AGE,
    TICKET_MAX_AGE,
    Grant,
    sign_grant,
    signed_at,
)
from flow_sdk.server.service_proxy import (
    check_grant as _check_signed,
)

#: The cookie a door sets. ``__Host-``: no Domain, so a cookie minted on one e2b port host is
#: never sent to another tenant's; Secure and Path=/ are implied by the prefix.
COOKIE_NAME = "__Host-grant"
#: The query parameter the ticket rides in, once: ``/auth/gate?ticket=…&next=…``.
TICKET_PARAM = "ticket"
#: The one path every door trades a ticket at.
GATE_PATH = "/auth/gate"
#: The platform's own prefix on a door; never the app's, never a landing.
RESERVED_PREFIX = "/__flowpad/"
#: Fresh per process: a restart invalidates every grant.
_BOOT_NONCE = secrets.token_hex(16)
#: When this process started — shown on the Forbidden page, since a restart kills every grant.
BOOT_TIME = int(time.time())


def _secret() -> Optional[str]:
    return cookie_gate.get_cookie_gate()


@functools.lru_cache(maxsize=4)
def _grant_key(secret: str, nonce: str) -> str:
    """The key grants are signed with: the gate secret bound to THIS process's life."""
    return hmac.new(secret.encode(), f"flowpad.grant.{nonce}".encode(), hashlib.sha256).hexdigest()


def check_ticket(
    value: Optional[str], *, audience: Optional[str] = None, secret: Optional[str] = None, now: Optional[int] = None
) -> tuple[str, Optional[Grant]]:
    """THE ticket rule: ``(reason, grant)``, signed with the gate secret, a minute old at most, not from before a
    revocation, for *audience* (any door when None). The reason is words for the Forbidden page; it names no secret."""
    reason, grant = _check_signed(value, secret or _secret(), now=int(now or time.time()), max_age=TICKET_MAX_AGE)
    if value and grant is not None and is_revoked(grant, issued=signed_at(value)):
        return "revoked", None
    return _at_door(reason, grant, audience)


def read_ticket(value: Optional[str], *, secret: Optional[str] = None, now: Optional[int] = None) -> Optional[Grant]:
    """The grant a hub ticket carries — verified with the gate secret — or None."""
    return check_ticket(value, secret=secret, now=now)[1]


def mint_grant(grant: Grant, *, secret: Optional[str] = None, now: Optional[int] = None) -> Optional[str]:
    """The cookie value for *grant*, or None on an unarmed box (nothing to sign with)."""
    secret = secret or _secret()
    return sign_grant(grant, _grant_key(secret, _BOOT_NONCE), now=int(now or time.time())) if secret else None


def check_cookie(
    value: Optional[str], *, audience: Optional[str] = None, secret: Optional[str] = None, now: Optional[int] = None
) -> tuple[str, Optional[Grant]]:
    """THE grant-cookie rule: ``(reason, grant)``, signed by this process, not expired, not revoked, for *audience*
    (any door when None). A bad signature on a well-formed grant almost always means it was minted before this
    process started (or by another box), so the reason says so. Names no secret."""
    secret = secret or _secret()
    moment = int(now or time.time())
    key = _grant_key(secret, _BOOT_NONCE) if secret else None
    # The browser returns the cookie exactly as it was set: percent-encoded (``set_cookie_header``).
    value = unquote(value) if value else value
    reason, grant = _check_signed(value, key, now=moment, max_age=GRANT_MAX_AGE)
    if reason == "bad-signature":
        return "bad-signature (from before a restart, or another box)", None
    if value and grant is not None and is_revoked(grant, issued=signed_at(value)):
        return "revoked", None
    return _at_door(reason, grant, audience)


def read_grant(value: Optional[str], *, secret: Optional[str] = None, now: Optional[int] = None) -> Optional[Grant]:
    """The grant a cookie carries — this process's signature, not revoked — or None."""
    return check_cookie(value, secret=secret, now=now)[1]


def _at_door(reason: str, grant: Optional[Grant], audience: Optional[str]) -> tuple[str, Optional[Grant]]:
    if grant is not None and audience is not None and grant.audience != audience:
        return "wrong-door", None
    return reason, grant


def set_cookie_header(value: str) -> str:
    """The ``Set-Cookie`` line for a grant.

    ``Partitioned`` (CHIPS): the app display embeds an audience door in an iframe on the box's own
    UI, a different port host; a partitioned cookie is the one a browser still keeps there. Browsers
    without CHIPS ignore the attribute. Session-scoped: closing the browser ends it, and the signature
    carries its own expiry anyway.
    """
    return f"{COOKIE_NAME}={quote(value, safe='')}; Path=/; Secure; HttpOnly; SameSite=None; Partitioned"


def safe_next(candidate: Optional[str]) -> str:
    """A same-origin landing on a door, or its root.

    ``startswith("/")`` alone is not enough: ``//evil.com`` is a protocol-relative URL, which a
    browser follows straight off the origin. The platform's own prefix is never a landing either.
    """
    if not candidate or not candidate.startswith("/") or candidate.startswith(("//", RESERVED_PREFIX)):
        return "/"
    return candidate


def exchange(ticket: Optional[str], *, audience: str, landing: str, conn: HTTPConnection) -> Optional[Response]:
    """The door's trade: a ticket for THIS door becomes its grant cookie and a 302 to *landing*.

    None when the ticket is not for this door (forged, stale, another audience's) — the caller
    says how that is refused. On an unarmed box there is nothing to sign with: the redirect
    happens without a cookie, so a stale link still lands in the app.

    Every trade is logged and remembered (``gate_trace``, from *conn*), so a refusal right after it
    can say this browser was just given a cookie.
    """
    grant = read_ticket(ticket)
    if grant is None or grant.audience != audience:
        return None
    response = RedirectResponse(landing, status_code=302, headers={"Cache-Control": "no-store"})
    value = mint_grant(grant)
    if value:
        response.headers.append("set-cookie", set_cookie_header(value))
    gate_trace.record_admit(conn, audience=audience, caller=grant.caller, value=value, ticket=ticket)
    return response


# ── what the hub revoked since ───────────────────────────────────────────────


class Revocation(NamedTuple):
    """Whose grants the hub closed one endpoint to: *caller*'s, or everyone's (None, the visitor's too) but *keep*'s."""

    caller: Optional[str]
    endpoint: str
    keep: frozenset[str] = frozenset()

    def closes(self, grant: Grant) -> bool:
        if grant.endpoint != self.endpoint:
            return False
        return grant.caller == self.caller if self.caller is not None else grant.caller not in self.keep


#: Each revocation → when it was last asked for.
_revoked: dict[Revocation, int] = {}

#: The WebSockets open on a grant: what :func:`revoke` sets to end one → the grant that let it in.
_sockets: dict[asyncio.Event, Grant] = {}


def revoke(
    caller: Optional[str], endpoints: Iterable[str], *, keep: Iterable[str] = (), now: Optional[float] = None
) -> int:
    """Refuse what *caller* (everyone but *keep* when None) holds on *endpoints* as of now, and close the WebSockets it
    has open there. Whoever the hub lets in again -- a changed role, a new invitation -- comes back with a later ticket, and
    that one is good."""
    moment = int(now or time.time())
    revocations = [Revocation(caller, str(endpoint), frozenset(keep)) for endpoint in endpoints]
    for revocation in revocations:
        _revoked[revocation] = moment
    # A grant from before it has expired by itself by then.
    for key in [k for k, when in _revoked.items() if when + GRANT_MAX_AGE <= moment]:
        _revoked.pop(key, None)
    for ended, grant in _sockets.items():
        if any(revocation.closes(grant) for revocation in revocations):
            ended.set()
    return len(revocations)


def is_revoked(grant: Grant, *, issued: int) -> bool:
    """Whether the hub closed *grant*'s door on its caller at or after the second it was *issued* in."""
    return any(issued <= when and revocation.closes(grant) for revocation, when in _revoked.items())


async def hold_socket(app: ASGIApp, scope: Scope, receive: Receive, send: Send, *, grant: Optional[Grant]) -> None:
    """Run *app* on the WebSocket *grant* let in, and close it the moment that grant is revoked. From then on nothing
    the client still sends reaches *app*, and nothing *app* says reaches the client. No grant (this machine, the hub's
    hop, a visitor of a public door): nothing to revoke, *app* runs as it is."""
    if grant is None:
        await app(scope, receive, send)
        return
    ended = asyncio.Event()

    async def heard() -> Message:
        message = await receive()
        if ended.is_set() and message["type"] == "websocket.receive":
            return {"type": "websocket.disconnect", "code": WS_1008_POLICY_VIOLATION}
        return message

    async def said(message: Message) -> None:
        if not ended.is_set():
            await send(message)

    async def close_when_revoked() -> None:
        await ended.wait()
        await send({"type": "websocket.close", "code": WS_1008_POLICY_VIOLATION, "reason": "revoked"})

    _sockets[ended] = grant
    closing = asyncio.create_task(close_when_revoked())
    try:
        await app(scope, heard, said)
    finally:
        del _sockets[ended]
        closing.cancel()
        await asyncio.gather(closing, return_exceptions=True)  # a client already gone is not an error


def reset_for_tests() -> None:
    _revoked.clear()


__all__ = [
    "BOOT_TIME",
    "COOKIE_NAME",
    "GATE_PATH",
    "RESERVED_PREFIX",
    "TICKET_PARAM",
    "exchange",
    "check_cookie",
    "check_ticket",
    "hold_socket",
    "is_revoked",
    "mint_grant",
    "read_grant",
    "read_ticket",
    "revoke",
    "safe_next",
    "set_cookie_header",
]
