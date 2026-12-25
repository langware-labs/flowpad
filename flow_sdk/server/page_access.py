"""Page access — how a page Flowpad did not open gets the user's permission to use it.

Such a page (a dev server's, say) holds no state key, so the API refuses it (``page_state.py``). It may
then do two things without one: **ask**, and **wait** for the answer. Asking writes a message with a card
into the user's "Page access" conversation, whose arrival is the notification; Approve gives the page a key of
its own, Reject says so in the page.

Everything is in memory: a restart closes every request and ends every approval. The rules that keep this from
being a way in, and what an approval gives away: ``docs/cookie-gate.md``, "page access".
"""

from __future__ import annotations

import re
import secrets
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Literal, Optional
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.types import Scope

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.schema.data_spec.page_state_spec import PageAccessAnswer, PageAccessRequest, PageState
from flow_sdk.server import page_state
from flow_sdk.utils.loopback import LOOPBACK_ORIGIN

ASK_PATH = "/api/v1/page-access/ask"
WAIT_PATH = "/api/v1/page-access/wait"

OPEN_FOR_S = 600
#: Open requests at once, over all origins: past it a page is told to try later.
MAX_OPEN = 20
#: Rejects after which an origin cannot ask again until Flowpad restarts.
MAX_REJECTS = 3
#: How often the page's button may announce a request that is already open.
REMIND_EVERY_S = 30
_MAX_TICKETS = 20
_MAX_KEPT = 200

Decision = Literal["approve", "reject", "remove"]


@dataclass
class _Request:
    origin: str
    path: str
    id: str = field(default_factory=mint_uuid)
    asked_at: float = field(default_factory=lambda: _now())
    #: The user's answer, once there is one.
    decided: Optional[Literal["approved", "rejected", "removed"]] = None
    #: The page loads that wait on this request: a refresh and a second tab each hold their own.
    tickets: deque[str] = field(default_factory=lambda: deque(maxlen=_MAX_TICKETS))
    key: Optional[str] = None
    #: The message that announced it, and when it last did.
    message: Optional[tuple[str, str]] = None
    announced_at: float = field(default_factory=lambda: _now())

    @property
    def in_time(self) -> bool:
        return _now() - self.asked_at <= OPEN_FOR_S

    @property
    def status(self) -> str:
        return self.decided or ("open" if self.in_time else "expired")

    @property
    def joinable(self) -> bool:
        """Open, or approved with nobody there to collect the key yet (the page reloaded just then)."""
        return self.in_time and (self.decided is None or (self.decided == "approved" and self.key is None))

    def view(self) -> PageAccessRequest:
        return PageAccessRequest(id=self.id, origin=self.origin, path=self.path, status=self.status)


_now = time.monotonic
_requests: dict[str, _Request] = {}
#: Rejects per origin since its last approval. Any at all: its pages no longer ask by themselves.
_rejects: Counter[str] = Counter()


def needs_no_key(scope: Scope, conn: HTTPConnection) -> bool:
    """Whether this is one of the two calls a page with no key may make, by a page that may make it. Both gates
    ask, so anybody else's call is refused there and never reaches the app."""
    return (
        scope["type"] == "http"
        and scope["method"] == "POST"
        and scope["path"] in (ASK_PATH, WAIT_PATH)
        and asking_origin(conn) is not None
    )


def asking_origin(conn: HTTPConnection) -> Optional[str]:
    """The origin of a page that may ask, or None: a page on this computer that Flowpad does not serve itself."""
    origin = conn.headers.get("origin") or ""
    if not page_state.enforced() or not re.fullmatch(LOOPBACK_ORIGIN, origin) or _is_own_origin(conn):
        return None
    return origin


def may_decide(conn: HTTPConnection) -> bool:
    """Only Flowpad's own window answers a request: not the page that asks, not an approved one, and not the
    CLI or an agent -- a machine caller passes the gate on its header, so it is noted with no key at all."""
    held = page_state.state_of(conn)
    return held is not None and held.grant == "app" and _is_own_origin(conn)


def _is_own_origin(conn: HTTPConnection) -> bool:
    """Whether the caller is a page this server served, under either loopback name. A browser names no origin on a
    same-origin read."""
    origin = conn.headers.get("origin")
    if origin is None:
        return conn.headers.get("sec-fetch-site") == "same-origin"
    port = f":{conn.url.port}" if conn.url.port else ""
    return origin in (f"http://localhost{port}", f"http://127.0.0.1{port}")


