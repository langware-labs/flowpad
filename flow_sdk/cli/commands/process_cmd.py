"""`flow process ...` CLI subgroup — lifecycle control for AgenticProcess.

``flow process restart [--process <id>]``

Restart an agentic-process session (the Claude/Codex worker + its PTY),
preserving the conversation session so the resumed worker continues where it
left off. The headline use case is *self-restart from inside a session* — e.g.
after installing an MCP server the agent runs ``flow process restart`` so the
new MCP config is loaded into a fresh worker. ``--process`` defaults to the
current process via ``FLOWPAD_EXECUTION_SCOPE``.

The command targets the backend ``self-restart`` action, which schedules the
restart on the server and returns immediately. That detachment matters: this
CLI process is a child of the worker the restart kills, so an inline restart
would sever the request mid-flight. Because the server owns the work, the
restart completes regardless, and the frontend terminal re-attaches to the new
PTY via the ``worker.restarted`` entity event the action emits.

``flow process start "<prompt>"``

Run one headless turn IN THIS PROCESS and stream what the agent writes: no
server, no login. Funding is whatever the box resolves — on a machine that has
never signed in to anything, a PUBLIC hub endpoint bound with
``flow llm user use <endpoint-id>``. The process id goes to stderr, the
agent's messages to stdout (whole messages: a transcript records messages, not
tokens), and the exit code is the turn's ``ExitCode``. With no ``--worker``
the selected harness runs when its CLI is installed, else the builtin
``deepagents`` worker, which ships with the wheel — so a box with only
flow_sdk installed answers with no flags at all.

``flow process open "<prompt>" [--title <title>] [--workdir <folder>]``

Open a NEW interactive session the user can see: its own tab beside the calling session's, with
the prompt already running in it. ``start`` is the headless twin, which opens no tab.

``flow process schedule "<prompt>" --name "<short name>" --at <ISO time> | --in <2h>``

Set a one-time callback into THIS session: at that time the session is started if it is stopped
and, once idle, receives the prompt. ``--name`` is what the Automations list calls it (default: the
start of the prompt). ``flow process schedules`` lists the ones still waiting;
``flow process unschedule <id>`` removes one.

``flow process recap [--process <id>] [--json]``

Where a session stands — one line — and up to three suggested next steps, written by a
small fast model from the end of the session's transcript (any worker).

``flow process`` is the home for future lifecycle siblings (``stop``,
``status``).
"""

from __future__ import annotations

import logging
from typing import Optional

import requests
import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import (
    EXIT_CONNECTION_ERROR,
    EXIT_INVALID_ARG,
    current_process_id,
    quiet_logs,
    run_async,
    safe_echo,
)
from flow_sdk.cli.commands._common import (
    _graph_json as _delete_graph_json,
)
from flow_sdk.cli.commands._common import (
    bad_response_message as _bad_response_message,
)
from flow_sdk.cli.commands._common import (
    caller_abs_path as _caller_abs_path,
)
from flow_sdk.cli.commands._common import (
    discover_port as _discover_port,
)
from flow_sdk.cli.commands._common import (
    fail as _fail,
)
from flow_sdk.cli.commands._common import (
    get_graph_json as _get_graph_json,
)
from flow_sdk.cli.commands._common import (
    graph_url as _graph_url,
)
from flow_sdk.cli.commands._common import (
    local_post as _local_post,
)
from flow_sdk.cli.commands._common import (
    ok as _ok,
)
from flow_sdk.cli.commands._common import (
    post_graph_json as _post_graph_json,
)
from flow_sdk.cli.commands._common import (
    resolve_process_id as _resolve_process_id,
)
from flow_sdk.core.headless_turn import HeadlessTurnRequest, headless_turn

process_app = typer.Typer(
    name="process",
    help="Lifecycle control for AgenticProcess sessions (restart, …).",
    add_completion=False,
    no_args_is_help=True,
)

EXIT_ACTION_FAILED = 7


