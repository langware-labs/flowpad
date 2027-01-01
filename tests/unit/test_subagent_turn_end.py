"""A subagent's turn ends like the main one: a RESULT and an END, owned by it. FLOWPAD-2352.

Claude says so with the subagent's ``task_notification`` (a background subagent outlives its
call's result); every other CLI with the result of the call that launched it.
"""

from __future__ import annotations

from collections import namedtuple

from flow_sdk.builtin.agentic_process.cli_drivers.claude.event_to_flowdata import ClaudeSubagentTasks
from flow_sdk.builtin.agentic_process.cli_drivers.subagent_envelope import SubagentTurnEnds
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
from flow_sdk.transcript_analyzer.entries import AgentSpawnEntry, ToolResultEntry

End = namedtuple("End", "element_type outcome owner")

BASE = {"session_id": "s1", "timestamp": "2026-01-01T00:00:00+00:00", "worker": "test", "parent_id": None}


def ends(frames: list[FlowData]) -> list[End]:
    return [
        End(str(f.attributes["element-type"]), f.attributes.get("outcome"), f.attributes.get("owned_by_agent"))
        for f in frames
        if str(f.attributes["element-type"]) in ("result", "end")
    ]


def claude_task(tasks: ClaudeSubagentTasks, subtype: str, task_id: str, call_id: str, **fields: str) -> list[FlowData]:
    return tasks.frames_for({"type": "system", "subtype": subtype, "task_id": task_id, "tool_use_id": call_id, **fields})


def test_claude_resumed_subagent_ends_under_the_call_that_first_started_it() -> None:
    tasks = ClaudeSubagentTasks()
    claude_task(tasks, "task_started", "task-resumed", "toolu-first", task_type="local_agent")
    claude_task(tasks, "task_started", "task-resumed", "toolu-resume", task_type="local_agent")
    frames = claude_task(tasks, "task_notification", "task-resumed", "toolu-resume", status="completed")
    assert {end.owner for end in ends(frames)} == {"toolu-first"}


def test_claude_background_shell_task_ends_no_subagent() -> None:
    tasks = ClaudeSubagentTasks()
    claude_task(tasks, "task_started", "task-shell", "toolu-shell", task_type="local_bash")
    assert ends(claude_task(tasks, "task_notification", "task-shell", "toolu-shell", status="completed")) == []


def test_launch_call_result_ends_the_subagent_once() -> None:
    tracker = SubagentTurnEnds()
    launch = AgentSpawnEntry(agent_type="general", tool_use_id="call-1", id="e1", **BASE)
    other = ToolResultEntry(tool_use_id="call-2", tool_output="x", is_error=False, file_path=None, id="e2", **BASE)
    done = ToolResultEntry(tool_use_id="call-1", tool_output="answer", is_error=False, file_path=None, id="e3", **BASE)
    assert tracker.frames_for([launch, other]) == []
    assert ends(tracker.frames_for([done])) == [End("result", "success", "call-1"), End("end", None, "call-1")]
    assert tracker.frames_for([done]) == []
