"""A burst of ``stream_inbox.touch`` runs the unread recompute once more, not once per touch.

The recompute is a whole-table scan; a projected message touches once, so a run per touch made
a burst of N messages cost N scans and the burst landed in quadratic time (120 seeded messages:
~50s, growing per message). It reads canonical rows, so one trailing run converges.
"""
from __future__ import annotations

import asyncio

import pytest

import flow_sdk.stream_inbox as stream_inbox

pytestmark = pytest.mark.timeout(10)  # do not increase timeout without approval


async def test_touches_during_a_recompute_coalesce_into_one_more_run(monkeypatch):
    runs: list[str] = []
    gate = asyncio.Event()

    async def recompute(reason: str, owner=None):
        runs.append(reason)
        if len(runs) == 1:
            await gate.wait()

    monkeypatch.setattr(stream_inbox, "recompute_unread", recompute)

    stream_inbox.touch("first")
    await asyncio.sleep(0)
    for _ in range(50):
        stream_inbox.touch("burst")
    gate.set()
    for _ in range(20):
        await asyncio.sleep(0)

    assert len(runs) == 2, runs

    # Idle again: the next touch schedules its own run.
    stream_inbox.touch("later")
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(runs) == 3, runs


async def test_a_failed_recompute_does_not_wedge_later_touches(monkeypatch):
    runs: list[str] = []

    async def recompute(reason: str, owner=None):
        runs.append(reason)
        raise RuntimeError("boom")

    monkeypatch.setattr(stream_inbox, "recompute_unread", recompute)

    stream_inbox.touch("one")
    for _ in range(20):
        await asyncio.sleep(0)
    stream_inbox.touch("two")
    for _ in range(20):
        await asyncio.sleep(0)
    assert runs == ["one", "two"]


# tag: breadcrumb.test.stream_inbox_on_item_burst_touch.rules
async def test_on_item_burst_calls_touch_once_when_in_flight_drains(monkeypatch):
    """A burst of concurrent _on_item events touches unread once when the burst finishes,
    not once per item while slower per-item projection lets fast recomputes finish between items."""
    from types import SimpleNamespace

    from flow_sdk.builtin.source_item import SourceItem
    import flow_sdk.stream_inbox.projection as projection

    touches: list[int] = []
    projected: list[str] = []
    lock = asyncio.Lock()

    async def fake_get_one(query):
        await asyncio.sleep(0)
        return SimpleNamespace(id=query["id"])

    async def fake_project(item, **kwargs):
        async with lock:
            await asyncio.sleep(0.005)
            projected.append(item.id)

    monkeypatch.setattr(SourceItem, "get_one", classmethod(lambda cls, q: fake_get_one(q)))
    monkeypatch.setattr(projection, "project_source_item", fake_project)
    monkeypatch.setattr(projection, "_touch", lambda: touches.append(len(projected)))

    events = [SimpleNamespace(tag="ingest.agent.item.created", data={"entity_id": f"item-{i}"}) for i in range(10)]
    await asyncio.gather(*(projection._on_item(ev) for ev in events))

    assert len(projected) == 10
    assert len(touches) == 1, f"expected 1 trailing _touch after burst, got {len(touches)}: {touches}"

