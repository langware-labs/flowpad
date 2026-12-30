"""Unit tests for 6-column FTS5 schema: upsert, search, BM25 ranking."""

from __future__ import annotations

import json

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from flow_sdk.db.drivers.sqlite.connection import Base
from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver, SearchCalibration


async def _insert_entity_and_fts(session_factory, eid, etype, name="", title="", description="", content=""):
    """Helper: insert both entity row and FTS row."""
    async with session_factory() as session:
        data_json = json.dumps({"name": name})
        await session.execute(
            text("INSERT INTO entities (id, type, created_date, updated_date, data) VALUES (:id, :type, '2024-01-01', '2024-01-01', :data)"),
            {"id": eid, "type": etype, "data": data_json},
        )
        await session.execute(
            text("INSERT INTO entities_fts (entity_id, type, name, title, description, content) VALUES (:id, :type, :name, :title, :desc, :content)"),
            {"id": eid, "type": etype, "name": name, "title": title, "desc": description, "content": content},
        )
        await session.commit()


@pytest_asyncio.fixture
async def fts_driver(tmp_path):
    """Temp-file driver with 6-column FTS5 schema."""
    db_file = str(tmp_path / "test_fts.db")
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("""
            CREATE VIRTUAL TABLE IF NOT EXISTS entities_fts USING fts5(
                entity_id, type, name, title, description, content,
                tokenize='porter unicode61'
            )
        """))

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    from flow_sdk.db.drivers.db_driver import DBConfig
    from flow_sdk.schema.entity_factory import type_registry

    cfg = DBConfig()
    driver = SQLiteDBDriver.__new__(SQLiteDBDriver)
    driver.registry = type_registry
    driver.config = cfg
    driver.session_factory = session_factory
    driver.engine = engine

    yield driver, session_factory

    await engine.dispose()


@pytest.mark.asyncio
async def test_fts_six_columns_searchable(fts_driver):
    """Each of the 6 columns is independently searchable."""
    driver, session_factory = fts_driver
    await _insert_entity_and_fts(
        session_factory, "col-001", "fts_test_type",
        name="uniquename", title="uniquetitle", description="uniquedescription", content="uniquecontent",
    )

    for term, label in [("uniquename", "name"), ("uniquetitle", "title"), ("uniquedescription", "description"), ("uniquecontent", "content")]:
        hits = await driver.fts_search(term, limit=5)
        assert any(getattr(e, "id", None) == "col-001" for e in hits), f"{label} column not searchable"


@pytest.mark.asyncio
async def test_fts_title_description_on_entity(fts_driver):
    """Searched entities carry _fts_title and _fts_description attributes."""
    driver, session_factory = fts_driver
    await _insert_entity_and_fts(
        session_factory, "col-002", "fts_test_type",
        name="somename", title="SpecialTitle999", description="SpecialDesc999", content="bodytext",
    )
    results = await driver.fts_search("SpecialTitle999", limit=5)
    hit = next((e for e in results if getattr(e, "id", None) == "col-002"), None)
    assert hit is not None
    assert getattr(hit, "_fts_title", None) == "SpecialTitle999"
    assert getattr(hit, "_fts_description", None) == "SpecialDesc999"


@pytest.mark.asyncio
async def test_fts_bm25_title_ranks_above_content(fts_driver):
    """A match in title ranks above a match in content-only for the same query term."""
    driver, session_factory = fts_driver
    term = "rankterm777"
    # Entity A: term in title (weight=8)
    await _insert_entity_and_fts(session_factory, "rank-title", "fts_test_type", name="alpha", title=term, content="unrelated")
    # Entity B: term in content only (weight=1)
    await _insert_entity_and_fts(session_factory, "rank-content", "fts_test_type", name="beta", content=term)

    results = await driver.fts_search(term, limit=10)
    ids = [getattr(e, "id", None) for e in results]
    assert "rank-title" in ids, "title match not found"
    assert "rank-content" in ids, "content match not found"
    assert ids.index("rank-title") < ids.index("rank-content"), (
        "Title match should rank above content-only match"
    )


