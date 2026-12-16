"""A session's subagents are decided by the backend from its live frames and published on the
process as ``subagents``; the UI only renders the list. FLOWPAD-2352."""

from __future__ import annotations

from collections import namedtuple

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.subagent_envelope import subagent_turn_end
from flow_sdk.builtin.agentic_process.subagent_substreams import (
    SubagentState,
    SubagentSubstreams,
)
from flow_sdk.builtin.agentic_process.worker_turns import WorkerTurns
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData

Listed = namedtuple("Listed", "id state runs")

T0, T1, T2 = "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:05+00:00", "2026-01-01T00:00:09+00:00"


def frame(
    kind: str, text: str = "", *, owner: str = "", at: str = T0, message: str = "", **attributes: str
) -> FlowData:
    attrs = {"element-type": kind, **attributes}
    if owner:
        attrs["owned_by_agent"] = owner
    entry = {"transcript_entry": {"entry_id": message}} if message else None
    return FlowData(flow_value=text, attributes=attrs, created_time=at, process_entry=entry)


def spawn(call_id: str, name: str = "", *, owner: str = "", at: str = T0) -> FlowData:
    return frame(
        "tool-call", owner=owner, at=at, subtype="agent_spawn", **{"tool-use-id": call_id, "agent-description": name}
    )


def feed(tracked: SubagentSubstreams, *frames: FlowData) -> bool:
    return any([tracked.feed(fd) for fd in frames])


def listed(tracked: SubagentSubstreams) -> list[Listed]:
    return [Listed(agent.id, agent.state, agent.runs) for agent in tracked.snapshot()]


def test_a_launch_lists_the_subagent_with_its_name_and_start() -> None:
    tracked = SubagentSubstreams()
    assert feed(tracked, spawn("call-1", "Count files", at=T1))
    [agent] = tracked.snapshot()
    assert (agent.id, agent.name, agent.state, agent.started_at, agent.has_output) == (
        "call-1",
        "Count files",
        None,
        T1,
        False,
    )


@pytest.mark.parametrize(("failed", "state"), [(False, SubagentState.DONE), (True, SubagentState.STOPPED)])
def test_its_own_turn_end_finishes_it(failed: bool, state: SubagentState) -> None:
    tracked = SubagentSubstreams()
    feed(tracked, spawn("call-1"), frame("chat", "working", owner="call-1"))
    assert feed(tracked, *subagent_turn_end("call-1", failed=failed))
    assert listed(tracked) == [Listed("call-1", state, 0)]


def test_a_prompt_after_its_end_starts_a_new_run() -> None:
    tracked = SubagentSubstreams()
    feed(tracked, spawn("call-1", at=T0), *subagent_turn_end("call-1", failed=False))
    assert feed(tracked, frame("user-message", "again", owner="call-1", at=T2))
    [agent] = tracked.snapshot()
    assert (agent.state, agent.runs, agent.started_at) == (SubagentState.RUNNING, 1, T2)


def test_a_nested_subagent_is_listed_beside_its_parent_in_start_order() -> None:
    tracked = SubagentSubstreams()
    feed(tracked, spawn("call-parent", "Parent"), spawn("call-child", "Child", owner="call-parent"))
    assert [agent.name for agent in tracked.snapshot()] == ["Parent", "Child"]


def test_its_last_words_join_one_messages_deltas_and_a_new_message_or_a_call_starts_them_over() -> None:
    tracked = SubagentSubstreams()
    feed(
        tracked,
        spawn("call-1"),
        frame("chat", "Hel", owner="call-1", message="m1"),
        frame("chat", "lo", owner="call-1", message="m1"),
    )
    assert tracked.snapshot()[0].last_words == "Hello"
    feed(tracked, frame("chat", "Reading.", owner="call-1", message="m2"))
    assert tracked.snapshot()[0].last_words == "Reading."
    feed(tracked, frame("tool-call", owner="call-1"), frame("chat", "Done.", owner="call-1", message="m2"))
    assert tracked.snapshot()[0].last_words == "Done."


def test_its_words_alone_do_not_change_the_list() -> None:
    tracked = SubagentSubstreams()
    assert feed(tracked, spawn("call-1"), frame("chat", "first", owner="call-1"))
    assert not feed(tracked, frame("chat", "second", owner="call-1"))


def test_a_subagent_whose_cli_streams_nothing_shows_its_calls_answer() -> None:
    tracked = SubagentSubstreams()
    answer = frame("tool-result", "\n12 files\n", **{"tool-use-id": "call-1"})
    feed(tracked, spawn("call-1"), answer, *subagent_turn_end("call-1", failed=False))
    [agent] = tracked.snapshot()
    assert (agent.state, agent.has_output, agent.last_words) == (SubagentState.DONE, False, "12 files")


@pytest.fixture
def process(monkeypatch: pytest.MonkeyPatch) -> AgenticProcess:
    async def notify_updated(_self: AgenticProcess) -> None:
        return None

    monkeypatch.setattr(AgenticProcess, "notify_updated", notify_updated)
    return AgenticProcess(id=mint_uuid(), worker_type="claude_code")


async def test_routed_frames_reach_the_process_api_data(process: AgenticProcess) -> None:
    turns = WorkerTurns(process, worker=None, log_prefix="test")
    frames = [spawn("call-1", "Count files"), frame("chat", "on it", owner="call-1")]
    for fd in [*frames, *subagent_turn_end("call-1", failed=False)]:
        await turns.route(fd)
    [agent] = process.model_dump(mode="json")["subagents"]
    assert (agent["id"], agent["name"], agent["state"], agent["last_words"]) == (
        "call-1",
        "Count files",
        "done",
        "on it",
    )
