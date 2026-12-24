---
id: 081e54fe-0a2a-4639-b9d2-50aa0a03d3ea
title: Tab @uname Project Resolution
tags:
- breadcrumb.test.tab_uname_project.rules
description: Resolve @uname project references (e.g. @flowpad_assistant) to canonical
  Project UUIDs before tab persistence and orphan reaping.
---
# Tab @uname Project Resolution

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.tab_uname_project.rules
sites:
  - rel_path: "tests/unit/test_resolve_tab_project.py"
    line: 297
    note: "FAILING? @uname project refs must resolve to UUID before tab persistence/reap — read rules before editing"
```

## Expected behavior

Navigating to a uname-addressed project route such as `/dock/project/@flowpad_assistant` (or a rebased route `/dock/project/@<uname>/...`) materializes a persistent `Tab` whose `project_id` and `target_id` hold the Project's canonical UUID, not the `@<uname>` alias. The tab survives `_reap_orphans` and appears in the project's tab list so the project view (`assets-page-header`) mounts normally.

## Internals

- Frontend `APIEntity.typeId` (`ts_sdk/src/APIEntity.ts`) uses `this.identifier` (`'@' + this.uname` when `uname` is set, else `this.id`). Consequently, for a `Project` with `uname = "flowpad_assistant"`, both `dock.targetTypeId.id` and `target.typeId.id` are `"@flowpad_assistant"`, while `target.id` is the canonical UUID.
- Frontend `tabOwnerProject`, `resolveTabProject`, and `Tab.getFromDockPointer` (`ts_sdk/src/entities/tab.ts`) must resolve `EntityTypes.Project` targets and `@uname` URL segments to the entity's canonical UUID (`target.id` or cache-first `dataManager.getByTypeId`), never sending `"@<uname>"` as `projectId` or `targetId`.
- Backend `Entity.load_by_type` (`flow_sdk/core/entity/entity_model.py`) resolves `@<uname>` strings via `model.get_by_uname(raw_id[1:])` (matching `DBEntity.get_by_typeid` in `flow_sdk/db/db_entity.py`).
- Backend `ensure_tab_created`, `tab_owner_project`, `resolve_tab_project`, `_project_from_pointer`, and `_load_target_entity` (`flow_sdk/builtin/tab.py`) resolve `@<uname>` project targets/pointers to `str(project.id)` before storing `Tab.target_id` and `Tab.project_id`.
- Backend `_existing_project_ids` / `_project_exists` / `_reap_orphans` (`flow_sdk/builtin/tab.py`) enforce no shape exemption and query `Project.get_all(id IN candidates)`. Any non-UUID `Tab.project_id` is immediately hard-deleted via `delete_tabs_for_missing_project`.

## Invariants

- Every persisted `Tab.project_id` for a live project is a canonical Project UUID — never an `@uname` string.
- `_existing_project_ids` and `_project_exists` keep no non-UUID shape exemption; canonicalization happens at resolution/persistence time, not by weakening the orphan reaper.
- `Entity.load_by_type(entity_type, "@<uname>")` resolves via `get_by_uname`, matching `DBEntity.get_by_typeid`.

## Failure modes

- If `tab_owner_project` / `resolve_tab_project` / `ensure_tab_created` returns `"@flowpad_assistant"` verbatim as `Tab.project_id`, `POST /api/v1/graph/tab/new_tab` creates the row and its immediate `_list_response` → `_build_tab_list` → `_reap_orphans` call queries `Project.id IN ["@flowpad_assistant"]`, gets an empty set, and hard-deletes the tab.
- The frontend `materializeTab` (`ui/src/tabs/tab-content-lifecycle.ts`) receives an empty tab list and renders "Tab failed to open — Tab could not be materialized for this URL", causing `/dock/project/@flowpad_assistant` tests to time out waiting for `assets-page-header`.
