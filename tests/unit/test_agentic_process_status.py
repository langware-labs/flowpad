"""Unit tests for the two-axis status model on AgenticProcess.

Covers:
- ``WorkerStatus`` (the worker's raw state) enum definitions
- set literals (running/terminal) matching the shared fixture
- ``is_ready_for_input`` predicate truth-table
- ``_tail_status`` mapping for every canonical WorkerStatus value + UNKNOWN fallback
- regression guards: ``is_active`` and ``waiting_for_prompt`` are gone
- lifecycle transitions via the public writer surface

See ``test_fixtures/status_sets.json`` — the single source of truth for the set
literals, shared with the TS vitest ``set parity`` test.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, WorkerStatus
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.status_predicates import (
    WorkerMode,
    get_worker_mode,
)
from flow_sdk.transcript_analyzer.worker_status import (
    _IGNORED_TYPES,
    _RUNNING_STATUSES,
    _TAIL_BYTES,
    _TERMINAL_STATUSES,
    _tail_status,
    tail_status_detail,
)
from tests.utils.session_status import live_worker, set_status

FIXTURE_PATH = Path(__file__).parent.parent.parent / "test_fixtures" / "status_sets.json"


@pytest.fixture(scope="module")
def status_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text())


# ── Set parity (against shared fixture) ──────────────────────────────────────


def test_running_set_matches_spec(status_fixture):
    """Python ``_RUNNING_STATUSES`` must equal the shared fixture literal."""
    expected = {WorkerStatus(v) for v in status_fixture["worker_running"]}
    assert _RUNNING_STATUSES == expected


def test_terminal_set_matches_spec(status_fixture):
    """Python ``_TERMINAL_STATUSES`` must equal the shared fixture literal."""
    expected = {WorkerStatus(v) for v in status_fixture["worker_terminal"]}
    assert _TERMINAL_STATUSES == expected


def test_error_set_matches_spec(status_fixture):
    """Python ``_ERROR_STATUSES`` must equal the shared fixture literal
    (``worker_execution_error``), kept in parity with the TS ``ERROR_WORKER_STATUSES``."""
    from flow_sdk.transcript_analyzer.worker_status import _ERROR_STATUSES

    expected = {WorkerStatus(v) for v in status_fixture["worker_execution_error"]}
    assert _ERROR_STATUSES == expected


def test_busy_worker_set_matches_spec(status_fixture):
    """Python ``_BUSY_WORKER_STATUSES`` (the raw worker states that make a turn
    ``busy``) must equal the shared fixture ``worker_busy`` literal — the same
    key the TS parity describe asserts against ``WORKER_BUSY_STATUSES``. Pins the
    busy predicate to one source of truth: ``{initializing, working, thinking,
    tool_call, tool_running}`` (api_error excluded — it maps to a *ready* process
    status)."""
    from flow_sdk.builtin.agentic_process.status_predicates import _BUSY_WORKER_STATUSES

    expected = {WorkerStatus(v) for v in status_fixture["worker_busy"]}
    assert _BUSY_WORKER_STATUSES == expected


# ── classify_execution_mode truth table ──────────────────────────────────────


def test_classify_execution_mode_truth_table():
    from flow_sdk.transcript_analyzer.worker_status import ExecutionMode, classify_execution_mode

    # Not live → None.
    for s in ("new", "stopping", "stopped", "failed"):
        assert classify_execution_mode(status=s, worker_status=None, pty_mode=True) is None

    # Live PTY / CLI split — keyed on the transport ``pty_mode``, not ``visible``.
    for s in ("running", "starting"):
        assert classify_execution_mode(status=s, worker_status=None, pty_mode=True) == ExecutionMode.INTERACTIVE
        assert classify_execution_mode(status=s, worker_status=None, pty_mode=False) == ExecutionMode.BACKGROUND

    # Error worker_status wins over transport, for both PTY and CLI.
    for w in ("error", "api_timeout", "inactive"):
        assert classify_execution_mode(status="running", worker_status=w, pty_mode=True) == ExecutionMode.ERROR
        assert classify_execution_mode(status="running", worker_status=w, pty_mode=False) == ExecutionMode.ERROR

    # Dead PTY pid → Error; CLI without pid liveness stays Background.
    assert (
        classify_execution_mode(status="running", worker_status=None, pty_mode=True, pid_alive=False)
        == ExecutionMode.ERROR
    )
    assert classify_execution_mode(status="running", worker_status=None, pty_mode=False) == ExecutionMode.BACKGROUND


def test_classify_execution_mode_hidden_live_pty_is_interactive():
    """A hidden live PTY (visible=False but pty_mode=True) is a PTY worker →
    INTERACTIVE, NOT the headless BACKGROUND bucket. Pins the transport-keyed
    contract that the old ``visible``-keyed classifier got wrong."""
    from flow_sdk.transcript_analyzer.worker_status import ExecutionMode, classify_execution_mode

    assert classify_execution_mode(status="running", worker_status=None, pty_mode=True) == ExecutionMode.INTERACTIVE
    # And a dead-PID hidden PTY still surfaces as Error (rule 2 keys on pty_mode).
    assert (
        classify_execution_mode(status="running", worker_status=None, pty_mode=True, pid_alive=False)
        == ExecutionMode.ERROR
    )


# ── WorkerStatus enum shape ──────────────────────────────────────────────────


EXPECTED_WORKER_VALUES = {
    "initializing",
    "idle",
    "complete",
    "error",
    "interrupted",
    "inactive",
    "working",
    "thinking",
    "tool_call",
    "tool_running",
    "api_error",
    "api_timeout",
    "pending_user",
    "background_work",
    "unknown",
}


def test_worker_status_values_match_spec():
    assert {s.value for s in WorkerStatus} == EXPECTED_WORKER_VALUES


@pytest.mark.parametrize("removed_name", ["NEW", "INIT", "EMPTY", "PAUSED", "STEPPING"])
def test_worker_status_removed_values(removed_name):
    """Values removed in the consolidation must not resolve."""
    with pytest.raises(AttributeError):
        _ = getattr(WorkerStatus, removed_name)


def test_worker_status_new_values_present():
    """Both rename results must be directly accessible."""
    assert WorkerStatus.INITIALIZING.value == "initializing"
    assert WorkerStatus.UNKNOWN.value == "unknown"


# ── _tail_status mapping ─────────────────────────────────────────────────────


def _write_jsonl(path: Path, entries: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(e) for e in entries))


def test_tail_status_missing_file_is_initializing(tmp_path: Path):
    """No JSONL file yet → worker is initialising."""
    assert _tail_status(tmp_path / "nope.jsonl") == WorkerStatus.INITIALIZING


def test_tail_status_empty_file_is_initializing(tmp_path: Path):
    """Empty JSONL (no parseable lines) → initialising."""
    f = tmp_path / "session.jsonl"
    f.write_text("")
    assert _tail_status(f) == WorkerStatus.INITIALIZING


def test_tail_status_end_turn_is_complete(tmp_path: Path):
    """Assistant stop_reason=end_turn → COMPLETE."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn", "content": []}},
        ],
    )
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_a_refused_turn_ends_as_error(tmp_path: Path):
    """Nir's live-session turn (2026-11-17): the safeguards refused it twice and the CLI
    ended cleanly. Read as WORKING, the host reported a worker that died mid-turn."""
    sid = "3b4b38b4-94b4-4a0e-91ca-898cf7badf19"
    refused = {"role": "assistant", "stop_reason": "refusal"}
    f = tmp_path / f"{sid}.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "sessionId": sid, "message": {"role": "user", "content": "READ-ONLY ..."}},
            {
                "type": "assistant",
                "sessionId": sid,
                "message": {**refused, "content": [{"type": "thinking", "thinking": "x"}]},
            },
            {
                "type": "system",
                "subtype": "model_refusal_no_fallback",
                "sessionId": sid,
                "content": "",
                "level": "warning",
            },
            {
                "type": "assistant",
                "sessionId": sid,
                "isApiErrorMessage": True,
                "message": {
                    **refused,
                    "content": [{"type": "text", "text": "API Error: safeguards flagged this message"}],
                },
            },
            {"type": "last-prompt", "lastPrompt": "READ-ONLY ...", "sessionId": sid},
            *({"type": t, "sessionId": sid} for t in ("ai-title", "mode", "session-owner", "atis-latch", "cost-state")),
        ],
    )
    assert _tail_status(f) == WorkerStatus.ERROR


