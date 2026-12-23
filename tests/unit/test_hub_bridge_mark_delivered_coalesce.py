"""Unit tests for batched ``mark_delivered`` coalescing in ``HubWsBridge``."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.cloud_client import hub_bridge as hub_bridge_mod
from flow_sdk.cloud_client.hub_bridge import HubWsBridge


class _FakeManager:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.requests: list[dict] = []
        self.send_gate: asyncio.Event | None = None

    def send(self, msg: dict) -> None:
        self.sent.append(msg)

    async def send_request(self, msg: dict, *, timeout: float = 10.0) -> dict:
        self.requests.append(msg)
        if self.send_gate is not None:
            await self.send_gate.wait()
        return {"status": "SUCCESS", "data": {}}


def _make_bridge(monkeypatch, *, coalesce_s: float = 0.02, max_batch: int = 50):
    monkeypatch.setattr(hub_bridge_mod, "message_status_sharing_enabled", lambda: True)
    mgr = _FakeManager()
    bridge = HubWsBridge(mgr)
    bridge._MARK_DELIVERED_COALESCE_S = coalesce_s
    bridge._MARK_DELIVERED_MAX_BATCH = max_batch
    return bridge, mgr


@pytest.mark.asyncio
async def test_burst_arrivals_coalesce_into_single_batched_mark_delivered(monkeypatch):
    bridge, mgr = _make_bridge(monkeypatch, coalesce_s=0.03)
    conv_id = str(mint_uuid())
    ids = [str(mint_uuid()) for _ in range(4)]

    for fm_id in ids:
        bridge._enqueue_delivered(fm_id, conv_id)
    # Duplicate arrival is deduplicated while preserving order.
    bridge._enqueue_delivered(ids[1], conv_id)

    assert mgr.sent == [], "auto-ack must wait for burst to settle"
    await asyncio.sleep(0.06)

    assert len(mgr.sent) == 1
    msg = mgr.sent[0]
    assert msg["direct_resource_type"] == "flow_message"
    assert msg["action"] == "mark_delivered"
    assert msg["body"] == {"flow_message_ids": ids}


@pytest.mark.asyncio
async def test_add_message_in_flight_defers_mark_delivered_until_reply_completes(monkeypatch):
    bridge, mgr = _make_bridge(monkeypatch, coalesce_s=0.02)
    mgr.send_gate = asyncio.Event()
    conv_id = str(mint_uuid())
    fm_id = str(mint_uuid())

    bridge._enqueue_delivered(fm_id, conv_id)
    send_task = asyncio.create_task(bridge.add_message(conversation_id=conv_id, text="reply"))
    await asyncio.sleep(0.05)

    assert mgr.sent == [], "must not collide with an in-flight outbound add_message"

    mgr.send_gate.set()
    await send_task
    assert mgr.sent == [], "timer restarts after add_message completes"

    await asyncio.sleep(0.05)
    assert len(mgr.sent) == 1
    assert mgr.sent[0]["body"] == {"flow_message_ids": [fm_id]}


@pytest.mark.asyncio
async def test_mark_received_and_conversation_delete_drop_superseded_acks(monkeypatch):
    bridge, mgr = _make_bridge(monkeypatch, coalesce_s=0.05)
    conv_keep = str(mint_uuid())
    conv_del = str(mint_uuid())
    fm_read = str(mint_uuid())
    fm_del = str(mint_uuid())
    fm_keep = str(mint_uuid())

    bridge._enqueue_delivered(fm_read, conv_keep)
    bridge._enqueue_delivered(fm_del, conv_del)
    bridge._enqueue_delivered(fm_keep, conv_keep)

    await bridge.mark_received(flow_message_ids=[fm_read])
    bridge.suppress_conversation_materialization(conv_del)

    assert bridge.flush_delivered() == 1
    assert len(mgr.sent) == 1
    assert mgr.sent[0]["body"] == {"flow_message_ids": [fm_keep]}


@pytest.mark.asyncio
async def test_max_batch_flushes_immediately_and_disabled_pref_drops_queue(monkeypatch):
    bridge, mgr = _make_bridge(monkeypatch, coalesce_s=10.0, max_batch=3)
    conv_id = str(mint_uuid())
    ids = [str(mint_uuid()) for _ in range(3)]

    for fm_id in ids:
        bridge._enqueue_delivered(fm_id, conv_id)

    assert len(mgr.sent) == 1
    assert mgr.sent[0]["body"] == {"flow_message_ids": ids}

    # Preference turned off before flush drops pending IDs without contacting the hub.
    bridge._enqueue_delivered(str(mint_uuid()), conv_id)
    monkeypatch.setattr(hub_bridge_mod, "message_status_sharing_enabled", lambda: False)
    assert bridge.flush_delivered() == 0
    assert len(mgr.sent) == 1


@pytest.mark.asyncio
async def test_handle_flow_message_create_enqueues_instead_of_immediate_send(monkeypatch):
    bridge, mgr = _make_bridge(monkeypatch, coalesce_s=0.05)
    conv_id = str(mint_uuid())
    fm_id = str(mint_uuid())
    local_user_id = str(mint_uuid())
    remote_sender_id = str(mint_uuid())

    async def _fake_get_local():
        return SimpleNamespace(id=local_user_id, typeid=SimpleNamespace(type="user", id=local_user_id))

    async def _fake_allows(_cid: str) -> bool:
        return True

    async def _fake_materialize(*_a, **_kw):
        return SimpleNamespace(id=fm_id)

    monkeypatch.setattr("flow_sdk.builtin.user.User.get_local", staticmethod(_fake_get_local))
    monkeypatch.setattr(hub_bridge_mod, "_conversation_allows_inbound_materialization", _fake_allows)
    monkeypatch.setattr(
        "flow_sdk.app.actions.materialize_flow_message.materialize_flow_message",
        _fake_materialize,
    )

    await bridge._handle_flow_message_op(
        "create",
        fm_id,
        {"id": fm_id, "conversation_id": conv_id, "sender_id": remote_sender_id, "text": "1"},
        conv_id,
    )

    # Immediately after CREATE handling, no mark_delivered RPC has been fired yet.
    assert mgr.sent == []
    assert fm_id in bridge._pending_delivered

    # Clean up the detached persist task and flush explicitly.
    persist = bridge._inbound_persists.get(fm_id)
    if persist is not None:
        await persist
    assert bridge.flush_delivered() == 1
    assert mgr.sent[0]["action"] == "mark_delivered"
    assert mgr.sent[0]["body"] == {"flow_message_ids": [fm_id]}
