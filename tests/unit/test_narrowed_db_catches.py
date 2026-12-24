"""The best-effort DB paths still swallow a real database failure (their catches name the types)."""
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from flow_sdk.builtin.faas.pty_actions import _evict_detached_sessions
from flow_sdk.builtin.shell import Shell
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.fs_store.exceptions import AssetRefLookupError

LOCKED = OperationalError("SELECT", {}, sqlite3.OperationalError("database is locked"))


async def test_a_failed_owner_lookup_answers_none_or_raises_when_strict(monkeypatch, tmp_path):
    monkeypatch.setattr(Entity._db, "get_all_across_types", AsyncMock(side_effect=LOCKED))
    path = str(tmp_path / "doc.md")

    # both queries fail: the owner lookup, then the containing-folder one
    assert await Entity.get_by_asset_ref(path, resolve_containing=True) is None
    with pytest.raises(AssetRefLookupError):
        await Entity.get_by_asset_ref(path, resolve_containing=False, strict=True)


async def test_a_driver_without_multi_type_queries_survives_a_failed_probe(monkeypatch, tmp_path):
    monkeypatch.setattr(Entity._db, "get_all_across_types", AsyncMock(side_effect=NotImplementedError))
    monkeypatch.setattr(Entity._db, "get_all", AsyncMock(side_effect=LOCKED))

    assert await Entity.get_by_asset_ref(str(tmp_path / "doc.md"), resolve_containing=True) is None
    assert Entity._db.get_all.await_count > 0


async def test_cap_eviction_outlives_a_failed_pty_close_and_a_failed_row_write(monkeypatch):
    shells = [await Shell(name=name).save() for name in ("first", "second")]
    provider = SimpleNamespace(close_pty_session=AsyncMock(side_effect=RuntimeError("no such pty")))
    items = [(("cn-1", "pn-1", s.id), SimpleNamespace(pty_stream_file=None)) for s in shells]

    await _evict_detached_sessions(items, provider)
    assert [(await Shell.get_by_id(s.id)).status for s in shells] == ["closed", "closed"]

    monkeypatch.setattr(Shell, "get_by_id", AsyncMock(side_effect=LOCKED))
    await _evict_detached_sessions(items, provider)
    assert Shell.get_by_id.await_count == len(items)
