---
id: 6c5c2f3a-9f1b-4c6e-9b7a-81e3f0d2a5c1
title: Project.save must invalidate the cached projects list
tags:
- breadcrumb.test.project_save_invalidates_projects_cache.rules
description: Project.delete and Project.delete_by_id invalidated all_projects._PROJECTS_CACHE,
  but Project.save did not. Once the cache was warmed, a newly saved Project was
  invisible to get_cached_projects(), causing it_session.project_workdir to fall back
  to the first cached project instead of the named project.
version: 1
---
# Project.save must invalidate the cached projects list

> Ground truth. Proven by RCA on 2026-11-27. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.project_save_invalidates_projects_cache.rules
sites:
  - rel_path: tests/unit/test_it_session.py
    line: 305
    note: FAILING? Read this tag's rules before editing; Project.save() must invalidate all_projects._PROJECTS_CACHE so get_cached_projects() sees newly created or renamed projects immediately.
proven: '2026-11-27'
statements:
  - text: Project.save() calls invalidate_projects_cache() after persisting the row, matching Project.delete() and Project.delete_by_id().
  - text: it_session.project_workdir() retries get_cached_projects(force=True) when a named project misses the warm cache.
```

## Expected behavior

Saving a new or renamed `Project` immediately invalidates `flow_sdk.fs_store.operations.all_projects._PROJECTS_CACHE`, so any caller using `get_cached_projects()` (such as `it_session.project_workdir`) resolves the newly saved project by folder name instead of falling back to an older cached project.

## Proof (the on/off switch)

- Warming `await get_cached_projects(force=True)` after saving `starter` and before saving `course` in `test_runs_in_the_project_the_hub_names_not_the_first_project` reproduces the stale-cache fallback (`my_first_project` instead of `ai-course-lesson-3`).
- Calling `invalidate_projects_cache()` in `Project.save()` (and retrying `force=True` on name miss in `it_session.project_workdir`) flips the test green.
