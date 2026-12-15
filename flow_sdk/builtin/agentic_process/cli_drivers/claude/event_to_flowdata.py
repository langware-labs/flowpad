"""Convert Claude CLI ``--output-format stream-json`` events into FlowData.

Stream-json events share the per-turn envelope shape of JSONL transcript
lines, so we delegate parsing to the canonical ``ClaudeParser`` and wrap
each emitted ``TranscriptEntry`` in a ``ProcessEntry(observation_kind='live')``.
The wrapper rides on ``FlowData.process_entry``; no per-block flattening,
no opaque attribute bags for transcript-shaped events.

Non-conversational events (``system: init``, ``result``, ``rate_limit_event``,
unknown) stay as plain FlowData (status / end frames). Those don't carry a
``process_entry`` payload.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import (
    final_end_frame,
    safe_dump,
    status_frame,
)
from flow_sdk.builtin.agentic_process.cli_drivers.subagent_envelope import stamp_owning_agent, subagent_turn_end
from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
    FlowData,
    FlowDataType,
    FlowElementType,
)
from flow_sdk.transcript_analyzer._helpers import flatten_tool_result
from flow_sdk.transcript_analyzer.derive import derive_entry
from flow_sdk.transcript_analyzer.entries import (
    AssistantMessageEntry,
    ToolResultEntry,
    UserMessageEntry,
)
from flow_sdk.transcript_analyzer.parsers.claude import (
    ClaudeParser,
    build_semantic_tool_entry,
    parse_worker_unavailable_event,
)
from flow_sdk.transcript_analyzer.process_entry import ProcessEntry

from .session_history import entry_to_flowdata

logger = logging.getLogger(__name__)


# ── Public API ────────────────────────────────────────────────────────────────


_parser = ClaudeParser()
_line_index = 0
# message.id -> the timestamp of its FIRST line. Claude writes one line per
# content block (thinking, then text) under one message.id, and the transcript
# folds them into one entry stamped with the first line's time
# (``_fold_assistant_messages``). A live frame must carry that same time, or the
# pane can't match it to its observe-turn twin and renders the answer twice.
_message_started_at: dict[str, str] = {}
_MESSAGE_STARTED_AT_CAP = 512


def convert_event(event: dict[str, Any]) -> list[FlowData]:
    """Map a single stream-json event to zero or more FlowData items.

    Conversational events (assistant / user) become FlowData with a typed
    ``process_entry`` payload. Lifecycle events (system, result, rate_limit)
    stay as plain status frames.

    Never raises on malformed input.
    """
    global _line_index

    etype = event.get("type")

    if etype == "assistant":
        try:
            worker_unavailable = parse_worker_unavailable_event(
                event,
                _base_for_event(event, _line_index, 0, ""),
            )
            if worker_unavailable is not None:
                out = entry_to_flowdata(
                    worker_unavailable,
                    observation_kind="live",
                )
            else:
                out = _convert_assistant_event(event, _line_index)
        except Exception:
            logger.debug("claude_event_to_flowdata: assistant parse failed", exc_info=True)
            out = [status_frame("parse-error", safe_dump(event))]
        _line_index += 1
        return stamp_owning_agent(str(event.get("parent_tool_use_id") or ""), out)

    if etype == "user":
        try:
            out = _convert_user_event(event, _line_index)
        except Exception:
            logger.debug("claude_event_to_flowdata: user parse failed", exc_info=True)
            out = [status_frame("parse-error", safe_dump(event))]
        _line_index += 1
        return stamp_owning_agent(str(event.get("parent_tool_use_id") or ""), out)

    if etype == "system":
        return [status_frame(event.get("subtype") or "system", safe_dump(event))]
    if etype == "rate_limit_event":
        return [status_frame("rate-limit", safe_dump(event))]
    if etype == "result":
        return _convert_result(event)

    return [status_frame("unknown", safe_dump(event))]


def convert_line(line: str) -> list[FlowData]:
    """Parse one JSON line and convert it. Empty/invalid lines yield []."""
    line = line.strip()
    if not line:
        return []
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        logger.debug("claude_event_to_flowdata: non-JSON line: %r", line[:200])
        return []
    if not isinstance(event, dict):
        return []
    return convert_event(event)


class ClaudeSubagentTasks:
    """One Claude run's subagents, by ``task_id``: the call that first started each. Its end, and a
    resumed run, arrive under the task id, a resume with another call id."""

    def __init__(self) -> None:
        self._calls: dict[str, str] = {}

    def frames_for(self, event: dict[str, Any]) -> list[FlowData]:
        """A subagent's turn end when ``event`` is its ``task_notification``: a background subagent
        outlives its call's result, so only this says it is done."""
        subtype = event.get("subtype")
        task_id = str(event.get("task_id") or "")
        call_id = str(event.get("tool_use_id") or "")
        ends: list[FlowData] = []
        if event.get("type") == "system" and task_id:
            # Without its call the task's end would be unowned, and read as the main turn's end
            if subtype == "task_started" and event.get("task_type") == "local_agent" and call_id:
                self._calls.setdefault(task_id, call_id)
            elif subtype == "task_notification" and task_id in self._calls:
                ends = subagent_turn_end(self._calls[task_id], failed=event.get("status") != "completed")
        return ends


