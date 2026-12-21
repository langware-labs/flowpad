---
id: 7a1b5f01-fe73-43fe-8614-83acbf7b9c77
title: FS scan over large agentic-assets trees
tags:
- breadcrumb.test.scan_agentic_assets.rules
description: Rules keeping GET /fs-records/scan fast over 60k+ repo assets so rebuild-index
  UI waits stay well inside the 45s/60s caps
---
# FS scan over large agentic-assets trees

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.scan_agentic_assets.rules
sites:
  - rel_path: "tests/unit/test_fs_store/test_scan_agentic_assets_perf.py"
    line: 100
    note: "FAILING? read this tag's rules before editing scan or folder-walker code"
```

## Expected behavior

`GET /api/v1/graph/compute_node/@local/fs-records/scan?trigger=manual` discovers and projects all indexable filesystem assets (including large `agentic-assets/` repositories such as Q's 64,305 `qa_test_execution` / `qa_test_case` / `rca` folders) in seconds (~8.5s on a 66k-node host corpus), so a rebuild triggered by `rebuild_index_ui.md.ts` Test 2 finishes well before Test 3's `waitForIndexerIdle` (45s) and Playwright test (60s) caps.

## Internals

- `flow_sdk/fs_store/indexer/functions/project_folder_walker.py` (`project_folder_walker_fn`, `_stage1_folders`): owns non-repo project directories (`FOLDER` refs) for `markdown`, `document`, `skill`, and `spreadsheet` walkers. Skips `agentic-assets/` (`AGENTIC_ASSETS_DIR`) because `repo_assets_fn` owns all `AssetClass.REPO` trees at any depth.
- `flow_sdk/assets/scanning.py` (`scan_repo_tree`, `AssetCandidate.is_resolved`): uses `os.scandir` for non-singleton `Folder` families, skips nested `scan(entry_path, ...)` when POSIX `st_nlink == 2` proves the directory has zero subdirectories, and passes `resolved=candidate.is_resolved` to `FSRef` (`flow_sdk/fs_store/fs_ref/base.py`, `flow_sdk/fs_store/indexer/functions/repo_assets.py`).
- `flow_sdk/fs_store/indexer/index_function.py` (`FSIndexer.scan`): passes `_is_dir_hint(child)` to `flowignore.excludes(child.path, is_dir)` so `FlowIgnore.verdict` skips redundant `os.lstat()` per child.
- `flow_sdk/fs_store/indexer/reconcile.py` (`scoped_flowignore`, `reconcile`) and `flow_sdk/builtin/faas/fs_records_actions.py` (`_project_fs_records_scan`, `_ref_id`): share one `FlowIgnore` via `ContextVar` (preserving the 1-arg `_ref_id(ref)` signature) and pre-scan existing shadow dir names once per type so unseen records skip `FSRecord` + `glob("*.hash")`. Runs single-threaded (multi-threading `_ref_id` regressed 2.4× under Python GIL contention).
- `flow_sdk/fs_store/schema_registry.py` (`TypeInfo.layout_for`): skips redundant `_refusal()` stat checks only when a walker already attached a `LayoutKind.FOLDER` layout for a `Folder`-shaped type.
- `flow_sdk/assets/identity_carrier.py` (`JsonRoot.read`): opens the JSON directly (`open(where, "rb")` catching `FileNotFoundError`/`NotADirectoryError`) and parses with `orjson` when installed.

## Invariants

- `project_folder_walker_fn` must never emit `FOLDER` nodes under `agentic-assets/` (both `gitignore=True` and `gitignore=False`, Python walk and stage-1 diskio path).
- `scan_repo_tree` must still recurse into any asset folder with subdirectories (`st_nlink != 2` or symlink or non-POSIX) so nested `agentic-assets/` inside agents/projects are always found.
- `_ref_id(ref)` keeps its 1-argument signature (callers and unit tests monkeypatch it with 1 arg); `FlowIgnore` caching flows via `scoped_flowignore`.
- Never raise test or wait timeouts to ride past slow scans.

## Failure modes

- Walking `agentic-assets/` in `project_folder_walker_fn` emits 64k+ spurious `FOLDER` nodes, fanning them out to markdown/document/skill/spreadsheet walkers and pushing `GET /fs-records/scan?trigger=manual` from ~8.5s to 71–100s.
- Because `rebuild_index_ui.md.ts` Test 2 clicks rebuild and closes its page after 1s while `GET /fs-records/scan?trigger=manual` keeps holding the backend `"scan"` activity lock, a >45s scan outlasts Test 3's `waitForIndexerIdle` and causes Test 3 to hit the 60s Playwright timeout on `rebuildBtn(page).click()`.