async def ask(origin: str, path: str, *, again: bool) -> PageAccessAnswer:
    """A page asks. It joins its origin's open request; else, unless the user already said no, it opens one.
    ``again``: the person pressed the page's button, which may ask after a reject."""
    request = next((r for r in _requests.values() if r.origin == origin and r.joinable), None)
    if request is None:
        if _rejects[origin] >= MAX_REJECTS:
            return PageAccessAnswer(status="blocked")
        if _rejects[origin] and not again:
            return PageAccessAnswer(status="declined")
        if sum(r.status == "open" for r in _requests.values()) >= MAX_OPEN:
            return PageAccessAnswer(status="busy")
        request = await _open(origin, path)
    elif again:
        await _remind(request)
    ticket = secrets.token_urlsafe(24)
    request.tickets.append(ticket)
    return PageAccessAnswer(status="waiting", ticket=ticket)


def wait(origin: str, ticket: str) -> PageAccessAnswer:
    """Where the request behind a ticket stands; an approved one hands over the key."""
    request = next((r for r in _requests.values() if r.origin == origin and ticket in r.tickets), None)
    if request is None:
        return PageAccessAnswer(status="unknown")
    status = request.status
    if status == "approved":
        if request.key is None:
            request.key = page_state.mint(PageState(grant="approved", title=origin))
        return PageAccessAnswer(status="approved", key=request.key)
    if status in ("rejected", "removed"):
        return PageAccessAnswer(status="blocked" if _rejects[origin] >= MAX_REJECTS else "declined")
    return PageAccessAnswer(status="expired" if status == "expired" else "waiting")


def read(request_id: str) -> Optional[PageAccessRequest]:
    request = _requests.get(request_id)
    return request.view() if request else None


def decide(request_id: str, decision: Decision) -> Optional[PageAccessRequest]:
    """The user's answer; what the request then is. One that no longer waits for this answer stays as it is."""
    request = _requests.get(request_id)
    if request is None:
        return None
    status = request.status
    if status == "open" and decision == "approve":
        request.decided = "approved"
        del _rejects[request.origin]
    elif status == "open" and decision == "reject":
        request.decided = "rejected"
        _rejects[request.origin] += 1
    elif status == "approved" and decision == "remove":
        _take_back(request.origin)
    return request.view()


def _take_back(origin: str) -> None:
    """End every approval of ``origin``. Its keys stop working, on the sockets it holds open too
    (``state_key_middleware.py``)."""
    for request in _requests.values():
        if request.origin == origin and request.status == "approved":
            request.decided = "removed"
            if request.key:
                page_state.forget(request.key)
    _rejects[origin] += 1


async def _open(origin: str, path: str) -> _Request:
    if len(_requests) >= _MAX_KEPT:
        _requests.pop(next((r.id for r in _requests.values() if r.status not in ("open", "approved")), ""), None)
    request = _Request(origin=origin, path=path)
    _requests[request.id] = request  # before the message is written, so a second tab joins it meanwhile
    try:
        request.message = await _write_message(request)
    except BaseException:
        del _requests[request.id]
        raise
    return request


async def _write_message(request: _Request) -> tuple[str, str]:
    """The request as a message in the "Page access" conversation; its arrival is the one notification."""
    from flow_sdk.app.automation_message import own_conversation, post_message, value_json  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import CARD_FILE, FlowMessageKind  # noqa: PLC0415
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    someone = (await get_or_create_local_user()).typeid
    conv = await own_conversation("page-access", "Page access", someone)
    message_id = await post_message(
        conv.id,
        _announcement(request),
        kind=FlowMessageKind.USER,
        sender_name="Flowpad",
        someone=someone,
        files={CARD_FILE: value_json(request.view())},
    )
    if not message_id:
        raise RuntimeError("the page access request could not be written as a message")
    return conv.id, message_id


def _announcement(request: _Request) -> str:
    return f"{urlsplit(request.origin).netloc} asks to use Flowpad"


async def _remind(request: _Request) -> None:
    """Announce an open request again: the person pressed the page's button, so they missed the first one."""
    from flow_sdk.notifications import notify_message_arrival  # noqa: PLC0415

    if request.message is None or request.status != "open" or _now() - request.announced_at < REMIND_EVERY_S:
        return
    request.announced_at = _now()
    await notify_message_arrival(*request.message, sender_name="Flowpad", text=_announcement(request))


def reset_for_tests() -> None:
    _requests.clear()
    _rejects.clear()


__all__ = ["ASK_PATH", "WAIT_PATH", "ask", "asking_origin", "decide", "may_decide", "needs_no_key", "read", "wait"]
