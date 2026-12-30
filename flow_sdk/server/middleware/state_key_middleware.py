"""state-key — the local server answers no API call a page makes without a key this machine minted.

Runs right after the cookie gate (which already admitted the request as coming from this machine).
Machine callers — the CLI, workers, Electron's main process — present the gate token as a header and
pass; everything else that reaches ``/api/*`` or any WebSocket, including the app's own windows and
every page they show, must carry a state key (``flow_sdk/core/webapp/page_key.py``). Two calls need none: a page
Flowpad did not open asking the user for one, and waiting for the answer (``flow_sdk/core/webapp/page_access.py``).

What is guarded is what a page can USE the API for: requests it makes from script (`fetch`, XHR, a
WebSocket — `Sec-Fetch-Mode: cors|websocket`) and anything that is not a plain read. A browser's own
GET navigation (a login redirect, a download, a page in a frame) and its passive resource loads (`<img>`,
`<video>`, classic `<script>`/`<link>`: `no-cors`; a served app's own ES-module imports: `script`) carry no key —
they cannot send a header, and an import's Referer is the importing module, not the page — and pass: a
page can act through them only by triggering a route that already acts on a GET, and cannot read what
they return. A navigation that POSTs (a form a page submits) is NOT passed.

One plain read does answer with a page: ``fs/serve`` shows a file from this machine. Opened without a key (a
link on any site can name a local file) it is given no origin, so it runs as nobody, not as the backend's page.

A refusal is a 403 with ``X-Flowpad-Gate: state=<reason>`` — ``missing`` (no key sent) or ``unknown``
(a key this server never minted: expired, or from another machine) — which the SDK turns into a clear
message inside the page. Static files (``/sdk``, the app's own assets, the sandbox proxy) are not
guarded: the SDK has to load for a page to be told why it cannot proceed.
"""

from __future__ import annotations

from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from flow_sdk.core.webapp import page_access, page_key
from flow_sdk.instance_settings import cookie_gate
from flow_sdk.utils.networking import is_loopback

from .cookie_gate_middleware import deny
from .local_cookiegate_middleware import _is_cors_preflight

_MESSAGE = "This page was not opened by Flowpad on this computer, so it may not use it."
#: A read the browser makes on its own: it cannot carry a header, and a page cannot read the answer.
_PLAIN_MODES = ("navigate", "no-cors")
_CLOSE = {"type": "websocket.close", "code": 1008, "reason": "state-key"}
#: What ends a socket, or an answer, in place of its next frame.
#: A document answered with this runs its scripts in an origin of its own: no cookies, no storage, no API.
_NO_ORIGIN = (b"content-security-policy", b"sandbox allow-scripts")
_LAST = {"websocket.send": _CLOSE, "http.response.body": {"type": "http.response.body", "body": b"", "more_body": False}}


def _is_plain_read(scope: Scope, conn: HTTPConnection) -> bool:
    headers = conn.headers
    return scope["type"] == "http" and scope["method"] in ("GET", "HEAD") and (
        headers.get("sec-fetch-mode") in _PLAIN_MODES
        or (headers.get("sec-fetch-dest") == "script" and headers.get("sec-fetch-site") == "same-origin")  # module import
    )


class StateKeyMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        guarded = scope["type"] == "websocket" or (scope["type"] == "http" and scope["path"].startswith("/api/"))
        if not guarded or not page_key.enforced():
            await self.app(scope, receive, send)
            return

        conn = HTTPConnection(scope)
        if not is_loopback(conn.url.hostname) or cookie_gate.verify_machine(conn) or _is_cors_preflight(scope, conn):
            await self.app(scope, receive, send)
            return

        # A key that is there is noted either way: a page's own relative link (a plain navigation) still
        # tells `serve_app_bytes` which key to hand the next page.
        key = page_key.presented_key(conn)
        state = page_key.lookup(key)
        if state is not None and state.grant == "approved" and not await page_access.key_holds(key):
            state = None
        if state is not None:
            scope.setdefault("state", {}).update(page_state=state, page_state_key=key)
            if state.grant == "approved" or "webapp" in state.context:  # a person let it in, and can take it back
                receive, send = _while_the_key_holds(key, scope, receive, send)
        elif not _is_plain_read(scope, conn) and not page_access.needs_no_key(scope, conn):
            await deny(scope, receive, send, _MESSAGE, details={"state": "missing" if not key else "unknown"})
            return
        elif "/fs/serve/" in scope["path"]:
            send = _without_an_origin(send)
        await self.app(scope, receive, send)


def _without_an_origin(send: Send) -> Send:
    async def sandboxed(message) -> None:
        if message["type"] == "http.response.start":
            message = {**message, "headers": [*message.get("headers", ()), _NO_ORIGIN]}
        await send(message)

    return sandboxed


def _while_the_key_holds(key: str, scope: Scope, receive: Receive, send: Send) -> tuple[Receive, Send]:
    """What a page has open outlives the check that let it in. Once the user takes the page's key back, a call not
    answered yet is refused, and the next frame of a socket or a streaming answer ends it instead. An answer that
    has stated its length is let finish: cut short it breaks the connection, and a dev server in between then
    leaves the page waiting for the rest."""
    ended = sized = False

    async def end(last) -> None:
        nonlocal ended
        ended = True
        await send(last)

    async def held_receive():
        message = await receive()
        if message["type"] == "websocket.receive" and page_key.lookup(key) is None:
            await end(_CLOSE)
            return {"type": "websocket.disconnect", "code": _CLOSE["code"]}
        return message

    async def held_send(message) -> None:
        nonlocal ended, sized
        if ended:
            return
        gone = page_key.lookup(key) is None
        if message["type"] == "http.response.start":
            if gone:
                ended = True
                await deny(scope, receive, send, _MESSAGE, details={"state": "unknown"})
                return
            sized = any(name.lower() == b"content-length" for name, _ in message.get("headers", ()))
        last = None if sized else _LAST.get(message["type"])
        await (end(last) if gone and last else send(message))

    return held_receive, held_send
