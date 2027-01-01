"""Derive ``WorkerStatus`` from Codex JSONL transcript tails.

Codex has two transcript shapes:

* process-local stream events from ``codex exec --json`` headless turns
  (``thread.started``, ``turn.started``, ``item.started``, ``turn.completed``);
* global Codex rollout files from visible/open interactive sessions under
  ``~/.codex/sessions/**/rollout-*.jsonl`` (``session_meta``,
  ``turn_context``, ``response_item``, ``event_msg``).

This module reads only the tail of either file and maps common signals to the
shared ``WorkerStatus`` enum so AgenticProcess has one consolidated worker
status path across Codex execution modes.

Logger namespace: ``flow_sdk.builtin.agentic_process.cli_drivers.codex.status``.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Literal, NamedTuple

from flow_sdk.builtin.agentic_process.cli_drivers.transcript_tail_status import tail_status
from flow_sdk.core.capabilities.models import CapabilityKind
from flow_sdk.transcript_analyzer.worker_status import StatusDetail, WorkerStatus

logger = logging.getLogger(__name__)


_TOOL_CALL_ITEMS = {
    "function_call",
    "custom_tool_call",
    "local_shell_call",
    "tool_call",
    "web_search_call",
    "tool_search_call",
}

_TOOL_OUTPUT_ITEMS = {
    "function_call_output",
    "custom_tool_call_output",
    "local_shell_call_output",
    "tool_output",
    "tool_search_output",
}

_TOOL_BEGIN_EVENTS = {
    "exec_command_begin",
    "mcp_tool_call_begin",
    "patch_apply_begin",
}

_TOOL_END_EVENTS = {
    "exec_command_end",
    "mcp_tool_call_end",
    "patch_apply_end",
}

_COMPLETE_EVENTS = {
    "turn.completed",
    "task_complete",
}

_INTERRUPTED_EVENTS = {
    "turn_aborted",
}


#: The tool Codex blocks on until the person answers. Its ``_async`` sibling returns at once and
#: lands as an ``AgentMessage`` item carrying ``questions`` (see ``_CodexTail``).
_ASK_TOOL = "request_user_input"
_ASK_IN_CODE = re.compile(r"request_user_input\s*\(")
_SUBAGENT_NOTIFICATION = "<subagent_notification>"


class CodexTail(NamedTuple):
    """What one walk of a Codex tail found."""

    status: WorkerStatus
    asked: Literal["question", "plan"] | None  # what PENDING_USER waits on
    error: StatusDetail | None  # Codex's own sentence for the turn that failed


class _Walk:
    """The classifier of one walk, newest line first.

    A line says what the worker is doing; what a FINISHED turn left for the person is said earlier
    in that turn — a plan it presented, a question it sent without waiting. So a ``task_complete``
    is held while the walk continues back through its turn.
    """

    def __init__(self) -> None:
        self.asked: Literal["question", "plan"] | None = None
        self.error: StatusDetail | None = None
        self._ended = False
        self._said_last = False  # the finished turn's last message was already walked past

    def __call__(self, raw: dict[str, Any]) -> tuple[WorkerStatus | None, bool]:
        payload = _payload(raw)
        if self._ended:
            return self._left_for_the_person(raw.get("type"), payload)
        if raw.get("type") == "event_msg" and payload.get("type") == "task_complete":
            error = payload.get("error")
            if not error:
                self._ended = True
                return None, False
            text = _as_str(error.get("message")) if isinstance(error, dict) else None
            self.error = StatusDetail(text, _as_str(payload.get("turn_id")), _error_code(error)) if text else None
        elif raw.get("type") == "turn.failed":
            error = raw.get("error")
            text = _as_str(error.get("message")) if isinstance(error, dict) else _as_str(error)
            code = _error_code(error) if isinstance(error, dict) else None
            self.error = StatusDetail(text, None, code) if text else None
        elif raw.get("type") == "error":
            text = _as_str(raw.get("message"))
            self.error = StatusDetail(text=text, entry_id=None) if text else None
        status, terminal = _classify_codex_entry(raw)
        if status is WorkerStatus.PENDING_USER:
            self.asked = "question"
        return status, terminal

    def _left_for_the_person(self, rtype: Any, payload: dict[str, Any]) -> tuple[WorkerStatus | None, bool]:
        ptype = payload.get("type")
        if rtype == "event_msg" and ptype == "item_completed":
            item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
            if item.get("type") == "Plan":
                self.asked = "plan"
            elif item.get("type") == "AgentMessage":
                # A question sent without waiting is left for the person only when the turn said
                # nothing after it; a turn that went on to its own answer is simply finished.
                if not self._said_last and item.get("delivery") == "async" and item.get("questions"):
                    self.asked = "question"
                self._said_last = True
            return (WorkerStatus.PENDING_USER, True) if self.asked else (None, False)
        # The turn's start, or the person speaking inside it (an answer): nothing is left waiting.
        if rtype == "event_msg" and ptype in ("task_started", "task_complete", "turn_aborted"):
            return WorkerStatus.COMPLETE, True
        if rtype == "response_item" and ptype == "message" and _person_spoke(payload):
            return WorkerStatus.COMPLETE, True
        return None, False

    def exhausted(self) -> WorkerStatus | None:
        """The window ran out inside the finished turn: it is complete, and nothing in reach waits."""
        return WorkerStatus.COMPLETE if self._ended else None


def codex_tail(path: str | Path) -> CodexTail:
    """Codex's classifier over the shared JSONL tail scanner.

    Terminal evidence wins even for stale files. Non-terminal evidence is
    reported only while the file is fresh; once the writer is stale, the worker
    is considered inactive rather than idle.
    """
    walk = _Walk()
    status = tail_status(path, walk, capability_kind=CapabilityKind.CODEX_CLI.value)
    return CodexTail(status, walk.asked, walk.error)


def codex_tail_status(path: str | Path) -> WorkerStatus:
    return codex_tail(path).status


def _error_code(error: dict[str, Any]) -> str | None:
    """Codex names the failure as a word, or as ``{kind: {"http_status_code": N}}``."""
    info = error.get("codex_error_info")
    if isinstance(info, dict):
        info = next((v.get("http_status_code") for v in info.values() if isinstance(v, dict)), None)
    return str(info) if info else None


def _payload(raw: dict[str, Any]) -> dict[str, Any]:
    payload = raw.get("payload")
    return payload if isinstance(payload, dict) else {}


def _text_from_content(content: Any) -> str:
    """A message's text, whatever its blocks are called (``input_text``, ``output_text``)."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    texts = [item.get("text") if isinstance(item, dict) else item for item in content]
    return "\n".join(text for text in texts if isinstance(text, str))


