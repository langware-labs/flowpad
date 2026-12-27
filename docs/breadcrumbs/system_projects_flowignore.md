---
id: 4c63a39b-eb59-4c59-aa1d-7661d3161d28
title: Running system_projects ignores ancestor .flowignore
tags:
- breadcrumb.test.system_projects_flowignore.rules
description: FlowIgnore stops ancestor .flowignore traversal at the running install's
  system_projects_root() so outer ignore files never hide shipped system assets.
---
# Running system_projects ignores ancestor .flowignore

> Ground truth. Proven by RCA on 2026-12-22. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.system_projects_flowignore.rules
sites:
  - rel_path: "tests/unit/test_fs_store/test_flowignore.py"
    line: 79
    note: "FAILING? Read this tag's rules before editing FlowIgnore or system_projects_root traversal"
```

## Expected behavior

- Flowpad's own shipped system assets under the running SDK installation's `system_projects_root()` (`flow_sdk/system_projects/flowpad_assistant/...`) are ALWAYS discoverable and indexable on startup, even when the installation resides inside a directory covered by an ancestor `.flowignore` (such as a QA worktree or workspace root `.flowignore`).
- `.flowignore` files placed *inside* `system_projects_root()` still apply beneath them.
- Other checkouts or copies of `flow_sdk/system_projects` that are **not** the running installation continue to obey ancestor `.flowignore` rules normally.

## Internals

- Server startup invokes `index_system_content()` (`flow_sdk/server/routes/bootstrap.py:1406`) → `ComputeNode._index_system_assets()` (`flow_sdk/builtin/faas/fs_records_actions.py:1982`) → `get_shared_indexer().index(IndexerOptions(roots=flowpad_assistant_scoped_roots(), ...))`.
- `FSIndexer.scan()` (`flow_sdk/fs_store/indexer/index_function.py:1706-1714`) gates initial roots and emitted children with `FlowIgnore().excludes(...)`. The same `FlowIgnore` gate is shared by `gitignore_walk()` (`flow_sdk/fs_store/indexer/walk.py`), `resolve_asset()` (`flow_sdk/fs_store/resolve.py`), `reconcile()` (`flow_sdk/fs_store/indexer/reconcile.py`), and `_source_gone_orphans()` (`flow_sdk/fs_store/indexer/index_function.py`).
- `FlowIgnore._folder()` and `FlowIgnore.verdict()` (`flow_sdk/fs_store/gitignore.py`) treat `_running_system_projects_root()` (`flow_sdk/fs_store/gitignore.py`, checked via `_is_running_system_projects_root()`) as an ancestor-traversal boundary: `_folder()` does not recurse above it, and `verdict()` returns `None` for the boundary directory itself.
- `stage1_items()` (`flow_sdk/diskio/stage1.py`) falls back to the in-process Python walk whenever `is_running_install_path(root)` is true so prebuilt Rust scanner binaries (which seed ancestor `.flowignore` files up to `/`) never bypass this boundary.

## Invariants

1. `FlowIgnore().excludes(system_projects_root())` and `FlowIgnore().excludes(flowpad_assistant_project_root())` are always `False`, regardless of any `.flowignore` in ancestor directories above the running SDK install.
2. `FSIndexer.scan(IndexerOptions(roots=flowpad_assistant_scoped_roots()))` always discovers shipped wizards and system assets even when an ancestor `.flowignore` excludes the checkout.
3. Ancestor `.flowignore` exemption applies **only** to `_running_system_projects_root()` (resolved real path of this running install), never structurally to arbitrary `*/flow_sdk/system_projects` folders.

## Failure modes

- If `FlowIgnore._folder()` walks past `_running_system_projects_root()` up to `/`, an outer `.flowignore` (e.g. `/*/*`) marks `<checkout>/flow_sdk` and `<checkout>/flow_sdk/system_projects` as `excluded=True`. `FSIndexer.scan()` drops `SYSTEM_ROOT` on entry, startup logs `[fs-records] system-assets index complete: 0 new, 0 errors`, `GET /api/v1/graph/wizard` returns `[]`, and shipped wizard/system-asset tests (such as `ui/tests/api/wizard_fe_contract.test.ts` and `tests/unit/test_system_assets_index_lock_race.py`) fail with 0 wizards indexed.
