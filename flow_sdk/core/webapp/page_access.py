"""Page access — how a page Flowpad did not open gets the user's permission to use it, and who remembers it.

A page on another port (a dev server's, say) holds no state key, so the API refuses it (``page_key.py``). It may
then do two things without one: **ask**, and **wait** for the answer. Asking writes the page's one message in the
App access conversation (``conversation_channel.APP_ACCESS``), whose arrival is the notification. The user answers
there or in the page's place, and Approve gives the page a key of its own. An ``.html`` file a link names is asked
about in its own place too (``open_page``).

**The yes is to an app or a folder, and the record of its ``WebApp`` row keeps it**
(``WebappLifecycleSpec.page_allowed``), so it outlives a restart:

* a page on a port is the app whose folder the program on that port runs in, looked up as it is NOW -- another
  program there asks for itself, and ends the keys the app's page had;
* a page on a port no app owns is the folder its program runs from, on any port. The first yes makes the row that keeps
  it (``WebApp.served_from``);
* a page in an app's folder is that app, opened by its file or on its port: one yes, until it is taken back;
* a one-file app is its content: a file that changed asks again. The id in it names it and proves nothing.

A program that cannot be read, or that runs from a very wide folder (``_too_wide``), is let in until Flowpad restarts.
Requests are in memory. The rules that keep this from being a way in, and what a yes gives away:
``docs/webapp-pages.md``.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import tempfile
import time
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Optional
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.types import Scope

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.core import app_ports
from flow_sdk.core.webapp import nano, page_key, record
from flow_sdk.fs_store.path_utils import canonical_posix_path, is_path_under
from flow_sdk.schema.data_spec.page_state_spec import PageAccessAnswer, PageAccessRequest, PageState
from flow_sdk.schema.data_spec.webapp_lifecycle_spec import PageAllowedSpec
from flow_sdk.utils.loopback import LOOPBACK_ORIGIN

if TYPE_CHECKING:
    from flow_sdk.builtin.faas.micro_app import WebApp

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
#: How a person lets a file run: this once, or until it changes.
Allow = Literal["once", "always"]


@dataclass(frozen=True)
class _Holder:
    """Who answers on a port, which is who a yes is remembered for, and the process that does."""

    #: The app, or the row that keeps the yes of the folder its program runs from: not saved before the first yes.
    app: "WebApp"
    port: int
    pid: int
    started: float

    @property
    def who(self) -> str:
        return self.app.served_from or self.app.id

    @property
    def there(self) -> bool:
        return app_ports.holds(self.pid, self.started, self.port)


@dataclass
class _Request:
    origin: str
    path: str
    id: str = field(default_factory=mint_uuid)
    asked_at: float = field(default_factory=lambda: _now())
    asked_on: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    #: How many times this page has asked, this one included: counted on from what its message says.
    times: int = 1
    #: Who a yes is remembered for; None when it lasts until Flowpad restarts.
    holder: Optional[_Holder] = None
    #: The user's answer, once there is one.
    decided: Optional[Literal["approved", "rejected", "removed", "ended"]] = None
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
#: Two windows answering at once are one answer after the other.
_DECIDING = asyncio.Lock()
#: One look at who took a port over serves every call that waits on it.
_LOOKING = asyncio.Lock()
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
    if not page_key.enforced() or not re.fullmatch(LOOPBACK_ORIGIN, origin) or _is_own_origin(conn):
        return None
    return origin


def may_decide(conn: HTTPConnection) -> bool:
    """Only Flowpad's own window answers a request: not the page that asks, not an approved one, and not the
    CLI or an agent -- a machine caller passes the gate on its header, so it is noted with no key at all."""
    held = page_key.state_of(conn)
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
    ``again``: the person pressed the page's button, which may ask after a reject. Who was let in before is answered
    at once, and nobody is asked."""
    apps = await _apps()
    # Looked up now only when a yes could be found by it.
    holder = await _who_on(origin, apps) if any(record.read(str(app.id)).page_allowed for app in apps) else None
    remembered = await _let_in_before(origin, path, holder)
    request = remembered or _joinable(origin)
    if request is None:
        if _rejects[origin] >= MAX_REJECTS:
            return PageAccessAnswer(status="blocked")
        if _rejects[origin] and not again:
            return PageAccessAnswer(status="declined")
        if sum(r.status == "open" for r in _requests.values()) >= MAX_OPEN:
            return PageAccessAnswer(status="busy")
        known = any(r.origin == origin and r.status != "ended" for r in _requests.values())
        request = await _open(origin, path, holder)
        if again or not known:  # a page that was announced asks again in silence, unless its button was pressed
            await _announce(request)
    elif again:
        await _remind(request)
    ticket = secrets.token_urlsafe(24)
    request.tickets.append(ticket)
    if request is remembered:
        return wait(origin, ticket).model_copy(update={"ticket": ticket})
    return PageAccessAnswer(status="waiting", ticket=ticket)


