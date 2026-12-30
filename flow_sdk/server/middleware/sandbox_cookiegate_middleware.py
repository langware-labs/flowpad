"""cookie-gate, sandbox: the hub-armed secret and the grants signed with it.

Dispatched by ``CookieGateMiddleware`` for requests that reach a hub-armed box
from outside — through its public URL (a non-loopback ``Host``). Requests from the
box itself go through the local gate instead.

Armed, nothing is answered without a credential — not the UI, not static, not the
API, not a WebSocket. **No path is exempt**, including ``/health/status``,
``/auth/login_callback``, and ``/auth/gate``: the gate is not "block everything
except these URLs", it is "block anything that cannot present a credential", and
every legitimate caller can. A path exemption would be a permanent hole; this is
a single rule with none.

Two credentials, three transports — not three special cases:

* header ``X-Cookie-Gate``   — the SECRET itself, from a machine that holds it: a worker on this
                               box, the hub's relay, the hub's loopback curl. Never a browser.
* cookie ``__Host-grant``    — a GRANT (``server/grants.py``): who may enter the ``system`` door,
                               signed by this process. The browser, on every request after its first.
                               Only from the box's own pages: a browser sends it with another
                               site's request too (``SameSite=None``), so a request that states
                               another ``Origin`` is refused.
* query  ``?ticket=``        — the hub's TICKET for the system door, signed with the secret: the
                               browser's *first* contact, which is necessarily cookie-less. It is
                               what ``GET /auth/gate`` trades for the cookie, and it admits the one
                               request it rides on, for a minute.

The secret never rides a URL or a cookie: a copied link is a ticket that dies in a
minute and names one caller, not the box's one key for everyone forever.

This gate only decides pass/deny, and a WebSocket it let in on a grant ends when that
grant is revoked (``grants.hold_socket``). Trading a ticket for a cookie is
``GET /auth/gate`` (see ``flow_sdk/server/routes/auth.py``) — a route, because
the caller states its intent by choosing it.

With no secret to check against (none armed and no local token), it refuses: a
non-loopback ``Host`` with nothing to verify has no legitimate sender.
"""

from __future__ import annotations

import secrets
from typing import Optional
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from flow_sdk.instance_settings import cookie_gate
from flow_sdk.server import gate_trace, grants
from flow_sdk.server.service_proxy import SYSTEM_AUDIENCE, Grant
from flow_sdk.utils.serialization import epoch_to_iso_utc

from .cookie_gate_middleware import HEADER_NAME, deny


class SandboxCookieGateMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        grant, refusal = _decide(HTTPConnection(scope), cookie_gate.get_cookie_gate())
        if refusal is not None:
            reasons, context = refusal
            await deny(scope, receive, send, details=reasons, context=context)
        elif scope["type"] == "websocket":
            await grants.hold_socket(self.app, scope, receive, send, grant=grant)
        else:
            await self.app(scope, receive, send)


def _decide(
    conn: HTTPConnection, secret: Optional[str]
) -> tuple[Optional[Grant], Optional[tuple[dict[str, str], dict[str, str]]]]:
    """``(grant, refusal)``. No refusal when this caller holds a credential for the system door, by any of the three
    transports, and then the grant it came in on (None for a machine that holds the secret itself). Otherwise
    ``(reasons, context)``: why each transport failed, and what happened just before — words, never values.

    Each transport is checked on its own rather than collapsed into ``a or b or c``: a stale
    cookie must not veto a valid header, and a grant from before a restart must not
    veto the fresh ticket that is there to replace it. The same check decides and explains,
    so the page can never name a reason other than the one that refused.
    """
    if secret is None:
        return None, ({"box": "not armed by the hub yet"}, _context(conn))
    presented = conn.headers.get(HEADER_NAME)
    if presented and secrets.compare_digest(presented, secret):
        return None, None
    cookie, grant = grants.check_cookie(conn.cookies.get(grants.COOKIE_NAME), audience=SYSTEM_AUDIENCE, secret=secret)
    if cookie == "ok" and _from_another_site(conn):
        cookie = "sent by another site's page"
    if cookie == "ok":
        return grant, None
    ticket, grant = grants.check_ticket(
        conn.query_params.get(grants.TICKET_PARAM), audience=SYSTEM_AUDIENCE, secret=secret
    )
    if ticket == "ok":
        return grant, None
    count = gate_trace.cookie_count(conn, grants.COOKIE_NAME)
    reasons = {"cookie": f"{cookie} (x{count})" if count > 1 else cookie, "ticket": ticket}
    if presented:
        reasons["machine header"] = "wrong"
    return None, (reasons, _context(conn))


def _from_another_site(conn: HTTPConnection) -> bool:
    """Whether a page that is not the box's own made this request. A browser states the ``Origin`` of every
    request a script makes and of every one that is not a plain read; ``null`` is a sandboxed frame. Hosts are
    compared, not schemes: TLS ends at the edge, so the box sees ``http`` where the page says ``https``."""
    origin = conn.headers.get("origin")
    return origin is not None and urlsplit(origin).netloc != conn.headers.get("host")


def _context(conn: HTTPConnection) -> dict[str, str]:
    """What only this gate knows: its last admits (``gate_trace``) and when this process started."""
    return {**gate_trace.refusal_facts(conn), "box up since": _BOOT}


_BOOT = epoch_to_iso_utc(grants.BOOT_TIME)
