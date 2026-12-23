"""``flow mcp ...`` — a project's MCP servers and their credentials, from the command line.

    flow mcp list [--project P] [--text]   — name, transport, url/command, credential, state
    flow mcp check <name> [--project P]    — resolve its credential, then one initialize + tools/list

``--project`` is a project id or folder (default: the working directory's). Over HTTP to the
running backend (it holds the vault session); in-process when none runs. Never prints a value:
``${VAR}`` references are shown as written, and a probe error that echoes a value is masked.

Exit codes: 0 ok · 1 a server needs a credential / the check failed · 2 bad request.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Optional

import typer
from typing_extensions import Annotated

from flow_sdk.builtin.mcp_credentials import STATE_NEEDS_CREDENTIAL
from flow_sdk.cli.commands._common import (
    EXIT_INVALID_ARG,
    discover_port,
    fail,
    get_graph_json,
    graph_url,
    ok,
    post_graph_json,
)
from flow_sdk.cli.commands.credentials_cmd import EXIT_NOT_YET, _here, _project, _project_id, _refused

mcp_app = typer.Typer(
    name="mcp",
    help="List a project's MCP servers and check one, with its credential. Never prints a value.",
    add_completion=False,
    no_args_is_help=True,
)


def _call(project: Optional[str], http: Callable[[str], Any], here: Callable[[Any], Any]) -> Any:
    """``http(<project action url prefix>)`` against the running backend (it holds the vault session), else
    ``here(<Project>)`` in this process. ``--project`` is an id or a folder (default: the working directory's)."""
    if project and os.path.isdir(project):
        os.chdir(project)  # a folder: resolved as the working directory's project
        project = None
    port = discover_port(required=False)
    if port is not None:
        pid = _project_id(port, project)
        if not pid:
            fail(EXIT_INVALID_ARG, "NO_PROJECT", f"{os.getcwd()} is not a Flowpad project folder")
        return http(graph_url(port, f"project/{pid}"))

    async def run() -> Any:
        found = await _project(project)
        if found is None:
            fail(EXIT_INVALID_ARG, "NO_PROJECT", f"no project {project or os.getcwd()}")
        return await here(found)

    return _here(run())


def _rows(project: Optional[str]) -> list[dict]:
    async def here(found: Any) -> list[dict]:
        return await found.mcp_server_rows()

    def http(url: str) -> list[dict]:
        return (get_graph_json(f"{url}/mcp-servers", on_error=_refused) or {}).get("servers") or []

    return _call(project, http, here)


def _check(name: str, project: Optional[str]) -> dict:
    async def here(found: Any) -> dict:
        return dict(getattr(await found.mcp_check_action(name=name), "data", None) or {})

    def http(url: str) -> dict:
        return post_graph_json(f"{url}/mcp-check", {"name": name}, timeout=40, on_error=_refused) or {}

    return _call(project, http, here)


@mcp_app.command("list")
def list_servers(
    project: Annotated[Optional[str], typer.Option("--project", help="Project id or folder (default: the working directory's).")] = None,
    text: Annotated[bool, typer.Option("--text", help="A table instead of JSON.")] = False,
) -> None:
    """Every MCP server of the project: name, transport, url/command, credential, state."""
    rows = _rows(project)
    if text:
        for r in rows:
            typer.echo(
                f"{r['name']:<24} {r['transport']:<6} {r.get('credential') or '-':<14} {r['state']:<17} {r.get('target') or ''}"
            )
    else:
        ok({"servers": rows})
    if any(r.get("state") == STATE_NEEDS_CREDENTIAL for r in rows):
        raise typer.Exit(EXIT_NOT_YET)


@mcp_app.command("check")
def check_server(
    name: Annotated[str, typer.Argument(help="The server's name, as `flow mcp list` shows it.")],
    project: Annotated[Optional[str], typer.Option("--project", help="Project id or folder (default: the working directory's).")] = None,
) -> None:
    """Resolve the server's credential, then one MCP initialize + tools/list."""
    result: dict[str, Any] = _check(name, project)
    if result.get("ok"):
        ok({k: v for k, v in result.items() if k != "ok"})
        return
    fail(EXIT_NOT_YET, str(result.get("state") or "FAILED").upper(), str(result.get("detail") or "check failed"))