@process_app.command(
    "restart",
    help=(
        "Restart an agentic-process session (kills the worker + PTY, then "
        "re-spawns it, resuming the same session). Defaults to the current "
        "process (FLOWPAD_EXECUTION_SCOPE). Run this after installing an MCP "
        "server so the new config is picked up. The restart is scheduled "
        "server-side and returns immediately; this command (and the worker it "
        "runs in) is then replaced."
    ),
)
def restart_process(
    process: Annotated[
        Optional[str],
        typer.Option(
            "--process",
            "-p",
            help="AgenticProcess id or TypeId. Defaults to FLOWPAD_EXECUTION_SCOPE.",
        ),
    ] = None,
) -> None:
    process_id = _resolve_process_id(process)
    port = _discover_port()
    url = f"http://127.0.0.1:{port}/api/v1/graph/agentic_process/{process_id}/self-restart"

    try:
        resp = _local_post(url, json={}, timeout=15)
    except requests.exceptions.RequestException as e:
        _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Cannot reach Flowpad server at {url}: {e}")
        return
    try:
        body = resp.json()
    except ValueError:
        _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", _bad_response_message(resp))
        return

    if resp.status_code != 200 or body.get("status") != "SUCCESS":
        _fail(
            EXIT_ACTION_FAILED,
            str(body.get("error_code") or "ACTION_FAILED"),
            str(body.get("message") or body.get("error") or f"HTTP {resp.status_code}"),
        )
        return

    data = body.get("data") or {}
    _ok(
        {
            "process_id": process_id,
            "scheduled": bool(data.get("scheduled", True)),
            "note": "Restart scheduled. If this is a self-restart, the session is being replaced now.",
            **{k: v for k, v in data.items() if k != "scheduled"},
        }
    )


def _worker_type(name: Optional[str]) -> Optional[str]:
    """The worker type of the harness a person named (``claude`` -> ``claude_code``); None when none was named."""
    from flow_sdk.flowpad_types.vendors import vendor_or_none  # noqa: PLC0415

    if not name:
        return None
    vendor = vendor_or_none(name)
    if vendor is None:
        _fail(EXIT_INVALID_ARG, "UNKNOWN_WORKER", f"No worker named {name!r}.")
    return vendor.worker_type


@process_app.command(
    "start",
    help=(
        "Run one headless turn and stream the agent's messages. Runs inside the instance's backend "
        "when one is up, else here with no server. Funded by whatever this box resolves — e.g. a "
        "public hub endpoint bound with `flow llm user use <endpoint-id>`. Exit code is the turn's "
        "(0 = answered)."
    ),
)
def start_process(
    prompt: Annotated[str, typer.Argument(help="What to ask the agent.")],
    worker: Annotated[
        Optional[str],
        typer.Option(
            "--worker",
            "-w",
            help="Harness to run (claude, codex, deepagents, …). Default: the selected one if installed, else deepagents.",
        ),
    ] = None,
    model: Annotated[
        Optional[str], typer.Option("--model", "-m", help="Model slug. Default: what the funding source resolves.")
    ] = None,
    workdir: Annotated[
        Optional[str], typer.Option("--workdir", help="Where the agent works. Default: a fresh temp directory.")
    ] = None,
    llm: Annotated[
        Optional[str],
        typer.Option(
            "--llm",
            help="Source that funds this run only: a `flow llm list` number, endpoint id or name prefix. "
            "Pins the process, never the box default.",
        ),
    ] = None,
) -> None:
    worker_type = _worker_type(worker)
    endpoint_typeid = None
    if llm:
        from flow_sdk.cli.commands.llm_cmd import _pick, _rows, _status  # noqa: PLC0415

        endpoint_typeid = _pick(_rows(_status()), llm).typeid
    port = _discover_port(required=False)
    request = HeadlessTurnRequest(prompt=prompt, worker=worker_type, model=model, workdir=workdir, llm=endpoint_typeid)
    if port is not None:
        raise typer.Exit(_run_on_server(port, request))
    # ERROR too: a turn that fails says why through its own verdict, so the log would only repeat it.
    quiet_logs(logging.ERROR)
    raise typer.Exit(run_async(_run_start(request)))


