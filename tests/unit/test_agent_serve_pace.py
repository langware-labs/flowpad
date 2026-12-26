"""An agent answers its channels at the channel's own pace — its serve loop never polls.

A real agent (``MockDriver`` from ``tests/utils/mock_worker.py``: a real headless turn that
answers "Mock reply: …", no model) served by the app's own ``AgentServer``, over the channel
drivers' own ``Double``s:

* a pull channel with no fast lane (Gmail) is asked only when the heartbeat says it is due —
  the agent answers the message that poll brought in, and the loop itself asks nothing;
* a pull channel with a fast lane (Telegram, ``attention_poll_seconds = 5``) is polled by the
  poller's attention lane while the agent serves it, so the agent answers within that cadence;
* a parked source is asked by nobody, however long it is served.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from flow_sdk.builtin.data_source import DataSource
from flow_sdk.ingest import sync as sync_module
from flow_sdk.ingest.poller import dispatch_due_sources
from tests.unit._stream_inbox_matrix import double_for, served
from tests.utils.mock_worker import MockDriver

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30), pytest.mark.usefixtures("fresh_user_scope")]  # do not increase timeout without approval


@pytest.fixture
def worker(monkeypatch, tmp_path):
    driver = MockDriver(tmp_path / "mock-transcripts")
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.agentic_process.get_driver", lambda _t: driver)
    return driver


@pytest.fixture
def syncs(monkeypatch):
    """Every poll of a source — the provider being asked — recorded by source id."""
    seen: list[str] = []
    real = sync_module.sync_source

    async def counted(source, *a, **k):
        seen.append(str(source.id))
        return await real(source, *a, **k)

    monkeypatch.setattr(sync_module, "sync_source", counted)
    return seen


async def _replied(double, *, within: float) -> list[dict]:
    for _ in range(int(within / 0.05)):
        if double.sent():
            return double.sent()
        await asyncio.sleep(0.05)
    return double.sent()


@pytest.mark.long  # 3.7s: one real MockWorker turn waits the transcript's 2s settle
async def test_a_pull_channel_without_a_fast_lane_is_asked_only_when_it_is_due(worker, syncs, monkeypatch):
    with double_for("gmail") as double:
        agent, source, server = await served("gmail", double, monkeypatch, syncs)
        try:
            double.deliver("is anyone there?", sender=double.sender)
            await asyncio.sleep(0.5)
            assert [s for s in syncs if s == str(source.id)] == [], "the serve loop asked the provider"
            assert double.sent() == [], "nothing answered a message nobody has fetched"

            source.next_poll_at = None  # due, as the heartbeat finds it at its interval
            await source.save_runtime()
            assert str(source.id) in await dispatch_due_sources()  # one heartbeat tick
            (reply,) = await _replied(double, within=10)
        finally:
            await server.stop()
            await agent.delete()

    assert reply["text"].startswith("Mock reply") and worker.received_messages == ["is anyone there?"]
    assert syncs.count(str(source.id)) == 1, "the heartbeat's one poll — and nothing else"


@pytest.mark.long  # 7.7s: the lane's 5s cadence plus one MockWorker turn
async def test_a_fast_lane_channel_is_polled_by_the_lane_while_an_agent_serves_it(worker, monkeypatch):
    with double_for("telegram") as double:
        agent, source, server = await served("telegram", double, monkeypatch)
        try:
            double.deliver("where is my order?", sender=double.sender)
            (reply,) = await _replied(double, within=12)  # the lane polls every 5s
        finally:
            await server.stop()
            await agent.delete()

    assert reply["text"].startswith("Mock reply") and worker.received_messages == ["where is my order?"]
    polls = [m for m, _ in double.bot.requests if m == "getUpdates"]
    assert 2 <= len(polls) <= 4, f"the lane's pace (the first pass, then one per 5s), not a 3s loop: {len(polls)}"


async def test_a_parked_source_is_asked_by_nobody_however_long_it_isserved(worker, syncs, monkeypatch):
    with double_for("gmail") as double:
        agent, source, server = await served("gmail", double, monkeypatch, syncs)
        try:
            source.health = "config_error"  # parked: needs a person
            await source.save()
            await server.reconcile()
            double.deliver("hello?", sender=double.sender)
            source.next_poll_at = None
            await source.save_runtime()
            dispatched = await dispatch_due_sources()
            await asyncio.sleep(0.3)
        finally:
            await server.stop()
            await agent.delete()

    assert str(source.id) not in dispatched, "the heartbeat skips a parked source"
    assert [s for s in syncs if s == str(source.id)] == [], "and so does every consumer"
    assert double.sent() == [] and worker.received_prompts == []


async def test_an_agents_poll_interval_arms_its_channels_fast_lane(monkeypatch):
    """``poll_interval_seconds`` on the agent is the pace its channels are re-read at while it serves them."""
    import asyncio

    from flow_sdk.builtin import agent_serve

    armed: list = []
    source = type("S", (), {"id": "s1", "note_attention": lambda self, cadence=None: armed.append(cadence)})()
    monkeypatch.setattr(DataSource, "get_by_id", AsyncMock(return_value=None))
    task = asyncio.get_running_loop().create_task(agent_serve._keep_attention([source], 10))
    await asyncio.sleep(0)
    task.cancel()
    assert armed == [10]


async def test_a_source_parked_when_the_agent_started_gets_its_fast_lane_back_once_it_is_well(monkeypatch):
    """The copy the loop started with says parked for ever; the row is what counts."""
    from flow_sdk.builtin import agent_serve
    from flow_sdk.ingest import poller

    armed: list = []
    monkeypatch.setattr(poller, "note_attention", lambda source_id, cadence: armed.append(source_id))
    monkeypatch.setattr(agent_serve, "ATTENTION_RENEW_SECONDS", 0)
    row = dict(id=str(uuid4()), name="chat", provider="telegram", status="active")
    parked, well = DataSource(**row, health="config_error"), DataSource(**row, health="healthy")
    monkeypatch.setattr(DataSource, "get_by_id", AsyncMock(side_effect=[parked, *[well] * 50]))
    task = asyncio.get_running_loop().create_task(agent_serve._keep_attention([parked], 5))
    while not armed:
        await asyncio.sleep(0)
    task.cancel()
    assert armed[0] == row["id"]
