"""The terminal link menu's "Open in ▸ browser / profile" — over ``flow_sdk.core.browser_profiles``.

Only meaningful when this backend runs on the user's own machine: a sandbox or
agent box (``get_assigned_runtime()`` set) would list and launch browsers on a
machine nobody is looking at, so both verbs refuse there with ``NOT_LOCAL``.
Refusals are HTTP errors carrying the envelope (``error_code`` + the sentence),
so ``apiClient`` rejects and the menu toasts the backend's reason. Plain ``def`` handlers — discovery reads files and may touch the registry, so
FastAPI runs them in its threadpool.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from flow_sdk.schema.data_spec.spec import DataSpec

from flow_sdk.builtin.faas.serve_static import inject_api_origin
from flow_sdk.core.browser_command import grammar_of, with_browser
from flow_sdk.core.browser_drivers import SETUP_PATH, name_of, worker_title
from flow_sdk.core.browser_profiles import (
    BrowserProfileError,
    OpenInProfileRequest,
    ProfileChoice,
    list_browser_profiles,
    open_in_profile,
)
from flow_sdk.instance_settings.runtime import get_assigned_runtime
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.browser_driver_spec import browser_id_of

router = APIRouter()


def _fail(status: int, error_code: str, message: str) -> JSONResponse:
    body = ApiFailResponse(message=message, data={"error_code": error_code}, status_code=status)
    return JSONResponse(content=body.model_dump(mode="json"), status_code=status)


def _not_local() -> JSONResponse | None:
    kind = get_assigned_runtime()
    return None if kind is None else _fail(403, "NOT_LOCAL", f"this backend runs as {kind}, not on your machine")


@router.get("/api/v1/browser-profiles")
def browser_profiles():
    if refused := _not_local():
        return refused
    return ApiSuccessResponse(data=list_browser_profiles())


@router.post("/api/v1/browser-profiles/open")
def browser_profiles_open(req: OpenInProfileRequest):
    if refused := _not_local():
        return refused
    try:
        open_in_profile(req)
    except BrowserProfileError as exc:
        return _fail(400, exc.code, str(exc))
    return ApiSuccessResponse(data={"opened": True})


class BrowserCommandRequest(ProfileChoice):
    """``POST /api/v1/browser-profiles/command`` — ``command`` with ``BROWSER`` set to that profile.

    ``target`` is the shell that will read the line: ``session`` is an agent's shell mode
    (Claude Code runs it in bash, Git Bash on Windows), ``terminal`` a Flowpad terminal
    (the shell ``default_terminal_shell`` names).
    """

    command: str
    target: Literal["session", "terminal"]


@router.post("/api/v1/browser-profiles/command")
def browser_profiles_command(req: BrowserCommandRequest):
    if refused := _not_local():
        return refused
    if req.target == "session":
        grammar = "posix"
    else:
        from flow_sdk.compute.providers.desktop.provider import default_terminal_shell  # noqa: PLC0415

        grammar = grammar_of(default_terminal_shell())
    return ApiSuccessResponse(data={"command": with_browser(req.command, req, grammar)})


# ── browser setup: the page that names a browser and marks it with its id ─────

_COOKIE_PREFIX = "flowpad-browser-"
_COOKIE_MAX_AGE = 400 * 24 * 3600  # the longest a browser keeps a cookie
_SETUP_PAGE = Path(__file__).resolve().parent.parent / "pages" / "browser-setup.html"


def _browser_cookie(request: Request) -> str:
    """Per port, by the cookie gate's own port rule: cookies ignore the port, so one name would let
    two local instances read each other's mark."""
    from flow_sdk.instance_settings.cookie_gate import _request_port  # noqa: PLC0415

    return f"{_COOKIE_PREFIX}{_request_port(request) or 0}"


@lru_cache(maxsize=1)
def _setup_page() -> str:
    """The page with its SDK pointed at this backend, like every page Flowpad serves."""
    return inject_api_origin(_SETUP_PAGE.read_text())


