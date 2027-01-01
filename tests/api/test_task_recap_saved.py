"""A task keeps its last recap (``Task.recap``): started through the route, written by the run that answers it.

Only the agent is doubled (``ComputeOp.call``), and the shipped block is read from its folder (a test instance
indexes no system project); the route, the durable call, the row and its files are real.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.compute_op import ComputeOp
from flow_sdk.builtin.task import Task
from flow_sdk.core.compute_op.durable import _tasks
from flow_sdk.schema.data_spec.compute_call_spec import CallState
from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue
from flow_sdk.schema.data_spec.task_recap_spec import TaskRecapSpec
from flow_sdk.tasks import recap

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

GRAPH = "/api/v1/graph"
FOLDER = Path(recap.__file__).parents[1] / "system_projects/flowpad_assistant/agentic-assets/compute_op/task-recap"
BLOCK = ComputeOp(id=json.loads((FOLDER / "compute_op.json").read_text())["id"], name="task-recap", asset_ref=str(FOLDER))


class Agent:
    """Answers one recap per run, once ``go`` is set; ``fails`` makes the next answer a failure."""

    def __init__(self):
        self.go, self.runs, self.fails = asyncio.Event(), 0, False
        self.go.set()

    async def call(self, op, *, input, **_kw):
        self.runs += 1
        self.read = input
        n = self.runs
        await self.go.wait()
        if self.fails:
            return ReturnedValue.not_yet("the agent did not finish")
        return ReturnedValue.satisfied(value=TaskRecapSpec(task=input.task, status=input.status, summary=f"recap {n}"))


@pytest.fixture
def agent(monkeypatch):
    double = Agent()

    async def block():
        return BLOCK

    monkeypatch.setattr(recap, "_recap_block", block)
    monkeypatch.setattr(ComputeOp, "call", lambda op, **kw: double.call(op, **kw))
    return double


@pytest.fixture
async def task(bootstrapped_client):
    made = (await bootstrapped_client.post(f"{GRAPH}/task", json={"type": "task", "title": f"Ship {mint_uuid()}", "description": "the notes"})).json()
    row = await Task.get_by_id(made["data"]["id"])
    yield row
    await row.delete()


async def _start(client, task) -> dict:
    answer = (await client.post(f"{GRAPH}/task/{task.id}/start-recap", json={})).json()
    assert answer["status"] == "SUCCESS", answer
    return answer["data"]


async def _finish() -> None:
    await asyncio.gather(*tuple(_tasks))


async def test_a_finished_recap_is_on_the_task_and_nothing_else_of_it_moved(bootstrapped_client, task, agent):
    document = Path(task.asset_ref) / "task.md"
    before = document.read_bytes()
    call = await _start(bootstrapped_client, task)
    await _finish()
    row = (await bootstrapped_client.get(f"{GRAPH}/task/{task.id}")).json()["data"]
    assert row["recap"]["recap"]["summary"] == "recap 1"
    assert (row["recap"]["title"], row["recap"]["status"], row["recap"].get("messages")) == (task.title, "to_do", None)
    assert not row.get("recap_call")
    assert (await BLOCK.get_call(call["call_id"])).state is CallState.COMPLETED
    kept = await Task.get_by_id(task.id)
    assert kept.updated_date == task.updated_date  # the clock the hub is compared against
    assert document.read_bytes() == before
    assert agent.read.description == "the notes"


async def test_a_status_picked_on_a_row_read_without_its_description_keeps_it(task):
    row = await Task.get_by_id(task.id)
    assert row.description is None
    row.status = "in_progress"
    await row.save()
    assert (Path(task.asset_ref) / "task.md").read_text().rstrip().endswith("the notes")


async def test_what_changes_during_the_run_stays_changed_and_makes_the_recap_out_of_date(bootstrapped_client, task, agent):
    agent.go.clear()
    call = await _start(bootstrapped_client, task)
    assert (await _start(bootstrapped_client, task))["call_id"] == call["call_id"]  # joined, not run twice
    moved = await Task.get_by_id(task.id)
    moved.status = "in_progress"
    await moved.save()
    agent.go.set()
    await _finish()
    row = await Task.get_by_id(task.id)
    assert agent.runs == 1
    assert (row.status, row.recap.status) == ("in_progress", "to_do")


async def test_a_failed_run_keeps_the_last_recap_and_says_why(bootstrapped_client, task, agent):
    await _start(bootstrapped_client, task)
    await _finish()
    agent.fails = True
    call = await _start(bootstrapped_client, task)
    await _finish()
    row = await Task.get_by_id(task.id)
    assert row.recap.recap.summary == "recap 1" and row.recap_call == call["call_id"]
    assert "did not finish" in (await BLOCK.get_call(call["call_id"])).result.detail


async def test_no_older_copy_puts_an_old_recap_back(bootstrapped_client, task, agent):
    await _start(bootstrapped_client, task)
    await _finish()
    page = (await bootstrapped_client.get(f"{GRAPH}/task/{task.id}")).json()["data"]
    held = await Task.get_by_id(task.id)
    await _start(bootstrapped_client, task)
    await _finish()
    await held.save()
    await bootstrapped_client.put(f"{GRAPH}/task/{task.id}", json={**page, "title": "Ship the notes"})
    row = await Task.get_by_id(task.id)
    assert (row.title, row.recap.recap.summary) == ("Ship the notes", "recap 2")


async def test_at_most_three_agents_run_at_once(bootstrapped_client, agent):
    agent.go.clear()
    tasks = [Task(title=f"t{i}") for i in range(5)]
    for row in tasks:
        await row.save()
        await _start(bootstrapped_client, row)
    await asyncio.sleep(0.1)
    assert agent.runs == 3
    agent.go.set()
    await _finish()
    assert all([(await Task.get_by_id(row.id)).recap for row in tasks])
    for row in tasks:
        await row.delete()


async def test_the_recap_outlives_the_database_row(bootstrapped_client, task, agent):
    from flow_sdk.fs_store.fs_record import FSRecord

    await _start(bootstrapped_client, task)
    await _finish()
    await task._db.delete(task.typeid)
    assert await Task.get_by_id(task.id) is None
    await FSRecord.load("task", task.id).sync_to_db()
    assert (await Task.get_by_id(task.id)).recap.recap.summary == "recap 1"