def test_tail_status_data_tracking_lines_after_a_finished_turn_read_complete(tmp_path: Path):
    """Claude 2.1.33x closes a turn with data-tracking lines, with the ``end_turn`` already out of the first tail
    window. Taken as the last entry they stopped the read there and the turn read UNKNOWN."""
    sid = "40be0539-9fc3-487a-99aa-9799c0121758"
    f = tmp_path / f"{sid}.jsonl"
    _write_jsonl(
        f,
        [
            *_answered_turn(),
            *({"type": "cost-state", "sessionId": sid, "pad": "x" * 1200} for _ in range(4)),
            {"type": "data-flow-records", "v": 1, "sessionId": sid, "records": []},
            {"type": "derived-from", "v": 1, "sessionId": sid, "sessions": []},
            {"type": "data-flow-incomplete", "v": 1, "sessionId": sid, "codes": [9, 18]},
            {"type": "api-request-route", "provider": "customEndpoint", "credential": "token", "sessionId": sid},
            {"type": "cost-state", "sessionId": sid},
        ],
    )
    assert _tail_status(f) == WorkerStatus.COMPLETE


def _task_notification(status: str, summary: str) -> dict:
    text = (
        "<task-notification>\n<task-id>b1</task-id>\n<tool-use-id>toolu_1</tool-use-id>\n"
        f"<output-file>/tmp/b1.output</output-file>\n<status>{status}</status>\n"
        f"<summary>{summary}</summary>\n</task-notification>"
    )
    return {"type": "user", "message": {"role": "user", "content": text}}


