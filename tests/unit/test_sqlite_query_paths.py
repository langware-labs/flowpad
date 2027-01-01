"""Dotted field paths are first-class in the SQLite driver; per-type indexes are declared on TypeInfo.

- A dotted filter (``origin.key``) means the same thing pushed to SQL and evaluated in Python.
- A dotted ORDER BY runs in SQL, so LIMIT/OFFSET stay in SQL.
- A field name that is not a plain identifier path raises instead of reaching SQL text.
- ``TypeInfo.indexes`` declarations are built idempotently; a removed one is dropped; the
  hand-written names they replaced are gone; the SourceItem natural-key lookup still uses an index.
"""

import pytest
import pytest_asyncio
from sqlalchemy import text

from flow_sdk.db.drivers.db_driver import DBConfig
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
from flow_sdk.db.drivers.sqlite.sqlite_driver import (
    _RETIRED_ENTITY_INDEXES,
    SQLiteDBDriver,
    declared_index_sql,
    json_path_sql,
)
from flow_sdk.fs_store.schema_registry import SchemaRegistry


@pytest_asyncio.fixture
async def driver(tmp_path):
    drv = SQLiteDBDriver(DBConfig(database=str(tmp_path / "test.db")))
    await drv.open()
    yield drv
    await drv.close()


async def _seed(driver):
    from flow_sdk.builtin.source_item import SourceItem
    from flow_sdk.sources.values.origin import CloudOrigin

    for key, body in (("k2", "b"), ("k1", "a"), ("k3", "c")):
        await driver.save(
            SourceItem(
                data_source_id="ds",
                body=body,
                recipients=["x"] if key != "k3" else [],
                origin=CloudOrigin(kind="mail", namespace="acct", key=key),
            )
        )
    return SourceItem.get_type()


def _eq(field, value):
    return ExpressionNode(op=QueryOp.EQ, operands=[field, value])


def _prop_in(value, prop):
    return ExpressionNode(op=QueryOp.IN, operands=[value, ExpressionNode(op=QueryOp.PROP, operands=[prop])])


async def test_dotted_filter_in_python_fallback(driver):
    t = await _seed(driver)
    # The PROP leaf is not SQL-pushable, so the whole AND is re-evaluated in Python.
    match = ExpressionNode(op=QueryOp.AND, operands=[_eq("origin.key", "k1"), _prop_in("x", "recipients")])
    assert driver._expr_to_sql(match, [0])[1] is False
    rows = await driver.get_all(QueryFilter(type=t, match=match))
    assert [r.body for r in rows] == ["a"]
    miss = ExpressionNode(op=QueryOp.AND, operands=[_eq("origin.key", "k3"), _prop_in("x", "recipients")])
    assert await driver.get_all(QueryFilter(type=t, match=miss)) == []

    # Paging runs AFTER the Python filter, in SQL order: k3/c (no recipient) is not counted by the offset.
    python_only = _prop_in("x", "recipients")
    page = await driver.get_all(QueryFilter(type=t, match=python_only, order_by=[{"body": "desc"}], limit=1, offset=1))
    assert [r.body for r in page] == ["a"]
    # Equal keys page by id, the hub's tie-break: every row once, none repeated.
    all_ids = sorted(r.id for r in await driver.get_all(QueryFilter(type=t, match=python_only)))
    paged_ids = []
    for offset in range(len(all_ids)):
        same = QueryFilter(type=t, match=python_only, order_by=[{"data_source_id": "asc"}], limit=1, offset=offset)
        paged_ids += [r.id for r in await driver.get_all(same)]
    assert paged_ids == all_ids
    # A page with no order is newest first.
    newest = await driver.get_all(QueryFilter(type=t, match=python_only, limit=2))
    assert [r.body for r in newest] == ["a", "b"]


async def test_a_match_with_no_conditions_runs_in_sql(driver):
    """No conditions -- alone or beside the list route's not-system filter -- runs in SQL, LIMIT included."""
    from flow_sdk.app.actions.graph_crud_actions import _NOT_SYSTEM

    t = await _seed(driver)
    empty = ExpressionNode(op=QueryOp.AND, operands=[])
    for match in (empty, ExpressionNode(op=QueryOp.AND, operands=[empty, _NOT_SYSTEM])):
        assert driver._expr_to_sql(match, [0])[1] is True
        assert len(await driver.get_all(QueryFilter(type=t, match=match, limit=2))) == 2
        assert len(await driver.get_all(QueryFilter(type=t, match=match))) == 3


