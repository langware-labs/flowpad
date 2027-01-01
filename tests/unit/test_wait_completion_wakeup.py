import asyncio
import time

import pytest

from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess, build_run_result, register_prompt_task
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus
from tests.utils.session_status import set_status


@pytest.mark.asyncio
async def test_wait_wakes_when_local_turn_finishes():
    process = AgenticProcess(worker_type='claude_code', pty_mode=False)
    async def finish():
        await asyncio.sleep(0)
        set_status(process, ss.ERROR_CRASHED)
    task = asyncio.create_task(finish())
    register_prompt_task(str(process.id), task)
    started = time.monotonic()
    await process.wait()
    assert time.monotonic() - started < 0.2

@pytest.mark.asyncio
async def test_cancelling_wait_preserves_worker_task():
    process = AgenticProcess(worker_type='claude_code', pty_mode=False)
    gate = asyncio.Event()
    task = asyncio.create_task(gate.wait())
    register_prompt_task(str(process.id), task)
    waiter = asyncio.create_task(process.wait())
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert not task.cancelled()
    gate.set()
    await task


@pytest.mark.asyncio
async def test_a_killed_worker_ends_the_wait_and_is_no_success(monkeypatch):
    """Its transcript stays mid-turn for good, so only the row says that the turn is over."""
    process = AgenticProcess(worker_type='claude_code', pty_mode=False)
    monkeypatch.setattr(AgenticProcess, '_discover_status_from_transcript', lambda _self: WorkerStatus.WORKING)

    async def killed():
        await asyncio.sleep(0)
        set_status(process, ss.interrupted(ss.CUT_BY_PROCESS))

    register_prompt_task(str(process.id), asyncio.create_task(killed()))
    await asyncio.wait_for(process.wait(), 1)
    result = await build_run_result(process)
    assert not result.ok and 'interrupted' in result.detail
