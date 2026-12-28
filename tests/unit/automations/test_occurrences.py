"""Automation runs as calendar rows: a fire a row, a day a row for a schedule that fires all day long."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.automations import occurrences as module
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.schema.data_spec.trigger_action import ActionType, TriggerAction
from flow_sdk.schema.data_spec.trigger_types import TriggerType
from tests.pytest_plugin import async_context
from tests.unit.automations._helpers import rule

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

#: A Wednesday noon, in this machine's zone: days are local days.
NOW = datetime(2026, 12, 16, 12, 0).astimezone()
START, END = NOW - timedelta(days=2), NOW + timedelta(days=3)


async def _rows(monkeypatch, rules, log=()):
    async def every(cls):
        return list(rules)

    monkeypatch.setattr(Trigger, "every", classmethod(every))
    monkeypatch.setattr("flow_sdk.fs_store.operations.trigger_log.discover", lambda *a, **k: list(log))
    return await module.occurrences(START, END, now=NOW)


def _ran(trigger, at, **kw):
    return {"id": f"row-{at.isoformat()}", "trigger_id": str(trigger.id), "rule_name": trigger.name,
            "hook_event": "schedule_fire", "ts": at.astimezone(timezone.utc).isoformat(), **kw}


@async_context
async def test_a_daily_schedule_is_a_row_per_fire_and_a_past_one_says_how_it_ended(monkeypatch):
    daily = rule(TriggerType.SCHEDULE, expr="0 8 * * *", enabled=True)
    ran = NOW.replace(hour=8)
    rows = await _rows(monkeypatch, [daily], [_ran(daily, ran), _ran(daily, ran - timedelta(days=1), error="boom")])
    assert [(r.status, r.all_day) for r in rows] == [("failed", False), ("done", False)] + [("upcoming", False)] * 3
    assert [r.error for r in rows[:2]] == ["boom", None]  # a failed row says why
    assert datetime.fromisoformat(rows[1].start) == ran and rows[1].when.preset == "daily"
    assert len({r.id for r in rows}) == len(rows)


@async_context
async def test_a_schedule_that_fires_all_day_is_one_all_day_row_a_day(monkeypatch):
    often = rule(TriggerType.SCHEDULE, expr="*/10 * * * *", enabled=True)
    log = [_ran(often, NOW - timedelta(minutes=10 * n)) for n in range(1, 4)]
    rows = await _rows(monkeypatch, [often], log)
    assert all(r.all_day for r in rows)
    late = NOW.astimezone().replace(hour=23, minute=55)  # its next two fires fall either side of midnight
    assert module.many_a_day(often, late)
    assert [r.start[:10] for r in rows] == [(NOW + timedelta(days=n)).date().isoformat() for n in range(4)]
    assert (rows[0].runs, rows[0].status) == (3, "upcoming")  # today: ran three times, and still runs
    # A day that failed stays failed, and stands for the run that failed: its reason and the run it opens.
    log[1]["error"] = "boom"
    today = (await _rows(monkeypatch, [often], log))[0]
    assert (today.runs, today.status, today.error, today.run_id) == (3, "failed", "boom", log[1]["id"])


@async_context
async def test_a_session_callback_names_its_session_and_a_builtin_rule_gives_nothing(monkeypatch):
    at = NOW + timedelta(hours=6)
    callback = rule(TriggerType.SCHEDULE, expr=at.isoformat(timespec="seconds"), sched_trigger_type="date",
                    enabled=True, actions=[TriggerAction(action_type=ActionType.PROMPT_PROCESS,
                                                         target_type_id="agentic_process-abc", prompt="check")])
    builtin = rule(TriggerType.SCHEDULE, expr="0 8 * * *", enabled=True, scope="system")
    (row,) = await _rows(monkeypatch, [callback, builtin])
    assert (row.session_type_id, row.status, row.when.preset) == ("agentic_process-abc", "upcoming", "once")


@async_context
async def test_a_rule_that_is_off_shows_when_it_would_run_and_so_does_a_builtin_one_a_person_can_switch(monkeypatch):
    off = rule(TriggerType.SCHEDULE, expr="0 8 * * *", enabled=False)
    ran = NOW.replace(hour=8) - timedelta(days=1)  # it ran while it was still on
    rows = await _rows(monkeypatch, [off], [_ran(off, ran)])
    assert [r.status for r in rows] == ["done"] + ["off"] * 3  # only from now on: no row for today's 8:00
    assert all(datetime.fromisoformat(r.start) > NOW for r in rows[1:])
    # A rule that runs all day long: a day it ran on stays as its runs left it, the days to come are off.
    often = rule(TriggerType.SCHEDULE, expr="*/10 * * * *", enabled=False)
    rows = await _rows(monkeypatch, [often], [_ran(often, NOW - timedelta(minutes=10))])
    assert [r.status for r in rows] == ["done"] + ["off"] * 3
    # Flowpad's own: only the ones a person can switch (the ones it ships off).
    offered = rule(TriggerType.SCHEDULE, expr="0 7 * * *", enabled=False, scope="system")
    monkeypatch.setattr(Trigger, "switchable", property(lambda self: self is offered))
    fixed = rule(TriggerType.SCHEDULE, expr="0 7 * * *", enabled=True, scope="system")
    rows = await _rows(monkeypatch, [offered, fixed])
    assert {r.trigger_id for r in rows} == {str(offered.id)} and {r.status for r in rows} == {"off"}