async def test_get_all_rows_reads_only_the_named_fields(driver):
    """Named fields come from SQL, equal to the same fields of the full read; a missing one is None."""
    t = await _seed(driver)
    full = {r["id"]: r for r in await driver.get_all_rows(t)}
    fields = ("data_source_id", "body", "no_such_field")
    for row in await driver.get_all_rows(t, fields):
        whole = full[row["id"]]
        assert row == {**{f: whole.get(f) for f in fields}, "id": whole["id"], "updated_date": whole["updated_date"]}


async def test_get_all_rows_by_id_reads_those_rows_only(driver):
    """Named ids are found by primary key: the type index would read every row of the type for them."""
    from sqlalchemy import event

    t = await _seed(driver)
    a, b, _ = sorted(r["id"] for r in await driver.get_all_rows(t))
    asked: list[tuple] = []
    listen = lambda _conn, _cursor, sql, args, *_: asked.append((sql, args))  # noqa: E731
    event.listen(driver.engine.sync_engine, "before_cursor_execute", listen)
    assert sorted(r["id"] for r in await driver.get_all_rows(t, ("body",), [b, a, "no-such-row"])) == [a, b]
    assert await driver.get_all_rows("conversation", ("body",), [a]) == [], "a row of another type is not one of them"
    sql, args = next(x for x in asked if " IN (" in x[0])
    async with driver.engine.connect() as conn:
        plan = [row[3] for row in (await conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {sql}", args)).all()]
    assert "sqlite_autoindex_entities_1 (id=?)" in plan[0], plan


async def test_field_values_reads_one_field_in_sql(driver):
    """Distinct values of one stored field, filtered in SQL -- no entity built; a filter SQL cannot run is refused."""
    t = await _seed(driver)
    like = ExpressionNode(op=QueryOp.LIKE, operands=["body", "a"])
    assert await driver.field_values([t], "body", like) == ["a"]
    assert sorted(await driver.field_values([t], "body")) == ["a", "b", "c"]
    with pytest.raises(ValueError):
        await driver.field_values([t], "body", _prop_in("x", "recipients"))


class TestDottedPaths:
    @pytest.mark.asyncio
    async def test_dotted_filter_in_sql(self, driver):
        t = await _seed(driver)
        rows = await driver.get_all(QueryFilter(type=t, match=_eq("origin.key", "k1")))
        assert [r.body for r in rows] == ["a"]

    def test_python_evaluator_walks_paths_and_keeps_flat_keys(self, driver):
        attrs = {"origin": {"key": "k1"}, "origin.key": None, "body": "a", "tags": [{"n": 1}, {"n": 2}]}
        # A flat key spelled with a dot wins over the walk (field_of's rule).
        assert driver._evaluate_expression(_eq("origin.key", "k1"), attrs) is False
        assert driver._evaluate_expression(_eq("origin.key", "k1"), {"origin": {"key": "k1"}}) is True
        assert driver._evaluate_expression(_eq("body", "a"), attrs) is True
        assert driver._evaluate_expression(_eq("tags.*.n", 2), attrs) is True
        assert driver._evaluate_expression(_eq("tags.1.n", 2), attrs) is True
        assert driver._evaluate_expression(_eq("tags.*.n", 3), attrs) is False

    @pytest.mark.asyncio
    async def test_dotted_order_by_keeps_limit_in_sql(self, driver):
        t = await _seed(driver)
        assert driver._build_sql_order_by([{"origin.key": "desc"}])
        rows = await driver.get_all(QueryFilter(type=t, order_by=[{"origin.key": "desc"}], limit=2))
        assert [r.body for r in rows] == ["c", "b"]
        rows = await driver.get_all(QueryFilter(type=t, order_by=[{"origin.key": "asc"}], limit=1, offset=1))
        assert [r.body for r in rows] == ["b"]

    @pytest.mark.asyncio
    async def test_flat_fields_unchanged(self, driver):
        t = await _seed(driver)
        rows = await driver.get_all(QueryFilter(type=t, match=_eq("body", "c")))
        assert [r.body for r in rows] == ["c"]
        rows = await driver.get_all(QueryFilter(type=t, order_by=[{"body": "asc"}]))
        assert [r.body for r in rows] == ["a", "b", "c"]
        assert [r.body for r in driver._apply_sorting(rows, ["-origin.key"])] == ["c", "b", "a"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad", ["x') OR 1=1 --", "a..b", "1abc", "a.b-c", ""])
    async def test_bad_field_name_raises(self, driver, bad):
        t = await _seed(driver)
        with pytest.raises(ValueError):
            await driver.get_all(QueryFilter(type=t, match=_eq(bad, "v")))
        with pytest.raises(ValueError):
            await driver.get_all(QueryFilter(type=t, order_by=[{bad: "asc"}]))
        with pytest.raises(ValueError):
            await driver.get_by_prop(bad, "v", t)

    def test_json_path_sql(self):
        assert json_path_sql("payload.conversation.key") == "json_extract(data, '$.payload.conversation.key')"


async def _index_names(driver):
    async with driver.session_factory() as session:
        result = await session.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'"))
        return {row[0] for row in result.fetchall()}


class TestDeclaredIndexes:
    @pytest.mark.asyncio
    async def test_declared_indexes_exist_and_old_names_are_gone(self, driver):
        names = await _index_names(driver)
        desired = declared_index_sql(SchemaRegistry, driver._COLUMN_FIELDS)
        assert set(desired) <= names
        assert not names & set(_RETIRED_ENTITY_INDEXES)
        # The ported ones: SourceItem (2), MessageThread (3), ConsumerPosition, SourceChange.
        by_type = {}
        for name in desired:
            for t in ("source_item", "message_thread", "consumer_position", "source_change"):
                if name.startswith(f"ix_entities_{t}_"):
                    by_type[t] = by_type.get(t, 0) + 1
        assert by_type == {"source_item": 3, "message_thread": 1, "consumer_position": 1, "source_change": 1}

    @pytest.mark.asyncio
    async def test_resync_is_noop_and_removed_declaration_drops(self, driver):
        before = await _index_names(driver)
        async with driver.engine.begin() as conn:
            await driver._sync_declared_indexes(conn)
        assert await _index_names(driver) == before

        info = SchemaRegistry.get("consumer_position")
        saved = info.indexes
        try:
            info.indexes = ()
            async with driver.engine.begin() as conn:
                await driver._sync_declared_indexes(conn)
            after = await _index_names(driver)
            gone = before - after
            assert len(gone) == 1 and next(iter(gone)).startswith("ix_entities_consumer_position_")
        finally:
            info.indexes = saved
        async with driver.engine.begin() as conn:
            await driver._sync_declared_indexes(conn)
        assert await _index_names(driver) == before

    @pytest.mark.asyncio
    async def test_retired_hand_written_index_is_dropped_on_open(self, tmp_path):
        drv = SQLiteDBDriver(DBConfig(database=str(tmp_path / "old.db")))
        await drv.open()
        async with drv.session_factory() as session:
            await session.execute(text(
                "CREATE INDEX ix_entities_source_item_origin_v3 ON entities(json_extract(data, '$.x')) "
                "WHERE type = 'source_item'"
            ))
            await session.commit()
        await drv.close()
        await drv.open()
        try:
            assert "ix_entities_source_item_origin_v3" not in await _index_names(drv)
        finally:
            await drv.close()

    @pytest.mark.asyncio
    async def test_source_item_natural_key_lookup_uses_an_index(self, driver):
        async with driver.session_factory() as session:
            result = await session.execute(text(
                "EXPLAIN QUERY PLAN SELECT id FROM entities WHERE type = 'source_item' "
                "AND json_extract(data, '$.data_source_id') = 'ds' "
                "AND json_extract(data, '$.origin_kind') = 'k' "
                "AND json_extract(data, '$.origin_namespace') = 'n' "
                "AND json_extract(data, '$.origin_key') = 'x'"
            ))
            plan = " ".join(str(row[-1]) for row in result.fetchall())
        assert "ix_entities_source_item_" in plan, plan

    @pytest.mark.asyncio
    async def test_source_item_identity_lookup_uses_an_index(self, driver):
        async with driver.session_factory() as session:
            result = await session.execute(text(
                "EXPLAIN QUERY PLAN SELECT id FROM entities WHERE type = 'source_item' "
                "AND json_extract(data, '$.data_source_id') = 'ds' "
                "AND json_extract(data, '$.item_scope') = 's' "
                "AND json_extract(data, '$.item_key') = 'x'"
            ))
            plan = " ".join(str(row[-1]) for row in result.fetchall())
        assert "ix_entities_source_item_" in plan, plan


class TestFtsSources:
    def test_fts_sources_walk_paths_and_read_accessors(self):
        from types import SimpleNamespace

        from flow_sdk.db.drivers.sqlite.sqlite_driver import FtsEntry
        from flow_sdk.fs_store.serializer.record import FTS_WEIGHT_CONTENT, FTS_WEIGHT_TITLE, fts_content

        class Row(SimpleNamespace):
            id = "r1"

            def get_type(self):
                return "source_item"

            @property
            def summary(self):   # an accessor is a property (``Payload.item_*``)
                return "from accessor"

        row = Row(name="n", payload={"subject": "Hello", "body": {"text": "deep"}})
        info = SimpleNamespace(
            fts_content=("payload.body.text",),
            fts={"payload.subject": FTS_WEIGHT_TITLE, "summary": FTS_WEIGHT_CONTENT},
        )
        assert fts_content(row, info) == "deep\nfrom accessor"
        entry = FtsEntry.from_entity(row, info=info)
        assert entry.title == "Hello" and entry.name == "n"
        # Flat names, no ``fts``: unchanged.
        assert fts_content(SimpleNamespace(body="b", links=["x", "y"]), SimpleNamespace(fts_content=("body", "links"))) == "b\nx y"


async def test_a_date_column_compares_as_a_datetime_not_as_text(driver):
    """Stored ``created_date`` is ``2026-10-23 11:25:07.768473``; a client sends ``…T…Z``. As text the
    space sorts before ``T`` and ``$LT`` returned every row of the day — keyset paging broke."""
    import asyncio
    from datetime import timedelta, timezone as tz

    from flow_sdk.builtin.source_item import SourceItem

    for body in ("older", "newer"):
        await driver.save(SourceItem(data_source_id="ds-dates", body=body))
        await asyncio.sleep(0.01)
    t = SourceItem.get_type()
    rows = await driver.get_all(QueryFilter(type=t, match=_eq("data_source_id", "ds-dates"), order_by=[{"body": "asc"}]))
    newer = next(r for r in rows if r.body == "newer")
    stamp = newer.created_date if newer.created_date.tzinfo else newer.created_date.replace(tzinfo=tz.utc)
    between = (stamp - timedelta(milliseconds=5)).astimezone(tz.utc).isoformat().replace("+00:00", "Z")

    def _cmp(op):
        return ExpressionNode(op=QueryOp.AND, operands=[
            _eq("data_source_id", "ds-dates"), ExpressionNode(op=op, operands=["created_date", between])])

    assert [r.body for r in await driver.get_all(QueryFilter(type=t, match=_cmp(QueryOp.LT)))] == ["older"]
    assert [r.body for r in await driver.get_all(QueryFilter(type=t, match=_cmp(QueryOp.GT)))] == ["newer"]


async def test_count_entities_grouped_by_type_matches_per_type_counts(driver: SQLiteDBDriver):
    """Single-query grouped type counting matches per-type count_entities_by_type (unscoped and scoped)."""
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.skill import Skill
    from flow_sdk.server.search_filters import ScopeFilter

    await driver.save(Skill(name="s1-a", scope="project", project_id="proj-1"))
    await driver.save(Skill(name="s1-b", scope="project", project_id="proj-1"))
    await driver.save(Skill(name="s2-a", scope="project", project_id="proj-2"))
    await driver.save(Skill(name="su", scope="user"))
    await driver.save(AgenticProcess(name="p1", project_id="proj-1"))

    types = (Skill.get_type(), AgenticProcess.get_type())
    for sf in (
        None,
        ScopeFilter(user=False, projects=("proj-1",), record_projects=("proj-1",)),
        ScopeFilter(user=True, projects=("proj-2",), record_projects=("proj-2",)),
    ):
        grouped = await driver.count_entities_grouped_by_type(scope=sf)
        for t in types:
            expected = await driver.count_entities_by_type(t, scope=sf)
            assert grouped.get(t, 0) == expected, f"mismatch for type={t} scope={sf}"
            # Naming the types the caller needs changes what is read, not the answer.
            asked = await driver.count_entities_grouped_by_type(scope=sf, types=[t])
            assert asked == ({t: expected} if expected else {})

    p1_counts = await driver.count_entities_grouped_by_type(
        scope=ScopeFilter(user=False, projects=("proj-1",), record_projects=("proj-1",))
    )
    assert p1_counts.get(Skill.get_type(), 0) == 2


async def test_nested_counts_for_the_asked_types_match_the_full_count(driver: SQLiteDBDriver):
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.skill import Skill

    parent = await driver.save(Skill(name="parent"))
    parent_ref = f"{parent.get_type()}-{parent.id}"
    for child in (Skill(name="nested"), AgenticProcess(name="nested")):
        child.parent_type_id = parent_ref
        await driver.save(child)

    skill, process = Skill.get_type(), AgenticProcess.get_type()
    assert await driver.count_nested_entities_by_type([skill]) == {skill: 1, process: 1}
    assert await driver.count_nested_entities_by_type([skill], types=[skill]) == {skill: 1}

