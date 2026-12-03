"""`flow browser ...` — the browsers a session can be given, as the footer menu lists them.

The list an agent reads here is the one a person sees: both come from the project's
``browser-status`` action, so neither can show a browser the other does not.

    flow browser list                       every browser on this machine: its id, name and how it is reached
    flow browser show                       the browser this session has, and what decided it
    flow browser select <browser>           give this session a browser (applies at its next launch)
    flow browser default <browser>          set the project's default on this computer
    flow browser error <browser> <message>  report a failing browser; then stop and ask the user
    flow browser verify                     the page that tells which browser a tab is really in

A browser is named by its id (``chrome:Profile 1``). Each has ``transports``, the ways it is
reached, the best first; a transport's ``status`` is one word: ``live``, ``idle``, ``failed``
(with ``error``), ``needs_setup`` (with ``needs``) or ``unsupported`` (not for this worker).

Error contract (parsed by the agent — keep stable):

    exit 0 — success, JSON written to stdout
    exit 2 — invalid arguments / no project or session to ask / a browser the server refused
    exit 5 — connection error (server unreachable)
"""

from __future__ import annotations

import os
from typing import NoReturn, Optional

import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import (
    EXIT_INVALID_ARG,
    current_process_id,
    discover_port,
    fail,
    get_graph_json,
    graph_url,
    ok,
    post_graph_json,
    project_for_path,
    server_error,
)

browser_app = typer.Typer(
    name="browser",
    help="The browsers a session can be given — the same list the footer's browser menu shows.",
    add_completion=False,
    no_args_is_help=True,
)

ProcessOpt = Annotated[
    Optional[str],
    typer.Option("--process", "-p", help="Target AgenticProcess id (defaults to the calling process)."),
]


def _target(process: Optional[str]) -> tuple[int, str, str]:
    """``(port, project id, process id)`` for the session named or the calling one; a command run
    outside a session answers for the working directory's project, with no process."""
    port = discover_port()
    process_id = (process or current_process_id() or "").strip().removeprefix("agentic_process-")
    project_id = None
    if process_id:
        row = get_graph_json(graph_url(port, f"agentic_process/{process_id}"), on_error=server_error) or {}
        project_id = row.get("project_id") if isinstance(row, dict) else None
    if not project_id:
        project_id = project_for_path(port, os.getcwd(), create=False)
    if not project_id:
        fail(EXIT_INVALID_ARG, "NO_PROJECT", "Run inside a session or a project folder, or pass --process")
    return port, project_id, process_id


def _refused(status_code: int, body: dict) -> NoReturn:
    """A 4xx is the caller's argument (an unknown browser, no such session); anything else the server's."""
    if 400 <= status_code < 500:
        fail(EXIT_INVALID_ARG, "REFUSED", str(body.get("message") or f"HTTP {status_code}"))
    server_error(status_code, body)


def _status(process: Optional[str]) -> dict:
    port, project_id, process_id = _target(process)
    params = {"process_id": process_id} if process_id else None
    return get_graph_json(graph_url(port, f"project/{project_id}/browser-status"), params=params, on_error=server_error) or {}


def _do(process: Optional[str], action: str, payload: dict, *, needs_session: bool = False) -> None:
    port, project_id, process_id = _target(process)
    if needs_session and not process_id:
        fail(EXIT_INVALID_ARG, "NO_PROCESS", "Run inside a session or pass --process")
    body = {**payload, "process_id": process_id} if needs_session else payload
    ok(post_graph_json(graph_url(port, f"project/{project_id}/{action}"), body, on_error=_refused))


BrowserArg = Annotated[str, typer.Argument(help="A browser's id (`flow browser list`), or a driver's name.")]


@browser_app.command("list", help="Print every browser on this machine as JSON: id, name, transports (kind, status, error), created, last_used.")
def list_browsers(process: ProcessOpt = None) -> None:
    ok({"browsers": [b for b in _status(process).get("browsers") or [] if not b.get("hidden")]})


@browser_app.command("show", help="Print the browser this session has as JSON: its id and driver, what decided it, and its last call.")
def show_browser(process: ProcessOpt = None) -> None:
    status = _status(process)
    mine = status.get("effective_browser") or ""
    ok({
        "id": mine,
        "driver": status.get("effective") or "",
        "source": status.get("source") or "",
        "requested": status.get("requested") or "",
        "browser": next((b for b in status.get("browsers") or [] if b.get("id") == mine), None),
        "last_use": status.get("last_use"),
    })


@browser_app.command("select", help="Give THIS session a browser (from `flow browser list`); it applies at the session's next launch. \"\" gives the choice back to the project.")
def select_browser(browser: BrowserArg, process: ProcessOpt = None) -> None:
    _do(process, "select-browser", {"browser": browser}, needs_session=True)


@browser_app.command("default", help="Set the project's default browser on this computer; \"\" goes back to what the project recommends. Sessions that already chose keep theirs.")
def default_browser(browser: BrowserArg, process: ProcessOpt = None) -> None:
    _do(process, "set-browser", {"browser": browser})


@browser_app.command("error", help="Report that a browser is failing: the message shows on its row. Then stop and ask the user what to do.")
def browser_error(
    browser: Annotated[str, typer.Argument(help="The failing browser's id (`flow browser show`).")],
    message: Annotated[str, typer.Argument(help="What failed, in one sentence; \"\" clears the report.")],
    process: ProcessOpt = None,
) -> None:
    _do(process, "browser-error", {"browser": browser, "message": message})


@browser_app.command("verify", help="Print this session's browser id and the page that tells which browser a tab is in: open `whoami_url` in your own tab; its `browser_id` must equal `expected`, else run `flow browser error`.")
def verify_browser(process: ProcessOpt = None) -> None:
    from flow_sdk.cli.auth.cloud_urls import wrap_url_auth_gate  # noqa: PLC0415
    from flow_sdk.core.browser_drivers import SETUP_PATH  # noqa: PLC0415

    base = f"http://127.0.0.1:{discover_port()}"
    status = _status(process)
    ok({"expected": status.get("effective_browser") or "", "whoami_url": wrap_url_auth_gate(f"{base}{SETUP_PATH}/whoami", base)})
