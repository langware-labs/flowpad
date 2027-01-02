"""Derive WorkerStatus from Copilot JSONL transcript tails."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flow_sdk.builtin.agentic_process.cli_drivers.transcript_tail_status import tail_error_detail, tail_rows, tail_status
from flow_sdk.builtin.process_lifecycle import is_recoverable_worker_interruption
from flow_sdk.core.capabilities.models import CapabilityKind
from flow_sdk.transcript_analyzer.worker_status import StatusDetail, WorkerStatus


def copilot_tail_status(path: str | Path) -> WorkerStatus:
    """Copilot's classifier over the shared JSONL tail scanner."""
    return tail_status(path, _Walk(), capability_kind=CapabilityKind.COPILOT_CLI.value)


def copilot_error_detail(path: str | Path) -> StatusDetail | None:
    """What the CLI said about the turn that failed."""
    return tail_error_detail(path, "user.message")


def copilot_open_permission(path: str | Path) -> dict[str, Any] | None:
    """The call this turn asks permission for: a ``permission.requested`` that no ``permission.completed`` follows."""
    answered = set()
    for raw in tail_rows(path):
        event_type, data = raw.get("type"), raw.get("data") or {}
        if event_type == "permission.completed":
            answered.add(data.get("requestId"))
        elif event_type == "permission.requested" and data.get("requestId") not in answered:
            request = data.get("permissionRequest") or {}
            command = request.get("fullCommandText") or request.get("intention") or ""
            return {"tool_name": str(request.get("kind") or ""), "input": {"command": command}}
        elif event_type in {"user.message", "session.resume", "session.shutdown", "abort"}:
            return None
    return None


class _Walk:
    """The classifier of one walk, newest line first.

    Copilot closes every model step with ``assistant.turn_end``, a cut one too, and writes
    ``session.shutdown`` when it is told to quit. Neither says how the turn went, so they are held
    while the walk goes back through that step. A plain message is the answer: the turn finished.
    Without one, a ``session.error`` says it failed, a tool that returned says the next step follows
    (unless Copilot quit), and anything else (an ``abort``, a tool that never returned, an empty
    step) says it was cut.
    """

    def __init__(self) -> None:
        self._held: WorkerStatus | None = None
        self._returned: set[str] = set()  # tool calls that completed after the line being read

    def __call__(self, raw: dict[str, Any]) -> tuple[WorkerStatus | None, bool]:
        event_type = str(raw.get("type") or "")
        if event_type == "session.shutdown":
            self._held = WorkerStatus.COMPLETE
            return None, False
        if event_type == "assistant.turn_end" and self._held is None:
            # The PTY worker stays alive at its prompt, ready for the next message: IDLE.
            self._held = WorkerStatus.IDLE
            return None, False
        if self._held is None or event_type in {"abort", "session.error"}:
            return _classify(raw)

        data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
        if event_type == "tool.execution_complete":
            self._returned.add(str(data.get("toolCallId") or ""))
        elif event_type == "tool.execution_start":
            if str(data.get("toolCallId") or "") not in self._returned:
                return WorkerStatus.INTERRUPTED, True
        elif event_type in {"assistant.turn_start", "user.message"}:
            if self._returned and self._held is WorkerStatus.IDLE:
                return WorkerStatus.THINKING, False
            return WorkerStatus.INTERRUPTED, True
        elif event_type in {"session.start", "session.resume"} or (
            event_type == "assistant.message" and not self._returned and not data.get("toolRequests")
        ):
            # IDLE is not terminal, so an aged session still downgrades to INACTIVE.
            return self._held, self._held is WorkerStatus.COMPLETE
        return None, False

    def exhausted(self) -> WorkerStatus | None:
        """The window ran out inside the held step."""
        return self._held


def _classify(raw: dict[str, Any]) -> tuple[WorkerStatus | None, bool]:
    event_type = str(raw.get("type") or "")
    if event_type in {"flowpad.interrupted", "abort"}:
        return WorkerStatus.INTERRUPTED, True
    if event_type in {"flowpad.error", "session.error"}:
        return WorkerStatus.ERROR, True
    if event_type == "result":
        exit_code = raw.get("exitCode")
        if is_recoverable_worker_interruption(exit_code):
            return WorkerStatus.INTERRUPTED, True
        return (WorkerStatus.COMPLETE if exit_code in (0, None) else WorkerStatus.ERROR), True
    if event_type == "tool.execution_complete":
        return WorkerStatus.THINKING, False
    if event_type == "tool.execution_start":
        return WorkerStatus.TOOL_RUNNING, False
    if event_type == "assistant.message":
        data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
        tool_requests = data.get("toolRequests")
        if isinstance(tool_requests, list) and tool_requests:
            return WorkerStatus.TOOL_CALL, False
        if data.get("content"):
            return WorkerStatus.THINKING, False
        return WorkerStatus.THINKING, False
    if event_type in {
        "assistant.message_delta",
        "assistant.reasoning",
        "assistant.reasoning_delta",
        "assistant.turn_start",
    }:
        return WorkerStatus.THINKING, False
    if event_type == "user.message":
        return WorkerStatus.WORKING, False
    if event_type == "session.resume":
        # Reopening a session does not start a user turn. New user/assistant
        # events will supersede this when the next turn actually begins.
        return WorkerStatus.IDLE, False
    if event_type in {"session.start", "system.message"}:
        return WorkerStatus.INITIALIZING, False
    # Usage checkpoints follow assistant.turn_end; permissions/model metadata
    # can arrive after resume. None of them starts or changes a worker turn.
    return None, False
