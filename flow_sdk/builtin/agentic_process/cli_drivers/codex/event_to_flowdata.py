"""Convert Codex CLI ``codex exec --json`` events into FlowData.

Stream events share the per-turn shape of Codex rollout JSONLs (the codex
parser auto-detects stream-vs-rollout). We delegate parsing to ``CodexParser``
and wrap each emitted ``TranscriptEntry`` in a
``ProcessEntry(observation_kind='live')`` rideing on ``FlowData.process_entry``.

Logger namespace: ``flow_sdk.builtin.agentic_process.cli_drivers.codex.event_to_flowdata``.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import wrap_live
from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
    FlowData,
    FlowDataType,
    FlowElementType,
)
from flow_sdk.transcript_analyzer.entries import AgentSpawnEntry, ToolResultEntry
from flow_sdk.transcript_analyzer.entry import EntryKind, TranscriptEntry
from flow_sdk.transcript_analyzer.parsers.codex import CodexParser
from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import (
    error_frame,
    final_end_frame,
    safe_dump,
    status_frame,
    task_frame,
)

logger = logging.getLogger(__name__)


_parser = CodexParser()
_line_index = 0


_TOOL_USE_KINDS = frozenset({
    "tool_use", "shell_command", "file_write", "file_edit", "file_read",
    "search", "web_fetch", "todo_update", "agent_spawn", "exit_plan_mode",
})


def convert_event(event: dict[str, Any]) -> list[FlowData]:
    """Map a single codex stream event to zero or more FlowData items.

    Conversational events become FlowData carrying a typed ``process_entry``.
    ``turn.completed`` ends the stream with a result frame + end frame.
    """
    global _line_index

    etype = event.get("type")

    if etype == "turn.completed":
        return _convert_turn_completed(event)
    try:
        entries = _parser.feed(event, _line_index)
    except Exception:
        logger.debug("codex_event_to_flowdata: parse failed", exc_info=True)
        return [status_frame("parse-error", safe_dump(event))]
    finally:
        _line_index += 1

    if etype == "error" and not any(
        e.kind is EntryKind.WORKER_UNAVAILABLE for e in entries
    ):
        # A provider quota/rate-limit error is not a crash: the parser
        # normalizes it into the vendor-blind WORKER_UNAVAILABLE frame (same
        # shape Claude emits) so callers can tell "the account is out" from
        # "the CLI broke". Anything else stays a raw ERROR frame.
        return [error_frame(safe_dump(event))]

    if not entries:
        # Non-conversational lines (thread.started, turn.started, item.started
        # for partial-stream items) — surface a small status so the wire stream
        # stays continuous but no process_entry is emitted.
        return [status_frame(str(etype) or "unknown", safe_dump(event))]

    return [_wrap_live(e) for e in entries] + [frame for e in entries if (frame := _subagent_run(e))]


def _subagent_run(entry: TranscriptEntry) -> FlowData | None:
    """A subagent run's start or end: the parser turns ``spawn_agent`` into its spawn and a ``wait``
    into its result, both keyed by the subagent's thread id."""
    if isinstance(entry, AgentSpawnEntry):
        return task_frame("task_started", entry.tool_use_id, entry.tool_use_id, description=entry.description)
    if isinstance(entry, ToolResultEntry) and entry.tool_name == "spawn_agent":
        status = "failed" if entry.is_error else "completed"
        return task_frame("task_notification", entry.tool_use_id, entry.tool_use_id, status=status)
    return None


def convert_line(line: str) -> list[FlowData]:
    line = line.strip()
    if not line:
        return []
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        logger.debug("codex_event_to_flowdata: non-JSON line: %r", line[:200])
        return []
    if not isinstance(event, dict):
        return []
    return convert_event(event)


# ── Internals ─────────────────────────────────────────────────────────────────


def _wrap_live(entry) -> FlowData:
    """This vendor's element-type mapping over the shared live envelope."""
    return wrap_live(entry, _element_type_for_kind)

def _element_type_for_kind(kind: str) -> str:
    if kind == "user_message":
        return FlowElementType.USER_MESSAGE
    if kind == "assistant_message":
        return FlowElementType.CHAT
    if kind in _TOOL_USE_KINDS:
        return FlowElementType.TOOL_CALL
    if kind == "tool_result":
        return FlowElementType.TOOL_RESULT
    return FlowElementType.STATUS


def _convert_turn_completed(event: dict[str, Any]) -> list[FlowData]:
    usage = event.get("usage") or {}
    attrs: dict[str, str] = {
        "element-type": FlowElementType.RESULT,
        "data-type": FlowDataType.OBJECT,
        "outcome": "success",
        "subtype": "turn_completed",
    }
    return [
        FlowData(flow_value={"usage": usage}, attributes=attrs),
        final_end_frame(),
    ]