@router.get(f"{SETUP_PATH}/whoami")
async def browser_whoami(request: Request, response: Response, process: str = Query(""), check: str = Query("")):
    """Which browser this is: the id its setup page left in a cookie, None when it was never set
    up here (or the cookie was cleared). A session opens this in its own tab with ``process`` (its
    id): the answer then says whether that is the session's browser (``match``), and the result is
    recorded here — the proof that makes its row ``connected``, or the failure shown on it. Setup's
    round trip opens it with ``check`` (its token): the result goes on that check
    (``core/browser_check.py``)."""
    response.headers["Vary"] = "Cookie"  # each browser gets its own answer
    browser = browser_id_of(request.cookies.get(_browser_cookie(request), "")) or None
    data: dict = {"browser_id": browser, "name": name_of(browser) if browser else None}
    if check:
        from flow_sdk.core import browser_check  # noqa: PLC0415

        data["checked"] = browser_check.answered(check, browser)
    if process and not check:
        from flow_sdk.core import browser_check  # noqa: PLC0415

        # A session that is setup's check turn: its answer is the check's too.
        browser_check.answered_by_process(process, browser)
    if process:
        data.update(await _check_session(process.removeprefix("agentic_process-"), browser))
    return ApiSuccessResponse(data=data)


async def _check_session(process_id: str, browser: str | None) -> dict:
    """Compare the browser a tab is in with the one session ``process_id`` has, and record it."""
    import asyncio  # noqa: PLC0415

    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.instances.model import utc_now_iso  # noqa: PLC0415

    session = await AgenticProcess.get_by_id(process_id)
    if session is None:
        return {"expected": "", "match": False}
    launch = await browser_choice.resolve_for(session)
    before = session.context_data or {}
    match = await asyncio.to_thread(browser_choice.record_check, session, launch, browser, utc_now_iso())
    if session.context_data != before:
        await session.save()
    return {"expected": launch.browser, "match": match}


class BrowserCheckRequest(DataSpec):
    browser: str
    #: The worker type to check with; "" is the first worker that can use the browser.
    worker: str = ""


@router.post(f"{SETUP_PATH}/check")
def browser_check_start(req: BrowserCheckRequest):
    """Start setup's round trip for a browser with one worker (``core/browser_check.py``); the
    setup page polls ``GET`` for its answer."""
    from flow_sdk.core import browser_check  # noqa: PLC0415

    if refused := _not_local():
        return refused
    try:
        return ApiSuccessResponse(data=browser_check.start(browser_id_of(req.browser) or req.browser, req.worker).model_dump(mode="json"))
    except ValueError as exc:
        return _fail(404, "UNKNOWN_BROWSER", str(exc))


@router.get(f"{SETUP_PATH}/check")
def browser_check_status(browser: str = Query(""), worker: str = Query("")):
    """The browser's round trip with ``worker`` as it stands (none: the one started last), with
    what the page shows beside it: its name, where its extension comes from and the workers a
    check can be run with."""
    from flow_sdk import browsers  # noqa: PLC0415
    from flow_sdk.core import browser_check  # noqa: PLC0415

    browser = browser_id_of(browser) or browser
    row = browsers.get_browser(browser)
    if row is None:
        return _fail(404, "UNKNOWN_BROWSER", f"{browser!r} is not a browser on this computer")
    check = browser_check.status(browser, worker)
    return ApiSuccessResponse(data={**check.model_dump(mode="json"), "workers": browser_check.choices(browser),
                                    "name": row.name, "needs": row.needs, "state": row.state, "install_url": row.install_url,
                                    "managed": row.owner == "flowpad",
                                    # Who reaches it: the worker the check runs with.
                                    "via": worker_title(check.worker) or "A worker"})


@router.get(SETUP_PATH)
def browser_setup_page(request: Request, browser: str = Query("")):
    """The page Set up opens inside the browser being set up (``server/pages/browser-setup.html``,
    a plain SDK page that names it). Serving it marks this profile with the browser's id, so
    ``whoami`` can tell it apart later."""
    from flow_sdk import browsers  # noqa: PLC0415

    row = browsers.get_browser(browser) if browser else None
    if row is None:
        return _fail(404, "UNKNOWN_BROWSER", f"{browser!r} is not a browser on this computer")
    response = HTMLResponse(_setup_page(), headers={"Cache-Control": "no-store"})
    response.set_cookie(_browser_cookie(request), row.id, max_age=_COOKIE_MAX_AGE, path="/", httponly=True, samesite="lax")
    return response
