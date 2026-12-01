"""The terminal link menu's "Open in ▸ browser / profile" — over ``flow_sdk.core.browser_profiles``.

Only meaningful when this backend runs on the user's own machine: a sandbox or
agent box (``get_assigned_runtime()`` set) would list and launch browsers on a
machine nobody is looking at, so both verbs refuse there with ``NOT_LOCAL``.
Refusals are HTTP errors carrying the envelope (``error_code`` + the sentence),
so ``apiClient`` rejects and the menu toasts the backend's reason. Plain ``def`` handlers — discovery reads files and may touch the registry, so
FastAPI runs them in its threadpool.
"""

from __future__ import annotations

import json
from html import escape
from typing import Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse

from flow_sdk.core.browser_command import grammar_of, with_browser
from flow_sdk.core.browser_drivers import SETUP_PATH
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
from flow_sdk.schema.data_spec.spec import DataSpec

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


def _browser_cookie(request: Request) -> str:
    """Per port, like the cookie gate's: cookies ignore the port, so one name would let two local
    instances read each other's mark."""
    return f"{_COOKIE_PREFIX}{request.url.port or 0}"


class BrowserNameRequest(DataSpec):
    """``POST /api/v1/browser-setup/name`` — the setup page's save (the project's ``browser-name``
    needs a project, which a page opened in a bare browser does not have)."""

    browser: str
    name: str


@router.get(f"{SETUP_PATH}/whoami")
def browser_whoami(request: Request):
    """Which browser this is: the id its setup page left in a cookie, None when it was never set
    up here (or the cookie was cleared). An agent opens this in its own tab to know its browser."""
    from flow_sdk.core.browser_drivers import name_of  # noqa: PLC0415

    browser = browser_id_of(request.cookies.get(_browser_cookie(request), "")) or None
    return ApiSuccessResponse(data={"browser_id": browser, "name": name_of(browser) if browser else None})


@router.post(f"{SETUP_PATH}/name")
async def browser_setup_name(req: BrowserNameRequest):
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    answer = await Project.name_browser(req.browser, req.name)
    if isinstance(answer, ApiFailResponse):  # an entity action's refusal; a plain route sets the status itself
        return JSONResponse(content=answer.model_dump(mode="json"), status_code=answer.status_code)
    return answer


@router.get(SETUP_PATH, response_class=HTMLResponse)
def browser_setup_page(request: Request, browser: str = Query("")):
    """The page Set up opens inside the browser being set up: it names it, and its cookie marks
    this profile with the browser's id so ``whoami`` can tell it apart later."""
    from flow_sdk import browsers  # noqa: PLC0415

    wanted = browsers.browser_id_of(browser)
    row = browsers.get_browser(wanted) if wanted else None
    if row is None:
        return HTMLResponse(_page("Unknown browser", f"<p>{escape(browser)!s} is not a browser on this computer.</p>"), status_code=404)
    body = f"""<p class="muted">{escape(row.id)}</p>
<form id="f"><input id="n" name="name" value="{escape(row.name or '')}" placeholder="Name this browser" autofocus required>
<button>Save</button></form><p id="s" class="muted"></p>
<script>
document.getElementById('f').onsubmit = async (e) => {{
  e.preventDefault();
  const r = await fetch('{SETUP_PATH}/name', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{browser: {json.dumps(row.id)}, name: document.getElementById('n').value}})}});
  const j = await r.json();
  document.getElementById('s').textContent = r.ok ? 'Saved. You can close this tab.' : (j.message || 'Not saved');
}};
</script>"""
    response = HTMLResponse(_page("Set up this browser", body), headers={"Cache-Control": "no-store"})
    response.set_cookie(_browser_cookie(request), row.id, max_age=_COOKIE_MAX_AGE, path="/", httponly=True, samesite="lax")
    return response


def _page(title: str, body: str) -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{escape(title)}</title><style>
:root{{--bg:#fff;--fg:#111;--muted:#666;--line:#ccc}}
@media (prefers-color-scheme: dark){{:root{{--bg:#111;--fg:#eee;--muted:#999;--line:#444}}}}
body{{background:var(--bg);color:var(--fg);font:15px system-ui;max-width:28rem;margin:4rem auto;padding:0 1rem}}
.muted{{color:var(--muted)}} input,button{{font:inherit;padding:.4rem .6rem;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}}
</style></head><body><h2>{escape(title)}</h2>{body}</body></html>"""