def _joinable(origin: str) -> Optional[_Request]:
    return next((r for r in _requests.values() if r.origin == origin and r.joinable), None)


def wait(origin: str, ticket: str) -> PageAccessAnswer:
    """Where the request behind a ticket stands; an approved one hands over the key."""
    request = next((r for r in _requests.values() if r.origin == origin and ticket in r.tickets), None)
    if request is None:
        return PageAccessAnswer(status="unknown")
    status = request.status
    if status == "approved":
        if request.key is None:
            names = {"webapp": str(request.holder.app.typeid)} if request.holder else {}
            request.key = page_key.mint(PageState(grant="approved", title=origin, context=names))
        return PageAccessAnswer(status="approved", key=request.key)
    if status in ("rejected", "removed"):
        return PageAccessAnswer(status="blocked" if _rejects[origin] >= MAX_REJECTS else "declined")
    return PageAccessAnswer(status={"expired": "expired", "ended": "unknown"}.get(status, "waiting"))


async def pages() -> list[PageAccessRequest]:
    """Every page that asked since Flowpad started, each once, as it stands now, and everything let in before."""
    origins = list(dict.fromkeys(r.origin for r in _requests.values()))
    shown = {r.holder.app.id for r in map(_stands, origins) if r.holder and r.status == "approved"}
    return [_page(origin) for origin in origins] + [
        _remembered(app, yes, "approved")
        for app in await _apps() if app.id not in shown and (yes := record.read(str(app.id)).page_allowed)
    ]


def _stands(origin: str) -> _Request:
    """The request that says where a page stands: one that waits, else one that has access, else its last."""
    asked = [r for r in _requests.values() if r.origin == origin]
    return next((r for status in ("open", "approved") for r in asked if r.status == status), asked[-1])


def _page(origin: str) -> PageAccessRequest:
    """Where a page stands: it waits, else it has access, else what became of its last request. A second tab asks
    for itself, so a page can hold access through an earlier request than its last one."""
    stands, last = _stands(origin), [r for r in _requests.values() if r.origin == origin][-1]
    holder = stands.holder
    return PageAccessRequest(
        id=stands.id, origin=origin, path=last.path, status=stands.status, asked_at=last.asked_on, times=last.times,
        **(_named(holder.app) if holder else {}), lasts=lasts_of(holder.app) if holder else "restart",
        closes_at=stands.asked_on + timedelta(seconds=OPEN_FOR_S) if stands.status == "open" else None,
    )


def title_of(app: "WebApp") -> str:
    return (app.title or "").strip() or app.name


def lasts_of(app: "WebApp") -> Literal["change", "removed"]:
    """How long a yes to ``app`` lasts: a page of its own is asked about again once its content changed."""
    return "change" if app.is_nano else "removed"


