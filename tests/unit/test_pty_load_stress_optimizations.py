"""Focused unit tests for the PTY load-stress fixes (bucket #37).

Covers:
- ``_terminate_pty`` joins the reader thread and calls ``process.close()``
  off-loop so GC never triggers ``PtyProcess.__del__`` on the asyncio loop.
- ``_OutputFeed.next`` coalesces queued chunks while preserving close sentinels.
- ``Shell.next_tab_order`` uses ``driver.max_tab_order`` instead of full scans.
- ``resolve_llm_endpoint`` consumes matching ``_preflight_llm_source`` and
  ignores mismatches.
- ``worker_identity.record(..., persist=False)`` skips the separate DB write.
- ``SQLiteDBDriver.save`` sets ``_project_id_changed`` accurately on updates.
- ``_PTY_CAP`` FIFO eviction runs ``pty_registry.close_session`` concurrently
  and batches evicted ``Shell`` closes in one write transaction.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

pytestmark = pytest.mark.timeout(5)


async def test_terminate_pty_joins_read_thread_and_closes_process():
    from flow_sdk.compute.providers.desktop.provider import _terminate_pty

    events: list[str] = []

    class FakePtyProcess:
        def isalive(self) -> bool:
            return True

        def terminate(self, force: bool = False) -> None:
            events.append(f"terminate:force={force}")

        def close(self) -> None:
            events.append("close")

    def _reader() -> None:
        time.sleep(0.02)
        events.append("thread_done")

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    await _terminate_pty(FakePtyProcess(), read_thread=t)

    assert events[0] == "terminate:force=True"
    assert "thread_done" in events
    assert events[-1] == "close"
    assert not t.is_alive()


async def test_output_feed_coalesces_queued_chunks_and_preserves_close():
    from flow_sdk.builtin.shell import _OutputFeed

    q: asyncio.Queue = asyncio.Queue()
    feed = _OutputFeed(initial=b"", queue=q, snapshot_max_seq=0)
    q.put_nowait((1, b"hello "))
    q.put_nowait((2, b"world"))
    q.put_nowait((3, b"!"))
    q.put_nowait(None)

    first = await feed.next(timeout=1.0)
    assert first == b"hello world!"
    second = await feed.next(timeout=1.0)
    assert second == b""
    assert feed.closed is True


async def test_shell_next_tab_order_uses_driver_max_tab_order():
    from flow_sdk.builtin.shell import Shell

    fake_db = SimpleNamespace(max_tab_order=AsyncMock(return_value=42))
    with patch.object(Shell, "_db", fake_db):
        assert await Shell.next_tab_order() == 43
    fake_db.max_tab_order.assert_awaited_once_with(Shell.get_type())


async def test_resolve_llm_endpoint_reuses_preflight_source_when_matching():
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source

    chosen = SimpleNamespace(endpoint=None, mode="device")
    proc = SimpleNamespace(
        llm_endpoint_typeid=None,
        worker_type="claude_code",
        project_id="proj-1",
    )
    proc._preflight_llm_source = llm_source.PreflightLLM("claude_code", "proj-1", chosen)

    with (
        patch.object(llm_source, "BUDGETS_USED", False),
        patch.object(llm_source, "list_llm_candidates", AsyncMock()) as mock_list,
    ):
        result = await llm_source.resolve_llm_endpoint(proc)
        assert result is chosen
        mock_list.assert_not_awaited()
        # Consumed once — not left dangling.
        assert proc._preflight_llm_source is None


async def test_resolve_llm_endpoint_ignores_mismatched_preflight_source():
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source

    stale = SimpleNamespace(endpoint=None, mode="device", tag="stale")
    fresh = SimpleNamespace(endpoint=None, mode="device", tag="fresh")
    proc = SimpleNamespace(
        llm_endpoint_typeid=None,
        worker_type="claude_code",
        project_id="proj-2",
    )
    proc._preflight_llm_source = llm_source.PreflightLLM("claude_code", "proj-1", stale)

    with (
        patch.object(llm_source, "BUDGETS_USED", False),
        patch.object(llm_source, "check_unchecked_login", AsyncMock()),
        patch.object(llm_source, "list_llm_candidates", AsyncMock(return_value=[fresh])) as mock_list,
        patch.object(llm_source, "pick_llm_candidate", return_value=fresh),
    ):
        result = await llm_source.resolve_llm_endpoint(proc)
        assert result is fresh
        mock_list.assert_awaited_once()


async def test_worker_identity_record_respects_persist_flag():
    from flow_sdk.builtin.agentic_process import worker_identity

    fake_db = SimpleNamespace(update_existing_data_field=AsyncMock())
    proc = SimpleNamespace(id="proc-b37-1", type="agentic_process", worker_proc=None, _db=fake_db)
    fake_ident = {"pid": 1234, "pgid": 1234, "start": 1.0}

    try:
        with patch.object(worker_identity, "identify", return_value=fake_ident):
            await worker_identity.record(proc, 1234, persist=False)
            assert proc.worker_proc == fake_ident
            fake_db.update_existing_data_field.assert_not_awaited()

            await worker_identity.record(proc, 1234, persist=True)
            fake_db.update_existing_data_field.assert_awaited_once_with(
                "proc-b37-1", "agentic_process", worker_identity.FIELD, fake_ident
            )
    finally:
        worker_identity._SEEN.pop("proc-b37-1", None)


async def test_sqlite_driver_save_tracks_project_id_change_flag(tmp_path):
    from flow_sdk.builtin.shell import Shell
    from flow_sdk.db.drivers.db_driver import DBConfig
    from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver

    driver = SQLiteDBDriver(DBConfig(database=str(tmp_path / "test_b37.db")))
    await driver.open()
    try:
        shell = Shell(name="s1", project_id="proj-a", tab_order=7)
        await driver.save(shell)
        assert await driver.max_tab_order(Shell.get_type()) == 7

        # Same project_id on update -> _project_id_changed is False.
        shell.name = "s1-renamed"
        await driver.save(shell)
        assert shell.__dict__.get("_project_id_changed") is False

        # Changed project_id on update -> _project_id_changed is True.
        shell.project_id = "proj-b"
        await driver.save(shell)
        assert shell.__dict__.get("_project_id_changed") is True
    finally:
        await driver.close()


async def test_pty_cap_eviction_closes_sessions_concurrently_in_one_tx():
    from contextlib import asynccontextmanager

    from flow_sdk.builtin.faas.pty_actions import _PTY_CAP, _PTY_EVICT_COUNT, PtyActionsMixin
    from flow_sdk.compute.providers.desktop.pty_session_manager import PtyState, pty_registry

    tx_entries = 0

    @asynccontextmanager
    async def _fake_write_tx():
        nonlocal tx_entries
        tx_entries += 1
        yield

    active_closes = 0
    max_concurrent_closes = 0
    closed_keys: list = []

    async def _slow_close(key):
        nonlocal active_closes, max_concurrent_closes
        active_closes += 1
        max_concurrent_closes = max(max_concurrent_closes, active_closes)
        await asyncio.sleep(0.03)
        closed_keys.append(key)
        pty_registry.states.pop(key, None)
        active_closes -= 1

    node_id = "cn-evict-test"
    provider_id = "pn-evict-test"
    seeded_keys = [(node_id, provider_id, f"sh-{i}") for i in range(_PTY_CAP)]
    for k in seeded_keys:
        pty_registry.states[k] = PtyState(pty_key=k, shell_id=k[2])

    class _DummyNode(PtyActionsMixin):
        id = node_id
        node_provider_id = provider_id
        typeid = f"compute_node-{node_id}"
        active_pty_sessions: list[str] = []

        @property
        def compute_provider(self):
            return SimpleNamespace(
                get_or_create_pty_session=AsyncMock(side_effect=RuntimeError("stop-after-evict")),
            )

    saved_shells: list[str] = []

    async def _fake_get_by_id(sid: str):
        async def _save():
            saved_shells.append(sid)

        return SimpleNamespace(id=sid, status="running", save=_save)

    fake_shell_cls = SimpleNamespace(
        _db=SimpleNamespace(write_transaction=_fake_write_tx),
        get_by_id=AsyncMock(side_effect=_fake_get_by_id),
    )

    try:
        with (
            patch.object(pty_registry, "close_session", side_effect=_slow_close),
            patch("flow_sdk.builtin.shell.Shell", fake_shell_cls),
        ):
            with pytest.raises(RuntimeError, match="stop-after-evict"):
                await _DummyNode().start_machine_pty_session(shell_id="sh-trigger")

        assert len(closed_keys) == _PTY_EVICT_COUNT
        assert len(saved_shells) == _PTY_EVICT_COUNT
        assert tx_entries == 1, "all evicted shell closes must share one write_transaction"
        assert max_concurrent_closes >= 2, "evicted PTYs must close concurrently via asyncio.gather"
    finally:
        for k in seeded_keys:
            pty_registry.states.pop(k, None)
