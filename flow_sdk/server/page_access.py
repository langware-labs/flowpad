"""Page access — how a page Flowpad did not open gets the user's permission to use it.

Such a page (a dev server's, say) holds no state key, so the API refuses it (``page_state.py``). It may
then do two things without one: **ask**, and **wait** for the answer. Asking writes the page's one message in the
App access conversation (``conversation_channel.APP_ACCESS``), whose arrival is the notification; there the user
sees every page that asked, and Approve gives the page a key of its own, Reject says so in the page.

Requests and approvals are in memory: a restart closes every request and ends every approval. The messages stay,
as the history of who asked. The rules that keep this from
being a way in, and what an approval gives away: ``docs/cookie-gate.md``, "page access".
"""

from __future__ import annotations

import re
import secrets
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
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
#: Who the message is from, as it is shown.
SENDER = "Flowpad"
_MAX_TICKETS = 20
_MAX_KEPT = 200

Decision = Literal["approve", "reject", "remove"]


@dataclass
class _Request:
    origin: str
    path: str
    id: str = field(default_factory=mint_uuid)
    asked_at: float = field(default_factory=lambda: _now())
    asked_on: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    #: How many times this page has asked, this one included: counted on from what its message says.
    times: int = 1
    #: The user's answer, once there is one.
    decided: Optional[Literal["approved", "rejected", "removed"]] = None
    #: The page loads that wait on this request: a refresh and a second tab each hold their own.
    tickets: deque[str] = field(default_factory=lambda: deque(maxlen=_MAX_TICKETS))
    key: Optional[str] = None
    #: Its page's message (conversation id, message id), and when that last announced it: never, if it asked in silence.
    message: Optional[tuple[str, str]] = None
    announced_at: float = float("-inf")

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
        known = any(r.origin == origin for r in _requests.values())
        request = await _open(origin, path)
        if again or not known:  # a page that was announced asks again in silence, unless its button was pressed
            await _announce(request)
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


def pages() -> list[PageAccessRequest]:
    """Every page that asked since Flowpad started, each once, as it stands now."""
    return [_page(origin) for origin in dict.fromkeys(r.origin for r in _requests.values())]


def _page(origin: str) -> PageAccessRequest:
    """Where a page stands: it waits, else it has access, else what became of its last request. A second tab asks
    for itself, so a page can hold access through an earlier request than its last one."""
    asked = [r for r in _requests.values() if r.origin == origin]
    last = asked[-1]
    stands = next((r for status in ("open", "approved") for r in asked if r.status == status), last)
    return PageAccessRequest(
        id=stands.id, origin=origin, path=last.path, status=stands.status, asked_at=last.asked_on, times=last.times,
        closes_at=stands.asked_on + timedelta(seconds=OPEN_FOR_S) if stands.status == "open" else None,
    )


async def decide(request_id: str, decision: Decision) -> Optional[PageAccessRequest]:
    """The user's answer; where its page then stands. A request that no longer waits for this answer stays as it is."""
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
    await _keep(request)
    return _page(request.origin)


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
    """The request on its page's one message in App access: the message there is, counted on, or a new one."""
    from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message  # noqa: PLC0415
    from flow_sdk.app.automation_message import own_conversation  # noqa: PLC0415
    from flow_sdk.builtin.conversation_channel import APP_ACCESS  # noqa: PLC0415
    from flow_sdk.schema.data_spec.message_sender_spec import MessageSender  # noqa: PLC0415
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    someone = (await get_or_create_local_user()).typeid
    conv = await own_conversation("app-access", APP_ACCESS.title, someone, APP_ACCESS.name)
    message = await _message_of(conv.id, request.origin)
    if message is not None:
        request.times = message.page_access.times + 1
        message.page_access = _page(request.origin)
        await message.save(someone)
        return conv.id, message.id
    sender = MessageSender.external(APP_ACCESS.name)  # a notice the channel writes itself: nobody to trust or keep
    message = await materialize_flow_message(
        {
            "text": _announcement(request),
            "sender": sender,
            "sender_id": sender.wire_id,
            "sender_name": SENDER,
            "sent_at": request.asked_on,
            "page_access": _page(request.origin),
        },
        conv.id,
        someone_typeid=someone,
    )
    return conv.id, message.id


async def _message_of(conversation_id: str, origin: str):
    """The message of a page, or None. Found by who asked: a page has one."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    messages = await FlowMessage.sent_in(conversation_id)
    return next((m for m in messages if m.page_access is not None and m.page_access.origin == origin), None)


async def _keep(request: _Request) -> None:
    """Write where the page of an answered request stands now on its message, for whoever has App access open and
    for the history. A message the user deleted stays deleted."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    message = await FlowMessage.get_by_id(request.message[1]) if request.message else None
    if message is not None:
        message.page_access = _page(request.origin)
        await message.save()


def _announcement(request: _Request) -> str:
    return f"{urlsplit(request.origin).netloc} asks to use Flowpad"


async def _announce(request: _Request, at: Optional[datetime] = None) -> None:
    """Say that a page waits: its message is unread and the newest again (as of ``at``, else when it asked), and its
    arrival is the notification."""
    from flow_sdk.notifications import notify_message_arrival  # noqa: PLC0415

    request.announced_at = _now()
    await _bring_up(*request.message, at or request.asked_on)
    await notify_message_arrival(*request.message, sender_name=SENDER, text=_announcement(request))


async def _bring_up(conversation_id: str, message_id: str, at: datetime) -> None:
    from flow_sdk import stream_inbox  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.fs_store.operations.conversation import (  # noqa: PLC0415
        default_jsonl_path,
        from_jsonl,
        project_pointers_to_entity,
    )
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

    message = await FlowMessage.get_by_id(message_id)
    if message is not None and (message.is_read or message.sent_at != at):
        message.is_read, message.sent_at = False, at
        await message.save()
        path = default_jsonl_path(conversation_id)
        await project_pointers_to_entity(from_jsonl(path, "", conversation_id, parent_type=RecordType.PROJECT))
    stream_inbox.touch("page-access")


async def _remind(request: _Request) -> None:
    """Announce an open request again: the person pressed the page's button, so they missed the first one."""
    if request.message is None or request.status != "open" or _now() - request.announced_at < REMIND_EVERY_S:
        return
    await _announce(request, datetime.now(timezone.utc))


def reset_for_tests() -> None:
    _requests.clear()
    _rejects.clear()


__all__ = [
    "ASK_PATH", "WAIT_PATH", "ask", "asking_origin", "decide", "may_decide", "needs_no_key", "pages", "wait",
]
