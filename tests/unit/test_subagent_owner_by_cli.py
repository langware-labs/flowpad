"""Live frames from Codex, Copilot, opencode and Deep Agents say which agent produced them. FLOWPAD-2352.

A subagent's frames carry ``owned_by_agent``: the id of the call that launched it; main-agent
frames do not. The launch call's result ends the subagent's turn with a RESULT and an END owned
by it. Each stream is modelled on a real headless run, cut down to the fields its converter
reads, and goes through ``convert_line``: the Codex worker's call, and a wrapper of the
``convert_event`` the other workers call on the line they decode.
"""

from __future__ import annotations

import io
import json
from collections import namedtuple
from collections.abc import Callable
from contextlib import redirect_stdout
from dataclasses import dataclass
from typing import Protocol

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import TaskPayload

from flow_sdk.builtin.agentic_process.cli_drivers.codex.event_to_flowdata import CodexEventConverter
from flow_sdk.builtin.agentic_process.cli_drivers.copilot.event_to_flowdata import CopilotEventConverter
from flow_sdk.builtin.agentic_process.cli_drivers.deepagents.event_to_flowdata import DeepAgentsEventConverter
from flow_sdk.builtin.agentic_process.cli_drivers.deepagents.runner import Emitter, TurnTranslator
from flow_sdk.builtin.agentic_process.cli_drivers.opencode.event_to_flowdata import OpenCodeEventConverter
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
from tests.unit.test_subagent_turn_end import End, ends

Event = dict[str, object]

FIRST = "call-first"
SECOND = "call-second"
#: Codex names a subagent by its thread; that id stands for the ``spawn_agent`` call.
THREAD = "thread-sub"

CONVERSATION = {"chat", "reasoning", "user-message", "tool-call", "tool-result"}

#: One LangGraph ``astream(stream_mode=["updates", "tasks"], subgraphs=True)`` item.
Chunk = namedtuple("Chunk", "namespace mode data")


class Converter(Protocol):
    def convert_line(self, line: str) -> list[FlowData]: ...


def lines(*events: Event) -> list[str]:
    return [json.dumps(event) for event in events]


def codex(failed: bool) -> list[str]:
    def item(**fields: object) -> Event:
        return {"type": "item.completed", "item": fields}

    collab = {"type": "collab_tool_call", "receiver_thread_ids": [THREAD]}
    started = {THREAD: {"status": "pending_init"}}
    ended = {THREAD: {"status": "errored" if failed else "completed", "message": "PAPAYA"}}
    return lines(
        item(id="item_0", type="agent_message", text="delegating"),
        item(id="item_1", tool="spawn_agent", prompt="read note.txt", agents_states=started, **collab),
        item(id="item_2", tool="wait", agents_states=ended, **collab),
        item(id="item_3", type="agent_message", text="DONE PAPAYA"),
    )


def copilot(failed: bool) -> list[str]:
    def event(kind: str, agent: str = "", **data: object) -> Event:
        return {"type": kind, "data": data, **({"agentId": agent} if agent else {})}

    task = {"name": "task", "arguments": {"description": "read note.txt", "prompt": "read note.txt"}}
    return lines(
        event("user.message", content="delegate twice"),
        event("assistant.message", toolRequests=[{**task, "toolCallId": FIRST}, {**task, "toolCallId": SECOND}]),
        event("subagent.started", "agent-1", toolCallId=FIRST),
        event("subagent.started", "agent-2", toolCallId=SECOND),
        event("user.message", "agent-1", content="first: prompt"),
        event("assistant.message_delta", "agent-1", messageId="msg-1", deltaContent="first: reading"),
        event("tool.execution_start", "agent-2", toolCallId="call-view", toolName="view", arguments={"path": "a"}),
        event("tool.execution_complete", "agent-2", toolCallId="call-view", success=True, result={"content": "PAPAYA"}),
        event("subagent.completed", "agent-1", toolCallId=FIRST),
        event("tool.execution_complete", toolCallId=FIRST, success=not failed, result={"content": "PAPAYA"}),
        event("tool.execution_complete", toolCallId=SECOND, success=True, result={"content": "PAPAYA"}),
        event("assistant.message", content="DONE"),
    )


def opencode(failed: bool) -> list[str]:
    task = {
        "type": "tool",
        "tool": "task",
        "callID": FIRST,
        "state": {
            "status": "error" if failed else "completed",
            "input": {"prompt": "read note.txt"},
            "output": "PAPAYA",
        },
    }
    return lines(
        {"type": "tool_use", "sessionID": "ses-main", "part": task},
        {"type": "text", "sessionID": "ses-main", "part": {"type": "text", "text": "DONE PAPAYA"}},
    )


def tool_call(name: str, call_id: str) -> dict[str, object]:
    return {"name": name, "args": {}, "id": call_id, "type": "tool_call"}


