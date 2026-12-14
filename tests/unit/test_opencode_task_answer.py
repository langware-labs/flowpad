"""OpenCode's ``task`` call answers with its subagent's words wrapped in a ``<task>`` envelope; the
parser hands over the words alone, so no reader past it knows the envelope. FLOWPAD-2352."""

from __future__ import annotations

import json

from flow_sdk.builtin.agentic_process.cli_drivers.opencode.event_to_flowdata import OpenCodeEventConverter
from flow_sdk.transcript_analyzer.entries import ToolResultEntry
from flow_sdk.transcript_analyzer.parsers.opencode import OpenCodeParser

#: What OpenCode prints for a finished ``task`` call.
WRAPPED = '<task id="ses_sub" state="completed">\n<task_result>\nPAPAYA\n</task_result>\n</task>'


def tool_use(tool: str, output: str) -> dict[str, object]:
    return {
        "type": "tool_use",
        "timestamp": 1_700_000_000_000,
        "sessionID": "ses_main",
        "part": {
            "type": "tool",
            "tool": tool,
            "callID": "call_1",
            "state": {"status": "completed", "input": {"prompt": "read note.txt"}, "output": output},
        },
    }


def result_of(tool: str, output: str) -> str:
    entries = OpenCodeParser(session_id="ses_main").feed(tool_use(tool, output), 0)
    return next(entry.tool_output for entry in entries if isinstance(entry, ToolResultEntry))


def test_a_task_calls_result_is_its_subagents_answer_without_the_envelope() -> None:
    assert result_of("task", WRAPPED) == "PAPAYA"


def test_the_live_frame_carries_the_same_answer() -> None:
    frames = OpenCodeEventConverter().convert_line(json.dumps(tool_use("task", WRAPPED)))
    assert [f.flow_value for f in frames if f.attributes.get("element-type") == "tool-result"] == ["PAPAYA"]


def test_other_tools_keep_their_output_as_it_is() -> None:
    assert result_of("bash", WRAPPED) == WRAPPED


def test_a_task_answer_without_the_envelope_stays_as_it_is() -> None:
    assert result_of("task", "PAPAYA") == "PAPAYA"
