"""A callback into a session: linked both ways, delivered through the session's queue, gone with it —
and a one-shot whose time passed while nothing could run it still runs, once."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from flow_sdk.builtin import trigger_callbacks
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.hook_models import PromptProcessActionHandler, callback_text
import flow_sdk.builtin.trigger as trigger_module
from flow_sdk.builtin.trigger import Trigger, pending_callbacks, run_schedule_fire
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode
from flow_sdk.schema.data_spec.trigger_action import ActionType, TriggerAction
from flow_sdk.schema.data_spec.trigger_types import TriggerType
from tests.pytest_plugin import async_context
from tests.unit._detached_tasks import drain_detached
from tests.unit.automations._helpers import rule

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

FIRED: list[str] = []


@trigger_callbacks.register("test_one_shot_record")
async def _record(trigger, changes):
    FIRED.append(trigger.id)


def _at(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).isoformat(timespec="seconds")


async def _session() -> AgenticProcess:
    """A headless session whose queue is paused: a delivery is kept, never run."""
    process = AgenticProcess(name="chat", pty_mode=False, visible=False)
    await process.save()
    process.queue.set_enabled(False)
    return process


async def _callback(process: AgenticProcess, prompt: str = "check the deploy") -> Trigger:
    trigger = rule(TriggerType.SCHEDULE, sched_trigger_type="date", expr=_at(timedelta(days=1)), actions=[
        TriggerAction(action_type=ActionType.PROMPT_PROCESS, target_type_id=str(process.typeid), prompt=prompt)])
    assert await trigger.bind_callback() is None
    await trigger.save()
    await trigger.link_process()
    return trigger


@async_context
async def test_callback_and_session_know_each_other_until_it_is_removed():
    process = await _session()
    trigger = await _callback(process)

    process = await AgenticProcess.get_by_id(process.id)
    assert trigger.typeid in process.shared_context_entities
    assert process.typeid in (await Trigger.get_by_id(trigger.id)).shared_context_entities
    assert [t.id for t in await pending_callbacks(process)] == [trigger.id]

    await trigger.delete()
    assert trigger.typeid not in (await AgenticProcess.get_by_id(process.id)).shared_context_entities


@async_context
async def test_fire_queues_the_callback_line_for_the_session():
    process = await _session()
    trigger = await _callback(process)

    await run_schedule_fire(trigger, None, is_test=False)

    assert [e["prompt"] for e in process.queue.read()["entries"]] == [callback_text(trigger.id, "check the deploy")]
    line = callback_text(trigger.id, "x\ny")
    assert line.startswith(f"This is trigger {trigger.id} callback: x y ") and "\n" not in line
    assert await pending_callbacks(await AgenticProcess.get_by_id(process.id)) == []  # fired: no longer waiting


@async_context
async def test_a_session_that_is_gone_is_not_found():
    action = TriggerAction(action_type=ActionType.PROMPT_PROCESS, prompt="p",
                           target_type_id="agentic_process-7f0c0000-0000-4000-8000-000000000000")
    answer = await PromptProcessActionHandler().execute(rule(TriggerType.SCHEDULE), action)
    assert answer.exit_code == ExitCode.NOT_FOUND


@async_context
async def test_a_callback_must_end_and_stay_under_the_cap(monkeypatch):
    monkeypatch.setattr(trigger_module, "MAX_PENDING_CALLBACKS", 2)
    process = await _session()
    recurring = rule(TriggerType.SCHEDULE, actions=[
        TriggerAction(action_type=ActionType.PROMPT_PROCESS, target_type_id=str(process.typeid), prompt="p")])
    assert "needs an end" in await recurring.bind_callback()
    for _ in range(2):
        await _callback(process)
        process = await AgenticProcess.get_by_id(process.id)
    extra = rule(TriggerType.SCHEDULE, sched_trigger_type="date", expr=_at(timedelta(days=1)), actions=[
        TriggerAction(action_type=ActionType.PROMPT_PROCESS, target_type_id=str(process.typeid), prompt="p")])
    assert "waiting" in await extra.bind_callback()


@async_context
async def test_deleting_the_session_removes_its_waiting_callbacks():
    process = await _session()
    trigger = await _callback(process)

    await AgenticProcess.delete_by_id(process.id)  # the HTTP delete route

    assert await Trigger.get_by_id(trigger.id) is None


@async_context
async def test_an_overdue_one_shot_runs_once_when_armed():
    trigger = rule(TriggerType.SCHEDULE, sched_trigger_type="date", expr=_at(timedelta(hours=-3)), actions=[
        TriggerAction(action_type=ActionType.CALLBACK, callback_name="test_one_shot_record")])
    await trigger.save()
    assert trigger._overdue_one_shot()
    assert not rule(TriggerType.SCHEDULE, sched_trigger_type="date", expr=_at(timedelta(hours=3)))._overdue_one_shot()

    await trigger._register_schedule_job()
    await trigger._register_schedule_job()  # a re-index while the first fire is in flight
    await drain_detached()
    await (await Trigger.get_by_id(trigger.id))._register_schedule_job()  # and one after it
    await drain_detached()

    assert FIRED.count(trigger.id) == 1


async def _repeating(process: AgenticProcess, max_runs: int = 3) -> Trigger:
    trigger = rule(TriggerType.SCHEDULE, sched_trigger_type="interval", expr="10s", max_runs=max_runs, actions=[
        TriggerAction(action_type=ActionType.PROMPT_PROCESS, target_type_id=str(process.typeid), prompt="check X")])
    assert await trigger.bind_callback() is None
    await trigger.save()
    await trigger.link_process()
    return trigger


async def _tick(trigger: Trigger) -> None:
    await trigger_module._fire_schedule_job(trigger.id)


@async_context
async def test_a_repeating_callback_is_one_rule_that_counts_and_ends():
    from flow_sdk.automations.lifecycle import status  # noqa: PLC0415

    process = await _session()
    trigger = await _repeating(process)
    for _ in range(4):  # one tick past its limit
        await _tick(trigger)
        assert [t.id for t in await pending_callbacks(await AgenticProcess.get_by_id(process.id))] in ([trigger.id], [])

    done = await Trigger.get_by_id(trigger.id)
    assert (done.counter, status(done), done.ended_reason) == (3, "done", "max_runs")
    assert len(process.queue.read()["entries"]) == 3
    assert "run 2 of 3" in process.queue.read()["entries"][1]["prompt"]
    assert done.typeid not in (await AgenticProcess.get_by_id(process.id)).private_context_entities  # off the chip


@async_context
async def test_a_repeating_callback_past_its_end_time_never_runs():
    from flow_sdk.automations.lifecycle import status  # noqa: PLC0415

    process = await _session()
    trigger = await _repeating(process)
    trigger.max_runs, trigger.expires_at = None, datetime.now(timezone.utc) - timedelta(seconds=1)
    await trigger.update()

    await _tick(trigger)

    assert status(await Trigger.get_by_id(trigger.id)) == "expired" and process.queue.read()["entries"] == []


@async_context
async def test_an_update_cannot_take_the_end_off_a_repeating_callback(app):
    trigger = await _repeating(await _session())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
        answer = await api.put(f"/api/v1/graph/trigger/{trigger.id}", json={"max_runs": None, "expires_at": None})
        assert answer.status_code == 422 and "needs an end" in answer.text
        assert (await Trigger.get_by_id(trigger.id)).max_runs == 3
        assert (await api.put(f"/api/v1/graph/trigger/{trigger.id}", json={"max_runs": 5})).status_code == 200


@async_context
async def test_cancel_ends_it_and_keeps_the_row():
    from flow_sdk.automations.lifecycle import end, status  # noqa: PLC0415

    process = await _session()
    trigger = await _repeating(process)
    await end(trigger, "cancelled")
    await _tick(trigger)

    assert status(await Trigger.get_by_id(trigger.id)) == "cancelled" and process.queue.read()["entries"] == []


@async_context
async def test_a_fired_callback_names_the_sessions_other_triggers_to_turn_off():
    process = await _session()
    follow_up = await _repeating(process)
    other = await _callback(process, prompt="answer from Ami")
    await _tick(follow_up)
    line = process.queue.read()["entries"][0]["prompt"]
    assert f"{other.id} (once)" in line and "flow process unschedule <id>" in line
    assert f"{follow_up.id} (" not in line.split("still waiting:")[1]


@async_context
async def test_a_turn_holding_the_session_keeps_a_callback_set_during_it():
    held = await _session()  # what a headless turn holds from its start
    trigger = await _callback(await AgenticProcess.get_by_id(held.id))  # set from inside the turn
    await held.take_stored_links()  # the turn's tail (cli_drivers/headless_turn) before its saves
    await held.save()
    assert [t.id for t in await pending_callbacks(await AgenticProcess.get_by_id(held.id))] == [trigger.id]
