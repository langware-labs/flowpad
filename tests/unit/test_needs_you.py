"""Dismiss and the "needs you" flag: one writer, the saved row decides, a new turn brings it back."""

import uuid

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.session_status import StatusEvent
from flow_sdk.flowpad_types.enums import ProcessKind


async def _session(**kwargs) -> AgenticProcess:
    kwargs.setdefault("visible", True)
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=False, **kwargs)
    await proc.save(notify=False)
    return await AgenticProcess.get_by_id(proc.id)


@pytest.mark.asyncio
async def test_a_finished_turn_needs_you_until_dismissed_and_the_next_turn_brings_it_back(initialize_test_db):
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    assert (await AgenticProcess.get_by_id(proc.id)).needs_you is True

    await proc.set_dismissed(True)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.dismissed, stored.needs_you) == (ss.READY_DONE, True, False)

    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.dismissed, stored.needs_you) == (False, True)


@pytest.mark.asyncio
async def test_a_dismissed_error_leaves_the_menu_and_keeps_its_status(initialize_test_db):
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_FAILED, reason="limit")
    await proc.set_dismissed(True)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.needs_you) == ("error.turn.limit", False)


@pytest.mark.asyncio
async def test_a_stale_copy_cannot_save_an_old_status_back(initialize_test_db):
    proc = await _session()
    stale = await AgenticProcess.get_by_id(proc.id)
    await proc.transition(StatusEvent.TURN_STARTED)

    stale.name = "renamed elsewhere"
    await stale.save(notify=False)
    assert (await AgenticProcess.get_by_id(proc.id)).status == ss.WORKING


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "needs_you"),
    [
        ({"process_type": ProcessKind.EXECUTION}, False),
        ({"visible": False}, False),
        ({"process_type": ProcessKind.CONVERSATION, "visible": False}, False),
        ({"process_type": ProcessKind.CONVERSATION}, True),
    ],
    ids=["run", "background", "conversation-worker", "conversation-in-a-tab"],
)
async def test_only_a_session_its_person_has_open_needs_you(initialize_test_db, kwargs, needs_you):
    proc = await _session(**kwargs)
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    assert (await AgenticProcess.get_by_id(proc.id)).needs_you is needs_you


@pytest.mark.asyncio
async def test_a_question_moves_the_status_the_moment_the_hook_reports_it(initialize_test_db):
    """The prompt that asked still holds its turn lock; the question wins over that evidence."""
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc._note_pending_user_input(
        {"tool_name": "ExitPlanMode", "tool_use_id": "toolu_1", "tool_input": {"plan": "make hello.txt"}}
    )
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.needs_you) == (ss.WAITING_PLAN, True)
    assert await stored.follow_worker() is False  # a later flush does not take it back to working


@pytest.mark.asyncio
async def test_a_finished_turn_marked_working_again_while_its_task_closed_is_settled(initialize_test_db, monkeypatch):
    """A flush during the task's tail restarts the turn in the saved status; the task's end looks again."""
    from flow_sdk.transcript_analyzer.worker_status import WorkerStatus

    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    late = await AgenticProcess.get_by_id(proc.id)
    await late.transition(StatusEvent.TURN_STARTED)  # what the late flush did
    monkeypatch.setattr(AgenticProcess, "fetch_worker_status", lambda _self: WorkerStatus.COMPLETE)
    await proc.settle_ended_turn()
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.needs_you) == (ss.READY_DONE, True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event", "facts", "stays"),
    [
        (StatusEvent.TURN_ENDED, {}, False),
        (StatusEvent.TURN_FAILED, {}, False),
        (StatusEvent.TURN_FAILED, {"reason": "limit"}, False),
        (StatusEvent.TURN_FAILED, {"reason": "timeout"}, True),
        (StatusEvent.QUESTION_ASKED, {}, True),
        (StatusEvent.PLAN_PRESENTED, {}, True),
        (StatusEvent.CRASHED, {}, True),
    ],
    ids=["done", "failed", "limit", "timeout", "question", "plan", "crashed"],
)
async def test_looking_at_a_session_clears_a_result_or_a_failed_turn_only(initialize_test_db, event, facts, stays):
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(event, **facts)
    before = await AgenticProcess.get_by_id(proc.id)
    assert before.needs_you is True

    await proc.on_activated()
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.needs_you) == (before.status, stays)
