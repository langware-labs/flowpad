"""A creator's run cap holds when its tasks are dispatched at once.

Enters at `dispatch.dispatch`, the call the task runtime makes in its own detached task for every
`task.created` (flow_sdk/tasks/runtime.py). Only the model is replaced (the repo's mock worker)."""
import asyncio
import uuid

import pytest

from flow_sdk.tasks import dispatch, ledger
from tests.utils.mock_worker import mock_driver_for

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]


async def test_tasks_dispatched_at_once_start_no_more_runs_than_the_cap(monkeypatch, tmp_path):
    driver = mock_driver_for("claude", tmp_path / "transcripts", response_for=lambda _prompt: "ok")
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.agentic_process.get_driver", lambda _t: driver)
    creator = f"agent:{uuid.uuid4()}"
    tasks = [
        await ledger.create(title=f"job {n}", brief="nothing to do", creator=creator, owner="subagent:general-worker")
        for n in range(dispatch.MAX_RUNS * 2)
    ]
    assert not await ledger.tasks_with_a_run(tasks)  # the task runtime is off: nothing ran yet

    await asyncio.gather(*(dispatch.dispatch(task) for task in tasks))

    running = len(await ledger.tasks_with_a_run(tasks))
    assert running <= dispatch.MAX_RUNS, f"{running} runs at once against a cap of {dispatch.MAX_RUNS}"
