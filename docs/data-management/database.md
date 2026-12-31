---
id: 8106572b-f02b-5e7c-a9e7-c528fc03e0b5
---

# Database Architecture

How the SQLite layer is wired in flow-cli — one async engine, one transaction
per HTTP request, one ergonomic import for handlers and ORM-style objects.

This document captures the decisions made during the **v0.2.8 async DB
refactor** (2026-04). The motivation was a `database is locked` cascade
under a "close 100+ shells in parallel" flood. The investigation surfaced
five compounding issues, not one bug: missing pragmas on the hot-path
engine, a duplicate engine on the same SQLite file, a sync `sqlite3`
singleton in the wiki layer running from inside async handlers,
per-method `commit()` instead of one transaction per request, and
`SELECT then UPDATE` patterns that hit
[Bert Hubert's "SQLITE_BUSY despite timeout" trap](https://berthub.eu/articles/posts/a-brief-post-on-sqlite3-database-locked-despite-timeout/).

## TL;DR

- **WAL mode + production pragmas** on every aiosqlite connection,
  applied in the call that opens it (`_connect`, wired by
  `flow_sdk/db/drivers/sqlite/connection.py:install_pragmas_and_immediate`).
- **A statement is one hop to the connection's thread** (`_OneHopCursor`):
  execute, fetch and close together. Each hop costs two turns of the event
  loop, and a writer spends them holding the write lock.
  Both reach into aiosqlite 0.22; another version goes through SQLAlchemy's own
  connection, with the same pragmas.
- **`BEGIN IMMEDIATE` on every transaction**, installed via a `begin`
  event listener in the same `install_pragmas_and_immediate`. This is
  live in production (see "BEGIN IMMEDIATE" below).
- **Pooled connections by default** — `SQLitePool(pool_size=2,
  max_overflow=8)` (`DBConfig.pooled=True`, `db_driver.py:78`), an
  `AsyncAdaptedQueuePool` that gives a returned connection to the checkout
  that waits longest and, when one times out, logs who holds each connection
  ("db pool exhausted for …"). `NullPool`
  is the opt-out (`pooled=False`), used by the test conftest; see "Pooling"
  below for why the original NullPool choice was reversed.
- **Reads never take the writer lock**: SELECT-only driver methods use
  `_session_ctx(write=False)`, which draws from a reader session factory
  (`FLOW_WRITER_OPT=False` execution option) whose `begin` listener emits
  no `BEGIN` at all — a WAL snapshot read, not `BEGIN IMMEDIATE`.
- **A patch of one row is one statement, not a transaction**:
  `update_existing_data_fields` (and `compare_and_set_data_field`) runs a
  single `UPDATE` in autocommit — see "One-statement writes" below.
- **Driver methods share a single session via `_session_ctx()`**: a
  contextvar-backed helper in `SQLiteDBDriver` that yields a request
  session if one exists, an outer standalone session if nested in the
  same task, otherwise opens a fresh session that commits on exit. A
  write request never reuses an ambient *reader* session.
- **Single import for everyone**: `from flow_sdk.db import session`
  yields the request session inside a request, a fresh auto-committing
  session outside one.
- **Wiki layer** (`flow_sdk/wiki/`) runs over the **same engine** via
  `AsyncLinkStore`. No more sync `sqlite3` connection alongside.

### What's intentionally NOT wired

- **Per-request transaction binding** (`RequestTransactionMiddleware`
  passing the driver's `transaction_factory`) was tried but causes
  test-isolation issues. Driver methods open and commit their own
  short-lived sessions via `_session_ctx` instead. The middleware
  infrastructure is still in place (`RequestTransactionMiddleware` is
  registered in `flow_sdk/server/flow_server.py:87`) but the
  per-request transaction binding is left unwired — see
  `request_transaction_middleware.py:154`.

## Pooling (NullPool was reversed)

The v0.2.8 refactor picked `NullPool` — every operation opened a fresh
aiosqlite connection — for two reasons:

1. **The async-tests conftest tears down via a new event loop**. aiosqlite
   worker threads are bound to the loop they were created on; pooled
   connections that survive across that teardown become zombies that
   still hold the SQLite writer lock. The next test's `BEGIN IMMEDIATE`
   sees `database is locked` and waits up to `busy_timeout` for nothing.
   With `NullPool`, connections are opened-and-closed per operation, so
   there is nothing to leak.
2. **SQLite locking is database-wide**, so pool reuse looked like a
   sub-millisecond win not worth the complexity.

Reason 2 turned out to be wrong in practice: with `NullPool` every
operation opened a new OS thread and replayed the seven pragmas before
doing any work — about 3.7 ms of setup per call against ~0.02 ms for the
write itself, paid by every DB call in the app. The driver therefore now
pools by default (`sqlite_driver.py:382`):

```python
if self.config.pooled:   # DBConfig.pooled defaults to True
    engine = create_async_engine(url, echo=False, poolclass=SQLitePool,
                                 pool_size=2, max_overflow=8)
else:
    engine = create_async_engine(url, echo=False, poolclass=NullPool)
```

Reason 1 still holds for the test scaffolding, which is why
`tests/pytest_plugin.py` (the fixtures the repo-root `conftest.py` loads) builds its driver with `DBConfig(database=..., pooled=False)`
and records that as a known gap, not a preference. Reader sessions are an
`execution_options()` copy of the same engine, so they share the pool and
the pragmas.

All the writer-lock-friendly behavior comes from the pragmas + `BEGIN
IMMEDIATE`, not from the pool.

Two connections stay open, ten work under load. SQLAlchemy's own pool closes
every returned connection that does not fit among the idle two, also while
checkouts wait, so two serve a whole burst. `SQLitePool` gives it to the first
in line.

## The pragmas, and why each one

```python
PRAGMA journal_mode=WAL          # readers concurrent with one writer
PRAGMA synchronous=NORMAL        # safe with WAL, fsync only on checkpoint
PRAGMA busy_timeout=15000        # 15s wait on writer-lock contention
PRAGMA temp_store=MEMORY         # temp tables in RAM
PRAGMA cache_size=-8000          # 8 MB page cache, per connection (ten in a burst)
PRAGMA mmap_size=268435456       # 256 MB memory-mapped I/O for reads
PRAGMA foreign_keys=OFF          # FKs enforced at app level, not by SQLite DDL
```

These are set **on every new aiosqlite connection** by `_connect`, in the
same hop to its thread that opens the file: a burst of readers opens an
overflow connection each, and every hop counts against the pool. WAL mode is
sticky at the file level; the rest are per-connection. `foreign_keys` is set
explicitly to `OFF` because the schema doesn't declare FK constraints in its
SQL DDL (FKs are enforced at the app level); the sync `open_sqlite` path
applies the same set (`_SYNC_PRAGMAS` in `connection.py`) so a process
touching the same file through both paths never mixes WAL with
rollback-journal.

`busy_timeout=15000` is the single most important pragma for "database is
locked". Without it, SQLite returns `SQLITE_BUSY` immediately when a
writer is contended; with it, the connection sleeps up to 15 seconds for
the lock to free. Aligns with the
[OneUptime SQLite production guide](https://oneuptime.com/blog/post/2026-02-02-sqlite-production-setup/view)
and the SQLAlchemy docs.

## BEGIN IMMEDIATE — live

SQLite has a subtle trap (Bert Hubert's "locked despite timeout"): a
transaction that starts with a `SELECT` acquires a SHARED lock, and when
it later tries to `UPDATE/DELETE/INSERT` it must upgrade to RESERVED. If
another writer already holds RESERVED, SQLite returns `SQLITE_BUSY`
immediately, ignoring `busy_timeout`.

The textbook fix is to open every transaction with `BEGIN IMMEDIATE` so
the writer lock is acquired up-front. This is wired in production via a
`begin` event listener registered alongside the pragmas in
`install_pragmas_and_immediate` (`connection.py:194`):

```python
@event.listens_for(engine.sync_engine, "begin")
def _on_begin(conn):
    # reader connections (FLOW_WRITER_OPT=False) emit no BEGIN at all
    if conn.get_execution_options().get(FLOW_WRITER_OPT, True):
        conn.exec_driver_sql("BEGIN IMMEDIATE")
```

The reader exception matters: forcing SELECT-only driver methods through
`BEGIN IMMEDIATE` queued every read behind the single writer. Reads now go
through `_session_ctx(write=False)` → `reader_session_factory`, which
emits no `BEGIN` and relies on the WAL snapshot.

SQLite's busy handler is not a queue: a writer that commits and re-begins
at once re-takes the lock while a waiter sleeps between retries. So the
`begin` hook also counts this process's writers blocked in `BEGIN
IMMEDIATE` (`writers_waiting()`), and a long writer calls
`yield_to_waiting_writers()` between units of work to let one of them in.
The indexer does this before each record. Other back-to-back writers
(stream-inbox reconcile, the transcript reindex, bulk saves) do not hand
over yet — an in-process FIFO writer gate at `BEGIN IMMEDIATE` would cover
them all.

Combined with WAL + `busy_timeout=15000`, this eliminates both the
original "close-shells flood" cascade and the read-then-write upgrade
trap. The contention this once caused with the api-test scaffolding (each
test's teardown closing the SQLite driver on a fresh throwaway event
loop, leaving the WAL writer lock held by an orphan worker thread) no
longer blocks it — the part that stayed unwired is the per-request
transaction binding in the middleware, not the `begin`-listener itself
(see next section).

### One-statement writes

A transaction holds the writer lock across every hop between the connection's
thread and the event loop, so a late loop multiplies it: a whole-row `save()`
that changed one key once kept every other writer out for 12 s. A fact that a
hook or the engine notes on a row others write too goes through
`Entity.save_fields` (`update_existing_data_fields` in the driver) instead:
SQLite takes the lock, patches the named fields (or one key of a dict field,
`"context_data.<key>"`) and lets go inside that one statement. It never
upserts, and what the caller's copy holds in its other fields is not written.
Inside a caller's transaction it joins it.

## Per-request transaction (scaffolded but disabled)

`RequestTransactionMiddleware` is a pure ASGI middleware that has the
machinery to open one session per request, share it with all driver
calls during the request, and commit/rollback at the end. The wiring
exists: `ExecutionContext.commit_transaction()`,
`SQLiteTransactionHandler.commit/rollback/close`,
`get_current_transaction()` for driver methods to find the request
session via `_session_ctx`.

It is currently **passed `None` instead of the driver factory** because
of the test-scaffolding issue described in the BEGIN IMMEDIATE section
above. Re-enabling is a one-line change once the test teardown pattern
is updated.

## Driver session resolution

Inside `SQLiteDBDriver`, every public method goes through one helper:

```python
@asynccontextmanager
async def _session_ctx(self, *, write: bool = True):
    """Resolution order:
    1. Request-bound session (via SQLiteTransactionHandler.db_transaction)
    2. Standalone-task-bound session (set by an outer _session_ctx in same task)
       — except a write never reuses an ambient READER session
    3. New fresh session (writer or reader factory per ``write``):
       commit on success, rollback on exception, close on exit
    """
    ...
```

The contextvar handshake in (2) is what lets a method like
`SQLiteDBDriver.delete()` call `get_children_sub_tree()` (which itself
calls `_session_ctx`) without those nested calls racing for the writer
lock against each other. Outside a request, all the nested driver work
on the same task collapses onto a single session.

## Single import

Public ergonomic API:

```python
from flow_sdk.db import session, Entity, Relationship, get_db_driver

# In a route handler — yields the request session.
async with session() as s:
    result = await s.execute(...)

# In a CLI script — yields a fresh session, auto-commits on exit.
async with session() as s:
    ...
```

`Entity` and `Relationship` are aliases for `DBEntity` /
`DBRelationship`. The `LazyDBDriver` descriptor on those classes points
at the same single `SQLiteDBDriver` instance everyone uses.

Legacy names — `init_db`, `close_db`, `async_session`, `reinit_db` from
`flow_sdk.db.database` — are preserved as thin wrappers. `database.py` is
now a pure facade over the active driver: it owns **no** engine of its
own. There is exactly one engine, owned by the active `DBDriver`
instance (`get_db_driver()`); the old module-level `_engine` /
`_session_factory` globals are gone. `async_session` is just an alias for
`flow_sdk.db.session`, and `init_db` / `close_db` delegate to
`get_db_driver().open()` / `.close()`.

## What stays sync

`flow_sdk/system_tools.py:387` (`validate_db()`, PRAGMA integrity_check)
and `:694` (`get_database_stats()`, diagnostic COUNT queries) use the
sync `sqlite3` path. (`get_database_stats` is declared `async def` for its
callers' convenience but does its work on a sync connection.) They no
longer call `sqlite3.connect` directly — both route through
`open_sqlite()` in `connection.py`, so the WAL + `busy_timeout` pragma
discipline is uniform across sync and async paths (mixing pragma
configurations on the same file is a documented SQLite corruption
vector). They're short-lived, no transaction, and exist for offline
diagnostics.

## What landed and what didn't

**Landed**:

- `_session_ctx()` helper on the driver with the contextvar handshake
  for nested same-task calls.
- All ~47 driver methods refactored to use `_session_ctx()` instead of
  per-method open+commit. `_create_entity` uses `flush()` so the
  IntegrityError → `HTTPException(409)` mapping for `type_uname` stays
  local.
- Full pragma set + `BEGIN IMMEDIATE` (`begin` listener) installed via
  `install_pragmas_and_immediate` in `connection.py`. The engine used
  `NullPool` at the time; it has since moved to a small
  `AsyncAdaptedQueuePool` with a reader session factory (see "Pooling").
- `flow_sdk.db.session` and `Entity` / `Relationship` re-exports.
- `AsyncLinkStore` over the shared engine. Wiki indexer and resolver
  are now async. All wiki call sites in `entity_model.py`, `fs_record.py`,
  and `wiki_action.py` use `await`. The sync `LinkStore` is deleted.
- `FSRecord.sync_to_db` (`flow_sdk/fs_store/fs_record.py`) commits in short steps:
  the entity row (its read and its write in one transaction), the FTS entry, the
  wiki edges, then whatever the type's `post_sync_fn` writes. Disk work, link
  resolution and hooks run between them, with the writer lock free. The indexer
  holds no session over its loop and lets a queued writer in before each record
  (see BEGIN IMMEDIATE above). It removes a record's `.hash` sentinel before the
  first write and stamps it after the last.
- `BEGIN IMMEDIATE` on every transaction (`begin` event listener).
- Collapsing `database.py` to a pure facade with no engine of its own.

**Tried and reverted**:

- `RequestTransactionMiddleware` wiring
  `get_db_driver().get_transaction_factory()` per request.

The per-request transaction binding interacted with the existing test
scaffolding's "new event loop per teardown" pattern in ways that caused
`database is locked` cascades between tests (root cause traces to
SQLAlchemy issue #8145: async connection close needs async I/O that
can't reliably run during non-context-managed teardown). The full pragma
set + `BEGIN IMMEDIATE` + single-session indexer path are sufficient for
the writer-lock cascade the refactor was meant to solve. The middleware
infrastructure remains in place and the binding can be re-enabled once
the test teardown is updated to drain aiosqlite worker threads on the
same loop they were created on.

## References

- [SQLAlchemy 2.0 — SQLite dialect](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html)
- [SQLAlchemy 2.0 — Connection Pooling](https://docs.sqlalchemy.org/en/20/core/pooling.html)
- [Going Fast with SQLite and Python — Charles Leifer](https://charlesleifer.com/blog/going-fast-with-sqlite-and-python/)
- [SQLite Production Setup — OneUptime](https://oneuptime.com/blog/post/2026-02-02-sqlite-production-setup/view)
- [SQLITE_BUSY despite timeout — Bert Hubert](https://berthub.eu/articles/posts/a-brief-post-on-sqlite3-database-locked-despite-timeout/)
- [Abusing SQLite for Concurrency — SkyPilot](https://blog.skypilot.co/abusing-sqlite-to-handle-concurrency/)
- [aiosqlitepool](https://github.com/slaily/aiosqlitepool) — alternative pool layer; not adopted but worth knowing
- [SQLite — Using SQLite In Multi-Threaded Applications](https://sqlite.org/threadsafe.html)

## Files changed in this refactor

Primary:
- `flow_sdk/db/drivers/sqlite/sqlite_driver.py`
- `flow_sdk/db/drivers/sqlite/connection.py`
- `flow_sdk/db/database.py`
- `flow_sdk/db/__init__.py`
- `flow_sdk/server/middleware/request_transaction_middleware.py`
- `flow_sdk/request_context/execution_context.py`
- `flow_sdk/wiki/store.py`
- `flow_sdk/wiki/indexer.py`
- `flow_sdk/wiki/resolver.py`

Wiki call sites (added `await`):
- `flow_sdk/core/entity/entity_model.py`
- `flow_sdk/fs_store/fs_record.py`
- `flow_sdk/app/actions/wiki_action.py`

Tests:
- `tests/api/conftest.py` — drop references to deleted globals
- `tests/wiki/test_store.py`, `tests/wiki/test_resolver.py` — full async rewrite
- `tests/wiki/test_backlink_count_lifecycle.py`, `tests/wiki/test_skill_links_to_agentic_process.py` — `await`
