"""Copilot tail-status: ``assistant.turn_end`` means the turn is done and the
PTY sits at its prompt — IDLE, not THINKING. Mapping it to THINKING pinned
finished copilot sessions as perpetually busy (composer disabled, queue drain
blocked). The chat busy gate (``isWorkerRunning``) leans on this."""

import json
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.copilot.status import copilot_open_permission, copilot_tail_status
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus
from tests.utils.session_status import live_worker

_TURN = [
    {"type": "session.start", "data": {"sessionId": "s1"}},
    {"type": "user.message", "data": {"content": "hi"}},
    {"type": "assistant.message", "data": {"content": "hello"}},
    {"type": "assistant.turn_end", "data": {"turnId": "0"}},
]


def test_turn_end_is_idle(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in _TURN) + "\n")
    assert copilot_tail_status(path) == WorkerStatus.IDLE


def test_session_error_is_error(tmp_path):
    path = tmp_path / "events.jsonl"
    events = [
        {"type": "session.start", "data": {"sessionId": "s1"}},
        {"type": "user.message", "data": {"content": "hi"}},
        {"type": "session.error", "data": {"message": "CAPIError: 400 model auto not allowed"}},
    ]
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    assert copilot_tail_status(path) == WorkerStatus.ERROR


@pytest.mark.parametrize("prefix,status,busy", [
    (3, WorkerStatus.INITIALIZING, True),
    (20, WorkerStatus.WORKING, True),
    (30, WorkerStatus.THINKING, True),
    (31, WorkerStatus.IDLE, False),
    (32, WorkerStatus.IDLE, False),
    (34, WorkerStatus.IDLE, False),
    (36, WorkerStatus.IDLE, False),
    (42, WorkerStatus.IDLE, False),
    (43, WorkerStatus.COMPLETE, False),
])
async def test_native_pty_bookkeeping_preserves_turn_status(tmp_path, monkeypatch, prefix, status, busy):
    # Copilot 1.0.83 browser capture: two real turns, shutdown, then idle resume.
    # Event order/status payloads retained; system prompts and telemetry removed.
    monkeypatch.setenv("FLOWPAD_COPILOT_HOME", str(tmp_path / "copilot"))
    reset_instance_settings()
    process = AgenticProcess(id=mint_uuid(), worker_type=WorkerType.COPILOT,
                             session_id="d9a04cec-8f3c-4bc7-8625-78b3eabb8ae2",
                             status="ready", pty_mode=True)
    live_worker(process)  # the native PTY worker writing this transcript is alive
    path = get_instance_settings().copilot_session_state_dir / process.session_id / "events.jsonl"
    path.parent.mkdir(parents=True)
    capture = Path(__file__).parent / "resources" / "transcripts" / "copilot_pty_status_1_0_83.jsonl"
    path.write_text("\n".join(capture.read_text().splitlines()[:prefix]) + "\n")
    await process.follow_worker()  # the transcript flush moves a terminal turn onto the saved status
    response = await process.get_status()
    assert response.data["worker_status"] == status
    assert response.data["busy"] is busy


def _tool(event: str, call_id: str) -> dict:
    return {"type": f"tool.execution_{event}", "data": {"toolCallId": call_id}}


_PROMPT = [{"type": "user.message", "data": {"content": "hi"}}, {"type": "assistant.turn_start", "data": {}}]
_ASKS_A_TOOL = {"type": "assistant.message", "data": {"content": "", "toolRequests": [{"toolCallId": "a"}]}}
_ABORT, _END, _SHUTDOWN = {"type": "abort", "data": {}}, {"type": "assistant.turn_end"}, {"type": "session.shutdown"}


@pytest.mark.parametrize("tail,status", [
    ([_ASKS_A_TOOL, _tool("start", "a"), _ABORT, _END], WorkerStatus.INTERRUPTED),
    ([_ASKS_A_TOOL, _tool("start", "a"), _ABORT, _END, _SHUTDOWN], WorkerStatus.INTERRUPTED),
    ([_ASKS_A_TOOL, _tool("start", "a"), _END, _SHUTDOWN], WorkerStatus.INTERRUPTED),
    ([_END, _SHUTDOWN], WorkerStatus.INTERRUPTED),
    ([_END, {"type": "session.error", "data": {}}, _SHUTDOWN], WorkerStatus.ERROR),
    ([_ASKS_A_TOOL, _tool("start", "a"), _tool("complete", "a"), _END, _SHUTDOWN], WorkerStatus.INTERRUPTED),
    # Every step closes with turn_end: after a tool returned, the next step follows.
    ([_ASKS_A_TOOL, _tool("start", "a"), _tool("complete", "a"), _END], WorkerStatus.THINKING),
    ([{"type": "assistant.message", "data": {"content": "hello"}}, _END, _SHUTDOWN], WorkerStatus.COMPLETE),
    ([{"type": "result", "exitCode": 143}], WorkerStatus.INTERRUPTED),
], ids=["stop", "killed-chat", "killed-terminal", "stopped-while-thinking", "failed", "killed-between-steps",
        "between-steps", "finished", "killed-result"])
def test_a_cut_turn_is_told_from_a_finished_one(tmp_path, tail, status):
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in [*_PROMPT, *tail]) + "\n")
    assert copilot_tail_status(path) == status


@pytest.mark.parametrize("before,after", [("working", "ready.done"), ("ready", "ready"), ("starting", "starting")])
async def test_a_terminal_back_at_its_prompt_ends_only_a_running_turn(before, after):
    process = AgenticProcess(id=mint_uuid(), worker_type=WorkerType.COPILOT, status=before, pty_mode=True)
    await process.follow_worker(WorkerStatus.IDLE)
    assert process.status == after


def test_an_open_permission_prompt_is_the_one_nobody_answered(tmp_path):
    def asked(request_id: str, command: str) -> dict:
        request = {"kind": "shell", "fullCommandText": command}
        return {"type": "permission.requested", "data": {"requestId": request_id, "permissionRequest": request}}

    path = tmp_path / "events.jsonl"
    done = {"type": "permission.completed", "data": {"requestId": "r1", "result": {"kind": "approved"}}}
    events = [*_TURN[:2], asked("r1", "ls"), done, asked("r2", "rm -rf build")]
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    assert copilot_open_permission(path) == {"tool_name": "shell", "input": {"command": "rm -rf build"}}
    path.write_text("\n".join(json.dumps(e) for e in events[:-1]) + "\n")
    assert copilot_open_permission(path) is None