def _person_spoke(payload: dict[str, Any]) -> bool:
    """A ``user`` message the person wrote — not a sub-agent's notification, which Codex files as one."""
    if payload.get("role") != "user":
        return False
    return not _text_from_content(payload.get("content")).lstrip().startswith(_SUBAGENT_NOTIFICATION)


def _asks_the_person(payload: dict[str, Any]) -> bool:
    """A tool call that blocks on the person's answer — called directly, or from inside ``exec`` code."""
    if payload.get("name") == _ASK_TOOL:
        return True
    code = payload.get("input")
    return (
        payload.get("name") == "exec"
        and isinstance(code, str)
        and _ASK_TOOL in code  # the cheap test first: ``exec`` code can be long
        and bool(_ASK_IN_CODE.search(code))
    )


def _classify_codex_entry(raw: dict[str, Any]) -> tuple[WorkerStatus | None, bool]:
    """Return ``(status, terminal)`` for one Codex JSONL envelope."""
    rtype = _as_str(raw.get("type")) or ""

    # Process-local stream-event shape.
    if rtype == "turn.completed":
        return WorkerStatus.COMPLETE, True
    if rtype in {"error", "turn.failed", "item.failed"}:
        return WorkerStatus.ERROR, True
    if rtype in {"turn.aborted", "interrupt"}:
        return WorkerStatus.INTERRUPTED, True
    if rtype == "thread.started":
        return WorkerStatus.INITIALIZING, False
    if rtype == "turn.started":
        return WorkerStatus.WORKING, False
    if rtype == "item.started":
        item = raw.get("item") if isinstance(raw.get("item"), dict) else {}
        item_type = _as_str(item.get("type")) or ""
        if item_type == "command_execution":
            return WorkerStatus.TOOL_RUNNING, False
        if item_type in {"file_change", "agent_message"}:
            return WorkerStatus.TOOL_CALL, False
        return WorkerStatus.THINKING, False
    if rtype == "item.completed":
        return WorkerStatus.THINKING, False

    # Codex rollout shape.
    if rtype == "event_msg":
        payload = _payload(raw)
        event_type = _as_str(payload.get("type")) or ""
        if event_type in _COMPLETE_EVENTS:
            # A turn that failed still ends with ``task_complete``; the failure rides on it.
            return (WorkerStatus.ERROR if payload.get("error") else WorkerStatus.COMPLETE), True
        if event_type in _INTERRUPTED_EVENTS:
            return WorkerStatus.INTERRUPTED, True
        if "error" in event_type:
            return WorkerStatus.ERROR, True
        if event_type in _TOOL_BEGIN_EVENTS or event_type.endswith("_begin"):
            return WorkerStatus.TOOL_RUNNING, False
        if event_type in _TOOL_END_EVENTS or event_type.endswith("_end"):
            return WorkerStatus.THINKING, False
        if event_type == "task_started":
            return WorkerStatus.WORKING, False
        return None, False

    if rtype == "response_item":
        payload = _payload(raw)
        item_type = _as_str(payload.get("type")) or ""
        role = _as_str(payload.get("role")) or ""
        if item_type == "message":
            if role == "user":
                return (WorkerStatus.WORKING, False) if _person_spoke(payload) else (None, False)
            # ``final_answer`` is not the turn's end — ``task_complete`` is; a turn can go on after it.
            # A ``developer`` message is setup the CLI injects, idle or not: no signal.
            if role == "assistant":
                return WorkerStatus.THINKING, False
            return None, False
        if item_type in _TOOL_CALL_ITEMS:
            # Blocked on the person: terminal, so a question hours old still reads as one.
            if _asks_the_person(payload):
                return WorkerStatus.PENDING_USER, True
            return WorkerStatus.TOOL_CALL, False
        if item_type in _TOOL_OUTPUT_ITEMS:
            return WorkerStatus.THINKING, False
        if item_type == "reasoning":
            return WorkerStatus.THINKING, False
        return None, False

    if rtype == "session_meta":
        return WorkerStatus.INITIALIZING, False
    return None, False


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text else None
