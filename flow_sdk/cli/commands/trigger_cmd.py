"""`flow trigger ...` — for a script trigger's own background process.

    flow trigger fire [--data '<json object>'] [--trigger <id>]   fire the rule this process belongs to

A script trigger (a ``script`` block in ``trigger.json``) runs one background process while it is
on. That process calls this each time the rule should fire; ``--data`` is the fire's event data.
The rule is the one named by ``TRIGGER_ID``, which Flowpad sets for the process.

Exits: 0 posted · 2 bad arguments · 5 server unreachable or the tag was refused.
"""

from __future__ import annotations

import json
import os

import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import (
    EXIT_INVALID_ARG,
    discover_port,
    fail,
    ok,
    post_graph_json,
    server_error,
)
from flow_sdk.schema.data_spec.trigger_types import SCRIPT_FIRE_TAG, script_fire_target
from flow_sdk.tags.relay import RELAY_PATH

trigger_app = typer.Typer(help="A script trigger's own process: fire its rule.", no_args_is_help=True)


@trigger_app.command("fire")
def fire(
    data: Annotated[
        str, typer.Option("--data", help="The fire's event data, as a JSON object.")
    ] = "{}",
    trigger: Annotated[
        str, typer.Option("--trigger", help="The rule's id. Default: $TRIGGER_ID, set for a script trigger's process.")
    ] = "",
) -> None:
    """Fire the script trigger this process belongs to."""
    trigger_id = trigger.strip() or os.environ.get("TRIGGER_ID", "").strip()
    if not trigger_id:
        fail(EXIT_INVALID_ARG, "NO_TRIGGER", "no rule to fire: pass --trigger or run inside a script trigger's process")
    try:
        payload = json.loads(data)
    except ValueError as exc:
        fail(EXIT_INVALID_ARG, "BAD_DATA", f"--data is not valid JSON: {exc}")
    if not isinstance(payload, dict):
        fail(EXIT_INVALID_ARG, "BAD_DATA", "--data must be a JSON object")
    port = discover_port()
    envelope = {"tag": SCRIPT_FIRE_TAG, "target": script_fire_target(trigger_id), "data": payload}
    post_graph_json(f"http://127.0.0.1:{port}{RELAY_PATH}", envelope, on_error=server_error)
    ok({"fired": trigger_id})
