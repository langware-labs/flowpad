"""Tests for SQLite driver hardening: count/delete_entities_by_type, fts_clear, get_all filtering."""

import asyncio

import pytest
import pytest_asyncio
from pydantic import ValidationError

from flow_sdk.db.drivers.sqlite import sqlite_driver
from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver
from flow_sdk.db.drivers.db_driver import DBConfig
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter
from sqlalchemy import text


@pytest_asyncio.fixture
async def driver(tmp_path):
    """Create an in-memory SQLite driver with tables and FTS set up."""
    db_path = str(tmp_path / "test.db")
    config = DBConfig(database=db_path)
    drv = SQLiteDBDriver(config)
    await drv.open()
    yield drv
    await drv.close()


async def _insert_entity(driver, entity_id, entity_type, name="", record_data_ref=None, indexed_content=None):
    """Helper to insert a raw entity row."""
    async with driver.session_factory() as session:
        await session.execute(text(
            "INSERT INTO entities (id, type, namespace, data, record_data_ref) "
            "VALUES (:id, :type, '', '{}', :ref)"
        ), {"id": entity_id, "type": entity_type, "ref": record_data_ref})
        await session.commit()


async def _insert_fts(driver, entity_id, entity_type, name="", content=""):
    """Helper to insert a raw FTS row."""
    async with driver.session_factory() as session:
        await session.execute(text(
            "INSERT INTO entities_fts (entity_id, type, name, title, description, content) "
            "VALUES (:id, :type, :name, '', '', :content)"
        ), {"id": entity_id, "type": entity_type, "name": name, "content": content})
        await session.commit()


async def _count_fts(driver):
    async with driver.session_factory() as session:
        result = await session.execute(text("SELECT COUNT(*) FROM entities_fts"))
        return result.scalar() or 0


async def _count_entities(driver):
    async with driver.session_factory() as session:
        result = await session.execute(text("SELECT COUNT(*) FROM entities"))
        return result.scalar() or 0


class TestDeleteEntitiesByType:
    @pytest.mark.asyncio
    async def test_delete_by_type_removes_matching(self, driver):
        """delete_entities_by_type removes all entities of the given type."""
        await _insert_entity(driver, "e1", "note", record_data_ref="note/e1")
        await _insert_entity(driver, "e2", "task", record_data_ref="task/e2")
        await _insert_fts(driver, "e1", "note", content="note content")

        deleted = await driver.delete_entities_by_type("note")

        assert deleted == 1
        # e2 (task type) should still exist
        total = await _count_entities(driver)
        assert total == 1
        # FTS row for e1 should be gone
        fts_count = await _count_fts(driver)
        assert fts_count == 0

    @pytest.mark.asyncio
    async def test_delete_by_type_deletes_all_of_type(self, driver):
        """delete_entities_by_type deletes all entities of the given type unconditionally."""
        await _insert_entity(driver, "e1", "user", record_data_ref=None)
        await _insert_entity(driver, "e2", "user", record_data_ref="user/e2")
        await _insert_entity(driver, "e3", "task", record_data_ref="task/e3")

        deleted = await driver.delete_entities_by_type("user")

        assert deleted == 2
        # task entity survives
        total = await _count_entities(driver)
        assert total == 1

    @pytest.mark.asyncio
    async def test_delete_all_entities(self, driver):
        """delete_entities_by_type(None) removes all entities."""
        await _insert_entity(driver, "e1", "user", record_data_ref=None)
        await _insert_entity(driver, "e2", "note", record_data_ref="note/e2")
        await _insert_entity(driver, "e3", "task", record_data_ref="task/e3")
        await _insert_fts(driver, "e2", "note", content="note")
        await _insert_fts(driver, "e3", "task", content="task")

        deleted = await driver.delete_entities_by_type(None)

        assert deleted == 3
        total = await _count_entities(driver)
        assert total == 0
        fts_count = await _count_fts(driver)
        assert fts_count == 0


class TestCountEntitiesByType:
    @pytest.mark.asyncio
    async def test_count_returns_correct_count(self, driver):
        """count_entities_by_type returns correct counts."""
        await _insert_entity(driver, "e1", "note", record_data_ref="note/e1")
        await _insert_entity(driver, "e2", "note", record_data_ref="note/e2")
        await _insert_entity(driver, "e3", "task", record_data_ref="task/e3")

        assert await driver.count_entities_by_type("note") == 2
        assert await driver.count_entities_by_type("task") == 1
        assert await driver.count_entities_by_type("missing") == 0
        assert await driver.count_entities_by_type(None) == 3