def _answered_turn() -> list[dict]:
    return [
        {"type": "user", "message": {"role": "user", "content": "start it"}},
        {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn", "content": []}},
    ]


def test_tail_status_a_stop_report_is_not_a_prompt_the_agent_owes_an_answer(tmp_path: Path):
    """A session resumed in the terminal finds work its previous process left and the CLI writes a ``stopped``
    row. The agent answers nothing and the terminal sits idle at its prompt — the tail must not read that
    row as an unanswered request (it ended in ``api_timeout``: busy for good, no switch back to chat)."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            *_answered_turn(),
            _task_notification("stopped", "Background shell command didn't finish before the previous session ended"),
        ],
    )
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_the_goal_notice_rewritten_after_a_turn_is_not_a_prompt(tmp_path: Path):
    """With a ``/goal`` active, Claude Code writes the goal's notice again after every finished turn, as an
    ``isMeta`` user row carrying its ORIGINAL timestamp. Read as a prompt it was already past the timeout,
    so every finished turn of a goal session read ``api_timeout`` and sat in Needs you as "Timed out"."""
    f = tmp_path / "session.jsonl"
    goal = {
        "type": "user",
        "isMeta": True,
        "timestamp": "2026-12-08T13:44:41.461Z",
        "message": {"role": "user", "content": "A session-scoped Stop hook is now active with condition: \"x\"."},
    }
    _write_jsonl(f, [*_answered_turn(), {"type": "system", "subtype": "stop_hook_summary"}, goal])
    assert _tail_status(f) == WorkerStatus.COMPLETE
    _write_jsonl(f, [*_answered_turn(), goal, {"type": "last-prompt", "sessionId": "s"}])
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_a_killed_report_is_not_a_prompt_either(tmp_path: Path):
    f = tmp_path / "session.jsonl"
    _write_jsonl(f, [*_answered_turn(), _task_notification("killed", 'Background command "x" was stopped')])
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_a_finished_task_still_wakes_the_agent(tmp_path: Path):
    """``completed`` is the report the agent DOES answer: until it does, a turn is owed and the tail is working."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f, [*_answered_turn(), _task_notification("completed", 'Background command "x" completed (exit code 0)')]
    )
    os.utime(f, None)
    assert _tail_status(f) != WorkerStatus.COMPLETE


def test_tail_status_an_agent_that_answers_a_stop_report_is_read_from_its_own_rows(tmp_path: Path):
    """When the agent DOES respond to the report, its rows come after it and decide the status."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            *_answered_turn(),
            _task_notification("stopped", "Background shell command didn't finish before the previous session ended"),
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": None,
                    "content": [{"type": "thinking", "thinking": "hm"}],
                },
            },
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.THINKING


def test_tail_status_post_turn_system_lines_do_not_hide_end_turn(tmp_path: Path):
    """Claude 2.1.x closes an interactive turn with ``stop_hook_summary`` +
    ``turn_duration`` and writes ``last-prompt`` only at exit. The end_turn before
    them (here pushed beyond the 4 KB first window by a large reply) is the turn's
    end: a finished PTY turn used to read UNKNOWN until the session closed."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user", "content": "go"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "x" * 8000}],
                },
            },
            {"type": "system", "subtype": "stop_hook_summary", "content": "y" * 3000},
            {"type": "system", "subtype": "turn_duration", "durationMs": 2100},
            {"type": "cost-state"},
        ],
    )
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_away_summary_does_not_hide_end_turn(tmp_path: Path):
    """Claude writes an ``away_summary`` recap after a finished turn while the user
    is away. It is about the turn, not a worker state: read as the last meaningful entry
    it stopped the tail from widening to the ``end_turn`` beyond the 4 KB window."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user", "content": "go"}},
            {
                "type": "assistant",
                "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "x" * 8000}]},
            },
            {"type": "system", "subtype": "turn_duration", "durationMs": 2100},
            {"type": "system", "subtype": "away_summary", "content": "recap"},
        ],
    )
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_stop_sequence_is_error(tmp_path: Path):
    """Assistant stop_reason=stop_sequence → ERROR."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "stop_sequence", "content": []}},
        ],
    )
    assert _tail_status(f) == WorkerStatus.ERROR


def test_tail_status_last_prompt_after_stop_sequence_is_error(tmp_path: Path):
    """``last-prompt`` after a synthetic API/limit stop_sequence remains ERROR.

    Claude Code can write a synthetic assistant message for a 429/Fable limit
    with ``stop_reason=stop_sequence`` and then append ``last-prompt``. The
    ``last-prompt`` marker is an ack, not proof that the worker is still busy.
    """
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "model": "<synthetic>",
                    "stop_reason": "stop_sequence",
                    "stop_sequence": "",
                    "content": [
                        {
                            "type": "text",
                            "text": "You've reached your Fable 5 limit. Run /usage-credits to continue or switch models with /model.",
                        }
                    ],
                },
                "error": "rate_limit",
                "isApiErrorMessage": True,
                "apiErrorStatus": 429,
            },
            {"type": "last-prompt"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.ERROR


def test_tail_status_thinking(tmp_path: Path):
    """Active file + assistant with no stop_reason → THINKING."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": None, "content": []}},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.THINKING


def test_tail_status_tool_call(tmp_path: Path):
    """Active file + stop_reason=tool_use → TOOL_CALL."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use", "content": []}},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.TOOL_CALL


