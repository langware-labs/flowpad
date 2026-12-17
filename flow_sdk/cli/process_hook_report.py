"""``flow hooks report --process-id``: hand one native hook payload to the backend that launched the process.

It runs at the end of every turn, and when a worker asks the user something, so many busy sessions start many at
once. ``cli_main`` therefore runs it BEFORE importing the CLI, and nothing here may import more than the
standard library and the light ``flow_sdk`` leaves: the full CLI costs about a thousand modules.
"""

from __future__ import annotations

import http.client
import json
import sys
from typing import Any

_REPORT_TIMEOUT_SECONDS = 5


def run_from_argv(args: list[str]) -> int | None:
    """Run the report ``args`` ask for and return its exit code; ``None`` when the full CLI must handle them.

    Takes only the exact command the drivers install. Anything else (another command, a bad id, a person
    typing it, CLI logging set up by the user) needs the full CLI's parsing, messages or log.
    """
    if args[:3] != ["hooks", "report", "--process-id"] or args[4:] not in ([], ["--wait-for-response"]):
        return None
    from flow_sdk.api.api_types.identifier import is_valid_entity_id

    if len(args) < 4 or not is_valid_entity_id(args[3]) or sys.stdin is None or sys.stdin.isatty():
        return None
    if _cli_logging_configured():
        return None
    data = report(args[3])
    return apply_outcome(data) if args[4:] else 0


def _cli_logging_configured() -> bool:
    from flow_sdk.instance_settings import get_instance_settings

    return (get_instance_settings().records_root / "cli_log_settings").exists()


def report(process_id: str) -> dict[str, Any]:
    """Forward the hook payload on stdin; the backend's ``data``, or ``{}`` on any failure.

    Deliberately separate from the global AgentHook transport: a process-local hook never reads global hook
    metadata, an override URL, or the all-instance discovery list. The payload is passed on as the vendor
    wrote it; the process driver normalizes it at the listen boundary.
    """
    from flow_sdk.discovery.flowpad_discovery import DEFAULT_WEBHOOK_PATH, local_headers, resolve_cli_port

    verbose = sys.stdin.isatty()
    try:
        native = {"hook_event_name": "test_ping", "source": "manual_cli"} if verbose else json.load(sys.stdin)
        payload = {
            "webhook_type": "agent_hook",
            "webhook_payload": {"agentic_process_id": process_id, "hook_data": {"raw_hook_data": native}},
        }
        port = resolve_cli_port()
        if verbose:
            url = f"http://127.0.0.1:{port}{DEFAULT_WEBHOOK_PATH}"
            sys.stdout.write(f"\nTarget: POST {url}\n\nPayload:\n{json.dumps(payload, indent=2)}\n")
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=_REPORT_TIMEOUT_SECONDS)
        try:
            headers = {"Content-Type": "application/json", **local_headers()}
            connection.request("POST", DEFAULT_WEBHOOK_PATH, json.dumps(payload).encode("utf-8"), headers)
            body = json.loads(connection.getresponse().read())
        finally:
            connection.close()
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001 — a report must never break the worker's turn
        if verbose:
            sys.stdout.write(f"Error: {exc}\n")
        return {}


def apply_outcome(data: dict[str, Any]) -> int:
    """Write what the backend's hook outcome says to write, and return the exit code it asks for.

    Deliberately vendor-blind: which exit code and which stream carry meaning is a per-harness fact, decided
    by the driver in the backend. Anything absent or malformed is an inert outcome (exit 0, no output): a
    non-zero exit can BLOCK the worker's turn, so a garbled payload must never produce one.
    """
    from flow_sdk.hook_outcome import HOOK_OUTCOME_KEY, HookOutcome

    outcome = HookOutcome.from_wire(data.get(HOOK_OUTCOME_KEY))
    if outcome.stdout:
        sys.stdout.write(json.dumps(outcome.stdout) + "\n")
    if outcome.stderr:
        sys.stderr.write(outcome.stderr + "\n")
    return outcome.exit_code
