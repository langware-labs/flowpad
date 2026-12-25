"""`flow browser ...` — the browsers a session can be given, as the footer menu lists them.

The list an agent reads here is the one a person sees: both come from the project's
``browser-status`` action, so neither can show a browser the other does not.

    flow browser list                       every browser on this machine: its id, name and state
    flow browser create <name>              make a browser of Flowpad's own, with an empty profile of its own
    flow browser rename <browser> <name>    what a browser is called on this computer
    flow browser delete <browser> --yes     delete a browser made here, with its profile and sign-ins
    flow browser show                       the browser this session has, and who decided it
    flow browser use <browser>              select the browser this computer's sessions use
    flow browser select <browser|none>      the user's order for this session (its tab's page moves now, its tools at its next launch)
    flow browser setup [<browser>]          open a browser so the user can set it up (name it)
    flow browser error <browser> <message>  report a failing browser; then stop and ask the user
    flow browser control [on|off]           browser control on this computer: off, sessions get no browser
    flow browser front                      bring this session's browser, on its tab, in front of the user
    flow browser verify                     the page that tells which browser a tab is really in
    flow browser window <change>            Flowpad's internal browser window: start | status | front | stop

A browser is named by its id (``chrome:Profile 1``). Its ``state`` is one word:
``setup_required`` (with ``needs``: ``name``, ``extension`` or ``app``), ``ready``,
``connected`` or ``failing`` (with ``error``).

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


def _status(process: Optional[str], target: Optional[tuple[int, str, str]] = None) -> dict:
    port, project_id, process_id = target or _target(process)
    params = {"process_id": process_id} if process_id else None
    return get_graph_json(graph_url(port, f"project/{project_id}/browser-status"), params=params, on_error=server_error) or {}


def _do(process: Optional[str], action: str, payload: dict, *, needs_session: bool = False) -> None:
    port, project_id, process_id = _target(process)
    if needs_session and not process_id:
        fail(EXIT_INVALID_ARG, "NO_PROCESS", "Run inside a session or pass --process")
    body = {**payload, "process_id": process_id} if needs_session else payload
    ok(post_graph_json(graph_url(port, f"project/{project_id}/{action}"), body, on_error=_refused))


BrowserArg = Annotated[str, typer.Argument(help="A browser's id (`flow browser list`).")]


@browser_app.command("list", help="Print every browser on this machine as JSON: id, name, state (needs, error), created, last_used.")
def list_browsers(process: ProcessOpt = None) -> None:
    ok({"browsers": [b for b in _status(process).get("browsers") or [] if not b.get("hidden")]})


@browser_app.command("create", help="Make a browser of Flowpad's own, with an empty profile of its own (no sign-ins; the ones made there are kept). It is not opened and not selected. Prints it as JSON.")
def create_browser(
    name: Annotated[str, typer.Argument(help="What to call it.")],
    app: Annotated[str, typer.Option("--app", help="The browser app it runs (chrome, edge, brave...); none: the one Flowpad's own browser runs.")] = "",
    process: ProcessOpt = None,
) -> None:
    _do(process, "browser-create", {"name": name, "app": app})


@browser_app.command("rename", help="What a browser is called on this computer; its id never changes. Naming a browser of the user's own is what sets it up.")
def rename_browser(browser: BrowserArg, name: Annotated[str, typer.Argument(help="Its new name.")], process: ProcessOpt = None) -> None:
    _do(process, "browser-name", {"browser": browser, "name": name})


@browser_app.command("delete", help="Delete a browser made with `flow browser create`: it is closed, and its profile with the sign-ins in it is gone for good. Only when the user asked for it.")
def delete_browser(
    browser: BrowserArg,
    yes: Annotated[bool, typer.Option("--yes", help="Required: this cannot be undone.")] = False,
    process: ProcessOpt = None,
) -> None:
    if not yes:
        fail(EXIT_INVALID_ARG, "CONFIRM", f"This deletes {browser} and every sign-in in its profile, for good: add --yes")
    _do(process, "browser-delete", {"browser": browser})


@browser_app.command("show", help="Print the browser this session has as JSON: its id and driver, who decided it (user, launch, tab, selected) or why it has none, and its last call.")
def show_browser(process: ProcessOpt = None) -> None:
    status = _status(process)
    mine = status.get("session") or {}
    ok({
        "id": mine.get("browser") or "",
        "driver": mine.get("kind") or "",
        "source": mine.get("source") or "none",
        "reason": mine.get("reason") or "",
        "asked": mine.get("asked") or "",
        "selected": status.get("selected") or "",
        "control": status.get("control", True),
        "browser": next((b for b in status.get("browsers") or [] if b.get("id") == mine.get("browser")), None),
        "last_use": status.get("last_use"),
    })


@browser_app.command("select", help="The user's order for THIS session: the browser it uses (from `flow browser list`); it applies at the session's next launch, and its tab's page opens there now. \"none\" removes the session's browser; \"\" gives the choice back to the selected one.")
def select_browser(browser: BrowserArg, process: ProcessOpt = None) -> None:
    _do(process, "select-browser", {"browser": browser}, needs_session=True)


@browser_app.command("use", help="Select the browser this computer's sessions use (from `flow browser list`); \"\" selects none. Sessions that already launched keep theirs.")
def use_browser(browser: BrowserArg, process: ProcessOpt = None) -> None:
    _do(process, "set-browser", {"browser": browser})


@browser_app.command("control", help="Browser control on this computer: on | off; with no argument, print it. Off: a session nobody gave a browser gets none and is told nothing about browsers. Sessions that already launched keep theirs.")
def control_browser(
    change: Annotated[str, typer.Argument(help="on | off; empty prints what it is now.")] = "",
    process: ProcessOpt = None,
) -> None:
    if not change:
        ok({"control": _status(process).get("control", True)})
        return
    if change not in ("on", "off"):
        fail(EXIT_INVALID_ARG, "REFUSED", "on or off")
    _do(process, "browser-control", {"on": change == "on"})


@browser_app.command("front", help="Bring this session's browser in front of the user, on the session's tab when it has one. Use it to hand the user a page you opened (a sign-in).")
def front_browser(process: ProcessOpt = None) -> None:
    _do(process, "browser-open", {"front": True}, needs_session=True)


@browser_app.command("setup", help="Open a browser on its setup page so the user can name it; naming the first one selects it. With no id: the browser used last that is not set up yet.")
def setup_browser(
    browser: Annotated[str, typer.Argument(help="The browser's id (`flow browser list`); empty: the one used last that is not set up.")] = "",
    process: ProcessOpt = None,
) -> None:
    if not browser:
        waiting = [b for b in _status(process).get("browsers") or [] if b.get("needs") == "name" and not b.get("hidden")]
        if not waiting:
            fail(EXIT_INVALID_ARG, "NOTHING_TO_SET_UP", "Every browser here is set up: select one with `flow browser use <id>`")
        browser = max(waiting, key=lambda b: b.get("last_used") or "")["id"]
    _do(process, "browser-open", {"browser": browser, "setup": True})


@browser_app.command("window", help="Flowpad's internal browser window, the one entry point to it: start | status | front | stop. Prints {up, pid, port, browser, was_up}. It runs only when it is named: no session gets it by default.")
def internal_window(change: Annotated[str, typer.Argument(help="start (reuse it or launch it) | status | front (bring it up for the user) | stop")]) -> None:
    from flow_sdk.core import agent_browser  # noqa: PLC0415

    if change not in ("start", "status", "front", "stop"):
        fail(EXIT_INVALID_ARG, "BAD_CHANGE", "change must be start, status, front or stop")
    was_up = agent_browser.status().up
    try:
        if change == "start":
            agent_browser.ensure_running()
        elif change == "front":
            agent_browser.show_window()
        elif change == "stop":
            agent_browser.stop()
    except agent_browser.AgentBrowserError as exc:
        code, _, detail = str(exc).partition(": ")
        fail(EXIT_INVALID_ARG, code if detail else "WINDOW_FAILED", detail or code)
    # ``was_up``: the window was already running before this change.
    ok({**agent_browser.status().model_dump(), "was_up": was_up})


@browser_app.command("error", help="Report that a browser is failing: the message shows on its row. Then stop and ask the user what to do.")
def browser_error(
    browser: Annotated[str, typer.Argument(help="The failing browser's id (`flow browser show`).")],
    message: Annotated[str, typer.Argument(help="What failed, in one sentence; \"\" clears the report.")],
    process: ProcessOpt = None,
) -> None:
    _do(process, "browser-error", {"browser": browser, "message": message})


@browser_app.command("verify", help="Print this session's browser id and the page that tells which browser a tab is in: open `whoami_url` in your own tab. It answers `match`; a mismatch is reported on the browser's row for you.")
def verify_browser(process: ProcessOpt = None) -> None:
    from flow_sdk.core.browser_drivers import SETUP_PATH  # noqa: PLC0415

    target = _target(process)
    port, _, process_id = target
    base = f"http://127.0.0.1:{port}"
    query = f"?process={process_id}" if process_id else ""
    expected = (_status(process, target).get("session") or {}).get("browser") or ""
    # Opened directly, the page passes the local gate as it is: no token in a link an agent is handed.
    ok({"expected": expected, "whoami_url": f"{base}{SETUP_PATH}/whoami{query}"})
