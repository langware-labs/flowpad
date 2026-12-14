"""OpenCode's ``task`` call answers with its subagent's words wrapped in a ``<task>`` envelope; the
parser hands over the words alone, so no reader past it knows the envelope. FLOWPAD-2352."""

from __future__ import annotations

import json

from flow_sdk.builtin.agentic_process.cli_drivers.opencode.event_to_flowdata import OpenCodeEventConverter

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


def test_a_task_calls_result_is_its_subagents_answer_without_the_envelope() -> None:
    frames = OpenCodeEventConverter().convert_line(json.dumps(tool_use("task", WRAPPED)))
    assert [f.flow_value for f in frames if f.attributes.get("element-type") == "tool-result"] == ["PAPAYA"]