@process_app.command(
    "open",
    help=(
        "Open a new session in its own tab beside this one, with PROMPT as its first turn, and return at once "
        "(the session keeps running; the user can follow it and type in it). One call per session. "
        "`start` is the headless form: no tab."
    ),
)
def open_process(
    prompt: Annotated[str, typer.Argument(help="The new session's first prompt. It knows nothing of this session.")],
    title: Annotated[Optional[str], typer.Option("--title", "-t", help="The tab's title.")] = None,
    worker: Annotated[
        Optional[str],
        typer.Option("--worker", "-w", help="Harness to run (claude, codex, …). Default: the selected one."),
    ] = None,
    workdir: Annotated[
        Optional[str], typer.Option("--workdir", help="Where the session works. Default: the current folder.")
    ] = None,
    process: Annotated[
        Optional[str],
        typer.Option("--process", "-p", help="Open the tab beside this session. Default: the current one."),
    ] = None,
) -> None:
    if not prompt.strip():
        _fail(EXIT_INVALID_ARG, "EMPTY_PROMPT", "Give the new session a prompt.")
    worker_type = _worker_type(worker)
    beside = _resolve_process_id(process)
    port = _discover_port()
    context = {"workdir": _caller_abs_path(workdir or "."), **({"worker_type": worker_type} if worker_type else {})}
    created = _post_graph_json(
        _graph_url(port, "compute_node/@local/createProcess"),
        {"context": context, "visible": True, "pty_mode": True, "launch_prompt": prompt, "title": title or ""},
        timeout=60,
        on_error=_action_failed,
    )
    typeid = f"agentic_process-{created['id']}"

    def _not_shown(status_code: int, body: dict) -> None:
        # It IS running: name it, so the caller shows it again instead of opening a second one.
        _fail(
            EXIT_ACTION_FAILED,
            "TAB_NOT_SHOWN",
            f"{typeid} is running but its tab did not open ({body.get('message') or f'HTTP {status_code}'}). "
            f"Run: flow show view shell/{typeid}",
        )

    shown = _post_graph_json(
        _graph_url(port, f"agentic_process/{beside}/show"), {"view": f"shell/{typeid}", "trigger": "process_open"}, on_error=_not_shown
    )
    _ok({"process_id": typeid, "delivered": bool(shown.get("delivered")), "detail": shown.get("detail") or ""})


_IN_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _run_time(at: Optional[str], in_: Optional[str]) -> str:
    """``--at`` / ``--in`` as one ISO time with its offset (a bare ``--at`` is this machine's local time)."""
    from datetime import datetime, timedelta  # noqa: PLC0415

    if bool(at) == bool(in_):
        _fail(EXIT_INVALID_ARG, "BAD_TIME", "Give exactly one of --at <ISO time> or --in <30m|2h|3d>.")
    try:
        if in_:
            when = datetime.now().astimezone() + timedelta(seconds=float(in_[:-1]) * _IN_UNITS[in_[-1].lower()])
        else:
            when = datetime.fromisoformat(at).astimezone()
    except (ValueError, KeyError, IndexError):
        _fail(
            EXIT_INVALID_ARG, "BAD_TIME", f"Cannot read the time {at or in_!r}. Use --at 2026-01-31T09:00 or --in 2h."
        )
    return when.isoformat(timespec="seconds")


def _action_failed(status_code: int, body: dict) -> None:
    _fail(
        EXIT_ACTION_FAILED,
        str(body.get("error_code") or "ACTION_FAILED"),
        str(body.get("message") or body.get("error") or f"HTTP {status_code}"),
    )


def _seconds(value: str, flag: str) -> float:
    try:
        return float(value[:-1]) * _IN_UNITS[value[-1].lower()]
    except (ValueError, KeyError, IndexError):
        _fail(EXIT_INVALID_ARG, "BAD_TIME", f"Cannot read {flag} {value!r}. Use 30s, 10m, 2h or 3d.")
        raise


