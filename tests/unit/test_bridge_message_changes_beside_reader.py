"""A change to an older message must not hold up a new one on its way in from the hub.

The hub socket has one reader, and every frame waits for the one before it. A receipt for an older message
writes to the database; right after a start that took over 600 ms, and a new message behind it waited.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.cloud_client.hub_bridge import HubWsBridge
from flow_sdk.cloud_client.ws_client import HubWebSocketManager

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


class _Hub:
    """The bridge behind a real socket manager. A frame's handling is written down; a held one waits for release."""

    def __init__(self, monkeypatch):
        self.manager = HubWebSocketManager()
        self.bridge = HubWsBridge(self.manager)
        self.done: list[str] = []
        self.held: dict[str, asyncio.Event] = {}
        monkeypatch.setattr(self.bridge, "_on_data_op", self._handle)
        self.bridge.install()

    async def _handle(self, message: dict) -> None:
        name = message["data"]["name"]
        if name in self.held:
            await self.held[name].wait()
        self.done.append(name)

    def hold(self, name: str) -> asyncio.Event:
        self.held[name] = asyncio.Event()
        return self.held[name]

    async def read(self, op: str, fm_id: str, name: str) -> None:
        """One frame off the socket; returns when the reader is free for the next one."""
        frame = {
            "message_type": "data_op_msg", "op": op, "to_entity": f"flow_message-{fm_id}",
            "from_entity": f"conversation-{uuid.uuid4()}", "data": {"id": fm_id, "name": name},
        }
        await asyncio.wait_for(self.manager._handle_message(json.dumps(frame)), 5)

    async def until(self, name: str) -> None:
        """Returns once the frame ``name`` was handled."""
        async with asyncio.timeout(5):
            while name not in self.done:
                await asyncio.sleep(0.005)


async def _stored_message() -> str:
    fm = FlowMessage(id=str(uuid.uuid4()), text="hi", conversation_id=str(uuid.uuid4()))
    await fm.save(notify=False)
    return str(fm.id)


async def test_a_slow_change_to_an_older_message_does_not_hold_up_new_ones(monkeypatch):
    hub = _Hub(monkeypatch)
    release = hub.hold("receipt")
    await hub.read("update", await _stored_message(), "receipt")
    await hub.read("create", str(uuid.uuid4()), "new 1")
    await hub.read("create", str(uuid.uuid4()), "new 2")
    assert hub.done == ["new 1", "new 2"], "new messages are handled at once, in the order they were sent"
    release.set()
    await hub.until("receipt")
    assert hub.done == ["new 1", "new 2", "receipt"]


async def test_changes_to_one_message_keep_their_order(monkeypatch):
    hub = _Hub(monkeypatch)
    fm_id, release = await _stored_message(), hub.hold("delivered")
    for op, name in (("update", "delivered"), ("update", "received"), ("delete", "gone")):
        await hub.read(op, fm_id, name)
    await asyncio.sleep(0.05)
    assert hub.done == []
    release.set()
    await hub.until("gone")
    assert hub.done == ["delivered", "received", "gone"]


async def test_changes_wait_for_the_message_to_be_stored_and_keep_their_order(monkeypatch):
    hub = _Hub(monkeypatch)
    fm_id, stored = str(uuid.uuid4()), asyncio.Event()

    async def _store() -> None:
        await stored.wait()
        hub.done.append("stored")

    hub.bridge._inbound_persists[fm_id] = asyncio.create_task(_store())
    await hub.read("update", fm_id, "delivered")
    await hub.read("update", fm_id, "received")
    await hub.read("update", await _stored_message(), "another message")
    await hub.until("another message")
    assert hub.done == ["another message"], "a message still being stored holds up only its own changes"
    stored.set()
    await hub.until("received")
    assert hub.done == ["another message", "stored", "delivered", "received"]


async def test_a_change_to_a_message_not_here_is_handled_in_place(monkeypatch):
    """One's own message sent from another computer comes as an UPDATE: it is a new message here."""
    hub = _Hub(monkeypatch)
    await hub.read("update", str(uuid.uuid4()), "sent elsewhere 1")
    await hub.read("create", str(uuid.uuid4()), "answer")
    assert hub.done == ["sent elsewhere 1", "answer"]


async def test_the_fields_of_one_change_are_written_and_announced_once(monkeypatch):
    fm_id = await _stored_message()
    db, writes, announced = FlowMessage._db, [], []
    real_write, real_announce = db.update_existing_data_fields, FlowMessage.add_entity_op_notification

    async def _write(entity_id, entity_type, values, **kw):
        writes.append(dict(values))
        return await real_write(entity_id, entity_type, values, **kw)

    async def _announce(self, change, *a, **kw):
        announced.append(change.data)
        return await real_announce(self, change, *a, **kw)

    monkeypatch.setattr(db, "update_existing_data_fields", _write)
    monkeypatch.setattr(FlowMessage, "add_entity_op_notification", _announce)
    receipt = {
        "delivery_status": "received", "delivered_at": "2026-12-30T10:00:00+00:00",
        "received_at": "2026-12-30T10:00:01+00:00", "body_status": "ready",
    }
    bridge = HubWsBridge(HubWebSocketManager())
    await bridge._handle_flow_message_op("update", fm_id, receipt)

    assert [set(receipt) <= set(values) for values in writes] == [True]
    assert len(announced) == 1
    row = await FlowMessage.get_by_id(fm_id)
    for shown in (announced[0], row):
        assert (shown.delivery_status, shown.body_status) == ("received", "ready")
        assert shown.delivered_at and shown.received_at

    await bridge._handle_flow_message_op("update", fm_id, {"delivery_status": "sent", "body_status": "uploading"})
    row = await FlowMessage.get_by_id(fm_id)
    assert (row.delivery_status, row.body_status) == ("received", "ready"), "a late frame takes nothing back"
