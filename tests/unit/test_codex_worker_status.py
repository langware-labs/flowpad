"""Codex worker status consolidation tests.

These cover both Codex transcript sources:
- process-local stream JSONL from ``codex exec --json``;
- global rollout JSONL from visible/open Codex TUI sessions.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, WorkerStatus
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.cli_drivers import AgenticProcessContextKey
from flow_sdk.builtin.agentic_process.cli_drivers.codex.driver import CodexDriver
from flow_sdk.builtin.agentic_process.cli_drivers.codex.status import (
    codex_tail,
    codex_tail_status,
    codex_turn_error_reason,
)
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import reset_instance_settings
from tests.utils.session_status import set_status


@pytest.fixture()
def isolated_instance_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    codex_home = tmp_path / ".codex"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("FS_RECORD_PATH", str(tmp_path / "records"))
    reset_instance_settings()
    yield codex_home
    reset_instance_settings()


def _write_jsonl(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(entry) for entry in entries), encoding="utf-8")


def _rollout_path(codex_home: Path, session_id: str) -> Path:
    return codex_home / "sessions" / "2026" / "03" / "11" / (
        f"rollout-2026-03-11T17-02-01-{session_id}.jsonl"
    )


def test_codex_stream_turn_completed_is_complete(tmp_path: Path):
    transcript = tmp_path / "codex_stream.jsonl"
    _write_jsonl(transcript, [
        {"type": "thread.started", "thread_id": "sid"},
        {"type": "turn.started"},
        {"type": "item.started", "item": {"type": "agent_message"}},
        {"type": "turn.completed"},
    ])

    assert codex_tail_status(transcript) == WorkerStatus.COMPLETE


def test_codex_rollout_task_complete_is_complete(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        {"type": "session_meta", "payload": {"id": "sid", "cwd": "/repo"}},
        {"type": "event_msg", "payload": {"type": "task_started"}},
        {"type": "event_msg", "payload": {"type": "task_complete"}},
    ])

    assert codex_tail_status(transcript) == WorkerStatus.COMPLETE


def test_codex_rollout_final_answer_alone_does_not_end_the_turn(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        {"type": "session_meta", "payload": {"id": "sid", "cwd": "/repo"}},
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "phase": "final_answer",
                "content": [{"type": "output_text", "text": "done"}],
            },
        },
        {"type": "event_msg", "payload": {"type": "token_count"}},
    ])
    # ``task_complete`` ends a turn; a turn can keep working after its ``final_answer``.
    assert codex_tail_status(transcript) == WorkerStatus.THINKING


def test_codex_rollout_user_message_is_waiting_when_active(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        {"type": "session_meta", "payload": {"id": "sid", "cwd": "/repo"}},
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "work"}],
            },
        },
    ])

    assert codex_tail_status(transcript) == WorkerStatus.WORKING


def test_codex_rollout_tool_begin_is_tool_running_when_active(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        {"type": "session_meta", "payload": {"id": "sid", "cwd": "/repo"}},
        {"type": "event_msg", "payload": {"type": "exec_command_begin", "call_id": "call-1"}},
    ])

    assert codex_tail_status(transcript) == WorkerStatus.TOOL_RUNNING


def test_codex_rollout_tool_call_is_tool_call_when_active(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        {"type": "session_meta", "payload": {"id": "sid", "cwd": "/repo"}},
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "shell",
                "call_id": "call-1",
                "arguments": "{}",
            },
        },
    ])

    assert codex_tail_status(transcript) == WorkerStatus.TOOL_CALL


def test_codex_rollout_stale_nonterminal_signal_is_inactive(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        {"type": "session_meta", "payload": {"id": "sid", "cwd": "/repo"}},
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "work"}],
            },
        },
    ])
    old = time.time() - 900
    os.utime(transcript, (old, old))

    assert codex_tail_status(transcript) == WorkerStatus.INACTIVE


def test_codex_driver_falls_back_to_rollout_by_session_id(isolated_instance_paths: Path):
    session_id = "019cdd6b-49a7-7480-9da1-aaaaaaaaaaaa"
    rollout = _rollout_path(isolated_instance_paths, session_id)
    _write_jsonl(rollout, [
        {"type": "session_meta", "payload": {"id": session_id, "cwd": "/repo"}},
        {"type": "event_msg", "payload": {"type": "task_complete"}},
    ])
    proc = AgenticProcess(worker_type=WorkerType.CODEX, session_id=session_id)

    assert CodexDriver().transcript_path(proc) == rollout


def test_codex_driver_falls_back_to_recent_rollout_by_workdir(
    isolated_instance_paths: Path,
    tmp_path: Path,
):
    workdir = tmp_path / "repo"
    workdir.mkdir()
    real_session_id = "019cdd6b-49a7-7480-9da1-bbbbbbbbbbbb"
    rollout = _rollout_path(isolated_instance_paths, real_session_id)
    _write_jsonl(rollout, [
        {
            "type": "session_meta",
            "payload": {"id": real_session_id, "cwd": str(workdir)},
        },
        {"type": "event_msg", "payload": {"type": "task_started"}},
    ])
    proc = AgenticProcess(
        worker_type=WorkerType.CODEX,
        session_id="flowpad-preassigned-session-id",
        workdir=str(workdir),
        # The fallback is bounded by the worker's own launch; unlaunched owns none.
        context_data={AgenticProcessContextKey.WORKER_STARTED_AT.value: datetime.now(tz=timezone.utc).isoformat()},
    )
    proc.updated_date = datetime.now(tz=timezone.utc)

    assert CodexDriver().transcript_path(proc) == rollout


def test_agentic_process_running_missing_transcript_is_none_and_ready(
    isolated_instance_paths: Path,
):
    # A RUNNING worker with no transcript yet is spawned-and-idle, waiting for its
    # first prompt. Under the realigned RAW model there is nothing to derive, so
    # the raw status is None; the ready/busy meaning comes from is_turn_busy, and
    # with no turn in flight the process is READY (not pinned on a spinner).
    from flow_sdk.builtin.agentic_process.status_predicates import is_ready_for_input

    proc = AgenticProcess(worker_type=WorkerType.CODEX, session_id="missing")
    set_status(proc, ss.READY)

    assert proc._discover_status_from_transcript() is None
    assert is_ready_for_input(proc) is True


def test_agentic_process_starting_missing_transcript_is_initializing(
    isolated_instance_paths: Path,
):
    # STARTING with no transcript is the real lifecycle boot → INITIALIZING.
    proc = AgenticProcess(worker_type=WorkerType.CODEX, session_id="missing")
    set_status(proc, ss.STARTING)

    assert proc._discover_status_from_transcript() == WorkerStatus.INITIALIZING


def _event(kind: str, **payload) -> dict:
    return {"type": "event_msg", "payload": {"type": kind, **payload}}


def _call(name: str, call_id: str = "call-1", **payload) -> dict:
    kind = "custom_tool_call" if "input" in payload else "function_call"
    return {"type": "response_item", "payload": {"type": kind, "name": name, "call_id": call_id, **payload}}


def _user(text: str) -> dict:
    content = [{"type": "input_text", "text": text}]
    return {"type": "response_item", "payload": {"type": "message", "role": "user", "content": content}}


@pytest.mark.parametrize(
    "ask",
    [
        _call("request_user_input", arguments='{"questions": []}'),
        _call("exec", input="text(await tools.message_user__request_user_input({questions: []}))"),
    ],
    ids=["direct", "inside-exec"],
)
def test_codex_unanswered_question_waits_for_the_person_even_when_stale(tmp_path: Path, ask: dict):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [_event("task_started"), ask, _event("token_count")])
    old = time.time() - 900
    os.utime(transcript, (old, old))

    assert codex_tail(transcript)[:2] == (WorkerStatus.PENDING_USER, "question")


def test_codex_answered_question_is_working_again(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    answer = {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "call-1"}}
    _write_jsonl(transcript, [_event("task_started"), _call("request_user_input"), answer])

    assert codex_tail_status(transcript) == WorkerStatus.THINKING


@pytest.mark.parametrize(
    ("item", "found"),
    [
        ({"type": "Plan", "text": "# The plan"}, (WorkerStatus.PENDING_USER, "plan")),
        (
            {"type": "AgentMessage", "delivery": "async", "questions": [{"title": "Which?"}]},
            (WorkerStatus.PENDING_USER, "question"),
        ),
        ({"type": "AgentMessage"}, (WorkerStatus.COMPLETE, None)),  # the earlier turn's plan is not this turn's
    ],
    ids=["plan", "async-question", "plain-answer"],
)
def test_codex_finished_turn_reads_what_it_left_for_the_person(tmp_path: Path, item: dict, found: tuple):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        _event("task_started"),
        _event("item_completed", item={"type": "Plan", "text": "an earlier turn's plan"}),
        _event("task_complete"),
        _event("task_started"),
        _event("item_completed", item=item),
        _event("task_complete"),
    ])

    assert codex_tail(transcript)[:2] == found


def test_codex_failed_turn_is_an_error_with_its_sentence(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    failed = _event("task_complete", turn_id="t1", error={"message": "unexpected status 401 Unauthorized"})
    _write_jsonl(transcript, [_event("task_started"), failed])

    found = codex_tail(transcript)
    assert found.status == WorkerStatus.ERROR
    assert codex_turn_error_reason(found.error.text) == "signed_out"


@pytest.mark.parametrize(
    ("tail_entry", "expected"),
    [
        ({"type": "turn.failed", "error": {"message": "400 model not allowed"}}, "400 model not allowed"),
        ({"type": "error", "message": "unexpected status 401 Unauthorized"}, "unexpected status 401 Unauthorized"),
    ],
)
def test_codex_stream_error_extracts_detail(tmp_path: Path, tail_entry: dict, expected: str):
    transcript = tmp_path / "codex_stream.jsonl"
    _write_jsonl(transcript, [{"type": "thread.started", "thread_id": "sid"}, {"type": "turn.started"}, tail_entry])

    found = codex_tail(transcript)
    assert found.status == WorkerStatus.ERROR
    assert found.error is not None and found.error.text == expected


def test_codex_oversized_last_line_does_not_hide_the_status(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    huge = _event("item_completed", item={"type": "CommandExecution", "output": "x" * 200_000})
    _write_jsonl(transcript, [_event("task_started"), _event("task_complete"), huge])

    assert codex_tail_status(transcript) == WorkerStatus.COMPLETE


def test_codex_subagent_notification_after_the_turn_is_not_work(tmp_path: Path):
    transcript = tmp_path / "rollout.jsonl"
    _write_jsonl(transcript, [
        _event("task_started"),
        _event("task_complete"),
        _user('<subagent_notification>\n{"status": {"completed": "done"}}'),
    ])

    assert codex_tail_status(transcript) == WorkerStatus.COMPLETE