class TestUpdateNullCreatedBy:
    @pytest.mark.asyncio
    async def test_update_existing_row_with_null_created_by_succeeds(self, driver):
        """Regression (soc2 missing attachments): a hub-origin reflection persists
        with ``created_by=None`` — the hub stamps no owner (``initiated_by``) for
        share/diagnostics conversations, and the receiver reflects that verbatim.

        Re-saving that already-existing row to backfill fields (participants /
        title / parent during invitation-preview + bundle unpack) must UPDATE it.
        ``_update_entity`` used to treat the null ``created_by`` as a
        create-on-existing collision and raise ``... already exists``, which
        aborted the unpack so the recipient never saw the messages or their
        attachments. The row provably exists by the time we reach the update, so
        a null owner is legitimate and the update must proceed.
        """
        from flow_sdk.core.entity.entity_model import remote_reflection
        from flow_sdk.builtin.agentic_process import AgenticProcess

        p = AgenticProcess(session_id="soc2")
        # Reflect a hub-origin row: created_by stays null (no fabricated owner).
        with remote_reflection():
            await driver.save(p)
        existing = await driver.get_all(QueryFilter(type=AgenticProcess.get_type()))
        assert len(existing) == 1
        assert existing[0].created_by is None  # the reflection left it null

        # The backfill re-save (invitation-preview / bundle-unpack update path).
        p.session_id = "soc2-updated"
        updated = await driver.save(p)  # must NOT raise "... already exists"
        assert updated.session_id == "soc2-updated"

        reloaded = await driver.get_all(QueryFilter(type=AgenticProcess.get_type()))
        assert len(reloaded) == 1
        assert reloaded[0].session_id == "soc2-updated"


class TestCompareAndSetDataField:
    @pytest.mark.asyncio
    async def test_updates_only_the_expected_existing_value(self, driver):
        from flow_sdk.builtin.agentic_process import AgenticProcess

        process = AgenticProcess(session_id="cas-active")
        await driver.save(process)

        updated, changed = await driver.compare_and_set_data_field(
            str(process.id),
            process.type,
            "name",
            None,
            "First title",
        )
        assert changed is True
        assert updated is not None
        assert updated.name == "First title"

        _, stale_changed = await driver.compare_and_set_data_field(
            str(process.id),
            process.type,
            "name",
            None,
            "Late stale title",
        )
        assert stale_changed is False
        persisted = await driver.get_by_id(str(process.id), process.type)
        assert persisted is not None
        assert persisted.name == "First title"

    @pytest.mark.asyncio
    async def test_never_recreates_a_deleted_row(self, driver):
        from flow_sdk.builtin.agentic_process import AgenticProcess

        process = AgenticProcess(session_id="cas-deleted")
        await driver.save(process)
        await driver.delete(process.typeid)

        updated, changed = await driver.compare_and_set_data_field(
            str(process.id),
            process.type,
            "name",
            None,
            "Late title",
        )
        assert updated is None
        assert changed is False
        assert await driver.get_by_id(str(process.id), process.type) is None


class TestGetAllJsonFieldFilter:
    def test_unknown_kwarg_raises(self):
        """QueryFilter(unknown_field=X) must raise, not silently drop the filter."""
        with pytest.raises(ValidationError):
            QueryFilter(worker_session_id="abc")

    @pytest.mark.asyncio
    async def test_filters_by_json_field(self, driver):
        """get_all with a JSON-field ExpressionNode must return only matching entities.

        Regression: ExpressionNode(session_id=X) was silently ignored (Pydantic dropped
        the unknown kwarg), so get_all returned all entities unfiltered.
        """
        from flow_sdk.builtin.agentic_process import AgenticProcess

        p1 = AgenticProcess(session_id="session-A")
        p2 = AgenticProcess(session_id="session-B")
        await driver.save(p1)
        await driver.save(p2)

        results = await driver.get_all(
            QueryFilter(
                type=AgenticProcess.get_type(),
                match=ExpressionNode(session_id="session-A"),
            )
        )

        assert len(results) == 1
        assert results[0].session_id == "session-A"


class TestGetAllSkipsUnreadableRows:
    """A list survives a row it cannot build; a single-row read still says it is broken.

    A `source_item` whose payload named a `spec_kind` this process could not reach used to
    abort the whole hydration loop, so `GET /api/v1/graph/source_item` answered 500 and the
    screen was empty — several hundred good rows lost to one bad one.
    """

    async def _insert_broken(self, driver, entity_id):
        """A body the model cannot validate: `data` must be a dict, not a list."""
        async with driver.session_factory() as session:
            await session.execute(text(
                "INSERT INTO entities (id, type, namespace, data, record_data_ref) "
                "VALUES (:id, 'note', '', :data, NULL)"
            ), {"id": entity_id, "data": '{"created_date": []}'})
            await session.commit()

    @pytest.mark.asyncio
    async def test_the_good_rows_still_come_back(self, driver, caplog):
        await _insert_entity(driver, "ok1", "note")
        await self._insert_broken(driver, "bad")
        await _insert_entity(driver, "ok2", "note")

        rows = await driver.get_all(QueryFilter(type="note"))

        assert sorted(r.id for r in rows) == ["ok1", "ok2"]
        assert "bad" in caplog.text and "skipped 1 unreadable row" in caplog.text

    @pytest.mark.asyncio
    async def test_a_list_of_only_broken_rows_is_empty_not_an_error(self, driver):
        await self._insert_broken(driver, "bad")
        assert await driver.get_all(QueryFilter(type="note")) == []

    @pytest.mark.asyncio
    async def test_a_systematic_failure_warns_once_not_once_per_row(self, driver, caplog):
        """These failures are a property of a TYPE — a payload class this process cannot
        reach poisons every row of it — so per-row logging would emit thousands of
        identical multi-line pydantic errors. The count is the diagnostic."""
        for i in range(25):
            await self._insert_broken(driver, f"bad{i}")

        assert await driver.get_all(QueryFilter(type="note")) == []

        warnings = [r for r in caplog.records if "unreadable" in r.getMessage()]
        assert len(warnings) == 1
        assert "skipped 25 unreadable row(s)" in warnings[0].getMessage()


