"""Derive WorkerStatus from OpenCode JSONL transcript tails.

Both FlowPad-owned formats share one line vocabulary (the stdout stream's
envelope), so this classifier serves the headless tee and the store projection
alike.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flow_sdk.builtin.agentic_process.cli_drivers.transcript_tail_status import tail_error_detail, tail_status
from flow_sdk.core.capabilities.models import CapabilityKind
from flow_sdk.transcript_analyzer.worker_status import StatusDetail, WorkerStatus


def opencode_tail_status(path: str | Path) -> WorkerStatus:
    """OpenCode's classifier over the shared JSONL tail scanner."""
    return tail_status(path, _classify, capability_kind=CapabilityKind.OPENCODE_CLI.value)


def opencode_error_detail(path: str | Path) -> StatusDetail | None:
    """What the CLI said about the turn that failed."""
    return tail_error_detail(path, "flowpad.user_prompt", _said)


def _said(raw: dict[str, Any]) -> tuple[str, str | None] | None:
    """OpenCode's own error line: ``{"error": {"data": {"message", "statusCode"}}}``."""
    if raw.get("type") != "error":
        return None
    error = raw.get("error") if isinstance(raw.get("error"), dict) else {}
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    code = data.get("statusCode")
    return str(data.get("message") or ""), str(code) if code else None


def _classify(raw: dict[str, Any]) -> tuple[WorkerStatus | None, bool]:
    event_type = str(raw.get("type") or "")
    part = raw.get("part") if isinstance(raw.get("part"), dict) else {}

    # FlowPad-synthesized terminals (the worker writes these into its own tee).
    if event_type == "flowpad.interrupted":
        return WorkerStatus.INTERRUPTED, True
    if event_type == "flowpad.error":
        return WorkerStatus.ERROR, True
    if event_type == "flowpad.result":
        exit_code = raw.get("exitCode")
        return (WorkerStatus.COMPLETE if exit_code in (0, None) else WorkerStatus.ERROR), True

    if event_type == "error":
        return WorkerStatus.ERROR, True

    if event_type == "step_finish":
        reason = str(part.get("reason") or "")
        if reason == "stop":
            # The turn ended cleanly. Terminal: it must beat a stale mtime.
            return WorkerStatus.COMPLETE, True
        # "tool-calls" (and any future reason) means the loop continues.
        return WorkerStatus.THINKING, False

    if event_type == "tool_use":
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        status = str(state.get("status") or "")
        if status == "completed":
            # The tool returned; the model is composing the next step.
            return WorkerStatus.THINKING, False
        if status in {"running", "pending"}:
            return WorkerStatus.TOOL_RUNNING, False
        return WorkerStatus.TOOL_CALL, False

    if event_type in {"text", "reasoning"}:
        return WorkerStatus.THINKING, False
    if event_type == "flowpad.user_prompt":
        return WorkerStatus.WORKING, False
    if event_type == "step_start":
        # A model step is in flight. Never INITIALIZING: the prompt line before it already said
        # WORKING, and a running tool prints nothing until it returns, so this line can stay last
        # for as long as the tool takes.
        return WorkerStatus.THINKING, False
    return None, False