def test_tail_status_pending_user_question_is_pending_user(tmp_path: Path):
    """An unanswered blocking user-input tool (AskUserQuestion / ExitPlanMode)
    is PENDING_USER ("Idle"), NOT TOOL_CALL — Claude has yielded to
    the user and is idle awaiting their answer, so the spinner must not spin.
    """
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "tool_use",
                    "content": [
                        {"type": "tool_use", "id": "toolu_ask1", "name": "AskUserQuestion", "input": {}},
                    ],
                },
            },
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.PENDING_USER


def test_tail_status_pending_user_question_survives_trailing_meta(tmp_path: Path):
    """Trailing ``last-prompt``/``mode``/``permission-mode`` markers after the
    asking turn must not mask the pending question (the real regressed case)."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "tool_use",
                    "content": [
                        {"type": "tool_use", "id": "toolu_ask2", "name": "AskUserQuestion", "input": {}},
                    ],
                },
            },
            {"type": "last-prompt"},
            {"type": "mode"},
            {"type": "permission-mode"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.PENDING_USER


def test_tail_status_interrupt_behind_trailing_meta_is_interrupted(tmp_path: Path):
    """A user interrupt buried under trailing ``last-prompt``/``system`` envelope
    markers must classify as INTERRUPTED — not WORKING.

    The real regressed case: the user hits Escape mid-turn, Claude writes the
    synthetic ``[Request interrupted by user]`` ``user`` entry, then appends
    ``system``/``last-prompt`` acks. ``_scan_reversed`` then reports
    ``last_type == "last-prompt"``, and with the killed turn's assistant message
    beyond the tail window the ``last-prompt`` branch used to return WORKING —
    pinning the process at "working forever" until the session was resumed.
    """
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "tool_use",
                    "content": [
                        {"type": "tool_use", "id": "toolu_x", "name": "Bash", "input": {}},
                    ],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "[Request interrupted by user]"},
                    ],
                },
            },
            {"type": "system", "subtype": "init"},
            {"type": "last-prompt"},
            {"type": "permission-mode"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.INTERRUPTED


def test_tail_status_interrupt_for_tool_use_is_interrupted(tmp_path: Path):
    """The ``for tool use`` interrupt variant classifies the same way."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "[Request interrupted by user for tool use]"},
                    ],
                },
            },
            {"type": "last-prompt"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.INTERRUPTED


def test_tail_status_fresh_prompt_after_interrupt_is_working(tmp_path: Path):
    """A real prompt submitted AFTER an interrupt supersedes the abort marker —
    the worker is genuinely WORKING again and must not read as INTERRUPTED."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "[Request interrupted by user]"},
                    ],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "actually, do this instead"},
                    ],
                },
            },
            {"type": "last-prompt"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.WORKING


def test_tail_status_fresh_turn_does_not_reuse_previous_end_turn(tmp_path: Path):
    """A new user turn supersedes the previous turn's terminal evidence."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user", "content": "turn one"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [],
                },
            },
            {
                "type": "user",
                "message": {"role": "user", "content": "turn two"},
            },
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.WORKING


def test_tail_status_fresh_turn_ack_does_not_reuse_previous_end_turn(
    tmp_path: Path,
):
    """An early last-prompt ack still belongs to the fresh, active turn."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user", "content": "turn one"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [],
                },
            },
            {
                "type": "user",
                "message": {"role": "user", "content": "turn two"},
            },
            {"type": "last-prompt"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.WORKING


def test_tail_status_current_end_turn_wins_after_fresh_turn_ack(tmp_path: Path):
    """Current-turn terminal evidence remains COMPLETE behind an idle ack."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user", "content": "turn one"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [],
                },
            },
            {
                "type": "user",
                "message": {"role": "user", "content": "turn two"},
            },
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [],
                },
            },
            {"type": "last-prompt"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_answered_user_question_falls_through(tmp_path: Path):
    """Once the user answers, the ``tool_result`` (paired by ``tool_use_id``)
    resolves the question and the tail classifies normally (here → COMPLETE)."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "tool_use",
                    "content": [
                        {"type": "tool_use", "id": "toolu_ask3", "name": "AskUserQuestion", "input": {}},
                    ],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "toolu_ask3", "content": "ok"},
                    ],
                },
            },
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn", "content": []}},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_tool_running(tmp_path: Path):
    """Active file + last entry type=progress → TOOL_RUNNING."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "progress", "message": {"phase": "tool"}},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.TOOL_RUNNING


def test_tail_status_last_prompt_after_end_turn_is_complete(tmp_path: Path):
    """``last-prompt`` idle marker trailing a genuine ``end_turn`` → COMPLETE.

    The normal end-of-turn shape: the model finishes (``stop_reason=end_turn``)
    and Claude appends a ``last-prompt`` ack. This must stay terminal.
    """
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn", "content": []}},
            {"type": "last-prompt"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_last_prompt_with_end_turn_past_tail_window_is_complete(tmp_path: Path):
    """``end_turn`` stranded past the 4 KB tail window must still read COMPLETE.

    Regression for the "pinned at WORKING / never PENDING_USER" bug: the turn
    genuinely ended (``stop_reason=end_turn``) and Claude appended trailing
    ``last-prompt`` / ``system`` / envelope markers, but a large preceding
    ``tool_use`` line pushed the ``end_turn`` entry just past the 4 KB
    (``_TAIL_BYTES``) tail read. The ``last-prompt`` branch then saw no completed
    assistant in-window and fell through to WORKING — leaving a finished, idle
    worker stuck on the animated "Waiting" pill (``ready_for_input=False``,
    never projected to PENDING_USER). The tail read must widen until the
    completing assistant turn is in-window.
    """
    f = tmp_path / "session.jsonl"
    # A large final assistant turn (a long summary message is routine), so the
    # ``end_turn`` line's START lands > 4096 bytes from EOF once the trailing
    # ack/envelope run is appended — exactly the on-disk shape that pinned a
    # finished worker at WORKING.
    big_blob = "x" * 6000
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": big_blob}],
                },
            },
            {"type": "system", "subtype": "info"},
            {"type": "last-prompt"},
            {"type": "last-prompt"},
            # Trailing ignored session-envelope run, exactly as Claude Code writes it.
            {"type": "ai-title"},
            {"type": "mode"},
            {"type": "permission-mode"},
        ],
    )
    os.utime(f, None)
    # Sanity: the end_turn really is stranded past the 4 KB tail window.
    raw = f.read_bytes()
    assert len(raw) - raw.rindex(b'"end_turn"') > 4096
    assert _tail_status(f) == WorkerStatus.COMPLETE