def _named(app: "WebApp") -> dict[str, str]:
    """Who a yes is to, as a person reads it: the app, or the folder."""
    if not app.served_from:
        return {"app": title_of(app)}
    home = canonical_posix_path(Path.home())
    inside = app.served_from.startswith(home + "/")
    return {"folder": f"~{app.served_from[len(home):]}" if inside else app.served_from}


def _remembered(app: "WebApp", yes: PageAllowedSpec, status: Literal["approved", "removed"]) -> PageAccessRequest:
    """Who was let in before, as its line in App access: the id of its row is the request's."""
    return PageAccessRequest(
        id=app.id, origin=yes.origin, path=app.page or ("" if yes.origin else app.asset_ref), status=status, asked_at=yes.at,
        **_named(app), lasts=lasts_of(app),
    )


async def decide(request_id: str, decision: Decision) -> Optional[PageAccessRequest]:
    """The user's answer; where its page then stands. A request that no longer waits for this answer stays as it is.
    Who was let in before is named by the id of its row, and can only lose its access."""
    async with _DECIDING:
        request = _requests.get(request_id)
        if request is None:
            return await _remove_app(request_id) if decision == "remove" else None
        if request.status == "open" and decision == "approve":
            if not await _still_its(request):
                request.decided = "ended"  # the person was shown one program, and another answers there now
            elif request.status == "open":
                if request.holder:
                    app = await _with_row(request.holder.app)
                    request.holder = replace(request.holder, app=app)
                    await _remember(app, PageAllowedSpec(at=datetime.now(timezone.utc), origin=request.origin))
                request.decided = "approved"
                del _rejects[request.origin]
        elif request.status == "open" and decision == "reject":
            request.decided = "rejected"
            _rejects[request.origin] += 1
        elif request.status == "approved" and decision == "remove":
            await _take_back(request.origin, request.holder.app if request.holder else None)
    await _keep(request)
    return _page(request.origin)


async def _remove_app(webapp_id: str) -> Optional[PageAccessRequest]:
    app = next((app for app in await _apps() if app.id == webapp_id), None)
    yes = record.read(webapp_id).page_allowed if app else None
    if yes is None:
        return None
    await _take_back(yes.origin, app)
    return _remembered(app, yes, "removed")


async def _take_back(origin: str, app: Optional["WebApp"]) -> None:
    """End every approval of ``origin``, and of ``app`` wherever it answers. Its keys stop working, on the sockets it
    holds open too (``state_key_middleware.py``)."""
    if app is not None:
        await _remember(app, None)  # first, so a tab that asks meanwhile is not let in by it
        page_key.forget_app(str(app.typeid))
    for request in _requests.values():
        if request.status == "approved" and (
            request.origin == origin or (app is not None and request.holder and request.holder.app.id == app.id)
        ):
            _end(request, "removed")
    if origin:
        _rejects[origin] += 1


def _end(request: _Request, why: Literal["removed", "ended"]) -> None:
    request.decided = why
    if request.key:
        page_key.forget(request.key)


# ── who a page is ────────────────────────────────────────────────────────


async def _remember(app: "WebApp", yes: Optional[PageAllowedSpec]) -> None:
    """Write the person's answer about ``app``. It takes the place of the one its folder had before it was an app."""
    await record.change(str(app.id), project_id=str(app.project_id or ""), push=False, page_allowed=yes)
    if not app.asset_ref or (before := await _keeper(app.asset_ref)) is None:
        return
    for request in _requests.values():
        if request.holder and request.holder.app.id == before.id:
            request.holder = replace(request.holder, app=app)
    await before.delete()
    record.forget(str(before.id))


async def _apps() -> list["WebApp"]:
    """Every app and let-in folder that is on this machine, whatever its project."""
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415
    from flow_sdk.core import QueryFilter  # noqa: PLC0415

    rows = await WebApp.get_all(QueryFilter.by_type(WebApp.get_type()))
    return [app for app in rows if app.place and app.on_disk()]


