"""`flow tab ...` — the calling session's own tab.

    flow tab icon rocket | --none                 its icon: a name, a tag (`brands.slack`) or an emoji
    flow tab color blue | --none                  its color
    flow tab icon                                 what it has now, both of them (`flow tab color` says the same)
    flow tab close --asked "<the user's words>"   close the tab this session is open in, on the user's explicit ask

Exits: 0 done · 2 not inside a session, or no such icon or color · 4 (close) the session is not open as a tab ·
5 server unreachable. The close answers before the session ends: the backend hides the tab, replies, and only then
tears the session down (``Tab.close`` → ``AgenticProcess.teardown_for_tab``).
"""

from __future__ import annotations

from typing import Optional

import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import (
    EXIT_INVALID_ARG,
    discover_port,
    fail,
    get_graph_json,
    graph_url,
    ok,
    post_graph_json,
    refused,
    resolve_process_id,
    server_error,
)
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode

tab_app = typer.Typer(help="The calling session's own tab: its icon, its color, close it.", no_args_is_help=True)


def _mark(key: str, value: Optional[str], none: bool) -> None:
    """Set or clear one half of the tab's look, or neither, and print what the tab has now."""
    if value is not None and (none or not value.strip()):
        fail(EXIT_INVALID_ARG, "ONE_OF", f"give one {key}, or --none")
    url = f"agentic_process/{resolve_process_id(None)}/tab-mark"
    change = {key: ""} if none else {key: value.strip()} if value else {}
    ok(post_graph_json(graph_url(discover_port(), url), change, on_error=refused))


@tab_app.command("icon")
def icon(
    name: Annotated[Optional[str], typer.Argument(help="`rocket`, a tag such as `brands.slack`, or an emoji.")] = None,
    none: Annotated[bool, typer.Option("--none", help="Back to its normal icon.")] = False,
) -> None:
    """Set the icon of this session's own tab; without a name, say what the tab has."""
    _mark("icon", name, none)


@tab_app.command("color")
def color(
    name: Annotated[Optional[str], typer.Argument(help="Such as `blue`; a wrong one is refused with the list.")] = None,
    none: Annotated[bool, typer.Option("--none", help="No color.")] = False,
) -> None:
    """Set the color of this session's own tab; without a name, say what the tab has."""
    _mark("color", name, none)


@tab_app.command("close")
def close(
    asked: Annotated[
        str,
        typer.Option(
            "--asked",
            help="The user's own words asking to close THIS session, quoted. No explicit ask, no close.",
        ),
    ],
) -> None:
    """Close this session's own tab — only on the user's explicit ask. Ends the session; the user can reopen it from history."""
    if not asked.strip():
        fail(EXIT_INVALID_ARG, "NOT_ASKED", "quote the user's explicit request to close this session in --asked")
    process_id = resolve_process_id(None)
    port = discover_port()
    tabs = (get_graph_json(graph_url(port, "tab/list_all"), on_error=server_error) or {}).get("tabs") or []
    # Its OWN tab — never a tab it merely showed (those target the shown thing, not the process).
    tab_id = next(
        (t["id"] for t in tabs if t.get("target_type") == "agentic_process" and t.get("target_id") == process_id),
        None,
    )
    if not tab_id:
        fail(ExitCode.NOT_FOUND, "NO_TAB", "this session is not open as a tab")
    preview = post_graph_json(graph_url(port, "tab/close_preview"), {"tab_ids": [tab_id]}, on_error=server_error)
    # The workspace may also host live terminals. The ask covers this process alone.
    own = {tab_id: row["generation"] for row in preview["running"] if row["tab_id"] == tab_id}
    decision = {"disposition": "stop", "confirmed": own} if own else {"disposition": "hide"}
    post_graph_json(graph_url(port, f"tab/{tab_id}/close"), decision, on_error=server_error)
    ok({"closed": tab_id})
