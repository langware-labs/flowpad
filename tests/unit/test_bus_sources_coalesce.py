"""A burst of bus events polls a bus-fed driver once, not once per event.

One task note fires several events (the comment, the task, the ledger tag), and each used to poll every
source of the driver: 769 polls for 150 notes, each queued on the writer lock (RCA 2026-12-02).
"""

from types import SimpleNamespace

import pytest

from flow_sdk.ingest import bus_sources

from .test_worker_history_cache import _spy


@pytest.mark.asyncio
async def test_a_burst_of_events_is_one_delivery(monkeypatch):
    delivered = _spy(monkeypatch, bus_sources, "deliver")
    on_event = bus_sources._handler_for("rca-probe-driver")
    for i in range(5):
        on_event(SimpleNamespace(tag="task.note", data={"n": i}))
    await bus_sources.settle()
    assert len(delivered) == 1, "events that land before the delivery runs share it"

    delivered.clear()
    on_event(SimpleNamespace(tag="task.note", data={}))
    await bus_sources.settle()
    assert len(delivered) == 1, "a later event still delivers"


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.bus_source_scoped_delivery.rules: FAILING? bus_sources.deliver
#       must scope polls via the driver's select_sources and keep every event in a coalesced
#       burst — read this tag's rules before touching bus_sources or TaskManagerSource
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_task_event_polls_only_the_involved_principals_tasks_channel(tmp_path):
    """A task event polls only the Tasks channel(s) whose principal the task involves, not every active channel."""
    import uuid

    from flow_sdk.builtin.agent import Agent
    from flow_sdk.config import default_service_config
    from flow_sdk.request_context import methods as _ctx
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver
    from flow_sdk.tags import on_tag
    from flow_sdk.tasks import ledger
    from flow_sdk.tasks.cos import sync_tasks_channel

    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))

    polled: list[str] = []
    unsub = on_tag("ingest.*.sync.completed", lambda ev: polled.append(str((ev.data or {}).get("source_id") or "")))
    was_started = bool(bus_sources._UNSUBSCRIBE)
    bus_sources.start()
    agent_a = await Agent(name=f"Chief A {uuid.uuid4().hex[:6]}", chief_of_staff=True).save()
    agent_b = await Agent(name=f"Chief B {uuid.uuid4().hex[:6]}", chief_of_staff=True).save()
    channel_a = await sync_tasks_channel(agent_a)
    channel_b = await sync_tasks_channel(agent_b)
    assert channel_a is not None and channel_b is not None
    try:
        await bus_sources.settle()
        polled.clear()

        await ledger.create(
            title="Only for Chief A",
            brief="Scoped delivery probe",
            creator=f"agent:{agent_a.id}",
            owner="subagent:general-worker",
        )
        await bus_sources.settle()
        assert channel_a.id in polled, "the task's creator channel must be polled"
        assert channel_b.id not in polled, f"unrelated channel {channel_b.id} was polled: {polled}"

        # A burst touching two different principals must still reach BOTH channels.
        polled.clear()
        await ledger.create(
            title="Burst A",
            brief="Burst probe A",
            creator=f"agent:{agent_a.id}",
            owner="subagent:general-worker",
        )
        await ledger.create(
            title="Burst B",
            brief="Burst probe B",
            creator=f"agent:{agent_b.id}",
            owner="subagent:general-worker",
        )
        await bus_sources.settle()
        assert channel_a.id in polled and channel_b.id in polled, f"burst missed a principal: {polled}"
    finally:
        unsub()
        if not was_started:
            bus_sources.stop()
        await channel_a.delete()
        await channel_b.delete()
        await agent_a.delete()
        await agent_b.delete()
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev
