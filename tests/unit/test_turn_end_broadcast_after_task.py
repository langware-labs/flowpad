"""The last word on a headless turn is broadcast after its task has really ended.

``end_headless_turn`` broadcasts from INSIDE the turn task, and ``is_turn_busy`` counts that
still-running task — so the terminal broadcast said ``busy: True, worker_status: complete``.
Nothing guaranteed a later one, and a Copilot chat whose turn ended on a tool call showed
"Working" until the next turn (new prompts queued behind the stale flag).
"""
from __future__ import annotations

import asyncio

import pytest

from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.agentic_process import (
    _PROMPT_TASKS,
    AgenticProcess,
    prompt_task_active,
    register_prompt_task,
)


@pytest.mark.asyncio
async def test_on_done_runs_once_the_task_no_longer_counts_as_active():
    seen: list[bool] = []

    async def on_done() -> None:
        seen.append(prompt_task_active("p-broadcast"))

    async def turn() -> None:
        await asyncio.sleep(0)

    task = asyncio.create_task(turn())
    register_prompt_task("p-broadcast", task, on_done=on_done)
    await task
    for _ in range(5):
        await asyncio.sleep(0)

    assert seen == [False], "the final broadcast must see the turn as over"


@pytest.mark.asyncio
async def test_a_switch_asked_on_the_first_idle_broadcast_is_not_refused(
    initialize_test_db, tmp_records_root, mock_driver, monkeypatch, tmp_path
):
    """A client switches mode the moment it reads the turn as done. Every ``ready.done`` broadcast of a
    headless turn, the first included, must find the turn no longer in flight, or that switch is a 409."""
    mock_driver()
    process = AgenticProcess(workdir=str(tmp_path), pty_mode=False)
    await process.save()
    refusals: list[bool] = []
    notify_updated = AgenticProcess.notify_updated

    async def switch_when_done(self: AgenticProcess) -> None:
        if self.id == process.id and self.status == ss.READY_DONE:
            refusals.append(await self._reject_if_turn_in_flight() is not None)
        await notify_updated(self)

    monkeypatch.setattr(AgenticProcess, "notify_updated", switch_when_done)
    response = await process.prompt("hi")
    assert response.data["status"] == "started"
    await _PROMPT_TASKS[process.id]

    assert refusals and not any(refusals), refusals
    assert (await AgenticProcess.get_by_id(process.id)).status == ss.READY_DONE, "saved when the turn's task is over"
