---
id: c3074d10-a0ee-47e0-8e3d-2d0a971c5609
title: Event-loop reads build no entity per row
tags:
- breadcrumb.test.loop_entity_builds.rules
description: A read on the server's asyncio loop that only needs a field or a filter
  must not build an entity per stored row - read the stored fields (get_all_rows /
  field_values) or filter in SQL. Building every row froze the Q box's loop for 0.2-65
  s per call (FLOWPAD-2438); the tests count entities built, never seconds.
version: 2
---
# Event-loop reads build no entity per row

> Ground truth. Proven on 2026-12-21 (FLOWPAD-2438): the old and the new code ran in one process against a backup of the Q box's live database, same answers, entities built and loop freeze measured both ways. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.loop_entity_builds.rules
sites:
  - rel_path: tests/wiki/test_link_run_scope.py
    line: 151
    note: FAILING? read this tag's rules first; never build an entity per row in _load_names
  - rel_path: tests/api/test_task_ledger.py
    line: 132
    note: FAILING? read this tag's rules first; leave finished tasks out in SQL
  - rel_path: tests/api/test_http_chat_channel.py
    line: 212
    note: FAILING? read this tag's rules first; find the turn's session in SQL
proven: 2026-12-21 · FLOWPAD-2438
statements:
  - text: An index run's name load builds no entity for the rows a project owns.
    about:
      - flow_sdk/wiki/run_scope.py:160
  - text: An index run reads a project's names once, however many links its docs hold.
    about:
      - flow_sdk/wiki/run_scope.py:160
  - text: open_tasks builds only the tasks it returns; finished tasks are excluded in SQL.
    about:
      - flow_sdk/tasks/ledger.py:263
  - text: The failed-turn check builds only the sessions whose context_data holds the asked message's turn key.
    about:
      - flow_sdk/server/routes/service_channel.py:190
  - text: A SQL LIKE or NIN only narrows the rows; the exact condition is re-checked in Python.
    about:
      - flow_sdk/server/routes/service_channel.py:190
      - flow_sdk/tasks/ledger.py:263
```

## Expected behavior

The Flowpad server runs reads on its asyncio loop. A read that only needs a few stored fields, or a subset of rows, costs time in proportion to what it returns, not to how many rows the project or deployment has ever stored. The loop-stall watchdog (`flow_sdk/server/loop_stall_watchdog.py`, `STALL_S = 2.0`) stays quiet on these paths however big the project grows.

## Internals

Building an entity from a stored row (`SQLiteDBDriver._schema_to_entity`, `flow_sdk/db/drivers/sqlite/sqlite_driver.py:3382`) runs Pydantic validation and hydration in Python, on the loop. At tens of thousands of rows that is seconds to a minute of frozen loop. The driver has two ways to avoid it:

- `get_all_rows(entity_type, fields)` (`sqlite_driver.py:3324`) returns plain dicts of the named stored fields.
- `field_values(entity_types, field, match)` (`sqlite_driver.py:3312`) returns one field's values for the rows a match selects.

And `get_all(QueryFilter(match=ExpressionNode(...)))` pushes `AND / OR / EQ / IN / NIN / LIKE / IS_NULL / IS_NOT_NULL` into SQL (`_expr_to_sql`), so only matching rows get built.

The three paths these tests guard:

1. **Wiki link names** - `_load_names` (`flow_sdk/wiki/run_scope.py:160`) maps every name a project owns to its asset, once per index run. It reads `project_id, uname, name, asset_ref` with `get_all_rows` and stores each with `_ProjectNames.put_stored` (`run_scope.py:84`); a `TypeId` is built only for a name a link resolves to. On Q (234,570 rows) the old build-every-row load took 91 s with a 65.8 s loop freeze; the new one 7.5-8 s with 2.2 s, same 74,807 words.
2. **Open tasks** - `open_tasks` (`flow_sdk/tasks/ledger.py:263`) runs every 60 s and on each `GET /tasks`. The query keeps `owner IS NOT NULL AND (status IS NULL OR status NOT IN TERMINAL_STATUSES)`; the Python re-check stays. On Q it built 2,699 tasks to keep 53 (0.86-1.66 s); now 0.03 s.
3. **Failed-turn check** - `_turn_failed` (`flow_sdk/server/routes/service_channel.py:190`) runs about once a second while a caller waits on a deployed agent's reply. It matches the message's `turn_key` (`flow_sdk/builtin/agent_serve.py:219`) inside the sessions' `context_data` with `LIKE`, then re-checks the exact record. On Q it built all 787 sessions of the manager deployment per check (0.30-0.66 s); now 1 session, 0.07 s, same answers.

## Invariants

- **Entities built do not grow with unrelated rows.** Each test seeds many rows the read must ignore (20 docs, 15 canceled tasks, 30 other sessions) and counts `_schema_to_entity` calls. A count that grows with them is the bug coming back.
- **One read per index run, not per link.** `tests/wiki/test_link_run_scope.py::test_an_index_run_reads_the_same_whether_a_doc_has_one_link_or_many` pins that. So the name load cannot become a per-word SQL lookup: it stays one field-only load per project per run.
- **SQL narrows, Python decides.** `LIKE` treats `_` and `%` in a turn key as wildcards and ignores case, and `NIN` leaves out rows with an unexpected status. The result is a superset, so the Python re-check on the exact key / status is what gives the answer. Removing it gives wrong answers, not just slow ones.
- **Counted, never timed.** QA and CI machines are loaded; wall time is flaky there. The count is what stays true.

## Failure modes

- **A count assertion fails with a number close to the seeded rows** (about 20, 15 or 30): someone went back to `get_all(...)` without a match, or to `get_all` + a Python filter. Read the stored fields or move the filter into the query.
- **The failed-turn test answers 504 instead of 422**: the `LIKE` match missed the turn record. Check that `context_data` still keeps the turns under `TURNS` in the row's JSON, and that `turn_key` is built the same way on both sides (`agent_serve.turn_key`).
- **The wiki read-count test fails after a "faster" name load**: a per-name lookup was added. Keep one load per project per run.
- **Field-only reads miss data**: the field is a real column, not stored in the row's JSON. Check `_COLUMN_FIELDS` in `sqlite_driver.py` before reading it as a JSON field.

