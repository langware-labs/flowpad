"""An index run hands the SQLite writer lock to a writer that is waiting for it.

A fresh instance's first index (hundreds of records) starved the user's first
prompt: ``createProcess`` → ``AgenticProcess.save`` failed with ``database is
locked [SQL: BEGIN IMMEDIATE]`` while the footer read "Indexing markdown
490/947". Two things combined:

* a session held across records keeps the writer lock through their parse,
  wiki-link resolution reads, metadata.json writes, FTS and post-sync hooks —
  measured at 0.5–10s per 50 records on a booting instance; and
* SQLite's busy handler is not a queue. A waiter sleeps up to 100ms between
  retries while the indexer re-takes the lock soon after each commit,
  so the waiter misses release after release until ``busy_timeout`` expires.
  Live: holds of ~1s, while a concurrent ``POST /graph/task`` waited 6.6s.

The contract: a writer queued on BEGIN IMMEDIATE waits for at most the record
the indexer is on, and not at all while that record's hook runs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from flow_sdk.builtin.task import Task
from flow_sdk.core.asset_type_bindings import register_asset_runtime_bindings
from flow_sdk.db import get_db_driver
from flow_sdk.db.drivers.sqlite import connection as sqlite_connection
from flow_sdk.fs_store import fs_record as fs_record_mod
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer import FSIndexer, IndexerOptions
from flow_sdk.fs_store.indexer.walkers.generic import walker_for
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.schema_registry import SchemaRegistry

# The writer arrives at record 2. With a session held across the run it sits behind
# every record after that, so any count from 4 up tells the two apart.
_DOCS = 10


@pytest.fixture()
def blob_storage(tmp_path):
    """Blob-storage fallback: a new Task's template fills its description, a blob field."""
    from flow_sdk.config import default_service_config
    from flow_sdk.request_context import methods as _ctx
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver

    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    try:
        yield
    finally:
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev


@pytest.mark.asyncio
async def test_waiting_writer_is_served_within_one_record(tmp_path: Path, monkeypatch, blob_storage) -> None:
    docs = tmp_path / "proj" / "docs"
    docs.mkdir(parents=True)
    for i in range(_DOCS):
        (docs / f"d{i}.md").write_text(f"# doc {i}\n\nbody\n", encoding="utf-8")

    driver = get_db_driver()
    await driver.delete_entities_by_type(str(RecordType.MARKDOWN))

    synced = 0
    in_transaction = asyncio.Event()
    original_sync = fs_record_mod.FSRecord.sync_to_db

    async def counting_sync(self, *args, **kwargs):
        nonlocal synced
        await original_sync(self, *args, **kwargs)
        synced += 1
        # Two records in: the run is under way, with more records to write.
        if synced == 2:
            in_transaction.set()

    monkeypatch.setattr(fs_record_mod.FSRecord, "sync_to_db", counting_sync)

    indexer = FSIndexer()
    indexer.add_root(FSRef(tmp_path / "proj", record_type=RecordType.USER_HOME_FOLDER))
    indexer.add_function(RecordType.USER_HOME_FOLDER, walker_for("markdown"))
    index_run = asyncio.create_task(indexer.index(IndexerOptions(verbose=False, types=[RecordType.MARKDOWN])))

    # Every BEGIN IMMEDIATE the interactive write issues, and how many records
    # the indexer synced while it was blocked there. A save is several writer
    # transactions, so the bound is per acquisition, not per save.
    writer_name = "interactive-write"
    blocked_for: list[int] = []
    real_begin = sqlite_connection._begin_immediate

    def timed_begin(conn):
        task = asyncio.current_task()
        started = synced
        real_begin(conn)
        if task is not None and task.get_name() == writer_name:
            blocked_for.append(synced - started)

    monkeypatch.setattr(sqlite_connection, "_begin_immediate", timed_begin)
    await in_transaction.wait()
    # An interactive write — its own fresh writer sessions, the way a request
    # saving an AgenticProcess arrives while the index runs.
    await asyncio.create_task(Task(title="written during index").save(), name=writer_name)
    result = await index_run

    assert result.per_type[RecordType.MARKDOWN].indexed == _DOCS
    assert blocked_for, "the interactive write never reached BEGIN IMMEDIATE"
    assert max(blocked_for) <= 1, (
        f"a write transaction stayed blocked while the indexer synced {max(blocked_for)} more records "
        f"(per acquisition: {blocked_for}) — the indexer kept the writer lock instead of handing it "
        "over at the next record"
    )
    assert sqlite_connection.writers_waiting() == 0


@pytest.mark.asyncio
async def test_a_write_lands_while_a_records_hook_runs(tmp_path: Path, monkeypatch, blob_storage) -> None:
    """A hook takes 50-150 ms (placing a web app, arming a trigger): a message sent meanwhile waited for it."""
    docs = tmp_path / "proj" / "docs"
    docs.mkdir(parents=True)
    (docs / "one.md").write_text("# one\n", encoding="utf-8")
    await get_db_driver().delete_entities_by_type(str(RecordType.MARKDOWN))

    in_hook, saved = asyncio.Event(), asyncio.Event()

    async def slow_hook(_record) -> None:
        in_hook.set()
        await saved.wait()

    register_asset_runtime_bindings()  # it adds markdown's own hooks, once
    monkeypatch.setattr(SchemaRegistry.get("markdown"), "post_sync_fn", slow_hook)
    indexer = FSIndexer()
    indexer.add_root(FSRef(tmp_path / "proj", record_type=RecordType.USER_HOME_FOLDER))
    indexer.add_function(RecordType.USER_HOME_FOLDER, walker_for("markdown"))
    index_run = asyncio.create_task(indexer.index(IndexerOptions(verbose=False, types=[RecordType.MARKDOWN])))
    await in_hook.wait()
    try:
        # With the lock held by the record, this fails with "database is locked".
        await Task(title="written during a hook").save()
    finally:
        saved.set()
    result = await index_run

    assert result.per_type[RecordType.MARKDOWN].indexed == 1
