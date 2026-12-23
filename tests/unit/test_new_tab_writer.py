"""Opening a tab holds the database's writer only to place the tab.

Every other write of the app waits for the writer and fails after 15 s ("database is locked").
Opening a tab once held it while it read the session's name from its transcript, and while it
waited for work that needs the writer itself.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import sqlite3
import uuid

import pytest
from sqlalchemy import event

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.naming import runtime as naming
from flow_sdk.builtin.tab import _PENDING_TEARDOWNS, Tab, _http_new_tab, ensure_tab, tab_id_for
from flow_sdk.db.drivers.sqlite import connection as sqlite_connection

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


def _dock(view: str, inner: str, host: str = "") -> str:
    tab_hash = f"{'shell' if view == 'vibe' else view}|{inner}" + (f"|@{host}" if host else "")
    return json.dumps({"viewType": view, "pointer": inner, "tabHash": tab_hash})


@pytest.fixture(autouse=True)
async def empty_desk():
    """A full desk closes its oldest tab for every new one, and other test files leave theirs open."""
    for tab in await Tab.get_all({"visible": True}):
        tab.visible = False
        await tab.save()


async def _workspace() -> tuple[Tab, str]:
    """An open Vibe tab, and the address of a document nested in it."""
    key = f"agentic_process-{uuid.uuid4()}"
    return await ensure_tab(_dock("vibe", key)), _dock("assets", f"editor/markdown/vfs/{uuid.uuid4()}.md", key)


async def test_a_session_tab_reads_the_name_first_and_places_itself_in_few_statements(tmp_path, monkeypatch):
    process = await AgenticProcess(workdir=str(tmp_path), pty_mode=False, name="kept").save()
    for i in range(3):
        await ensure_tab(f"writer/{uuid.uuid4()}")
    transactions: list[list[str]] = []
    writer_free: list[bool] = []

    class Adapter:
        def read(self, _process):
            probe = sqlite3.connect(Tab._db.config.database, timeout=0, isolation_level=None)
            try:
                probe.execute("BEGIN IMMEDIATE")
                writer_free.append(True)
            except sqlite3.OperationalError:
                writer_free.append(False)
            finally:
                probe.close()
            return ()

    def on_statement(conn, _cursor, sql, *_rest):
        if sql == "BEGIN IMMEDIATE":
            transactions.append(conn.info.setdefault("statements", []))
        elif "statements" in conn.info:
            conn.info["statements"].append(sql)

    monkeypatch.setattr(naming, "_adapter", lambda _process: Adapter())
    engine = Tab._db.engine.sync_engine
    event.listen(engine, "before_cursor_execute", on_statement)
    event.listen(engine, "commit", ended := lambda conn: conn.info.pop("statements", None))
    try:
        dock = _dock("shell", f"agentic_process-{process.id}")
        opened = await _http_new_tab(Tab, dock, target_type=process.type, target_id=process.id)
    finally:
        event.remove(engine, "before_cursor_execute", on_statement)
        event.remove(engine, "commit", ended)

    assert opened.data["created"] is True
    assert writer_free and all(writer_free), "the name was read while the tab held the writer"
    assert max(map(len, transactions)) <= 12


async def test_an_open_tab_asked_for_again_needs_no_writer(tmp_path):
    process = await AgenticProcess(workdir=str(tmp_path), pty_mode=False, name="kept").save()
    dock = _dock("shell", f"agentic_process-{process.id}")
    await _http_new_tab(Tab, dock, target_type=process.type, target_id=process.id)

    somebody = sqlite3.connect(Tab._db.config.database, isolation_level=None)
    somebody.execute("BEGIN IMMEDIATE")
    try:
        again = await _http_new_tab(Tab, dock, target_type=process.type, target_id=process.id)
    finally:
        somebody.close()

    assert again.data["created"] is False


@pytest.mark.parametrize("meanwhile", ["its teardown", "a save of it"])
async def test_opening_a_tab_never_waits_for_work_that_waits_for_the_writer(monkeypatch, meanwhile):
    host, dock = await _workspace()
    nested = await ensure_tab(dock, parent_tab_id=host.id)
    await nested.close()
    take_writer = sqlite_connection._begin_immediate
    work: list[asyncio.Task] = []

    async def write():
        if meanwhile != "its teardown":
            await nested.save()
        await Tab._db.update_existing_data_fields(host.id, host.type, {"icon_key": "written"})

    def take_writer_as_the_work_starts(conn):
        take_writer(conn)
        if not work:
            # An empty context: another request's task shares nothing with this transaction.
            work.append(asyncio.create_task(write(), context=contextvars.Context()))
            if meanwhile == "its teardown":
                _PENDING_TEARDOWNS[nested.id] = work[0]
                work[0].add_done_callback(lambda _task: _PENDING_TEARDOWNS.pop(nested.id))

    monkeypatch.setattr(sqlite_connection, "_begin_immediate", take_writer_as_the_work_starts)
    opened = await _http_new_tab(Tab, dock, parent_tab_id=host.id)
    await work[0]

    assert opened.data["created"] is False
    assert (await Tab.get_one({"id": host.id})).icon_key == "written"


async def test_tabs_opened_at_once_get_one_row_and_one_place_each():
    docks = [f"writer/{uuid.uuid4()}" for _ in range(3)]
    opened = await asyncio.gather(*(_http_new_tab(Tab, dock) for dock in [*docks, docks[0]]))

    assert sorted(r.data["created"] for r in opened) == [False, True, True, True]
    rows = [await Tab.get_one({"id": tab_id_for(dock)}) for dock in docks]
    assert len({row.tab_order for row in rows}) == 3
