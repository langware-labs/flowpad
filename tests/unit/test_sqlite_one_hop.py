"""Each trip to a connection's thread costs two turns of the event loop, spent holding the writer or
a pool slot. A statement is one trip, opening a connection is one trip. The pool serves those who
wait in turn, with all its connections, and says who has them when it runs dry."""

from __future__ import annotations

import asyncio

import aiosqlite
import pytest
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeout

from flow_sdk.db.drivers.db_driver import DBConfig
from flow_sdk.db.drivers.sqlite import connection
from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


@pytest.fixture
async def driver(tmp_path):
    driver = SQLiteDBDriver(DBConfig(database=str(tmp_path / "test.db")))
    await driver.open()
    yield driver
    await driver.close()


@pytest.fixture
def trips(monkeypatch) -> list:
    made: list = []
    execute = aiosqlite.Connection._execute

    async def counted(self, fn, *args, **kwargs):
        made.append(fn)
        return await execute(self, fn, *args, **kwargs)

    monkeypatch.setattr(aiosqlite.Connection, "_execute", counted)
    return made


async def test_a_statement_is_one_trip(driver, trips):
    async with driver.session_factory() as session:
        await session.execute(text("INSERT INTO entities (id, type, namespace, data) VALUES ('a', 't', '', '{}')"))
        assert len(trips) == 2  # BEGIN IMMEDIATE, INSERT
        trips.clear()
        rows = (await session.execute(text("SELECT id, type FROM entities"))).all()
        assert (len(trips), [tuple(row) for row in rows]) == (1, [("a", "t")])


PRAGMAS = {
    "journal_mode": "wal",
    "synchronous": 1,
    "busy_timeout": 15000,
    "temp_store": 2,
    "cache_size": -64000,
    "mmap_size": 268435456,
    "foreign_keys": 0,
}


async def _pragmas(conn) -> dict:
    return {name: (await conn.execute(text(f"PRAGMA {name}"))).scalar() for name in PRAGMAS}


async def test_a_new_connection_has_every_pragma_without_a_trip_of_their_own(driver, trips):
    held = [await driver.engine.connect() for _ in range(3)]  # the pool keeps two: the next one is opened
    trips.clear()
    async with driver.engine.connect() as conn:
        assert {fn.__name__ for fn in trips} <= {"create_function"}  # SQLAlchemy's own set-up
        assert await _pragmas(conn) == PRAGMAS
    for conn in held:
        await conn.close()


async def test_another_aiosqlite_goes_through_sqlalchemys_own_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "_KNOWN_AIOSQLITE", False)
    monkeypatch.setattr(connection, "_connect", None)
    driver = SQLiteDBDriver(DBConfig(database=str(tmp_path / "test.db")))
    await driver.open()
    async with driver.engine.connect() as conn:
        assert await _pragmas(conn) == PRAGMAS
    await driver.close()


async def test_those_who_wait_get_the_returned_connections_in_turn(driver):
    served: list[int] = []

    async def use(i: int, done: asyncio.Event) -> None:
        async with driver.engine.connect():
            served.append(i)
            await done.wait()

    first, second = asyncio.Event(), asyncio.Event()
    using = [asyncio.create_task(use(i, first)) for i in range(10)]
    while len(served) < 10:
        await asyncio.sleep(0)
    waiting = [asyncio.create_task(use(i, second)) for i in range(10, 20)]
    await asyncio.sleep(0)
    first.set()
    await asyncio.gather(*using)
    for _ in range(20):
        await asyncio.sleep(0)
    assert served[10:] == list(range(10, 20))
    second.set()
    await asyncio.gather(*waiting)


async def test_a_connection_that_comes_as_its_checkout_is_cancelled_goes_to_the_next(driver):
    driver.engine.pool._max_overflow = 0

    async def take():
        return await driver.engine.connect()

    held = [await take(), await take()]
    cancelled, following = asyncio.create_task(take()), asyncio.create_task(take())
    await asyncio.sleep(0)
    await held[0].close()
    cancelled.cancel()
    await (await following).close()
    await held[1].close()
    assert (cancelled.cancelled(), driver.engine.pool.checkedout()) == (True, 0)


async def test_a_dry_pool_names_who_has_its_connections(driver, caplog):
    pool = driver.engine.pool
    pool._timeout, pool._max_overflow = 0.05, 0
    ready = [asyncio.Event(), asyncio.Event()]
    done = asyncio.Event()

    async def write():
        async with driver.write_transaction():
            await driver.count_entities_by_type("tab")
            ready[0].set()
            await done.wait()

    async def read():
        async with driver.reader_session_factory() as session:
            await session.execute(text("SELECT 1"))
            ready[1].set()
            await done.wait()

    holders = [asyncio.create_task(write(), name="the-writer"), asyncio.create_task(read(), name="the-reader")]
    await asyncio.gather(*(event.wait() for event in ready))
    with pytest.raises(PoolTimeout):
        await driver.engine.connect()
    done.set()
    await asyncio.gather(*holders)

    (line,) = [r.getMessage() for r in caplog.records if "pool exhausted" in r.getMessage()]
    assert "the-writer:" in line and "holds the write lock" in line
    assert "the-reader:" in line and "reads" in line
