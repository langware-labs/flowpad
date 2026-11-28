---
id: 6d8b9f21-4c73-4f10-9c42-2f0c8d7a1e3b
title: Project folder walker prunes agentic-assets
tags:
- breadcrumb.test.folder_walker_prunes_agentic_assets.rules
description: project_folder_walker_fn must prune agentic-assets/ because repo_assets_fn owns that hierarchy
---
# Project folder walker prunes agentic-assets

> Ground truth. Proven by RCA on 2026-11-28. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.folder_walker_prunes_agentic_assets.rules
sites:
  - rel_path: "tests/unit/test_fs_store/test_indexer_folder_walker.py"
    line: 203
    note: "FAILING? read this tag's rules before editing — project_folder_walker_fn must not descend into agentic-assets/"
```

## Expected behavior
`project_folder_walker_fn` walks project directories to emit transient `RecordType.FOLDER` refs for content consumers (`markdown_in_folder_fn`, `document_files_in_folder_fn`, and folder-rooted `Walk(roots=("folder",), anywhere=True)` types like `skill` and `spreadsheet`). It must prune `agentic-assets/` directories because `repo_assets_fn` (`scan_repo_tree`) already owns the entire `agentic-assets/<family>/...` hierarchy with type-pruned scanning.

## Internals
- `flow_sdk/fs_store/indexer/functions/project_folder_walker.py`: passes `extra_deny=frozenset({AGENTIC_ASSETS_DIR})` (when `opts.gitignore=True`) to both `_stage1_folders` (diskio) and `gitignore_walk` (Python).
- `flow_sdk/fs_store/indexer/walk.py`: `gitignore_walk(..., extra_deny=...)` skips matching basenames alongside `_WALK_IGNORED`, without mutating `_WALK_IGNORED` (which `is_under_denylisted_dir` and non-indexer walkers share).
- `flow_sdk/diskio/stage1.py` & `flow_sdk/diskio/python/tree_walker.py`: `stage1_items(..., extra_deny=...)` merges `extra_deny` into `WalkPolicy.deny_basenames` so both Python and Rust diskio backends apply the same prune.
- `flow_sdk/fs_store/indexer/functions/repo_assets.py` & `flow_sdk/assets/scanning.py`: `repo_assets_fn` / `scan_repo_tree` independently discovers all `AssetClass.REPO` assets under `agentic-assets/` with per-type pruning.

## Invariants
1. `project_folder_walker_fn` with `opts.gitignore=True` never emits a `RecordType.FOLDER` ref for `agentic-assets` or any descendant under it.
2. `AGENTIC_ASSETS_DIR` must NOT be added to global `_WALK_IGNORED` in `gitignore.py`, because `is_under_denylisted_dir` and non-indexer walkers (`tags/bindings.py`, `serve_static.py`, `llm_index`) still need to address files under `agentic-assets/`.
3. `repo_assets_fn` continues to discover all repo-class assets under `agentic-assets/` during full and repo-type scans.
4. Per-type `?type=skill` scans over projects with large `agentic-assets/` data-record stores complete within the 5s SLO (`ui/tests/api/progress_report_fast.test.ts`).

## Failure modes
- **Unpruned `agentic-assets/` walk in `project_folder_walker_fn`**: When any known project on the machine holds large data-record families under `agentic-assets/` (e.g., `qa_cycle`, `qa_test_case`, `qa_test_execution` — ~99,700 directories), `POST /fs-records/index?type=skill` runs `project_folder_walker_fn` (needed for `skill`'s `Walk(roots=("folder",), anywhere=True)`), walks every directory under `agentic-assets/`, and stalls ~17–21s instead of ~0.03s, violating the 5s `PER_TYPE_INDEX_TIMEOUT_MS` SLO.
