"""Dismiss and the "needs you" flag: one writer, the saved row decides, a new turn brings it back."""

import json
import uuid

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.session_status import StatusEvent
from flow_sdk.flowpad_types.enums import ProcessKind, WorkerType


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
        (StatusEvent.TURN_ENDED, {"goal_met": True}, False),
        (StatusEvent.TURN_ENDED, {}, True),
        (StatusEvent.TURN_INTERRUPTED, {}, True),
        (StatusEvent.TURN_FAILED, {}, True),
        (StatusEvent.QUESTION_ASKED, {}, True),
        (StatusEvent.PLAN_PRESENTED, {}, True),
        (StatusEvent.CRASHED, {}, True),
    ],
    ids=["goal", "done", "interrupted", "failed", "question", "plan", "crashed"],
)
async def test_looking_at_a_session_clears_a_completed_goal_only(initialize_test_db, event, facts, stays):
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(event, **facts)
    before = await AgenticProcess.get_by_id(proc.id)
    assert before.needs_you is True

    await proc.on_activated()
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.needs_you) == (before.status, stays)


# ── "Remind me": off the list now, back at a time, with an optional prompt ─────────────────────


async def _fire(rule) -> None:
    from flow_sdk.builtin.hook_models import get_action_handler

    action = rule.actions[0]
    await get_action_handler(action.action_type).execute(rule, action=action)


@pytest.mark.asyncio
async def test_a_reminder_takes_it_off_now_and_brings_it_back_whatever_the_status(initialize_test_db):
    from datetime import datetime, timedelta, timezone

    from flow_sdk.builtin.trigger import Trigger

    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    rule = await Trigger.remind(proc, datetime.now(timezone.utc) + timedelta(hours=1))
    await proc.set_dismissed(True)
    assert (await AgenticProcess.get_by_id(proc.id)).needs_you is False

    await _fire(rule)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.remind_due, stored.needs_you, stored.reminder_at) == (True, True, None)

    await stored.set_dismissed(True)  # Dismiss spends it
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.remind_due, stored.needs_you) == (False, False)


@pytest.mark.asyncio
async def test_a_fired_reminder_stays_on_top_through_its_turn_until_the_session_is_opened(initialize_test_db):
    proc = await _session()
    await proc.set_remind_due(True)
    await proc.transition(StatusEvent.TURN_STARTED)  # its prompt runs: off the list while it works
    assert (await AgenticProcess.get_by_id(proc.id)).needs_you is False
    await proc.transition(StatusEvent.TURN_ENDED)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.remind_due, stored.needs_you) == (True, True)

    await stored.on_activated()
    assert (await AgenticProcess.get_by_id(proc.id)).remind_due is False


@pytest.mark.asyncio
async def test_a_reminders_prompt_goes_in_as_the_persons_words(initialize_test_db, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from flow_sdk.builtin.hook_models import REMINDER_SOURCE
    from flow_sdk.builtin.trigger import Trigger

    sent = []

    async def deliver(self, prompt, *, source, trigger=None):
        sent.append((prompt, source))

    monkeypatch.setattr(AgenticProcess, "deliver_when_idle", deliver)
    proc = await _session()
    rule = await Trigger.remind(proc, datetime.now(timezone.utc) + timedelta(hours=1), "Is CI green?")
    await _fire(rule)
    assert sent == [("Is CI green?", REMINDER_SOURCE)]


@pytest.mark.asyncio
async def test_one_reminder_per_session_and_it_can_be_removed(initialize_test_db):
    from datetime import datetime, timedelta, timezone

    from flow_sdk.automations.lifecycle import status
    from flow_sdk.builtin.trigger import Trigger

    proc = await _session()
    soon = datetime.now(timezone.utc) + timedelta(hours=1)
    first = await Trigger.remind(proc, soon)
    proc = await AgenticProcess.get_by_id(proc.id)
    second = await Trigger.remind(proc, soon + timedelta(days=1), "again")
    proc = await AgenticProcess.get_by_id(proc.id)
    assert status(await Trigger.get_by_id(first.id)) == "cancelled"
    assert (await Trigger.reminder_of(proc)).id == second.id

    await second.cancel()
    assert await Trigger.reminder_of(await AgenticProcess.get_by_id(proc.id)) is None
    with pytest.raises(ValueError, match="future"):
        await Trigger.remind(proc, datetime.now(timezone.utc) - timedelta(minutes=1))


@pytest.mark.asyncio
async def test_a_turn_that_compacts_does_not_need_you(initialize_test_db, monkeypatch):
    """Claude compacts by itself in the middle of a long turn; the session goes on working."""
    from flow_sdk.builtin.agentic_process.transcript_subscriber import _route_to_ap
    from flow_sdk.instance_settings import get_instance_settings
    from tests.utils.session_status import live_worker

    from .conftest import settle_transcript_flushes

    monkeypatch.setattr(AgenticProcess, "_DEBOUNCE_SECONDS", 0)
    session_id = str(uuid.uuid4())
    path = get_instance_settings().claude_projects_dir / "-tmp-compacts" / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    proc = AgenticProcess(
        id=str(uuid.uuid4()), pty_mode=True, visible=True, session_id=session_id, worker_type=WorkerType.CLAUDE_CODE
    )
    live_worker(proc)
    await proc.save(notify=False)

    async def write(*rows: dict) -> tuple[str, bool]:
        with path.open("a") as f:
            f.writelines(json.dumps(row) + "\n" for row in rows)
        await _route_to_ap(session_id, path, [])
        await settle_transcript_flushes()
        stored = await AgenticProcess.get_by_id(proc.id)
        return stored.status, stored.needs_you

    result = [{"type": "tool_result", "content": "ok"}]
    assert await write({"type": "user", "message": {"content": result}}) == (ss.WORKING, False)
    assert await write(
        {"type": "system", "subtype": "compact_boundary"},
        {"type": "user", "isCompactSummary": True, "message": {"content": "summary"}},
    ) == (ss.WORKING, False)
    assert await write({"type": "assistant", "message": {"stop_reason": "end_turn"}}) == (ss.READY_DONE, True)
