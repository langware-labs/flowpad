---
id: 996e5a7d-b238-4e18-a7d7-d98e6a5f12af
title: Vanished trigger folders must not be resurrected by the indexer
tags:
- breadcrumb.test.trigger_vanished_folder_indexer.rules
description: When a trigger folder is deleted while a background index is in flight,
  extract_trigger and IndexFunction batch sync must skip it instead of resurrecting
  a ghost trigger row
---
# Vanished trigger folders must not be resurrected by the indexer

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.trigger_vanished_folder_indexer.rules
sites:
  - rel_path: "tests/unit/test_trigger_asset.py"
    line: 144
    note: "FAILING? Read breadcrumb.test.trigger_vanished_folder_indexer.rules before editing extract_trigger or IndexFunction batch sync"
```

## Expected behavior

When a trigger folder is deleted from disk (for example by `remove_schedule` executing `shutil.rmtree(folder)` and `await trigger.delete()`) after an in-flight indexer walk already discovered the `FSRef`, neither `extract_trigger` nor `IndexFunction._flush_parsed_batch` resurrects the trigger row in SQLite or writes a shadow `.hash` sentinel. An existing folder containing a malformed `trigger.json` still emits one record so the user can open and repair it.

## Internals

- `flow_sdk/assets/types/trigger.py` (`extract_trigger`): returns `[]` immediately when `not path.is_dir()`. Only when `path.is_dir()` is `True` does it call `read_trigger_result(path)` and emit an `FSRecord`.
- `flow_sdk/fs_store/indexer/index_function.py` (`IndexFunction._index_inner`, `_flush_parsed_batch`):
  - If `from_disk(ref, ref_id)` returns `[]` and `not ref._path.exists()`, removes `ref_id` from `seen_ids` and skips appending to `parsed_batch` (so no shadow `.hash` sentinel is stamped for a vanished asset).
  - Inside `_flush_parsed_batch`, right before `rec.sync_to_db(...)`, re-checks `b_ref._path.exists()`; if the path disappeared while yielding to a foreground delete request, removes `b_probe.id` from `seen_ids` and skips DB sync and sentinel stamping.

## Invariants

1. **Missing directory ≠ broken document.** `extract_trigger` returns `[]` when `not path.is_dir()`; only an existing directory with invalid `trigger.json` produces a fallback record.
2. **No resurrection across foreground yields.** `_flush_parsed_batch` never calls `sync_to_db` for a ref whose path no longer exists on disk at commit time.

## Failure modes

- If `extract_trigger` falls through with `spec = None` when `not path.is_dir()`, a background `[auto-index] (auto:every_selection)` triggered by `page.reload()` races `remove_schedule` (`scheduled_agent_run.md.ts:178-187`) and inserts a ghost `Trigger` row (`trigger_type="hook"`, `action={"action_type": "nop"}`, `name=path.name`) with the deleted trigger's id right after `trigger.delete()`, causing `GET /api/v1/graph/trigger/<id>` to return the resurrected row instead of `null`.