def test_tail_status_last_prompt_between_tool_calls_is_not_complete(tmp_path: Path):
    """``last-prompt`` idle marker during an inter-tool pause must NOT be COMPLETE.

    Regression: the worker finished a tool (tool_result landed, so nothing is
    pending) and is slowly planning its next call — its last assistant turn ended
    with ``stop_reason=tool_use``. Claude rides a ``last-prompt`` idle ack in
    during that pause. Before the fix this was read as COMPLETE, cutting
    ``stream_transcript`` off mid-turn so ``flow diagnose`` falsely reported the
    result "not recorded". Only a real ``end_turn`` is terminal → here it stays
    WORKING so the stream keeps reading.
    """
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "tool_use",
                    "content": [{"type": "tool_use", "id": "tu1", "name": "Bash", "input": {}}],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "ok"}],
                },
            },
            {"type": "last-prompt"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.WORKING


def test_tail_status_waiting(tmp_path: Path):
    """Active file + last entry is a fresh user message (<90s) → WORKING."""
    f = tmp_path / "session.jsonl"
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    _write_jsonl(
        f,
        [
            {"type": "user", "timestamp": now_iso, "message": {"role": "user"}},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.WORKING


def test_tail_status_api_error(tmp_path: Path):
    """Active file + system subtype=api_error → API_ERROR."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "system", "subtype": "api_error", "message": "529 overloaded"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.API_ERROR


def test_tail_status_inactive_stale_file(tmp_path: Path):
    """Stale file (mtime >5 min ago) with no terminal signal → INACTIVE."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": None, "content": []}},
        ],
    )
    old = time.time() - 600
    os.utime(f, (old, old))
    assert _tail_status(f) == WorkerStatus.INACTIVE


def test_tail_status_unknown_fallback(tmp_path: Path):
    """Active file with unrecognised entry type → UNKNOWN (not hidden as RUNNING)."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "future-type-that-does-not-exist", "message": "?"},
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.UNKNOWN


# ── ignored session-envelope types (regression: the UNKNOWN-flicker bug) ──────
#
# Claude Code writes content-free envelope lines (ai-title / agent-name / mode /
# bridge-session / permission-mode …) as a session prologue/epilogue. Before the
# fix, ``_IGNORED_TYPES`` skipped only ``permission-mode`` + ``file-history-snapshot``,
# so a real ``end_turn`` (COMPLETE) or ``tool_use`` (TOOL_CALL) followed by an
# envelope block was masked as UNKNOWN — yanking a still-active agent off the
# footer "active agents" chip and back on, i.e. the flicker.


def test_ignored_types_match_meta_types():
    """``_IGNORED_TYPES`` must equal the transcript parser's ``_META_TYPES`` minus
    ``last-prompt`` (which ``_tail_status`` classifies explicitly). This contract
    is the anti-drift guard: when Claude's format adds a new envelope type, the
    parser's set and this one must move together or this test fails."""
    from flow_sdk.transcript_analyzer.parsers.claude import _META_TYPES

    assert _IGNORED_TYPES == (_META_TYPES - {"last-prompt"})


