"""Shared plumbing for ``flow`` CLI command modules.

Every ``flow <group>`` command speaks the same parseable envelope (agents
parse these — keep the shapes stable):

* success → stdout ``{"ok": true, ...}``
* failure → stderr ``Error: <msg>`` + ``{"ok": false, "error_code": ..., "error": ...}``
  and a non-zero exit code.

Command modules import these as their private names
(``from ._common import fail as _fail, ...``) so call sites read the same
everywhere; group-specific EXIT_* codes stay in each module as part of its
documented contract.

It also owns the CLI's HTTP transport (``local_get`` / ``local_post``). That is
not an aesthetic grouping: a bare ``requests`` call to the local server is
refused outright on a gated instance, so every command that builds its own is a
command that breaks the moment the gate is armed. One seam, one place that
presents the secret.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import TYPE_CHECKING, Any, AsyncIterator, Awaitable, Callable, Literal, NoReturn, Optional, overload

import typer

if TYPE_CHECKING:
    import requests

EXIT_INVALID_ARG = 2
EXIT_CONNECTION_ERROR = 5
#: Ctrl-C — the shell's own convention (128 + SIGINT), not click's "Aborted!" exit 1.
EXIT_INTERRUPTED = 130


WINDOW_HELP = "How far back: all, 1m (a month), or a number and h, d, w or y (12h, 90d, 2w, 1y)."
_DAY = 86400
_WINDOW_UNITS = {"h": 3600, "d": _DAY, "w": 7 * _DAY, "y": 365 * _DAY}


def parse_time_window(window: str) -> Optional[int]:
    """How far back, in seconds; None = no limit (``all``, ``0``, empty). ``1m`` is a month and the only
    ``m``: elsewhere in the CLI ``30m`` is minutes."""
    key = window.strip().lower()
    if key in ("", "all", "0"):
        return None
    found = re.fullmatch(r"([0-9]+)([hdwy])", "30d" if key == "1m" else key)
    if not found:
        raise ValueError(f"Unknown time window: {window!r}. {WINDOW_HELP}")
    return min(int(found[1]) * _WINDOW_UNITS[found[2]], 100 * _WINDOW_UNITS["y"])  # a century: still a date


def run_async(awaitable: "Awaitable[Any]") -> Any:
    """``asyncio.run`` for a command body; Ctrl-C exits ``EXIT_INTERRUPTED``."""
    try:
        return asyncio.run(awaitable)
    except KeyboardInterrupt:
        raise typer.Exit(EXIT_INTERRUPTED) from None


def quiet_logs(level: int = logging.WARNING) -> None:
    """Silence in-process backend logging at *level* and below, for a command whose stream IS
    its output (an agent's turn): log lines would interleave with it."""
    logging.disable(level)


# Glyph → ASCII fallbacks for consoles whose codepage can't encode the decorative
# characters (Windows cp1252 has no ▸ / ✓, so ``typer.echo`` raises
# UnicodeEncodeError on them). Only consulted when a direct echo fails, so UTF-8
# terminals render the real glyphs unchanged.
_GLYPH_FALLBACKS = {"▸": ">", "✓": "v", "✗": "x", "·": ".", "…": "...", "—": "-", "–": "-"}


def safe_echo(message: str = "", *, nl: bool = True, err: bool = False) -> None:
    """``typer.echo`` that degrades gracefully instead of crashing the run on a
    non-UTF-8 console. The encode error fires before any bytes are written, so the
    ASCII-fallback retry cannot double-print.
    """
    try:
        typer.echo(message, nl=nl, err=err)
    except UnicodeEncodeError:
        safe = "".join(_GLYPH_FALLBACKS.get(c, c) for c in message)
        typer.echo(safe.encode("ascii", "replace").decode("ascii"), nl=nl, err=err)


def fail(exit_code: int, error_code: str, message: str, extra: "dict[str, Any] | None" = None) -> NoReturn:
    """Print a parseable error envelope to stderr and exit with the given code.

    ``extra`` merges structured fields into the envelope — a `remediation` list,
    the project that needs linking, a docs path. An agent should be able to act
    on a refusal without scraping the prose message for it.
    """
    typer.echo(f"Error: {message}", err=True)
    for step in (extra or {}).get("remediation") or []:
        typer.echo(f"  → {step}", err=True)
    typer.echo(json.dumps({"ok": False, "error_code": error_code, "error": message, **(extra or {})}), err=True)
    raise typer.Exit(exit_code)


def parse_config_pairs(pairs: Optional[list[str]], error_code: str, usage: str) -> dict[str, str]:
    """``--config key=value`` options as a dict (key stripped, value as typed). A pair with no ``=``
    or an empty key fails with ``error_code`` and ``"<usage>, got '<pair>'"``."""
    out: dict[str, str] = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep or not key.strip():
            fail(EXIT_INVALID_ARG, error_code, f"{usage}, got {pair!r}")
        out[key.strip()] = value
    return out


def ok(payload: dict[str, Any]) -> None:
    typer.echo(json.dumps({"ok": True, **payload}))


def caller_abs_path(path: str) -> str:
    """Absolutize a caller-supplied path before it crosses the wire.

    The CLI runs in the agent's working directory; the server does not, and that
    cwd never crosses the wire. A relative path sent as typed therefore gets
    resolved against the SERVER's launch directory instead — for a packaged
    install, ``~/.local/bin`` — addressing a different, usually nonexistent
    file while the route still answers success.

    Every command that puts a ``path`` on the wire routes through here, so the
    fix cannot be applied to one command and missed by the next.
    """
    return os.path.abspath(os.path.expanduser(path.strip()))


@overload
def discover_port(required: Literal[True] = ...) -> int: ...


@overload
def discover_port(required: Literal[False]) -> "int | None": ...


def discover_port(required: bool = True) -> "int | None":
    """Resolve the active instance's running port (FLOW_INSTANCE-aware).

    ``required=False`` answers ``None`` instead of exiting, for a command that has something
    useful to do without a server — ``flow llm`` resolves in-process on a pure-CLI box. One
    probe either way, so "is an instance running" is asked the same way everywhere.
    """
    from flow_sdk.discovery.flowpad_discovery import InstanceNotRunningError, resolve_cli_port

    try:
        return resolve_cli_port()
    except InstanceNotRunningError as e:
        if not required:
            return None
        fail(EXIT_CONNECTION_ERROR, "INSTANCE_NOT_RUNNING", str(e))


def local_request(method: str, url: str, **kwargs: Any) -> "requests.Response":
    """``requests.request`` with this instance's cookie-gate header attached.

    THE transport for every CLI call to the local server, and the reason this
    module owns one: ``CookieGateMiddleware`` refuses every request that cannot
    present the secret, with NO path and NO loopback exemption. A command that
    builds its own bare ``requests`` call therefore stops working the moment the
    instance is gated — which is what shipped, and what answered every ``flow``
    command inside a gated sandbox with the gate's 403 HTML page.

    The gate header goes to a loopback URL only, and not at all without a token,
    so this is safe to use for every outbound call a command makes.

    An explicit ``headers`` kwarg wins — the gate header is merged underneath it
    — so a caller can still override it deliberately.
    """
    from urllib.parse import urlsplit

    import requests

    from flow_sdk.discovery.flowpad_discovery import local_headers
    from flow_sdk.utils.loopback import is_loopback

    local = is_loopback(urlsplit(url).hostname)
    headers = {**(local_headers() if local else {}), **(kwargs.pop("headers", None) or {})}
    if headers:
        kwargs["headers"] = headers
    return requests.request(method, url, **kwargs)


def local_get(url: str, **kwargs: Any) -> "requests.Response":
    return local_request("GET", url, **kwargs)


def local_post(url: str, **kwargs: Any) -> "requests.Response":
    return local_request("POST", url, **kwargs)


def tell_backend_of_sign_in() -> bool:
    """Ask the running backend to connect to the hub with the sign-in this process just stored.

    A CLI sign-in is finalized in the CLI's own short-lived process: the hub connection and the
    message catch-up it starts end with it, and the backend that is already running keeps no
    connection. False when no backend runs or it does not connect — the next start connects anyway."""
    import requests  # noqa: PLC0415

    port = discover_port(required=False)
    if port is None:
        return False
    try:
        return local_post(f"http://127.0.0.1:{port}/api/v1/cloud/ws/connect", timeout=15).status_code == 200
    except requests.RequestException:
        return False


def bad_response_message(resp: "requests.Response") -> str:
    """Describe a response that is not the JSON envelope, naming the gate.

    The gate answers with an HTML page, so a caller expecting JSON used to
    report ``Bad response: <!doctype html>…`` — the first 200 characters of a
    document written for a human, which says nothing an agent can act on. With
    ``local_request`` presenting the secret this should now be unreachable, so
    if it is reached the secret could not be read at all, and that is what the
    message says.
    """
    if resp.status_code == 403 and "html" in (resp.headers.get("content-type") or "").lower():
        return (
            "Request refused by this instance's cookie-gate (HTTP 403): the CLI "
            "could not read the gate secret. Check that the instance is logged in "
            "and its secret store is readable, or run "
            "`flow auth clear-cookie-gate` to disarm the gate."
        )
    return f"Bad response (status {resp.status_code}): {resp.text[:200]}"


def _json_body(resp: "requests.Response") -> Any:
    try:
        return resp.json()
    except ValueError:
        fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", bad_response_message(resp))


def json_response(send: "Callable[[], requests.Response]", url: str) -> "tuple[requests.Response, Any]":
    """Make one request and parse its JSON body. A transport error or a body that is not JSON is exit 5.

    ``send`` is a thunk so the call goes through the caller's own transport alias.
    """
    import requests

    try:
        resp = send()
    except requests.exceptions.RequestException as e:
        fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Cannot reach Flowpad server at {url}: {e}")
    return resp, _json_body(resp)


def graph_url(port: int, path: str) -> str:
    """The local graph endpoint for ``path`` (``"project"``, ``"skill/<id>/show"``, …)."""
    return f"http://127.0.0.1:{port}/api/v1/graph/{path}"


def _graph_json(
    method: str,
    url: str,
    *,
    timeout: int,
    on_error: "Callable[[int, dict], NoReturn]",
    answer_may_lag: bool = False,
    **kwargs: Any,
) -> Any:
    import requests

    try:
        resp = local_request(method, url, timeout=timeout, **kwargs)
    except requests.exceptions.ReadTimeout:
        # The request reached the server and is still running there: a caller that follows its outcome elsewhere
        # (an activity on the socket) goes on following it instead of calling the server unreachable.
        if answer_may_lag:
            return None
        fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Flowpad server at {url} did not answer in {timeout}s")
    except requests.exceptions.RequestException as e:
        fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Cannot reach Flowpad server at {url}: {e}")
    body = _json_body(resp)

    if resp.status_code != 200 or body.get("status") != "SUCCESS":
        on_error(resp.status_code, body)
    return body.get("data")


#: Asks this instance to answer a graph request from the hub (``_hub_reflect.decide``): a hub action with no local twin.
HUB_REFLECT = {"Hub-Reflect": "true"}


def post_graph_json(
    url: str,
    payload: Optional[dict],
    *,
    timeout: int = 15,
    on_error: "Callable[[int, dict], NoReturn]",
    answer_may_lag: bool = False,
    params: Optional[dict] = None,
    hub: bool = False,
) -> dict:
    """POST JSON to a graph endpoint and return the SUCCESS envelope's ``data``.

    ``answer_may_lag``: the caller follows the outcome another way, so an answer slower than ``timeout`` is ``{}``,
    not a failure.

    Owns the transport layer every graph-action command shares: request errors
    and non-JSON bodies fail as CONNECTION_ERROR; any other non-success response
    is delegated to ``on_error(status_code, body)`` — which must exit — so each
    command keeps its own documented exit-code contract without re-implementing
    the POST/parse/envelope boilerplate.
    """
    return (
        _graph_json(
            "POST",
            url,
            json=payload or {},
            params=params or {},
            timeout=timeout,
            on_error=on_error,
            answer_may_lag=answer_may_lag,
            headers=HUB_REFLECT if hub else None,
        )
        or {}
    )


def get_graph_json(
    url: str,
    *,
    params: Optional[dict] = None,
    timeout: int = 15,
    on_error: "Callable[[int, dict], NoReturn]",
) -> Any:
    """GET a graph endpoint and return the SUCCESS envelope's ``data`` — the
    read twin of ``post_graph_json``, same transport and error contract."""
    return _graph_json("GET", url, params=params or {}, timeout=timeout, on_error=on_error)


def delete_graph_json(url: str, *, timeout: int = 15, on_error: "Callable[[int, dict], NoReturn]") -> dict:
    """DELETE a graph endpoint and return the SUCCESS envelope's ``data``."""
    return _graph_json("DELETE", url, timeout=timeout, on_error=on_error) or {}


def patch_graph_json(
    url: str, payload: dict, *, timeout: int = 15, on_error: "Callable[[int, dict], NoReturn]"
) -> dict:
    """PATCH fields of a graph entity and return the SUCCESS envelope's ``data``."""
    return _graph_json("PATCH", url, json=payload, timeout=timeout, on_error=on_error) or {}


def server_error(status_code: int, body: dict) -> NoReturn:
    """The default ``on_error``: any non-success answer is the server's fault."""
    fail(EXIT_CONNECTION_ERROR, "SERVER_ERROR", str(body.get("message") or f"HTTP {status_code}"))


def refused(status_code: int, body: dict) -> NoReturn:
    """An ``on_error`` for a command whose 4xx is the caller's argument (an unknown name); anything else is the server's."""
    if 400 <= status_code < 500:
        fail(EXIT_INVALID_ARG, "REFUSED", str(body.get("message") or f"HTTP {status_code}"))
    server_error(status_code, body)


def data_source_create_path(port: int, project_id: "str | None" = None, provider: str = "") -> str:
    """Where a new data source is POSTed (under ``/graph/``).

    A named ``project_id`` always wins — the project was chosen. Unnamed, a MESSAGE CHANNEL (a driver
    that sends) is the person's own and goes to the user scope, whatever folder the command ran in.
    Any other source goes into a project, the way the app's add form starts on "Project": the working
    directory's, else the one this instance was last used in (``project/last-active``); only an
    instance with no project at all lands it in the user scope."""
    from flow_sdk.fs_store.path_utils import is_valid_project_folder  # noqa: PLC0415

    if not project_id:
        if provider and _driver_sends(port, provider):
            return "data_source"
        cwd = os.getcwd()
        project_id = project_for_path(port, cwd, create=False) if is_valid_project_folder(cwd) else None
    if not project_id:
        last = get_graph_json(graph_url(port, "project/last-active"), on_error=server_error) or {}
        project_id = last.get("project_id") if isinstance(last, dict) else None
    return f"project/{project_id}/data_source" if project_id else "data_source"


def _driver_sends(port: int, provider: str) -> bool:
    """Whether the installed driver ``provider`` can send — what makes its source a message channel."""
    drivers = rows_of(get_graph_json(graph_url(port, "data_driver"), on_error=server_error))
    return any(isinstance(r, dict) and r.get("name") == provider and r.get("sends") for r in drivers)


def rows_of(data) -> list:
    """The rows of a list answer, whichever envelope key carries them."""
    if isinstance(data, dict):
        for key in ("items", "entities", "results", "data"):
            if isinstance(data.get(key), list):
                return data[key]
    return data if isinstance(data, list) else []


def project_for_path(port: int, cwd: str, *, create: bool) -> "str | None":
    """The id of the project whose folder is ``cwd``, or ``None``.

    The natural key is the canonical mount path and it is QUERIED — the list
    route pushes the ``filter`` down as an indexed EQ — never scanned client
    side. ``create`` mints the project for a folder that has none, so a second
    run lands in the same project rather than a twin (``Project.find_by_cwd``'s
    own upsert rule: find, else save-new).
    """
    from flow_sdk.fs_store.path_utils import canonical_posix_path, is_valid_project_folder

    if not is_valid_project_folder(cwd):
        fail(EXIT_INVALID_ARG, "INVALID_CWD", f"{cwd} cannot be a project folder; pass --project or cd into one")
    canonical = canonical_posix_path(cwd)
    rows = get_graph_json(
        graph_url(port, "project"),
        params={"filter": json.dumps({"fs_storage_mount_path": canonical})},
        on_error=server_error,
    )
    project_id: str | None = None

    for row in rows if isinstance(rows, list) else []:
        project_id = row.get("id")

        if project_id is not None:
            break

    if not create or project_id is not None:
        return project_id

    created = post_graph_json(
        graph_url(port, "project"),
        {
            "type": "project",
            "name": os.path.basename(canonical.rstrip("/")) or canonical,
            "fs_storage_mount_path": canonical,
        },
        on_error=server_error,
    )
    return str(created["id"]) if created.get("id") else None


def current_process_typeid() -> "str | None":
    """The AgenticProcess this command is running inside, or ``None`` outside one.

    The non-fatal half of :func:`resolve_process_id`: a command that merely wants to
    ATTRIBUTE something to the calling process (progress, say) must not abort when there
    is no process — a plain shell on the box is a legitimate caller.
    """
    from flow_sdk.utils.environment import get_execution_scope

    try:
        for scope in get_execution_scope():
            if isinstance(scope, dict) and scope.get("type") == "agentic_process" and scope.get("id"):
                return f"agentic_process-{scope['id']}"
            if isinstance(scope, str) and scope.startswith("agentic_process-"):
                return scope
    except Exception:  # noqa: BLE001 — no scope is an answer, not a failure
        return None
    return None


def current_process_id() -> Optional[str]:
    """The AgenticProcess this command runs inside (``FLOWPAD_EXECUTION_SCOPE``), or ``None``."""
    from flow_sdk.utils.environment import get_execution_scope

    for s in get_execution_scope():
        if isinstance(s, dict) and s.get("type") == "agentic_process" and s.get("id"):
            return str(s["id"])
        if isinstance(s, str) and s.startswith("agentic_process-"):
            return s.split("-", 1)[1]
    return None


def resolve_process_id(process_opt: Optional[str]) -> str:
    """Target AgenticProcess id from ``--process`` (bare id or
    ``agentic_process-<id>`` TypeId), falling back to the current process
    advertised in ``FLOWPAD_EXECUTION_SCOPE``."""
    if process_opt:
        raw = process_opt.strip()
        return raw.split("agentic_process-", 1)[1] if raw.startswith("agentic_process-") else raw

    if found := current_process_id():
        return found

    fail(
        EXIT_INVALID_ARG,
        "NO_PROCESS",
        "Pass --process or run inside an AgenticProcess (FLOWPAD_EXECUTION_SCOPE)",
    )


async def backend_frames(
    port: int,
    kinds: "frozenset[str] | set[str]",
    *,
    on_connected: "Callable[[], Awaitable[None]] | None" = None,
    connection_id: "str | None" = None,
) -> "AsyncIterator[dict]":
    """Yield each WebSocket frame the local backend broadcasts whose ``message_type`` is in
    *kinds*. Blocks until the socket closes.

    The CLI's answer to "do something in the UI, and tell me when it lands". Every other command
    here is request/response, which cannot express that: the thing being waited for is a person,
    and the obvious spelling — poll on an interval with a timeout — is both banned by CLAUDE.md
    and wrong on the merits, because no number is the right one for a human. The backend already
    broadcasts on every state change worth waking for, so a caller blocks on the socket instead
    and needs no budget at all.

    *connection_id* names this socket for a caller that must register it with the backend (a watch on an
    entity) from *on_connected*; none: a fresh one.

    *on_connected* fires AFTER the socket is established and before the first frame is read.
    That ordering is the whole reason it is a callback rather than something the caller does
    around this function: a caller that opens a browser first can be beaten by a user who acts
    instantly, and the frame that mattered is gone before anyone is listening. ``_login_by_window``
    resets its waiter for the same race.

    A frame is a WAKE-UP, not an answer. "A credential changed" and "the box can now do X" are
    different claims — a FAILED login broadcasts too — so callers re-ask whatever authority owns
    the second question rather than reading the frame's payload as a verdict.

    Carries the cookie-gate secret: the gate refuses WebSocket handshakes like everything else
    ("no path is exempt"), and a CLI is a machine caller, so it uses the header transport rather
    than the browser's query one.
    """
    import json as _json
    from uuid import uuid4

    import websockets

    from flow_sdk.instance_settings import cookie_gate

    connection_id = connection_id or f"flow-cli-{uuid4().hex[:8]}"
    # A fresh connection id per call: the backend keys its connection registry on it, and a
    # reused id would evict whatever else is listening under that name.
    url = f"ws://127.0.0.1:{port}/api/v1/connect/ws/{connection_id}"
    gate = cookie_gate.get_header()

    async with websockets.connect(url, additional_headers=[gate] if gate else None) as socket:
        if on_connected is not None:
            await on_connected()
        async for raw in socket:
            try:
                frame = _json.loads(raw)
            except (ValueError, TypeError):
                # The socket also carries msgpack binary frames (PTY streams). Not ours.
                continue
            if isinstance(frame, dict) and frame.get("message_type") in kinds:
                yield frame
