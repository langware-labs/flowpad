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