@pytest.mark.asyncio
async def test_fts_upsert_via_driver(fts_driver):
    """fts_upsert inserts 6-column rows correctly (requires pre-existing entity)."""
    driver, session_factory = fts_driver
    # Insert entity first (JOIN required by fts_search)
    async with session_factory() as session:
        await session.execute(
            text("INSERT INTO entities (id, type, created_date, updated_date, data) VALUES ('upsert-001', 'bookmark', '2024-01-01', '2024-01-01', '{}')"),
        )
        await session.commit()

    from flow_sdk.db.drivers.sqlite.sqlite_driver import FtsEntry
    await driver.fts_upsert(FtsEntry(
        entity_id="upsert-001",
        entity_type="bookmark",
        name="bookmarkname",
        title="BookmarkTitle",
        description="BookmarkDesc",
        content="BookmarkContent",
    ))
    results = await driver.fts_search("BookmarkTitle", limit=5)
    hit = next((e for e in results if getattr(e, "id", None) == "upsert-001"), None)
    assert hit is not None
    assert getattr(hit, "_fts_title", None) == "BookmarkTitle"
    assert getattr(hit, "_fts_description", None) == "BookmarkDesc"


@pytest.mark.asyncio
async def test_an_upsert_replaces_only_its_own_row(fts_driver):
    """The old row is found through the FTS index by its id, not by reading the whole table while the
    write lock is held; a row whose TEXT names that id stays."""
    driver, sf = fts_driver
    from flow_sdk.db.drivers.sqlite.sqlite_driver import FtsEntry

    deletes: list[tuple] = []

    @event.listens_for(driver.engine.sync_engine, "before_cursor_execute")
    def _note(_conn, _cursor, statement, parameters, _context, _many):
        if statement.startswith("DELETE FROM entities_fts"):
            deletes.append((statement, parameters))

    mine, other = "0a1b2c3d-1111-4222-8333-444455556666", "9f8e7d6c-1111-4222-8333-444455556666"
    await driver.fts_upsert(FtsEntry(entity_id=other, entity_type="note", name="other", content=f"see {mine}"))
    for name in ("first", "second"):
        await driver.fts_upsert(FtsEntry(entity_id=mine, entity_type="note", name=name))

    async def names():
        async with sf() as session:
            return sorted((await session.execute(text("SELECT name FROM entities_fts"))).scalars())

    assert await names() == ["other", "second"]
    await driver.fts_delete(mine)
    assert await names() == ["other"]
    async with driver.engine.connect() as conn:
        plans = [(await conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {sql}", args)).first()[-1] for sql, args in deletes]
    assert len(plans) == 4 and all(":M" in plan for plan in plans), plans  # M: answered by MATCH


@pytest.mark.asyncio
async def test_a_sentence_finds_its_thing_with_any_of_its_words(fts_driver):
    # A request names its thing with a few of its words, never all of them: every term required
    # finds nothing, any term ranks the thing that matches most of them first.
    driver, sf = fts_driver
    await _insert_entity_and_fts(sf, "t1", "task", name="Stripe webhook retries", title="Stripe webhook retries")
    await _insert_entity_and_fts(sf, "t2", "task", name="Q4 launch", title="Q4 launch")
    await _insert_entity_and_fts(sf, "c1", "credential", name="stripe-live-secret-key", title="stripe-live-secret-key")
    sentence = "one about stripe webhook retries open that"
    assert await driver.fts_search(sentence, limit=5) == []
    found = await driver.fts_search(sentence, limit=5, match="any")
    assert [e.id for e in found][:1] == ["t1"] and "t2" not in {e.id for e in found}


@pytest.mark.asyncio
async def test_an_or_the_caller_writes_is_an_operator_not_a_word(fts_driver):
    driver, sf = fts_driver
    await _insert_entity_and_fts(sf, "p1", "task", name="plumber", title="plumber")
    found = await driver.fts_search("plumber OR zzzz", limit=5)
    assert [e.id for e in found] == ["p1"]


@pytest.mark.asyncio
async def test_punctuation_in_a_query_is_text_not_syntax(fts_driver):
    driver, sf = fts_driver
    await _insert_entity_and_fts(sf, "d1", "markdown", name="notes", content="what's the release flow, and don't stop")
    for query in ("what's the release flow?", "release & flow", '"release flow" don\'t', 'flow" release', "*release relea* *"):
        assert [e.id for e in await driver.fts_search(query, limit=5)] == ["d1"], query
    assert await driver.fts_search('"flow release"', limit=5) == [], "a quoted phrase keeps its order"
