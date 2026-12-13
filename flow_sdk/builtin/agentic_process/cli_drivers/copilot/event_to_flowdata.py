"""Convert Copilot CLI JSON events into FlowData."""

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
from flow_sdk.transcript_analyzer.entries import AssistantMessageEntry
from flow_sdk.transcript_analyzer.parsers.copilot import CopilotParser
from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import (
    error_frame,
    final_end_frame,
    safe_dump,
    stamp_parent_call,
    status_frame,
    task_frame,
)

logger = logging.getLogger(__name__)


class CopilotEventConverter:
    """Stateful converter for one live Copilot stream."""

    def __init__(self) -> None:
        self._parser = CopilotParser()
        self._line_index = 0
        self._message_ids_with_deltas: set[str] = set()
        self._reasoning_ids_with_deltas: set[str] = set()
        #: Subagent ``agentId`` to the ``toolCallId`` that started it.
        self._subagent_calls: dict[str, str] = {}

    def convert_event(self, event: dict[str, Any]) -> list[FlowData]:
        agent_id = str(event.get("agentId") or "")
        lifecycle = self._subagent_lifecycle(event, agent_id)
        frames = lifecycle or self._convert(event)
        return stamp_parent_call("" if lifecycle else self._subagent_calls.get(agent_id, ""), frames)

    def _subagent_lifecycle(self, event: dict[str, Any], agent_id: str) -> list[FlowData]:
        event_type = str(event.get("type") or "")
        if event_type not in ("subagent.started", "subagent.completed", "subagent.failed") or not agent_id:
            return []
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        call_id = str(data.get("toolCallId") or self._subagent_calls.get(agent_id) or "")
        self._subagent_calls[agent_id] = call_id
        if event_type == "subagent.started":
            description = str(data.get("agentDescription") or data.get("agentDisplayName") or "")
            return [task_frame("task_started", agent_id, call_id, description=description)]
        status = "completed" if event_type == "subagent.completed" else "failed"
        return [task_frame("task_notification", agent_id, call_id, status=status)]

    def _convert(self, event: dict[str, Any]) -> list[FlowData]:
        event_type = event.get("type")
        flowpad_terminal = flowpad_terminal_event_frames(event)
        if flowpad_terminal is not None:
            return flowpad_terminal
        if event_type == "result":
            self._capture_session(event)
            return _result(event)
        if event_type == "assistant.message_delta":
            return self._message_delta(event)
        if event_type == "assistant.reasoning_delta":
            return self._reasoning_delta(event)

        try:
            entries = self._parser.feed(event, self._line_index)
        except Exception:
            logger.debug("copilot_event_to_flowdata: parse failed", exc_info=True)
            return [status_frame("parse-error", safe_dump(event))]
        finally:
            self._line_index += 1

        out: list[FlowData] = []
        for entry in entries:
            if isinstance(entry, AssistantMessageEntry):
                if entry.text and entry.entry_id in self._message_ids_with_deltas:
                    continue
                if entry.thinking and entry.entry_id in self._reasoning_ids_with_deltas:
                    continue
            out.append(_wrap_live(entry))
        if not out:
            return [status_frame(str(event_type) or "unknown", safe_dump(event))]
        return out

    def convert_line(self, line: str) -> list[FlowData]:
        line = line.strip()
        if not line:
            return []
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            logger.debug("copilot_event_to_flowdata: non-JSON line: %r", line[:200])
            return []
        if not isinstance(event, dict):
            return []
        return self.convert_event(event)

    def _message_delta(self, event: dict[str, Any]) -> list[FlowData]:
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        message_id = str(data.get("messageId") or event.get("id") or "")
        delta = str(data.get("deltaContent") or "")
        if not delta:
            return [status_frame("assistant.message_delta", safe_dump(event))]
        if message_id:
            self._message_ids_with_deltas.add(message_id)
        entry = AssistantMessageEntry(
            id=str(event.get("id") or message_id or "copilot-delta"),
            session_id=self._parser.session_id,
            timestamp=str(event.get("timestamp") or ""),
            worker="copilot",
            parent_id=event.get("parentId"),
            entry_id=message_id or None,
            model=self._parser._current_model,  # intentionally same parser state as final events
            text=delta,
        )
        return [_wrap_live(entry)]

    def _reasoning_delta(self, event: dict[str, Any]) -> list[FlowData]:
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        reasoning_id = str(data.get("reasoningId") or event.get("id") or "")
        delta = str(data.get("deltaContent") or "")
        if not delta:
            return [status_frame("assistant.reasoning_delta", safe_dump(event))]
        if reasoning_id:
            self._reasoning_ids_with_deltas.add(reasoning_id)
        entry = AssistantMessageEntry(
            id=str(event.get("id") or reasoning_id or "copilot-reasoning"),
            session_id=self._parser.session_id,
            timestamp=str(event.get("timestamp") or ""),
            worker="copilot",
            parent_id=event.get("parentId"),
            entry_id=reasoning_id or None,
            model=self._parser._current_model,
            text="",
            thinking=delta,
        )
        return [_wrap_live(entry)]

    def _capture_session(self, event: dict[str, Any]) -> None:
        sid = event.get("sessionId")
        if sid and not self._parser.session_id:
            self._parser.session_id = str(sid)


_default_converter = CopilotEventConverter()


def convert_event(event: dict[str, Any]) -> list[FlowData]:
    return _default_converter.convert_event(event)


def convert_line(line: str) -> list[FlowData]:
    return _default_converter.convert_line(line)


def flowpad_terminal_event_frames(event: dict[str, Any]) -> list[FlowData] | None:
    """Convert a Flowpad-authored Copilot terminal marker for live or replay."""
    event_type = event.get("type")
    if event_type == "flowpad.interrupted":
        from flow_sdk.builtin.agentic_process.turn_abort import (
            abort_status_frame,  # noqa: PLC0415 — avoid import cycle at module load
        )

        # User-requested cancel is not an error: emit the canonical turn-abort
        # STATUS so in-flight tool calls terminate instead of painting a crash.
        return [abort_status_frame(), final_end_frame()]
    if event_type == "flowpad.error":
        message = str(event.get("message") or "copilot exited with an error")
        return [error_frame(message), final_end_frame()]
    return None


def _wrap_live(entry) -> FlowData:
    """This vendor's element-type mapping over the shared live envelope."""
    return wrap_live(entry, _element_type_for_kind)

def _element_type_for_kind(kind: str) -> str:
    if kind == "user_message":
        return FlowElementType.USER_MESSAGE
    if kind == "assistant_message":
        return FlowElementType.CHAT
    if kind == "tool_use":
        return FlowElementType.TOOL_CALL
    if kind == "tool_result":
        return FlowElementType.TOOL_RESULT
    return FlowElementType.STATUS


def _result(event: dict[str, Any]) -> list[FlowData]:
    exit_code = event.get("exitCode")
    outcome = "success" if exit_code in (0, None) else "error"
    attrs = {
        "element-type": FlowElementType.RESULT,
        "data-type": FlowDataType.OBJECT,
        "outcome": outcome,
        "subtype": "result",
    }
    return [
        FlowData(
            flow_value={
                "session_id": event.get("sessionId"),
                "exit_code": exit_code,
                "usage": event.get("usage") or {},
            },
            created_time=str(event.get("timestamp") or ""),
            attributes=attrs,
        ),
        final_end_frame(),
    ]