@process_app.command(
    "schedule",
    help=(
        "Set a callback into this session: once (--at / --in), or repeating (--every 10m, ending after --times N "
        "runs or at --for 8h / --until <ISO>; default --for 1d). Each time, the session is started if stopped and, "
        "once idle, receives PROMPT. A repeating one is ONE automation that counts its runs and ends by itself — "
        "never schedule it again from inside a callback. Write PROMPT so it stands on its own."
    ),
)
def schedule_prompt(
    prompt: Annotated[str, typer.Argument(help="What the session should do or check at that time.")],
    at: Annotated[
        Optional[str], typer.Option("--at", help="When, ISO: 2026-01-31T09:00 (local time unless it has an offset).")
    ] = None,
    in_: Annotated[Optional[str], typer.Option("--in", help="How long from now: 30m, 2h, 3d.")] = None,
    every: Annotated[Optional[str], typer.Option("--every", help="Repeat every 30s, 10m, 2h, 1d.")] = None,
    times: Annotated[Optional[int], typer.Option("--times", help="With --every: end after this many runs.")] = None,
    for_: Annotated[
        Optional[str], typer.Option("--for", help="With --every: end after this long (8h). Default 1d.")
    ] = None,
    until: Annotated[Optional[str], typer.Option("--until", help="With --every: end at this ISO time.")] = None,
    name: Annotated[
        Optional[str],
        typer.Option("--name", help='What the Automations list calls it: "Deploy check". Default: the start of PROMPT.'),
    ] = None,
    process: Annotated[Optional[str], typer.Option("--process", "-p", help="Defaults to the current session.")] = None,
) -> None:
    from datetime import datetime, timedelta  # noqa: PLC0415

    process_id = _resolve_process_id(process)
    action = {"action_type": "prompt_process", "target_type_id": f"agentic_process-{process_id}", "prompt": prompt}
    called = " ".join((name or "").split()) or " ".join(prompt.split())
    body: dict = {"name": called[:60], "trigger_type": "schedule", "actions": [action]}
    if every:
        if at or in_:
            _fail(EXIT_INVALID_ARG, "BAD_TIME", "Give --every, or --at / --in — not both.")
        _seconds(every, "--every")
        ends = until or (
            None
            if times and not for_
            else (datetime.now().astimezone() + timedelta(seconds=_seconds(for_ or "1d", "--for"))).isoformat(
                timespec="seconds"
            )
        )
        body.update(sched_trigger_type="interval", expr=every.strip().lower())
        if times:
            body["max_runs"] = times
        if ends:
            body["expires_at"] = datetime.fromisoformat(ends).astimezone().isoformat()
    else:
        if times or for_ or until:
            _fail(EXIT_INVALID_ARG, "BAD_TIME", "--times / --for / --until go with --every.")
        body.update(sched_trigger_type="date", expr=_run_time(at, in_))
    port = _discover_port()
    same = [
        s
        for s in _get_graph_json(
            _graph_url(port, f"agentic_process/{process_id}/scheduled-prompts"), on_error=_action_failed
        )
        or []
        if every and s.get("prompt") == prompt and s.get("every")
    ]
    if same:  # already repeating: the same automation, not a second one
        _ok(
            {
                "trigger_id": same[0]["id"],
                "already_scheduled": True,
                **{k: same[0].get(k) for k in ("every", "runs", "max_runs", "until", "status")},
            }
        )
        return
    data = _post_graph_json(_graph_url(port, "trigger"), body, on_error=_action_failed)
    _ok(
        {
            "trigger_id": data.get("id"),
            "process_id": process_id,
            **({"every": every, "max_runs": times, "until": body.get("expires_at")} if every else {"at": body["expr"]}),
        }
    )


@process_app.command("schedules", help="The callbacks this session has waiting or repeating: status, runs, next, end.")
def list_scheduled(
    process: Annotated[Optional[str], typer.Option("--process", "-p", help="Defaults to the current session.")] = None,
) -> None:
    process_id = _resolve_process_id(process)
    url = _graph_url(_discover_port(), f"agentic_process/{process_id}/scheduled-prompts")
    _ok({"process_id": process_id, "scheduled": _get_graph_json(url, on_error=_action_failed)})


@process_app.command("recap", help="Where a session stands, and up to 3 suggested next steps.")
def recap(
    process: Annotated[Optional[str], typer.Option("--process", "-p", help="Defaults to the current session.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the session.recap value as JSON.")] = False,
) -> None:
    process_id = _resolve_process_id(process)
    url = _graph_url(_discover_port(), f"agentic_process/{process_id}/recap")
    value = _get_graph_json(url, on_error=_action_failed)
    if as_json:
        _ok(value)
        return
    typer.echo(value["summary"])
    for number, step in enumerate(value.get("suggestions") or [], start=1):
        typer.echo(f"{number}. {step['label']} — {step['description']}")