# ── Internals ─────────────────────────────────────────────────────────────────


def _base_for_event(event: dict[str, Any], line_index: int, block_index: int, fallback: str) -> dict[str, Any]:
    return {
        "id": str(event.get("uuid") or fallback or f"claude-live:{line_index}:{block_index}"),
        "session_id": str(event.get("sessionId") or ""),
        "timestamp": str(event.get("timestamp") or ""),
        "worker": "claude",
        "parent_id": str(event.get("parentUuid") or "") or None,
        "is_sidechain": bool(event.get("isSidechain", False)),
    }


def _content_blocks(event: dict[str, Any]) -> list[Any]:
    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    content = message.get("content") if isinstance(message, dict) else []
    if isinstance(content, list):
        return content
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return []


def _with_process_entry(fd: FlowData, entry) -> FlowData:
    pe = ProcessEntry(transcript_entry=entry, observation_kind="live")
    fd.process_entry = pe.to_dict()
    return fd


def _folded_timestamp(event: dict[str, Any]) -> dict[str, Any]:
    """``event`` stamped with the time of its message's first text/thinking line.

    Only text and thinking lines fold into one transcript entry; a tool call keeps
    its own row and time, so it neither sets nor takes the folded time.
    """
    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    msg_id = str(message.get("id") or "")
    stamp = str(event.get("timestamp") or "")
    folds = any(isinstance(b, dict) and b.get("type") in ("text", "thinking") for b in _content_blocks(event))
    if not msg_id or not stamp or not folds:
        return event
    if msg_id not in _message_started_at:
        if len(_message_started_at) >= _MESSAGE_STARTED_AT_CAP:
            del _message_started_at[next(iter(_message_started_at))]
        _message_started_at[msg_id] = stamp
    return {**event, "timestamp": _message_started_at[msg_id]}


def _convert_assistant_event(event: dict[str, Any], line_index: int) -> list[FlowData]:
    out: list[FlowData] = []
    folded = _folded_timestamp(event)
    for block_index, block in enumerate(_content_blocks(event)):
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text = str(block.get("text") or "")
            if not text:
                continue
            entry = AssistantMessageEntry(
                text=text,
                **_base_for_event(folded, line_index, block_index, str(block.get("id") or "")),
            )
            out.append(
                _with_process_entry(
                    FlowData(
                        flow_value=text,
                        created_time=entry.timestamp,
                        attributes={
                            "element-type": FlowElementType.CHAT,
                            "data-type": FlowDataType.TEXT,
                            "role": "assistant",
                        },
                    ),
                    entry,
                )
            )
        elif btype == "thinking":
            thinking = str(block.get("thinking") or block.get("text") or "")
            if not thinking:
                continue
            entry = AssistantMessageEntry(
                text="",
                thinking=thinking,
                **_base_for_event(folded, line_index, block_index, str(block.get("id") or "")),
            )
            out.append(
                _with_process_entry(
                    FlowData(
                        flow_value=thinking,
                        created_time=entry.timestamp,
                        attributes={
                            "element-type": FlowElementType.REASONING,
                            "data-type": FlowDataType.TEXT,
                            "role": "assistant",
                        },
                    ),
                    entry,
                )
            )
        elif btype == "tool_use":
            tool_name = str(block.get("name") or "")
            tool_use_id = str(block.get("id") or "")
            tool_input = block.get("input") if isinstance(block.get("input"), dict) else {}
            # Route through the SAME semantic mapping the JSONL parser uses,
            # then the SAME converter the history path uses, so a live frame is
            # identical to the one a reload replays — including the semantic
            # subtype (file_write / skill_call / flow_command …) the chips read.
            entry = derive_entry(
                build_semantic_tool_entry(
                    tool_name=tool_name,
                    tool_use_id=tool_use_id,
                    tool_input=tool_input,
                    envelope={},
                    base=_base_for_event(event, line_index, block_index, tool_use_id),
                )
            )
            out.extend(entry_to_flowdata(entry, observation_kind="live"))
    return out


