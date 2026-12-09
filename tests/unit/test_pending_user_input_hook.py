"""A question the agent blocks on is known from its ``PreToolUse`` hook.

Claude may keep a pending ``AskUserQuestion`` out of its transcript until it is
answered, so the transcript tail reads "mid-turn" — busy — and a chat surface
can neither switch off the PTY nor show the question. The hook records it on
the process; it reads as waiting-for-user until the transcript carries the
call's result (an answer, or Claude's own interrupted marker on resume).
"""

from __future__ import annotations

import json
from unittest.mock import PropertyMock, patch

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.core.flow.models.webhook_flow_data import AgentHookData
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus

from .conftest import write_claude_transcript

QUESTION = {"questions": [{"question": "Which VM?", "options": [{"label": "mac-vm"}, {"label": "diag-user2"}]}]}


@pytest.fixture
def no_side_effects(monkeypatch):
    async def save(entity):
        return entity

    async def emit(_self, _flow_data):
        return None

    monkeypatch.setattr(AgenticProcess, "save", save)
    monkeypatch.setattr(AgenticProcess, "emit_flow_data", emit)


def _hook(process_id: str, tool_name: str) -> AgentHookData:
    raw = {"hook_event_name": "PreToolUse", "tool_name": tool_name, "tool_use_id": "toolu_q", "tool_input": QUESTION}
    return AgentHookData(
        agentic_process_id=process_id, hook_data={"hook_event_name": "PreToolUse", "raw_hook_data": raw}
    )


def _transcript(path, *, answered: bool):
    lines = [{"type": "user", "message": {"content": "ask me which VM"}}]
    if answered:
        lines.append(
            {
                "type": "user",
                "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_q", "content": "mac-vm"}]},
            }
        )
    path.write_text("".join(json.dumps(line, separators=(",", ":")) + "\n" for line in lines))
    return path


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_question_hook_reads_as_waiting_for_user_until_answered(tmp_path):
    process = AgenticProcess(id=mint_uuid(), worker_type="claude_code", status="running", pty_mode=True)
    process.enable_worker_report_hooks()
    assert "PreToolUse" in process.process_hook_events
    transcript = _transcript(tmp_path / "s.jsonl", answered=False)

    with (
        patch.object(AgenticProcess, "transcript_path", new_callable=PropertyMock, return_value=transcript),
        patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.WORKING),
    ):
        await process.on_hook(_hook(str(process.id), "AskUserQuestion"))
        assert process.pending_user_input() == {
            "tool_use_id": "toolu_q",
            "tool_name": "AskUserQuestion",
            "input": QUESTION,
        }
        assert process.fetch_worker_status() is WorkerStatus.PENDING_USER

        # Claude Code repeats the call's id on its own bookkeeping line: still not an answer.
        with transcript.open("a") as fh:
            fh.write(json.dumps({"type": "data-flow-records", "records": [{"tool_name": "AskUserQuestion", "tool_use_id": "toolu_q"}]}, separators=(",", ":")) + "\n")
        assert process.pending_user_input() is not None

        _transcript(transcript, answered=True)  # answered in the terminal
        assert process.pending_user_input() is None
        assert process.fetch_worker_status() is WorkerStatus.WORKING


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_other_tools_are_not_questions(tmp_path):
    process = AgenticProcess(id=mint_uuid(), worker_type="claude_code", process_hook_events=["PreToolUse"])
    with patch.object(AgenticProcess, "transcript_path", new_callable=PropertyMock, return_value=None):
        await process.on_hook(_hook(str(process.id), "Bash"))
        assert process.pending_user_input() is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_answered_question_stays_answered_after_the_session_keeps_working(tmp_path):
    """The answer scrolls far up the transcript as work goes on; the worker is still working."""
    process = AgenticProcess(id=mint_uuid(), worker_type="claude_code", status="running", pty_mode=True)
    process.enable_worker_report_hooks()
    transcript = _transcript(tmp_path / "s.jsonl", answered=False)
    work = json.dumps({"type": "assistant", "message": {"content": "x" * 1000}}, separators=(",", ":")) + "\n"

    with (
        patch.object(AgenticProcess, "transcript_path", new_callable=PropertyMock, return_value=transcript),
        patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.WORKING),
    ):
        await process.on_hook(_hook(str(process.id), "AskUserQuestion"))
        assert process.fetch_worker_status() is WorkerStatus.PENDING_USER

        _transcript(transcript, answered=True)  # answered in the terminal
        assert process.fetch_worker_status() is WorkerStatus.WORKING

        with transcript.open("a") as fh:
            fh.write(work * 300)  # ~300 KB of later turns
        assert process.fetch_worker_status() is WorkerStatus.WORKING


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_plan_answered_in_an_earlier_session_is_not_pending_in_the_next(claude_projects):
    """RCA 2026-12-09 ("New user onboarding flow" stuck in Needs you as "Plan to approve"): a plan
    approved in session A was still read as pending once the process moved on to session B,
    because the answer was looked for only in B's transcript."""
    first, second = str(mint_uuid()), str(mint_uuid())
    process = AgenticProcess(
        id=mint_uuid(), worker_type="claude_code", workdir="/repo", status="running", pty_mode=True, session_id=first
    )
    process.enable_worker_report_hooks()
    write_claude_transcript(claude_projects, first)
    await process.on_hook(_hook(str(process.id), "ExitPlanMode"))
    assert process.fetch_worker_status() is WorkerStatus.PENDING_USER

    write_claude_transcript(claude_projects, second)  # the plan was approved; the work goes on in session B
    process.session_id = second
    assert process.fetch_worker_status() is not WorkerStatus.PENDING_USER