async def _keeper(folder: str) -> Optional["WebApp"]:
    """The row that keeps the yes to ``folder``, if it has one."""
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

    return next(iter(await WebApp.get_all({"match": {"served_from": canonical_posix_path(folder)}})), None)


async def _with_row(app: "WebApp") -> "WebApp":
    """``app`` as a saved row, which is what keeps a yes: a folder's is made with its first one."""
    return app if not app.served_from else await _keeper(app.served_from) or await app.save()


async def _who_on(origin: str, apps: Optional[list["WebApp"]] = None) -> Optional[_Holder]:
    """Who answers at ``origin``: the app whose folder every program listening there runs inside, and in no other app's
    inside that one; else the one folder they all run from. None for a program that cannot be read, or runs from a folder
    too wide to say who it is. ``apps``: what ``_apps`` just answered."""
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

    port = _port(origin)
    found = await asyncio.to_thread(app_ports.listeners, port)
    if not found or (started := app_ports.started_at(found[0].pid)) is None:
        return None
    if not all(one.cwd for one in found):
        return None
    folders = {canonical_posix_path(one.cwd) for one in found}
    apps = await _apps() if apps is None else apps
    homes = [(canonical_posix_path(app.asset_ref), app) for app in apps if app.asset_ref]
    inside = [(len(home), app.id, app) for home, app in homes if all(is_path_under(one, home) for one in folders)]
    if inside:
        return _Holder(max(inside, key=lambda one: one[:2])[2], port, found[0].pid, started)
    folder = folders.pop()
    if folders:
        return None
    kept = next((app for app in apps if app.served_from == folder), None)
    # A yes that was given there holds until it is taken back, whatever the folder became since.
    if (kept is None or record.read(str(kept.id)).page_allowed is None) and await _too_wide(folder):
        return None
    # In no project, so it is no app of one.
    return _Holder(kept or WebApp(name=Path(folder).name, served_from=folder), port, found[0].pid, started)