@process_app.command("tab", help="The session's browser tab: give it one (an id, or --new [URL]), take it away (--none), or list its browser's tabs (no argument).")
def process_tab(
    tab: Annotated[Optional[str], typer.Argument(help="A browser_tab id.")] = None,
    new: Annotated[Optional[str], typer.Option("--new", help="Open a new tab (on this URL; \"\" for blank) and give it.")] = None,
    none: Annotated[bool, typer.Option("--none", help="Take the session's tab away.")] = False,
    process: Annotated[Optional[str], typer.Option("--process", "-p", help="Defaults to the current session.")] = None,
) -> None:
    process_id = _resolve_process_id(process)
    port = _discover_port()
    if tab is None and new is None and not none:
        _ok(_get_graph_json(_graph_url(port, f"agentic_process/{process_id}/browser-tabs"), on_error=_action_failed))
        return
    body = {} if none else {"new": new} if new is not None else {"tab": tab}
    data = _post_graph_json(_graph_url(port, f"agentic_process/{process_id}/use-tab"), body, on_error=_action_failed)
    _ok({"process_id": process_id, **(data or {})})


@process_app.command("unschedule", help="End a callback now (its runs stay in Automations).")
def unschedule_prompt(trigger_id: Annotated[str, typer.Argument(help="The trigger id `schedule` printed.")]) -> None:
    # Named so the backend knows the session ended its own callback (anyone else's cancel is said to it).
    body = {"origin_process": current_process_id() or ""}
    data = _post_graph_json(_graph_url(_discover_port(), f"trigger/{trigger_id}/cancel"), body, on_error=_action_failed)
    _ok({"trigger_id": trigger_id, "status": (data or {}).get("status", "cancelled")})


@process_app.command("delete", help="Delete a session: its row, its transcript and its tabs. Cannot be undone.")
def delete_process(process_id: Annotated[str, typer.Argument(help="The session's id.")]) -> None:
    _delete_graph_json(
        "DELETE", _graph_url(_discover_port(), f"agentic_process/{process_id}"), timeout=60, on_error=_action_failed
    )
    _ok({"deleted": process_id})


class _Printer:
    """Prints a turn's events as ``flow process start`` always has -- the process id and tool steps on
    stderr, the agent's words on stdout -- and keeps the turn's exit code: 1 until a ``done`` arrives."""

    def __init__(self) -> None:
        self.exit_code: int | None = None

    def feed(self, event: dict) -> None:
        kind = event.get("kind")
        if kind == "process":
            safe_echo(f"running agentic process {event.get('id')}…", err=True)
        elif kind == "tool":
            safe_echo(f"· {event.get('name')}", err=True)
        elif kind == "text":
            safe_echo(event.get("text") or "")
        elif kind == "done":
            if event.get("text"):
                safe_echo(event["text"])
            if not event.get("ok"):
                safe_echo(event.get("detail") or "The turn did not finish.", err=True)
            self.exit_code = int(event.get("exit_code") or 0)

    def result(self) -> int:
        if self.exit_code is None:
            safe_echo("The turn ended before it reported a result.", err=True)
            return 1
        return self.exit_code


def _run_on_server(port: int, request: HeadlessTurnRequest) -> int:
    """The turn, run by the live backend (one SQLite writer) and streamed back as NDJSON."""
    import json  # noqa: PLC0415

    url = f"http://127.0.0.1:{port}/api/v1/agentic_process/headless-turn"
    try:
        resp = _local_post(url, json=request.model_dump(), stream=True, timeout=(10, None))
    except requests.exceptions.RequestException as e:
        _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Cannot reach Flowpad server at {url}: {e}")
        return 1
    if resp.status_code != 200:
        _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", _bad_response_message(resp))
        return 1
    printer = _Printer()
    for line in resp.iter_lines(decode_unicode=True):
        if line:
            printer.feed(json.loads(line))
    return printer.result()


async def _run_start(request: HeadlessTurnRequest) -> int:
    """One turn in THIS process (no backend up), printed as it streams."""
    from flow_sdk.migrations.runner import _bootstrap_local  # noqa: PLC0415

    await _bootstrap_local()
    printer = _Printer()
    async for event in headless_turn(request):
        printer.feed(event)
    return printer.result()


# The monitor commands live in their own module and register on ``process_app``; importing it here is what
# adds them to ``flow process``. Last, so everything it imports from this module is already defined.
from flow_sdk.cli.commands import process_monitor_cmd  # noqa: E402, F401