# Envelope epilogues that previously masked the real signal as UNKNOWN. Each is
# a real assistant stop_reason followed by the content-free envelope block Claude
# Code appends — the worker is still in the stop_reason's state, not UNKNOWN.
@pytest.mark.parametrize(
    "stop_reason,expected,envelope",
    [
        (
            "end_turn",
            WorkerStatus.COMPLETE,
            [
                {"type": "ai-title", "aiTitle": "some title"},
                {"type": "agent-name", "name": "some-agent"},
                {"type": "mode", "mode": "default"},
                {"type": "bridge-session", "sessionId": "abc"},
                {"type": "permission-mode", "permissionMode": "bypassPermissions"},
            ],
        ),
        (
            "tool_use",
            WorkerStatus.TOOL_CALL,
            [
                {"type": "bridge-session", "sessionId": "abc"},
                {"type": "agent-name", "name": "some-agent"},
            ],
        ),
        # `atis-latch` is written LAST after every turn by current Claude Code,
        # so before it was classified the whole of a live turn read UNKNOWN —
        # the mid-turn status the cancel/busy path gates on never appeared.
        (
            "tool_use",
            WorkerStatus.TOOL_RUNNING,
            [
                {"type": "last-prompt", "lastPrompt": "do the thing"},
                {"type": "ai-title", "aiTitle": "some title"},
                {"type": "atis-latch", "atis": "", "sessionId": "abc"},
            ],
        ),
        # Claude 2.1.3xx writes `api-request` rows as a turn re-enters the model (after a
        # tool result, or after a `!` shell command's output). Unclassified, the tail read
        # UNKNOWN — not busy — and a command link typed into the TUI mid-answer was lost.
        (
            "tool_use",
            WorkerStatus.TOOL_CALL,
            [
                {"type": "api-request-shape", "shapeHash": "x", "shape": {}},
                {"type": "api-request-blob", "blob": "x"},
                {"type": "api-request", "request": {}},
            ],
        ),
    ],
)
def test_tail_status_signal_survives_envelope_epilogue(tmp_path, stop_reason, expected, envelope):
    """A real stop_reason followed by an envelope block keeps its status (the
    'agent flickers off the active-agents chip' scenario), not UNKNOWN."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "message": {"role": "user"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": stop_reason, "content": []}},
            *envelope,
        ],
    )
    os.utime(f, None)
    assert _tail_status(f) == expected


def test_tail_status_expands_past_envelope_run_beyond_4kb(tmp_path: Path):
    """A trailing envelope run larger than the initial 4 KB window must not bury
    the real terminal signal — the expanding tail read recovers COMPLETE."""
    f = tmp_path / "session.jsonl"
    pad = "x" * 400  # ~430 bytes/line → well over 4 KB across the envelope run
    entries = [
        {"type": "user", "message": {"role": "user"}},
        {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn", "content": []}},
    ]
    entries += [{"type": "bridge-session", "sessionId": "abc", "pad": pad} for _ in range(40)]
    _write_jsonl(f, entries)
    # Sanity: the envelope run genuinely exceeds the first read window.
    assert f.stat().st_size > _TAIL_BYTES
    os.utime(f, None)
    assert _tail_status(f) == WorkerStatus.COMPLETE


# ── is_ready_for_input truth table ───────────────────────────────────────────
#
# Contract (realigned): is_ready_for_input(p) ⇔ ¬is_turn_busy(p) AND (
#   p.status == RUNNING  OR  fresh-headless (pty_mode is False ∧ status == NEW)
#   OR headless-idle (pty_mode is False ∧ status == STOPPED ∧ session_id)
# ). busy ⇔ prompt-lock held ∨ global print-worker registered ∨ _turn_in_flight
# ∨ worker ∈ {initializing, working, thinking, tool_call, tool_running}.
# Everything else while RUNNING (idle/complete/interrupted/pending_user AND the
# fail-open error states error/api_error/api_timeout/inactive/unknown/None) is
# READY — the user can just re-prompt.
# The headless-idle case (a CLI session between per-turn `claude -p` workers,
# STOPPED with a preserved session_id) is READY too — see the dedicated test
# below (RCA #12a: the chat⇄terminal toggle wedged off at headless-idle).


class _FakeProcess:
    """Minimal stand-in for AgenticProcess in the predicate truth-table."""

    _counter = 0

    def __init__(
        self,
        status: str,
        worker: WorkerStatus | None = None,
        session_id: str | None = None,
        turn_in_flight: bool = False,
        pty_mode: bool = True,
    ):
        # Unique id so ``is_turn_busy`` → ``_prompt_lock_locked`` reads a fresh
        # (unlocked) per-process lock and never a lock a prior case left held.
        _FakeProcess._counter += 1
        self.id = f"fake-proc-{_FakeProcess._counter}"
        set_status(self, status)
        self._worker = worker
        self.session_id = session_id
        self._turn_in_flight = turn_in_flight
        # Transport: the mid-turn-tail busy signal (3) applies to INTERACTIVE
        # (pty_mode=True) only — default True so the worker-status truth-table
        # rows exercise it; CLI-mode rows pass pty_mode=False explicitly.
        self.pty_mode = pty_mode
        live_worker(self)  # a live terminal worker writes the tail; a dead one's tail counts for nothing

    def fetch_worker_status(self) -> WorkerStatus | None:
        return self._worker


def test_is_turn_busy_signal_priority():
    """``is_turn_busy`` ORs the lock, global worker registry, object-local
    ``_turn_in_flight``, and a mid-turn worker status. Any one → busy. This is the SAME predicate the
    switch-mode 409 and the serialized ``busy`` field derive from."""
    from flow_sdk.builtin.agentic_process import agentic_process as ap_mod
    from flow_sdk.builtin.agentic_process.status_predicates import is_turn_busy

    # (1) No lock, no turn, a ready worker → NOT busy (the held-lock case is
    #     covered separately in the async test below, which needs a running loop).
    p_ready = _FakeProcess(ss.READY, WorkerStatus.COMPLETE)
    assert is_turn_busy(p_ready, WorkerStatus.COMPLETE) is False

    # (2) The process-global worker registry survives object rehydration: a
    # transcript watcher holding a different object still projects busy=True.
    try:
        ap_mod._PROMPT_WORKERS[p_ready.id] = object()
        assert is_turn_busy(p_ready, WorkerStatus.COMPLETE) is True
    finally:
        ap_mod._PROMPT_WORKERS.pop(p_ready.id, None)

    # (3) _turn_in_flight → busy regardless of worker status.
    p_turn = _FakeProcess(ss.READY, WorkerStatus.COMPLETE, turn_in_flight=True)
    assert is_turn_busy(p_turn, WorkerStatus.COMPLETE) is True

    # (4) A mid-turn worker status → busy with no lock / no turn flag —
    #     INTERACTIVE (PTY) transport only. A native-xterm turn holds no lock,
    #     so the transcript tail is its only busy signal.
    p_worker = _FakeProcess(ss.READY, WorkerStatus.THINKING)
    assert is_turn_busy(p_worker, WorkerStatus.THINKING) is True

    # (4-gated) CLI mode (pty_mode=False): every real turn has a registered
    #     worker, holds the lock, or
    #     _turn_in_flight, so a bare mid-turn tail means a dead turn (killed /
    #     crashed print-mode CLI that never wrote its terminal entry) → NOT
    #     busy. Counting it pinned ``busy`` True forever after cancel-prompt
    #     ("can't stop the conversation").
    # (4-dead) The same tail with its terminal worker gone (killed mid-turn) → NOT busy.
    p_dead_pty = _FakeProcess(ss.READY, WorkerStatus.THINKING)
    p_dead_pty.worker_proc = None
    assert is_turn_busy(p_dead_pty, WorkerStatus.THINKING) is False

    p_dead_cli = _FakeProcess(ss.READY, WorkerStatus.THINKING, pty_mode=False)
    assert is_turn_busy(p_dead_cli, WorkerStatus.THINKING) is False
    p_live_cli = _FakeProcess(ss.READY, WorkerStatus.THINKING, pty_mode=False, turn_in_flight=True)
    assert is_turn_busy(p_live_cli, WorkerStatus.THINKING) is True

    # api_error is re-promptable → NOT busy (maps to a ready process status).
    p_api = _FakeProcess(ss.READY, WorkerStatus.API_ERROR)
    assert is_turn_busy(p_api, WorkerStatus.API_ERROR) is False


@pytest.mark.asyncio
async def test_is_turn_busy_held_prompt_lock():
    """A held prompt lock makes the turn busy even when the worker status looks
    ready — the switch-mode 409's authoritative in-flight signal for a
    native-xterm turn (which holds no _turn_in_flight flag)."""
    from flow_sdk.builtin.agentic_process import agentic_process as ap_mod
    from flow_sdk.builtin.agentic_process.status_predicates import is_turn_busy
    from flow_sdk.stream_inbox._locks import keyed_loop_lock

    proc = _FakeProcess(ss.READY, WorkerStatus.COMPLETE)
    async with keyed_loop_lock(ap_mod._PROMPT_LOCKS, proc.id):
        assert is_turn_busy(proc, WorkerStatus.COMPLETE) is True
    # Released → back to ready.
    assert is_turn_busy(proc, WorkerStatus.COMPLETE) is False


# ── WorkerMode derivation ────────────────────────────────────────────────────


def test_worker_mode_enum_values():
    """Wire values are stable and exactly two."""
    assert WorkerMode.INTERACTIVE.value == "interactive"
    assert WorkerMode.CLI.value == "cli"
    assert {m.value for m in WorkerMode} == {"interactive", "cli"}


class _ModeProc:
    def __init__(self, pty_mode: bool):
        self.pty_mode = pty_mode


@pytest.mark.parametrize(
    "pty_mode,expected",
    [
        (True, WorkerMode.INTERACTIVE),
        (False, WorkerMode.CLI),
    ],
)
def test_get_worker_mode_derivation(pty_mode, expected):
    """WorkerMode keys on the transport ``pty_mode`` — a hidden live PTY
    (pty_mode=True) is INTERACTIVE regardless of tab visibility."""
    assert get_worker_mode(_ModeProc(pty_mode)) is expected


# ── Field-removal regression guards ──────────────────────────────────────────


def test_is_active_field_removed():
    """``is_active`` must not exist on the AgenticProcess pydantic model."""
    assert "is_active" not in AgenticProcess.model_fields


def test_waiting_for_prompt_field_removed():
    """``waiting_for_prompt`` must not exist on the AgenticProcess pydantic model."""
    assert "waiting_for_prompt" not in AgenticProcess.model_fields


def test_waiting_for_prompt_property_removed():
    """``waiting_for_prompt`` must no longer exist as a Python property either."""
    assert not hasattr(AgenticProcess, "waiting_for_prompt")


# ── Lifecycle transitions via public surface ─────────────────────────────────


# ── fetch_worker_status: the raw worker state behind a closed session ──────────

@pytest.mark.parametrize(
    "terminal",
    [
        WorkerStatus.COMPLETE,
        WorkerStatus.ERROR,
        WorkerStatus.INTERRUPTED,
        WorkerStatus.INACTIVE,
        WorkerStatus.API_TIMEOUT,
    ],
)
def test_fetch_worker_status_stopped_preserves_terminal_transcript(monkeypatch, terminal):
    """A headless CLI process sits at STOPPED between turns, but its terminal
    transcript status is still the user-visible outcome of the last turn."""
    proc = AgenticProcess()
    set_status(proc, ss.CLOSED)
    monkeypatch.setattr(
        AgenticProcess,
        "_discover_status_from_transcript",
        lambda self, terminal=terminal: terminal,
    )

    assert proc.fetch_worker_status() == terminal


def test_api_json_serializer_skip_context_suppresses_injection(monkeypatch):
    """The ``skip_api_serializer`` context short-circuits the projection — the
    computed fields are NOT injected (used by the internal persistence dump that
    must not pay the tail-read cost)."""
    proc = AgenticProcess()
    set_status(proc, ss.READY)
    monkeypatch.setattr(AgenticProcess, "fetch_worker_status", lambda self: WorkerStatus.COMPLETE)

    payload = proc.model_dump(mode="json", context={"skip_api_serializer": True})
    assert "worker_status" not in payload
    assert "busy" not in payload
    assert "ready_for_input" not in payload


def _user(content) -> dict:
    return {"type": "user", "message": {"role": "user", "content": content}}


def _compaction() -> list[dict]:
    """The rows of one, with a summary longer than the first tail read."""
    return [{"type": "system", "subtype": "compact_boundary"}, {**_user("summary " * 2000), "isCompactSummary": True}]


@pytest.mark.parametrize(
    ("before", "status"),
    [
        (_answered_turn(), WorkerStatus.COMPLETE),
        ([_user([{"type": "tool_result", "content": "ok"}])], WorkerStatus.WORKING),
        ([*_answered_turn(), _user("next")], WorkerStatus.WORKING),
        ([_user("[Request interrupted by user]")], WorkerStatus.INTERRUPTED),
        ([], WorkerStatus.COMPLETE),
    ],
    ids=["finished", "after-a-tool", "after-a-prompt", "interrupted", "a-fork-starts-with-it"],
)
@pytest.mark.parametrize("after", [[], [{"type": "last-prompt"}]], ids=["live", "resumed"])
def test_tail_status_a_compaction_leaves_the_turn_as_it_was(tmp_path: Path, before, status, after):
    """Claude compacts a finished session, and by itself one in the middle of a turn. Its summary is a ``user``
    row nobody answers: read as a prompt, an idle session was ``working`` for good; read as the turn's end,
    a working one was listed under "Chats need you"."""
    f = tmp_path / "session.jsonl"
    _write_jsonl(f, [*before, *_compaction(), *after])
    assert _tail_status(f) == status


def test_a_failed_turn_keeps_its_words_through_a_compaction(tmp_path: Path):
    f = tmp_path / "session.jsonl"
    failed = {
        "type": "assistant",
        "isApiErrorMessage": True,
        "message": {"stop_reason": "stop_sequence", "content": "You've hit your session limit"},
    }
    _write_jsonl(f, [_user("go"), failed, *_compaction()])
    assert _tail_status(f) == WorkerStatus.ERROR
    assert tail_status_detail(f).text == "You've hit your session limit"


def test_resume_bookkeeping_rows_are_not_a_turn_by_the_new_worker(tmp_path: Path):
    """``claude --resume`` appends untimestamped rows (cost-state) at launch: the file is newer than
    the worker, but its last turn is not — a reviewed session must not read as freshly done."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from flow_sdk.builtin.agentic_process.status_predicates import _tail_predates_worker

    f = tmp_path / "session.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "user", "timestamp": "2026-12-01T09:00:00Z", "message": {"role": "user", "content": "x"}},
            {"type": "assistant", "timestamp": "2026-12-01T09:00:05Z",
             "message": {"role": "assistant", "stop_reason": "end_turn", "content": []}},
            {"type": "cost-state", "sessionId": "s"},
        ],
    )
    started = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    os.utime(f, (started.timestamp() + 1, started.timestamp() + 1))
    process = SimpleNamespace(
        id="p-resume", worker_type="claude", session_id="s", workdir="", status=ss.READY,
        context_data={"_worker_started_at": started.isoformat()},
        driver=SimpleNamespace(transcript_path=lambda _p: f),
    )
    assert _tail_predates_worker(process)