async def _too_wide(folder: str) -> bool:
    """Whether programs of many kinds run from ``folder``, so that a yes to one is no yes to the next: it is or holds the
    person's home, a workspace, the temp folder or a whole project."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.config import all_workspace_roots  # noqa: PLC0415

    shared = (Path.home(), *all_workspace_roots(), tempfile.gettempdir())
    return any(is_path_under(canonical_posix_path(one), folder) for one in shared) or await Project.any_at_or_under(folder)


async def _yes_of(app: "WebApp") -> Optional[PageAllowedSpec]:
    """The yes ``app`` has. One its folder was given before it was an app goes to the app."""
    yes = record.read(str(app.id)).page_allowed
    if yes is None and app.asset_ref and (before := await _keeper(app.asset_ref)):
        yes = record.read(str(before.id)).page_allowed
        if yes is not None:
            await _remember(app, yes)
    return yes


def _port(origin: str) -> int:
    parts = urlsplit(origin)
    return parts.port or (443 if parts.scheme == "https" else 80)


async def _let_in_before(origin: str, path: str, holder: Optional[_Holder]) -> Optional[_Request]:
    """A request already answered: ``holder``, who answers at ``origin``, was let in before. One for each and its
    address, however many tabs ask."""
    if holder is None or await _yes_of(holder.app) is None:
        return None
    held = next(
        (r for r in _requests.values() if r.origin == origin and r.status == "approved" and r.holder
         and r.holder.app.id == holder.app.id), None,
    )
    if held is None:
        held = _Request(origin=origin, path=path, decided="approved")
        _requests[held.id] = held
    held.holder = holder
    left = next((r for r in _requests.values() if r.origin == origin and r.status == "open"), None)
    if left is not None:  # another program asked here, and is gone
        _end(left, "ended")
        await _keep(left)
    return held


async def _still_its(request: _Request) -> bool:
    """Whether who a request is of still answers there. So does one that stopped, until something else starts: the page
    its tab shows was loaded from it."""
    if request.holder is None or request.holder.there:
        return True
    async with _LOOKING:
        if request.holder.there:
            return True
        if not await asyncio.to_thread(app_ports.port_open, request.holder.port):
            return True
        now = await _who_on(request.origin)
        if now is None or now.who != request.holder.who:
            return False
        request.holder = now
        return True


async def key_holds(key: str) -> bool:
    """Whether the key of a page that was let in still speaks for it. Its address carries the key, so a program that
    takes the port over would be handed it by the next reload."""
    request = next((r for r in _requests.values() if r.key == key), None)
    if request is None or await _still_its(request):
        return True
    for other in _requests.values():
        if other.origin == request.origin and other.holder and other.status == "approved":
            _end(other, "ended")
    await _keep(request)
    return False


# ── an ``.html`` file a link names ───────────────────────────────────────


async def open_page(path: str, allow: Optional[Allow]) -> Optional[str]:
    """The key the file at ``path`` runs with: the person allows it now (``allow``), or let its app in before: a folder
    app as it is, a one-file app as this very content. None: ask them, or there is no such file. The key is the page's
    own, so it opens nothing else and can be taken back."""
    page = Path(canonical_posix_path(path))
    content, said = await asyncio.to_thread(_read_page, page)
    if not content:
        return None
    app = await nano.row_of(page, said, make=said is not None or allow == "always")
    if allow == "always" and app is not None:
        await _remember(app, PageAllowedSpec(at=datetime.now(timezone.utc), content=content if app.is_nano else ""))
    elif allow is None:
        yes = record.read(str(app.id)).page_allowed if app is not None else None
        if yes is None or yes.content not in ("", content):
            return None
    context = {"webapp": str(app.typeid)} if app is not None else {"page": str(page)}
    return page_key.mint(PageState(context=context, title=page.name))


def _read_page(page: Path):
    """The file's digest and what it says of itself, of one read; empty for a file that is not there. A page whose
    manifest has a mistake says nothing."""
    try:
        content = page.read_bytes()
    except OSError:
        return "", None
    try:
        return nano.digest(content), nano.read_nano_app(content.decode("utf-8", errors="replace"))
    except ValueError:
        return nano.digest(content), None


async def follow_content(app: "WebApp", before: str, after: str) -> None:
    """Flowpad itself changed the app's file (its icon): a yes to what it was is one to what it is."""
    yes = record.read(str(app.id)).page_allowed
    if yes is not None and yes.content == before:
        await _remember(app, yes.model_copy(update={"content": after}))


# ── the request's message ────────────────────────────────────────────────


async def _open(origin: str, path: str, holder: Optional[_Holder]) -> _Request:
    if len(_requests) >= _MAX_KEPT:
        _requests.pop(next((r.id for r in _requests.values() if r.status not in ("open", "approved")), ""), None)
    request = _Request(origin=origin, path=path)
    _requests[request.id] = request  # before the message is written, so a second tab joins it meanwhile
    try:
        request.holder = holder or await _who_on(origin)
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
        request.times = message.value.times + 1
        message.value = _page(request.origin)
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
            "value": _page(request.origin),
        },
        conv.id,
        someone_typeid=someone,
    )
    return conv.id, message.id


async def _message_of(conversation_id: str, origin: str):
    """The message of a page, or None. Found by who asked: a page has one."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    messages = await FlowMessage.sent_in(conversation_id)
    return next((m for m in messages if isinstance(m.value, PageAccessRequest) and m.value.origin == origin), None)


async def _keep(request: _Request) -> None:
    """Write where the page of an answered request stands now on its message, for whoever has App access open and
    for the history. A message the user deleted stays deleted."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    message = await FlowMessage.get_by_id(request.message[1]) if request.message else None
    if message is not None:
        message.value = _page(request.origin)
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
    "ASK_PATH", "Allow", "Decision", "WAIT_PATH", "ask", "asking_origin", "decide", "follow_content", "key_holds",
    "may_decide", "needs_no_key", "open_page", "pages", "title_of", "wait",
]
