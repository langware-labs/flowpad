---
title: Test suite uses pooled SQLite and WAL-safe online backup
tags:
  - breadcrumb.test.pooled_test_sqlite_backup.rules
description: The test DB driver uses pooled SQLite connections like production (never NullPool), and system_tools SQLite backup/archive uses SQLite's online backup API so WAL rows are never lost.
---

# Test suite uses pooled SQLite and WAL-safe online backup

> Ground truth. Proven on 2026-12-23 (QA cycle qa-20261221-230235, RCA 4bcd273c-8ab5-46ed-8dde-a3d8da601c3d).

```breadcrumb
tag: breadcrumb.test.pooled_test_sqlite_backup.rules
sites:
  - rel_path: "tests/unit/test_db_restore_keeps_rows.py"
    line: 40
    note: "FAILING? tests must run pooled SQLite like production and backup_db must use SQLite online backup (WAL-safe) — read this tag's rules before touching pytest_plugin or system_tools"
```

## Rules

- `tests/pytest_plugin.py` (`initialize_test_db`) must use `DBConfig(database=db_path, pooled=True)` (`AsyncAdaptedQueuePool`), matching production. Running tests with `pooled=False` (`NullPool`) spawns a fresh `aiosqlite` OS thread and runs 6 PRAGMAs on every DB session (9.6x slower; >1,200 thread lifecycles in a single Chief-of-Staff flow test, pushing tests over their 30s timeout under parallel CPU contention) and masks WAL-mode bugs that only happen when connections stay pooled.
- `flow_sdk/system_tools.py` (`backup_db` and `archive`) must snapshot the SQLite database via SQLite's online backup API (`sqlite3.Connection.backup`), never raw `shutil.copy2(db_path, ...)`. With pooled connections open in WAL mode, uncommitted-to-main-file WAL frames live in `<db>-wal` and raw file copy silently drops recent rows.
