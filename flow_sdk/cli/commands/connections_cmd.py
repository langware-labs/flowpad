"""``flow connections`` — the CLI presenter for the shared connection core."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from flow_sdk.cli.commands._common import EXIT_INTERRUPTED  # noqa: F401 — part of this group's exit contract
from flow_sdk.cli.commands._common import run_async as _run
from flow_sdk.core.connections import Authorization, list_connections
from flow_sdk.core.connections import connect as connect_provider
from flow_sdk.core.connections.presentation import open_authorization_in_system_browser
from flow_sdk.schema.data_spec.connection_spec import (
    BrowserAuthorization,
    ConnectionCancelled,
    ConnectionConnectError,
    ConnectionStage,
    DeviceAuthorization,
)

connections_app = typer.Typer(
    name="connections",
    help="List and connect this instance's external providers.",
    add_completion=False,
    no_args_is_help=True,
)

EXIT_INVALID_PROVIDER = 2
EXIT_CANCELLED = 4
EXIT_SERVICE = 5
EXIT_AUTH = 6


class _CliPresenter:
    async def present(self, authorization: Authorization) -> None:
        if isinstance(authorization, BrowserAuthorization):
            opened = open_authorization_in_system_browser(authorization)
            if opened:
                typer.echo(f"Opened a browser to connect {authorization.provider}.", err=True)
            else:
                typer.echo(f"Open this URL to connect {authorization.provider}: {authorization.url}", err=True)
            return

        if isinstance(authorization, DeviceAuthorization):
            open_authorization_in_system_browser(authorization)
            typer.echo(f"Open: {authorization.verification_uri}", err=True)
            typer.echo(f"Code: {authorization.user_code}", err=True)


def _error_exit(error: ConnectionConnectError, *, json_output: bool) -> None:
    payload = {
        "ok": False,
        "provider": error.provider,
        "stage": error.stage.value,
        "code": error.code,
        "detail": error.detail,
    }
    if json_output:
        typer.echo(json.dumps(payload), err=True)
    else:
        typer.echo(f"Error [{error.stage.value}/{error.code}]: {error.detail or str(error)}", err=True)

    if isinstance(error, ConnectionCancelled):
        code = EXIT_CANCELLED
    elif error.code in {"unknown_provider", "invalid_provider"}:
        code = EXIT_INVALID_PROVIDER
    elif error.stage in {ConnectionStage.SERVICE, ConnectionStage.CATALOG}:
        code = EXIT_SERVICE
    else:
        code = EXIT_AUTH
    raise typer.Exit(code)


@connections_app.command("list")
def list_connections_cmd(
    json_output: Annotated[bool, typer.Option("--json", help="Emit one JSON object.")] = False,
    project: Annotated[
        str,
        typer.Option("--project", help="Project id — adds its API-key credentials."),
    ] = "",
) -> None:
    """Every connection this box has: OAuth grants, API keys, FlowPad, harnesses.

    Machine-level kinds always. API-key credentials are identified by
    ``(project_id, env_var)``, so they appear only with ``--project`` — without
    one the list is honestly smaller rather than quietly guessing which project
    you meant.
    """
    try:
        specs = _run(list_connections(project))
    except ConnectionConnectError as error:
        _error_exit(error, json_output=json_output)
        return
    if json_output:
        typer.echo(
            json.dumps(
                {
                    "ok": True,
                    "connections": [row.model_dump(mode="json") for row in specs],
                }
            )
        )
        return

    for row in specs:
        # The state word, not the boolean: "unknown" is a real answer for a
        # harness login and "not connected" would be a false one.
        name = f"{row.provider}:{row.group}" if row.group else row.provider
        who = f"\t{row.identity}" if row.identity else ""
        typer.echo(f"{name}\t{row.kind}\t{row.state}\t{row.display_name}{who}")
    if any(row.provider == "slack" and row.state == "connected" for row in specs):
        typer.echo("\nRead Slack: `flow connections recent slack --hours 24` (channels you are in, who said what).")


_GROUP_HELP = "The provider's scope group (Google: drive, gmail, calendar); each has its own sign-in."
_ACCOUNT_HELP = "Which signed-in account, by its address (as `flow connections list` shows it). None: the first."


@connections_app.command("connect")
def connect_connection(
    provider: Annotated[str, typer.Argument(help="Canonical provider id from `flow connections list`.")],
    group: Annotated[str, typer.Option("--group", help=_GROUP_HELP)] = "",
    scope: Annotated[
        list[str], typer.Option("--scope", help="A scope to ask beyond the provider's own. Repeatable.")
    ] = [],  # noqa: B006 — typer reads the default, never mutates it
    reauthorize: Annotated[bool, typer.Option("--reauthorize", help="Run the consent even over a held grant.")] = False,
    account: Annotated[str, typer.Option("--account", help=_ACCOUNT_HELP + " Reconnects that one.")] = "",
    add_account: Annotated[
        bool, typer.Option("--add-account", help="Sign in with another account, beside those connected.")
    ] = False,
    json_output: Annotated[bool, typer.Option("--json", help="Emit machine-readable errors.")] = False,
) -> None:
    try:
        result = _run(connect_provider(
            provider, _CliPresenter(), reauthorize=reauthorize, scopes=tuple(scope), group=group,
            account=account, add_account=add_account,
        ))
    except ConnectionConnectError as error:
        _error_exit(error, json_output=json_output)
        return

    typer.echo(
        json.dumps(
            {
                "ok": True,
                "provider": result.spec.provider,
                "group": result.spec.group,
                "connected": True,
                "identity": result.test.identity or result.spec.identity,
                "account_key": result.spec.account_key,
            }
        )
    )


EXIT_NOT_CONNECTED = 1


@connections_app.command("disconnect")
def disconnect_connection(
    provider: Annotated[str, typer.Argument(help="Canonical provider id from `flow connections list`.")],
    group: Annotated[str, typer.Option("--group", help=_GROUP_HELP + " Only that one is removed.")] = "",
    account: Annotated[str, typer.Option("--account", help=_ACCOUNT_HELP + " Only that one is removed.")] = "",
    json_output: Annotated[bool, typer.Option("--json", help="Emit machine-readable errors.")] = False,
) -> None:
    """Remove a connection, on this machine and at the hub."""
    from flow_sdk.core.connections import disconnect  # noqa: PLC0415

    try:
        _run(disconnect(provider, group, account))
    except ConnectionConnectError as error:
        _error_exit(error, json_output=json_output)
        return
    typer.echo(json.dumps({"ok": True, "provider": provider, "group": group, "connected": False}))


@connections_app.command("test")
def test_connection(
    provider: Annotated[str, typer.Argument(help="Canonical provider id from `flow connections list`.")],
    scope: Annotated[
        list[str],
        typer.Option("--scope", help="A scope the grant must cover. Repeatable."),
    ] = [],  # noqa: B006 — typer reads the default, never mutates it
    group: Annotated[str, typer.Option("--group", help=_GROUP_HELP)] = "",
    account: Annotated[str, typer.Option("--account", help=_ACCOUNT_HELP)] = "",
    json_output: Annotated[bool, typer.Option("--json", help="Emit one JSON object.")] = False,
) -> None:
    """Exit 0 when ``provider`` is connected, its test passes, and its grant covers every ``--scope``.

    The completion check of a setup step: it prints no token, only the verdict.
    """
    from flow_sdk.core.connections import test as test_provider  # noqa: PLC0415
    from flow_sdk.core.connections.specs import coverage  # noqa: PLC0415

    try:
        result = _run(test_provider(provider, group, account))
        ok = bool(result.ok)
        missing: list[str] = []
        if scope:
            rows = _run(list_connections("", include_unconnected=True))
            state, missing = coverage(rows, provider, scope, group, account, tested=result)
            ok = ok and state == "connected"
    except ConnectionConnectError as error:
        _error_exit(error, json_output=json_output)
        return

    payload = {"ok": ok, "provider": provider, "group": group, "identity": result.identity, "missing_scopes": missing,
               "detail": result.detail}
    if json_output:
        typer.echo(json.dumps(payload))
    else:
        verdict = "connected" if ok else ("missing scopes: " + ", ".join(missing) if missing else "not connected")
        typer.echo(f"{provider}: {verdict}" + (f" ({result.identity})" if ok and result.identity else ""))
    if not ok:
        raise typer.Exit(EXIT_NOT_CONNECTED)


@connections_app.command("recent")
def recent_cmd(
    driver: Annotated[str, typer.Argument(help="The data source to read, e.g. slack.")],
    hours: Annotated[float, typer.Option("--hours", help="How far back to read.")] = 24.0,
    json_output: Annotated[bool, typer.Option("--json", help="Emit one JSON object.")] = False,
) -> None:
    """What happened on DRIVER in the last HOURS, read with this machine's own connection.

    Every channel the connected account is a member of, newest first, one block per channel with
    who said what — the input for "summarize the last 24 hours on Slack". The token stays with the
    machine's server; this prints messages only.
    """
    from flow_sdk.cli.commands._common import discover_port, local_get  # noqa: PLC0415

    url = f"http://127.0.0.1:{discover_port()}/api/v1/graph/data_driver/recent"
    resp = local_get(url, params={"driver": driver, "hours": str(hours)}, timeout=120)
    body = resp.json() if resp.content else {}
    if body.get("status") != "SUCCESS":
        typer.echo(f"Error: {body.get('message') or resp.status_code}", err=True)
        raise typer.Exit(1)
    data = body.get("data") or {}
    if json_output:
        typer.echo(json.dumps(data))
        return
    users = data.get("users") or {}
    channels = data.get("channels") or []
    if not channels:
        typer.echo(f"No messages in the last {hours:g} hours.")
        return
    for channel in channels:
        typer.echo(f"#{channel['name']} ({channel.get('id', '')})")
        for m in channel["messages"]:
            typer.echo(f"  {users.get(m['user'], m['user'])}: {m['text']}")