def _convert_user_event(event: dict[str, Any], line_index: int) -> list[FlowData]:
    out: list[FlowData] = []
    for block_index, block in enumerate(_content_blocks(event)):
        if not isinstance(block, dict):
            continue
        # Framework-injected user lines (skill bodies, command expansions)
        # arrive on the live stream as user text blocks mid-turn — the same
        # lines the transcript stamps ``isMeta``. Emit them so the live chat
        # renders the same meta chip a reload does. ``is_meta=True`` is by
        # construction, not read off the event: the live stream strips the
        # ``isMeta`` field, and a genuine user turn is never echoed on stdout
        # (verified against the real CLI with ``--input-format stream-json``),
        # so a stdout user text block is always a framework injection.
        if block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str) and text:
                entry = UserMessageEntry(
                    text=text,
                    is_meta=True,
                    **_base_for_event(event, line_index, block_index, ""),
                )
                # Delegate to the history path's converter so the live frame
                # is identical to the one a reload replays.
                out.extend(entry_to_flowdata(entry, observation_kind="live"))
            continue
        if block.get("type") != "tool_result":
            continue
        tool_use_id = str(block.get("tool_use_id") or "")
        output = flatten_tool_result(block.get("content"))
        entry = ToolResultEntry(
            tool_use_id=tool_use_id,
            tool_output=output,
            is_error=bool(block.get("is_error", False)),
            **_base_for_event(event, line_index, block_index, tool_use_id),
        )
        out.append(
            _with_process_entry(
                FlowData(
                    flow_value={
                        "tool_call_id": tool_use_id,
                        "tool_use_id": tool_use_id,
                        "content": output,
                        "output": output,
                    },
                    created_time=entry.timestamp,
                    attributes={
                        "element-type": FlowElementType.TOOL_RESULT,
                        "data-type": FlowDataType.OBJECT,
                        "tool-use-id": tool_use_id,
                    },
                ),
                entry,
            )
        )
    return out


def _wrap_live(entry) -> FlowData:
    """Wrap one TranscriptEntry from the live stream in a FlowData envelope."""
    pe = ProcessEntry(transcript_entry=entry, observation_kind="live")
    return FlowData(
        flow_value={},  # canonical content lives on process_entry; flow_value kept for back-compat shape only
        created_time=entry.timestamp or "",
        attributes={
            "element-type": _element_type_for_kind(entry.kind.value),
            "data-type": FlowDataType.OBJECT,
        },
        process_entry=pe.to_dict(),
    )


_TOOL_USE_KINDS = frozenset(
    {
        "tool_use",
        "shell_command",
        "file_write",
        "file_edit",
        "file_read",
        "search",
        "web_fetch",
        "todo_update",
        "agent_spawn",
        "exit_plan_mode",
    }
)


def _element_type_for_kind(kind: str) -> str:
    """Map a TranscriptEntry kind to an existing FlowElementType so legacy
    consumers still see a meaningful element-type during the migration window."""
    if kind == "user_message":
        return FlowElementType.USER_MESSAGE
    if kind == "assistant_message":
        return FlowElementType.CHAT
    if kind in _TOOL_USE_KINDS:
        return FlowElementType.TOOL_CALL
    if kind == "tool_result":
        return FlowElementType.TOOL_RESULT
    return FlowElementType.STATUS


def _convert_result(event: dict[str, Any]) -> list[FlowData]:
    subtype = event.get("subtype") or "unknown"
    outcome = "success" if subtype == "success" else "error"
    attrs: dict[str, str] = {
        "element-type": FlowElementType.RESULT,
        "data-type": FlowDataType.OBJECT,
        "outcome": outcome,
        "subtype": str(subtype),
    }
    cost = event.get("total_cost_usd")
    if cost is not None:
        attrs["cost-usd"] = str(cost)
    return [
        FlowData(
            flow_value={
                k: event.get(k) for k in ("subtype", "total_cost_usd", "usage", "result", "duration_ms") if k in event
            },
            attributes=attrs,
        ),
        final_end_frame(),
    ]
