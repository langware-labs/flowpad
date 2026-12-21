"""Unit tests for cooperative foreground priority, writer serialization, and hot caches."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest
import pytest_asyncio

from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.db.drivers.db_driver import DBConfig
from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver
from flow_sdk.preferences import _PREFS_CACHE, read_instance_pref
from flow_sdk.request_context.foreground import (
    PriorityAsyncLock,
    clear_scoped_read_cache,
    foreground_request,
    get_scoped_read_cache,
    is_foreground_request,
    mark_background_task,
    scoped_read_cache,
    should_yield_to_foreground,
    suspend_foreground_priority,
    yield_to_foreground,
)


@pytest.mark.asyncio
async def test_priority_async_lock_wakes_foreground_before_background():
    lock = PriorityAsyncLock()
    order: list[str] = []

    await lock.acquire(high_priority=False)

    async def bg_waiter(name: str) -> None:
        async with lock:
            order.append(name)

    async def fg_waiter(name: str) -> None:
        with foreground_request():
            async with lock:
                order.append(name)

    t_bg1 = asyncio.create_task(bg_waiter("bg1"))
    t_bg2 = asyncio.create_task(bg_waiter("bg2"))
    await asyncio.sleep(0)
    t_fg = asyncio.create_task(fg_waiter("fg"))
    await asyncio.sleep(0)

    lock.release()
    await asyncio.gather(t_bg1, t_bg2, t_fg)

    assert order == ["fg", "bg1", "bg2"]


@pytest.mark.asyncio
async def test_priority_async_lock_cancel_does_not_wedge():
    lock = PriorityAsyncLock()
    await lock.acquire(high_priority=False)

    async def waiter() -> None:
        async with lock:
            pass

    t_cancel = asyncio.create_task(waiter())
    t_next = asyncio.create_task(waiter())
    await asyncio.sleep(0)

    t_cancel.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t_cancel

    lock.release()
    await t_next
    assert lock._locked is False


@pytest.mark.asyncio
async def test_foreground_yield_and_detached_child_task():
    resumed = asyncio.Event()
    detached_saw_fg: list[bool] = []

    with foreground_request() as slot:
        assert is_foreground_request() is True
        assert should_yield_to_foreground() is False

        async def detached() -> None:
            mark_background_task()
            detached_saw_fg.append(is_foreground_request())

        await asyncio.create_task(detached())
        assert detached_saw_fg == [False]

        with suspend_foreground_priority():
            assert is_foreground_request() is False

        assert is_foreground_request() is True

        async def real_bg() -> None:
            mark_background_task()
            assert should_yield_to_foreground() is True
            await yield_to_foreground()
            resumed.set()

        parked = asyncio.create_task(real_bg())
        await asyncio.sleep(0)
        assert not resumed.is_set()

        assert slot is not None
        slot.release()
        await parked
        assert resumed.is_set()


def test_scoped_read_cache_lifecycle():
    assert get_scoped_read_cache() is None
    with scoped_read_cache() as cache:
        cache["k"] = 1
        assert get_scoped_read_cache() == {"k": 1}
        clear_scoped_read_cache()
        assert get_scoped_read_cache() == {}
    assert get_scoped_read_cache() is None


@pytest_asyncio.fixture
async def sqlite_driver(tmp_path: Path):
    drv = SQLiteDBDriver(DBConfig(database=str(tmp_path / "test_hot.db")))
    await drv.open()
    yield drv
    await drv.close()


@pytest.mark.asyncio
async def test_sqlite_allocate_json_int_field_and_hot_cache_invalidation(sqlite_driver: SQLiteDBDriver):
    driver = sqlite_driver
    # O(1) monotonic allocation across consecutive calls.
    field_name = "test_fg_tab_order"
    v1 = await driver.allocate_json_int_field("shell", field_name)
    v2 = await driver.allocate_json_int_field("shell", field_name)
    v3 = await driver.allocate_json_int_field("shell", field_name)
    assert (v1, v2, v3) == (1, 2, 3)

    # Hot row cache populates on get_by_id and invalidates on update/delete.
    cn = ComputeNode(name="orig-name", node_provider_type="local_machine")
    await driver.save(cn)
    loaded1 = await driver.get_by_id(cn.id, "compute_node")
    assert loaded1 is not None and loaded1.name == "orig-name"
    assert ("compute_node", "id", cn.id) in driver._hot_row_cache

    cn.name = "updated-name"
    await driver.update(cn)
    loaded2 = await driver.get_by_id(cn.id, "compute_node")
    assert loaded2 is not None and loaded2.name == "updated-name"

    await driver.delete_by_id(cn.id, "compute_node")
    assert await driver.get_by_id(cn.id, "compute_node") is None


def test_preferences_mtime_cache_reloads_on_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class _FakeSettings:
        instance_dir = tmp_path

    import flow_sdk.instance_settings as inst_mod

    monkeypatch.setattr(inst_mod, "get_instance_settings", lambda: _FakeSettings())
    prefs_file = tmp_path / "preferences.json"
    _PREFS_CACHE.clear()

    assert read_instance_pref("preferences.test.k", "default") == "default"

    prefs_file.write_text(json.dumps({"preferences.test.k": "v1"}), encoding="utf-8")
    assert read_instance_pref("preferences.test.k", "default") == "v1"

    # Modify file with distinct size and mtime so cache invalidates cleanly.
    prefs_file.write_text(json.dumps({"preferences.test.k": "v2-updated"}), encoding="utf-8")
    st = prefs_file.stat()
    os.utime(prefs_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert read_instance_pref("preferences.test.k", "default") == "v2-updated"
