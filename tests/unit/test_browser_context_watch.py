"""Unit tests for ``BrowserContextWatch`` — the pure refcount/diff logic that
turns per-connection browser context into hub watch/unwatch calls.

Network is stubbed: ``_hub_call`` records (action, key) instead of POSTing, and
``_remote_keys`` is stubbed to treat the passed context's ``keys`` list as the
already-classified remote key set (so these tests exercise the diff/refcount
contract without DB or auth). Two tests at the end cover the real
``_remote_keys`` gating (logged-out / null values) cheaply.
"""
from __future__ import annotations

import asyncio

import pytest

from flow_sdk.cloud_client.context_watch import BrowserContextWatch


async def _settle(bcw, connection_id: str) -> None:
    """Let the connection's background reconcile finish."""
    while connection_id in bcw._workers:
        await asyncio.sleep(0)


def _make():
    bcw = BrowserContextWatch()
    calls: list[tuple[str, str]] = []

    async def fake_hub_call(key: str, action: str) -> None:
        calls.append((action, key))

    async def fake_remote_keys(context: dict) -> set[str]:
        return set(context.get("keys", []))

    bcw._hub_call = fake_hub_call  # type: ignore[assignment]
    bcw._remote_keys = fake_remote_keys  # type: ignore[assignment]
    return bcw, calls


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_first_add_watches_then_idempotent():
    bcw, calls = _make()
    await bcw.on_context("c1", {"keys": ["conversation:a"]})
    assert calls == [("watch", "conversation:a")]
    # identical context → no new hub call
    await bcw.on_context("c1", {"keys": ["conversation:a"]})
    assert calls == [("watch", "conversation:a")]


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_remove_unwatches_on_last_drop():
    bcw, calls = _make()
    await bcw.on_context("c1", {"keys": ["conversation:a"]})
    await bcw.on_context("c1", {"keys": []})
    assert calls == [("watch", "conversation:a"), ("unwatch", "conversation:a")]
    assert bcw._refcount == {}
    assert "c1" not in bcw._per_conn


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_multi_connection_dedup():
    bcw, calls = _make()
    await bcw.on_context("c1", {"keys": ["conversation:a"]})
    await bcw.on_context("c2", {"keys": ["conversation:a"]})  # 2nd holder → no new watch
    assert calls == [("watch", "conversation:a")]
    await bcw.on_context("c1", {"keys": []})  # c1 drops, c2 still holds → no unwatch
    assert calls == [("watch", "conversation:a")]
    await bcw.on_context("c2", {"keys": []})  # last drop → unwatch
    assert calls == [("watch", "conversation:a"), ("unwatch", "conversation:a")]


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_swap_active_entity_watches_new_unwatches_old():
    bcw, calls = _make()
    await bcw.on_context("c1", {"keys": ["conversation:a"]})
    await bcw.on_context("c1", {"keys": ["conversation:b"]})
    assert calls == [
        ("watch", "conversation:a"),
        ("watch", "conversation:b"),
        ("unwatch", "conversation:a"),
    ]


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_disconnect_unwatches_held_entities():
    bcw, calls = _make()
    await bcw.on_context("c1", {"keys": ["conversation:a", "conversation:b"]})
    bcw.on_disconnect("c1")
    await _settle(bcw, "c1")
    assert ("unwatch", "conversation:a") in calls
    assert ("unwatch", "conversation:b") in calls
    assert bcw._refcount == {}
    assert bcw._per_conn == {}


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_disconnect_respects_other_holders():
    bcw, calls = _make()
    await bcw.on_context("c1", {"keys": ["conversation:a"]})
    await bcw.on_context("c2", {"keys": ["conversation:a"]})
    bcw.on_disconnect("c1")
    await _settle(bcw, "c1")
    assert calls == [("watch", "conversation:a")]  # c2 still holds → no unwatch
    assert bcw._refcount == {"conversation:a": 1}


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_resync_reissues_active_watches():
    bcw, calls = _make()
    await bcw.on_context("c1", {"keys": ["conversation:a", "conversation:b"]})
    calls.clear()
    await bcw.resync()
    assert sorted(calls) == [("watch", "conversation:a"), ("watch", "conversation:b")]


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_remote_keys_empty_when_logged_out(monkeypatch):
    bcw = BrowserContextWatch()
    import flow_sdk.cli.auth.hub_login as hl

    monkeypatch.setattr(hl, "is_logged_in", lambda: False)
    # Logged out → no watches regardless of context content.
    assert await bcw._remote_keys({"CurrentActiveEntityTypeId": "conversation-x"}) == set()


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_remote_keys_skips_null_and_nonstring(monkeypatch):
    bcw = BrowserContextWatch()
    import flow_sdk.cli.auth.hub_login as hl

    monkeypatch.setattr(hl, "is_logged_in", lambda: True)
    # Null / non-string / empty slots resolve to nothing (no DB hit, empty set).
    assert await bcw._remote_keys({"a": None, "b": 123, "c": ""}) == set()


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
@pytest.mark.parametrize("still_held", [True, False])
async def test_a_failed_watch_is_sent_once_more_while_still_held(monkeypatch, still_held):
    """A reconnect landed while DNS was still down and the watch was lost until the next one
    (Ami, 2026-11-07: "/watch 0: [Errno 8]"). One retry, only for an entity still on screen."""
    import asyncio
    from types import SimpleNamespace

    from flow_sdk.cloud_client import context_watch, ws_client
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    monkeypatch.setattr(context_watch, "WATCH_RETRY_SECONDS", 0)
    monkeypatch.setattr(ws_client, "hub_ws_manager", SimpleNamespace(connection_id="conn", is_connected=True))
    sent: list[str] = []

    async def call(method, et, eid, action, **kw):
        sent.append(action)
        if len(sent) == 1:
            raise HubError(0, "[Errno 8] nodename nor servname provided, or not known")

    monkeypatch.setattr(HubProxy, "call", call)
    bcw = BrowserContextWatch()
    bcw._refcount["project:p1"] = 1
    await bcw._hub_call("project:p1", "watch")
    if not still_held:
        bcw._refcount.clear()
    for _ in range(5):
        await asyncio.sleep(0)
    assert sent == (["watch", "watch"] if still_held else ["watch"])
    assert bcw._retrying == set()


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_submit_never_blocks_and_reconciles_the_latest_snapshot_in_order():
    """The handler returns at once; a burst reconciles only its newest snapshot; a disconnect releases what was held."""
    bcw, calls = _make()
    gate = asyncio.Event()
    real = bcw.on_context

    async def slow(connection_id, context):
        await gate.wait()  # a slow reconcile: an entity load, a hub round-trip
        await real(connection_id, context)

    bcw.on_context = slow  # type: ignore[assignment]
    bcw.submit("c1", {"keys": ["conversation:a"]})
    bcw.submit("c1", {"keys": ["conversation:b"]})
    bcw.submit("c1", {})
    assert calls == []  # the caller did not wait
    gate.set()
    await _settle(bcw, "c1")
    assert calls == []  # only the newest snapshot ({}) ran: nothing held, nothing to watch
    bcw.submit("c1", {"keys": ["conversation:a"]})
    await _settle(bcw, "c1")
    bcw.submit("c1", {})  # the disconnect
    await _settle(bcw, "c1")
    assert calls == [("watch", "conversation:a"), ("unwatch", "conversation:a")]
    assert bcw._refcount == {}
