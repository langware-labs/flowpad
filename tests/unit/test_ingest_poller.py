"""The poll dispatcher: due-selection, no stacking, pre-scheduling, registration.

An injected clock and an injected spawn throughout — no sleeping, no racing a
real event loop, and no network. The dispatcher's whole job is selection, so
selection is what these assert.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.builtin.data_source import DataSource, SourceStatus
from flow_sdk.ingest import poller
from flow_sdk.ingest.health import SourceHealth

NOW = datetime(2026, 7, 31, 12, 0, 0, tzinfo=timezone.utc)


async def _source(**kw) -> DataSource:
    account = f"acct-{uuid.uuid4().hex[:8]}"
    fields = {
        "provider": "faketest",
        "account_key": account,
        "name": f"poll fixture {account}",
        # Far future by default so unrelated rows from other tests never make a
        # given assertion flaky.
        "next_poll_at": NOW + timedelta(days=365),
    }
    fields.update(kw)
    src = DataSource(
        **fields,
    )
    await src.save()
    return src


class _Spawn:
    """Records what would have been backgrounded, and never runs it."""

    def __init__(self):
        self.count = 0

    def __call__(self, coro):
        self.count += 1
        coro.close()  # we are not executing the poll here
        return None   # no add_done_callback → dispatcher clears _inflight itself


@pytest.fixture(autouse=True)
def _clear_inflight():
    poller._inflight.clear()
    yield
    poller._inflight.clear()


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_only_due_sources_are_dispatched():
    due = await _source(next_poll_at=NOW - timedelta(seconds=1))
    later = await _source(next_poll_at=NOW + timedelta(hours=1))
    disabled = await _source(status=SourceStatus.DISABLED.value, next_poll_at=NOW - timedelta(seconds=1))
    broken = await _source(
        next_poll_at=NOW - timedelta(seconds=1), health=SourceHealth.CONFIG_ERROR.value
    )

    spawn = _Spawn()
    dispatched = await poller.dispatch_due_sources(now_fn=lambda: NOW, spawn=spawn)

    assert due.id in dispatched
    assert later.id not in dispatched
    assert disabled.id not in dispatched, "a disabled source must never poll"
    assert broken.id not in dispatched, (
        "a config_error source needs a human; re-polling burns quota to re-learn it"
    )


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_source_already_in_flight_is_not_stacked():
    src = await _source(next_poll_at=NOW - timedelta(seconds=1))
    poller._inflight.add(src.id)

    dispatched = await poller.dispatch_due_sources(now_fn=lambda: NOW, spawn=_Spawn())
    assert src.id not in dispatched, (
        "a slow source was dispatched again while still running — polls would stack"
    )


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_dispatcher_does_no_io_itself():
    """It must return in milliseconds — the heartbeat budget is 5s, enforced."""
    import time

    await _source(next_poll_at=NOW - timedelta(seconds=1))
    started = time.monotonic()
    await poller.dispatch_due_sources(now_fn=lambda: NOW, spawn=_Spawn())
    elapsed = time.monotonic() - started

    assert elapsed < 1.0, (
        f"dispatch took {elapsed:.2f}s; it must hand work off, not perform it — "
        "system_heartbeat cancels a task at TASK_TIMEOUT_SECONDS"
    )


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_next_poll_is_pushed_out_before_any_io():
    """A crash mid-poll must cost one interval, not produce a hot loop."""
    src = await _source(next_poll_at=NOW - timedelta(seconds=1), poll_interval_seconds=300)

    # _run_poll pre-schedules, then syncs. sync_source will fail cleanly on the
    # unregistered provider; what matters is the pre-schedule already landed.
    await poller._run_poll(src, NOW)

    refreshed = await DataSource.get_one({"id": src.id})
    assert refreshed.next_poll_at is not None
    assert refreshed.is_due(NOW) is False, "the source is still immediately due — hot loop"


def test_the_task_is_registered_under_the_heartbeat():
    from flow_sdk.server.system_heartbeat import _registered_tasks

    assert "data_source_poll" in _registered_tasks(), (
        "the poller module was imported but its decorator did not register — "
        "check the lazy import in server/builtin_triggers.py"
    )


def test_builtin_triggers_imports_the_poller():
    """The registration only happens if boot actually imports the module."""
    from flow_sdk.server.builtin_triggers import _service_trigger_specs
    from flow_sdk.server.system_heartbeat import _registered_tasks

    _service_trigger_specs()
    assert "data_source_poll" in _registered_tasks()


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_change_event_and_a_poll_on_one_source_run_sync_once(monkeypatch):
    """`handle_change` goes through the poller's in-flight guard. Calling
    `sync_source` directly let a webhook race the heartbeat's poll of the same
    source, each writing the other's cursors."""
    import asyncio
    from types import SimpleNamespace

    import flow_sdk.ingest.sync as sync_mod
    from flow_sdk.ingest.change_event import handle_change

    src = await _source()
    calls: list[str] = []

    async def _fake_sync(source, **_kw):
        calls.append(source.id)
        await asyncio.sleep(0)  # yield, so the second entrant sees us in flight

    monkeypatch.setattr(sync_mod, "sync_source", _fake_sync)
    event = SimpleNamespace(data={"source_id": src.id})

    ran = await asyncio.gather(handle_change(event), poller.poll_source(src))
    assert calls == [src.id], f"one source was synced {len(calls)} times concurrently"
    assert sorted(ran) == [False, True], "exactly one entrant runs; the other reports it did not"
    assert src.id not in poller._inflight, "the slot must be released afterwards"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_change_event_does_not_wake_a_disabled_source(monkeypatch):
    """Disabled is a person's decision, and a provider nudge must not override
    it. The gate is deliberately narrower than `poll_refusal`: a source still in
    SETUP does reconcile from a bare event (a git watch is exactly that)."""
    from types import SimpleNamespace

    import flow_sdk.ingest.sync as sync_mod
    from flow_sdk.builtin.data_source import SourceStatus
    from flow_sdk.ingest.change_event import handle_change

    calls: list[str] = []

    async def _fake_sync(source, **_kw):
        calls.append(source.id)

    monkeypatch.setattr(sync_mod, "sync_source", _fake_sync)

    src = await _source(status=SourceStatus.DISABLED.value)
    assert await handle_change(SimpleNamespace(data={"source_id": src.id})) is False
    assert calls == []

    awake = await _source(status=SourceStatus.SETUP.value)
    assert await handle_change(SimpleNamespace(data={"source_id": awake.id})) is True
    assert calls == [awake.id], "a source mid-setup still reconciles from a nudge"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_heartbeat_runs_at_most_a_few_polls_at_once(monkeypatch):
    """Every due source starting together queued them all on SQLite's single writer (~2 s per 5-min burst)."""
    import asyncio

    running = {"now": 0, "max": 0, "ran": 0}

    async def probe(source, now):
        running["now"] += 1
        running["max"] = max(running["max"], running["now"])
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        running["now"] -= 1
        running["ran"] += 1
        poller._inflight.discard(source.id)

    monkeypatch.setattr(poller, "_run_poll", probe)
    due = [await _source(next_poll_at=NOW - timedelta(seconds=1)) for _ in range(8)]
    tasks: list = []
    dispatched = await poller.dispatch_due_sources(now_fn=lambda: NOW, spawn=lambda c: tasks.append(asyncio.ensure_future(c)))
    await asyncio.gather(*tasks)
    assert {s.id for s in due} <= set(dispatched)
    assert running["ran"] == len(tasks) and running["max"] == poller.HEARTBEAT_POLL_SLOTS