async def test_a_page_with_a_skipped_row_is_still_full(driver):
    """A skipped unreadable row must not short a list page: the store counts it into the rows it read
    (it took its place in the SQL page, like a row the hub hides), and the list route reads on until the
    page is full — so ``limit=2`` answers two, and its ``next_offset`` neither repeats nor skips a row."""
    from flow_sdk.app.actions.graph_crud_actions import _visible_page

    async with driver.session_factory() as session:
        for entity_id in ("a1", "bad1", "bad2", "ok2", "ok3", "ok4"):
            data = '{"created_date": []}' if entity_id.startswith("bad") else "{}"
            await session.execute(text(
                "INSERT INTO entities (id, type, namespace, data, record_data_ref) "
                "VALUES (:id, 'note', '', :data, NULL)"
            ), {"id": entity_id, "data": data})
        await session.commit()

    sql_page = QueryFilter(type="note", order_by=[{"id": "asc"}], limit=3)
    assert [r.id for r in await driver.get_all(sql_page)] == ["a1"]
    assert sql_page.rows_read == 3

    class _Notes:  # the list route's view of an entity model: a real driver read, nothing faked
        @staticmethod
        async def get_all(entities_filter, source_entity=None):
            return await driver.get_all(entities_filter, source_entity)

    ids, offset, pages = [], 0, []
    while True:
        flt = QueryFilter(type="note", order_by=[{"id": "asc"}], limit=2, offset=offset or None)
        page = await _visible_page(_Notes, flt, None, lambda entity: True)
        pages.append([r.id for r in page.data])
        ids += pages[-1]
        if not page.has_more:
            break
        offset = page.next_offset
    assert pages[0] == ["a1", "ok2"], f"short first page: {pages}"
    assert ids == ["a1", "ok2", "ok3", "ok4"]


class TestProjectScopeMatchesProjectId:
    """A project's scope covers rows stamped with its ``project_id``.

    Indexed assets (charts, docs, …) carry ``project_id`` but no role edge, so
    ``GET /api/v1/graph/project/<id>/chart`` used to answer ``[]``.
    """

    @pytest.mark.asyncio
    async def test_project_source_lists_rows_with_its_project_id(self, driver):
        import uuid

        from flow_sdk.fs_store.type_id import TypeId
        from flow_sdk.builtin.agentic_process import AgenticProcess

        project_id, other_id = str(uuid.uuid4()), str(uuid.uuid4())
        mine = AgenticProcess(session_id="mine", project_id=project_id)
        theirs = AgenticProcess(session_id="theirs", project_id=other_id)
        await driver.save(mine)
        await driver.save(theirs)

        rows = await driver.get_all(
            QueryFilter(type=AgenticProcess.get_type()),
            source_entity=TypeId(type="project", id=project_id),
        )
        assert [r.session_id for r in rows] == ["mine"]

    @pytest.mark.asyncio
    async def test_non_project_source_ignores_project_id(self, driver):
        import uuid

        from flow_sdk.fs_store.type_id import TypeId
        from flow_sdk.builtin.agentic_process import AgenticProcess

        shared_id = str(uuid.uuid4())
        await driver.save(AgenticProcess(session_id="x", project_id=shared_id))

        rows = await driver.get_all(
            QueryFilter(type=AgenticProcess.get_type()),
            source_entity=TypeId(type="group", id=shared_id),
        )
        assert rows == []


async def test_a_long_list_lets_the_loop_serve_others_but_not_inside_a_write_transaction(driver, monkeypatch):
    """Thousands of rows built in one go froze every other request. Inside a write transaction a turn of the
    loop would lengthen the lock it holds."""
    for i in range(6):
        await _insert_entity(driver, f"n{i}", "note")
    monkeypatch.setattr(sqlite_driver, "TURN_S", -1.0, raising=False)  # a turn after every row
    turn, built_in = [0], []
    build = driver._schema_to_entity
    monkeypatch.setattr(driver, "_schema_to_entity", lambda schema: built_in.append(turn[0]) or build(schema))

    async def everybody_else():
        while True:
            turn[0] += 1
            await asyncio.sleep(0)

    others = asyncio.create_task(everybody_else())
    try:
        assert len(await driver.get_all(QueryFilter(type="note"))) == 6
        assert len(set(built_in)) == 6

        built_in.clear()
        async with driver._session_ctx():
            assert len(await driver.get_all(QueryFilter(type="note"))) == 6
        assert len(set(built_in)) == 1
    finally:
        others.cancel()