def deepagents(failed: bool) -> list[str]:
    """What the runner prints for the LangGraph chunks of two ``task`` calls running at once."""
    first, second, ls = tool_call("task", FIRST), tool_call("task", SECOND), tool_call("ls", "call-ls")
    status = "error" if failed else "success"
    chunks = [
        Chunk((), "updates", {"model": {"messages": [AIMessage("delegating", tool_calls=[first, second])]}}),
        Chunk((), "tasks", TaskPayload(id="task-1", name="tools", input=[first], triggers=["__pregel_push"])),
        Chunk((), "tasks", TaskPayload(id="task-2", name="tools", input=[second], triggers=["__pregel_push"])),
        Chunk(("tools:task-1",), "updates", {"model": {"messages": [AIMessage("first: reading", tool_calls=[ls])]}}),
        Chunk(("tools:task-2",), "updates", {"model": {"messages": [AIMessage("second: done")]}}),
        Chunk(("tools:task-1",), "updates", {"tools": {"messages": [ToolMessage("note.txt", tool_call_id="call-ls")]}}),
        Chunk((), "updates", {"tools": {"messages": [ToolMessage("PAPAYA", tool_call_id=FIRST, status=status)]}}),
        Chunk((), "updates", {"tools": {"messages": [ToolMessage("PAPAYA", tool_call_id=SECOND)]}}),
        Chunk((), "updates", {"model": {"messages": [AIMessage("DONE")]}}),
    ]
    translator, stdout = TurnTranslator(Emitter("session-1"), model="scripted"), io.StringIO()
    with redirect_stdout(stdout):
        for chunk in chunks:  # as ``run_turn`` dispatches them
            if chunk.mode == "tasks":
                translator.feed_task(chunk.data)
            else:
                translator.feed(chunk.namespace, chunk.data)
    return stdout.getvalue().splitlines()


@dataclass(frozen=True)
class Cli:
    converter: Callable[[], Converter]
    #: The CLI's stdout for one turn that launches a subagent; ``True``: the launch call fails.
    stream: Callable[[bool], list[str]]
    #: The id the CLI's (first) subagent is known by.
    launch: str


CLIS = {
    "codex": Cli(CodexEventConverter, codex, THREAD),
    "copilot": Cli(CopilotEventConverter, copilot, FIRST),
    "opencode": Cli(OpenCodeEventConverter, opencode, FIRST),
    "deepagents": Cli(DeepAgentsEventConverter, deepagents, FIRST),
}


def frames_of(cli: str, *, failed: bool = False) -> list[FlowData]:
    converter = CLIS[cli].converter()
    return [frame for line in CLIS[cli].stream(failed) for frame in converter.convert_line(line)]


def label(frame: FlowData) -> str:
    kind = str(frame.attributes["element-type"])
    detail = frame.attributes["tool-use-id"] if kind in ("tool-call", "tool-result") else frame.flow_value
    return f"{kind} {detail}"


def by_agent(frames: list[FlowData]) -> dict[str | None, list[str]]:
    """Each agent's conversation frames, keyed by ``owned_by_agent`` (``None``: the main agent)."""
    grouped: dict[str | None, list[str]] = {}
    for frame in frames:
        if str(frame.attributes["element-type"]) in CONVERSATION:
            grouped.setdefault(frame.attributes.get("owned_by_agent"), []).append(label(frame))
    return grouped


def test_copilot_subagent_events_are_owned_by_the_task_call_that_started_their_agent() -> None:
    assert by_agent(frames_of("copilot")) == {
        None: [
            "user-message delegate twice",
            f"tool-call {FIRST}",
            f"tool-call {SECOND}",
            f"tool-result {FIRST}",
            f"tool-result {SECOND}",
            "chat DONE",
        ],
        FIRST: ["user-message first: prompt", "chat first: reading"],
        SECOND: ["tool-call call-view", "tool-result call-view"],
    }


def test_deepagents_subgraph_events_are_owned_by_the_task_call_running_the_subgraph() -> None:
    assert by_agent(frames_of("deepagents")) == {
        None: [
            f"tool-call {FIRST}",
            f"tool-call {SECOND}",
            "chat delegating",
            f"tool-result {FIRST}",
            f"tool-result {SECOND}",
            "chat DONE",
        ],
        FIRST: ["tool-call call-ls", "chat first: reading", "tool-result call-ls"],
        SECOND: ["chat second: done"],
    }


@pytest.mark.parametrize("cli", ["codex", "opencode"])
def test_codex_and_opencode_never_stream_a_subagents_output_so_only_its_turn_end_is_owned(cli: str) -> None:
    frames = frames_of(cli)
    assert set(by_agent(frames)) == {None}
    assert [str(f.attributes["element-type"]) for f in frames if "owned_by_agent" in f.attributes] == ["result", "end"]


@pytest.mark.parametrize("cli", list(CLIS))
@pytest.mark.parametrize(("failed", "outcome"), [(False, "success"), (True, "error")])
def test_the_launch_calls_result_ends_the_subagents_turn(cli: str, failed: bool, outcome: str) -> None:
    frames, launch = frames_of(cli, failed=failed), CLIS[cli].launch
    after_result = frames[[label(f) for f in frames].index(f"tool-result {launch}") + 1 :]
    turn_end = [End("result", outcome, launch), End("end", None, launch)]
    assert ends(after_result[:2]) == turn_end
    assert after_result[0].attributes["subtype"] == "subagent"
    assert [end for end in ends(frames) if end.owner == launch] == turn_end
