---
id: ab9fefcc-de10-42da-80ac-683d3f2e1907
title: Clearing the index keeps the system rows
tags:
- breadcrumb.test.clear_index_keeps_system_rows.rules
description: A clear of the whole index deletes only what a re-index brings back; the built-in Capability rows stay,
  and a delete of them by type makes the next lookup seed them again.
---

# Clearing the index keeps the system rows

> Ground truth. Proven by RCA on 2026-12-29 (FLOWPAD-2468). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.clear_index_keeps_system_rows.rules
sites:
  - rel_path: tests/unit/test_factory_reset_builtin_rows.py
    line: 92
    note: FAILING? read this tag's rules before editing - without its Capability row no harness can be funded
proven: 2026-12-29 · FLOWPAD-2468
statements:
  - text: '`delete_entities_by_type(None)` keeps a row that has a `uname` or is flagged `system`.'
  - text: '`clear_index(None)` keeps the search entries of those rows too: a boot seed skips a row that is there, so nothing
      writes them again.'
  - text: '`delete_entities_by_type(<type>)` deletes system rows too, and once that commits calls `on_rows_cleared` on
      the entity class.'
  - text: '`Capability.on_rows_cleared` drops the driver from `_seeded_dbs`, so the next lookup seeds again.'
  - text: The driver never names Capability. A type that remembers what it stored overrides `on_rows_cleared`.
```

## Expected behavior

`POST desktop-db/clear-index` with no types empties the index. Files on disk are indexed again later; a system row
has no file, so it stays, with the person's choices on it (`auth_mode`, `reference_kind`).

## Failure modes

- **Every prompt answers 400 "claude sign-in has not been checked".** `Capability.get_by_kind("harness.claude.cli")`
  is `None`, so `check_unchecked_login` (`cli_drivers/llm_source.py`) returns before it probes. The rows are gone while
  `_seeded_dbs` still holds the live driver.
- **`GET /graph/capability` lists nothing after a delete by type.** The generic graph routes do not seed. The first
  `Capability` accessor (`get_by_kind`, `get_all`) does.
