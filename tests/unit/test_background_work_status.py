"""A turn that ended with background work still running is not a finished session.

The transcript tail reads ``complete`` the moment the turn ends, while a
background command or subagent the turn launched is still going. Claude's
``Stop`` hook carries its own list of that work; the process reads as
``background_work`` until a later ``Stop`` reports the list empty.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import AgenticProcess, transcript_cache
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.agentic_process import _DEBOUNCE_TASKS, AgenticProcessContextKey
from flow_sdk.builtin.agentic_process.idle_rest import SCHEDULES_KEY
from flow_sdk.core.flow.models.webhook_flow_data import AgentHookData
from flow_sdk.fs_store.fs_record import record_sync_guard
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus
from tests.utils.session_status import live_worker, set_status

# The ``background_tasks`` of a real ``Stop`` payload (claude 2.1.332, interactive).
RUNNING = [
    {"id": "a1c50d27bf32ea847", "type": "subagent", "status": "running", "description": "Run sleep 25 and report", "agent_type": "Explore"},
    {"id": "b09jt2leb", "type": "shell", "status": "running", "description": "Sleep 40 seconds", "command": "sleep 40"},
]


@pytest.fixture
def no_side_effects(monkeypatch):
    async def save(entity):
        return entity

    async def emit(_self, _flow_data):
        return None

    monkeypatch.setattr(AgenticProcess, "save", save)
    monkeypatch.setattr(AgenticProcess, "emit_flow_data", emit)


def _stop(process_id: str, tasks: list[dict]) -> AgentHookData:
    raw = {"hook_event_name": "Stop", "background_tasks": tasks, "session_crons": []}
    return AgentHookData(agentic_process_id=process_id, hook_data={"hook_event_name": "Stop", "raw_hook_data": raw})


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_ended_turn_reads_as_background_work_until_the_work_ends():
    process = AgenticProcess(id=mint_uuid(), worker_type="claude_code", status="running", pty_mode=True)
    process.enable_worker_report_hooks()
    assert "Stop" in process.process_hook_events
    pid = str(process.id)

    with patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.COMPLETE):
        assert process.fetch_worker_status() is WorkerStatus.COMPLETE

        await process.on_hook(_stop(pid, RUNNING))
        assert [t["type"] for t in process.background_tasks()] == ["subagent", "shell"]
        assert process.fetch_worker_status() is WorkerStatus.BACKGROUND_WORK

        await process.on_hook(_stop(pid, RUNNING[1:]))  # the subagent ended and woke the worker
        assert process.fetch_worker_status() is WorkerStatus.BACKGROUND_WORK

        await process.on_hook(_stop(pid, []))
        assert process.fetch_worker_status() is WorkerStatus.COMPLETE


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_background_work_does_not_outlive_its_worker_or_hide_a_running_turn():
    process = AgenticProcess(id=mint_uuid(), worker_type="claude_code", status="running", pty_mode=True)
    process.enable_worker_report_hooks()
    await process.on_hook(_stop(str(process.id), RUNNING))

    with patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.THINKING):
        assert process.fetch_worker_status() is WorkerStatus.THINKING  # the next turn is running

    process._record_worker_started_at("2026-11-25T12:00:00+00:00")  # the worker was restarted
    with patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.COMPLETE):
        assert process.background_tasks() == []
        assert process.fetch_worker_status() is WorkerStatus.COMPLETE
    assert AgenticProcessContextKey.WORKER_STARTED_AT.value in process.context_data


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_a_command_the_person_ran_is_not_the_workers_background_work(tmp_path):
    # The person's ``! gcloud auth application-default login`` hung on its browser redirect and Claude
    # moved it to the background; Claude's own ``Stop`` still lists it as running.
    transcript = tmp_path / "session.jsonl"
    bash_stdout = (
        "<bash-stdout>Your browser has been opened to visit: …\n"
        "Command did not complete within its 120s timeout and was moved to the background (ID: bjb5qbws8)."
        "</bash-stdout><bash-stderr></bash-stderr>"
    )
    record = {"type": "user", "message": {"role": "user", "content": bash_stdout}}
    transcript.write_text(json.dumps(record, separators=(",", ":")) + "\n")  # compact, as Claude writes it
    login = {"id": "bjb5qbws8", "type": "shell", "status": "running", "description": "gcloud auth application-default login"}

    process = AgenticProcess(id=mint_uuid(), worker_type="claude_code", status="running", pty_mode=True)
    process.enable_worker_report_hooks()
    with (
        patch.object(transcript_cache, "transcript_path", return_value=transcript),
        patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.COMPLETE),
    ):
        await process.on_hook(_stop(str(process.id), [login, RUNNING[1]]))
        assert [t["id"] for t in process.background_tasks()] == ["b09jt2leb"]  # the worker's own still counts

        await process.on_hook(_stop(str(process.id), [login]))
        assert process.fetch_worker_status() is WorkerStatus.COMPLETE


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_side_effects")
async def test_an_idle_teammate_is_not_background_work(tmp_path):
    # Claude lists a teammate as running until it is shut down, idle or not (claude 2.1.358, RCA 2026-12-26).
    transcript = tmp_path / "session.jsonl"
    mate = {"id": "tpj8sibpz", "type": "teammate", "status": "running", "description": "Say ok"}
    process = AgenticProcess(id=mint_uuid(), worker_type="claude_code", status="running", pty_mode=True)
    process.enable_worker_report_hooks()

    def call(at: str, tool: str, /, **args) -> dict:
        content = [{"type": "tool_use", "id": "t", "name": tool, "input": args}]
        return {"type": "assistant", "timestamp": f"2026-12-26T{at}Z", "message": {"content": content}}

    def notice(sent: str, **reason) -> dict:
        body = {"type": "idle_notification", "from": "mate-one", "timestamp": f"2026-12-26T{sent}Z", **reason, "result": "ok"}
        text = f'<teammate-message teammate_id="mate-one" color="blue">\n{json.dumps(body, separators=(",", ":"))}\n</teammate-message>'
        return {"type": "user", "timestamp": "2026-12-26T23:00:00.000Z", "message": {"role": "user", "content": text}}

    async def after(entry: dict) -> WorkerStatus:
        with transcript.open("a") as f:
            f.write(json.dumps(entry, separators=(",", ":")) + "\n")
        await process.on_hook(_stop(str(process.id), [mate]))
        return process.fetch_worker_status()

    with (
        patch.object(transcript_cache, "transcript_path", return_value=transcript),
        patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.COMPLETE),
    ):
        spawn = call("10:00:00.000", "Agent", name="mate-one", description="Say ok")
        assert await after(spawn) is WorkerStatus.BACKGROUND_WORK
        assert await after(notice("10:01:00.000")) is WorkerStatus.BACKGROUND_WORK  # an interim report
        assert await after(notice("10:02:00.000", idleReason="available")) is WorkerStatus.COMPLETE
        assert await after(call("10:03:00.000", "SendMessage", to="mate-one")) is WorkerStatus.BACKGROUND_WORK
        # Sent before that message, delivered after it.
        assert await after(notice("10:02:30.000", idleReason="available")) is WorkerStatus.BACKGROUND_WORK
        assert await after(notice("10:04:00.000", idleReason="available")) is WorkerStatus.COMPLETE


@pytest.mark.asyncio
async def test_a_hook_and_a_whole_save_of_the_session_keep_each_others_news():
    """Both hold a copy from before the other, and the hook comes while the save is under way."""
    process = AgenticProcess(worker_type="claude_code", status="running", pty_mode=True, visible=False)
    process.enable_worker_report_hooks()
    await process.save()
    hooked = await AgenticProcess.get_by_id(process.id)
    process.context_data = {**process.context_data, "noted": "meanwhile"}

    async with record_sync_guard(process.type, process.id):
        hook = asyncio.create_task(hooked.on_hook(_stop(str(process.id), RUNNING)))
        await asyncio.sleep(0.05)  # the hook gets as far as it can on its own
        await process.save()
    await hook
    stored = await AgenticProcess.get_by_id(process.id)
    assert (len(stored.background_tasks()), stored.context_data.get("noted")) == (2, "meanwhile")

    await hooked.on_hook(_stop(str(process.id), []))
    stored = await AgenticProcess.get_by_id(process.id)
    # the key is gone, the rest untouched (and the hook named no schedules)
    assert stored.context_data == {**process.context_data, SCHEDULES_KEY: 0}


@pytest.mark.long  # 1.1s: the flush's 1s debounce
@pytest.mark.asyncio
async def test_work_reported_while_the_flush_waits_keeps_the_session_off_the_list():
    """The transcript change that arms the flush loads its copy of the session before the turn ends; the
    ``Stop`` hook reports the running work on another copy during the wait (RCA 2026-12-24)."""
    process = AgenticProcess(worker_type="claude_code", pty_mode=True, visible=True)
    process.enable_worker_report_hooks()
    set_status(process, ss.WORKING)
    live_worker(process)
    await process.save(notify=False)
    pid = str(process.id)

    with patch.object(AgenticProcess, "_discover_status_from_transcript", return_value=WorkerStatus.COMPLETE):
        await process.on_transcript_change(Path("/tmp/x.jsonl"), [])
        await (await AgenticProcess.get_by_id(pid)).on_hook(_stop(pid, RUNNING))
        await _DEBOUNCE_TASKS[pid]

    stored = await AgenticProcess.get_by_id(pid)
    assert (stored.status, stored.needs_you) == (ss.READY_BACKGROUND, False)
