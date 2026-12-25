---
id: 1be78b9e-054b-4c25-a199-3daaf2aa372b
title: 'Project list: each folder is resolved once per response'
tags:
- breadcrumb.test.project_list_one_lookup.rules
description: GET /graph/project is rendered on the event loop, and each computed field of a row
  resolved the project folder on disk again, so the list stalled the Windows backend.
---

# Project list: each folder is resolved once per response

> Measured on 2026-12-23 and 2026-12-24 (FLOWPAD-2448). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.project_list_one_lookup.rules
sites:
  - rel_path: tests/api/test_project_list_speed.py
    line: 23
    note: FAILING? read this tag's rules before editing - a project's folder is resolved once per response; never raise the limit
proven: 2026-12-23 · FLOWPAD-2448
statements:
  - text: While one project is serialized, `canonical_posix_path` asks the disk about each path once.
  - text: Nothing is kept after the project is serialized, so a folder that was moved or relinked is seen by the next one.
  - text: The lookup count is the exact guard. The time limit also depends on how busy the machine is.
  - text: The limit is 1 s, approved by the user on 2026-12-24. Do not raise it again without approval.
```

## Expected behavior

`Project.api_json_serializer` (`flow_sdk/builtin/project.py`) serializes a project inside `resolve_paths_once()`
(`flow_sdk/fs_store/path_utils.py`). A project's `hidden`, `folder_name_mismatch` and `context_roots` all need its
folder's canonical path, and share one lookup.

## What was measured

| Windows | Before | After |
|---|---|---|
| Disk lookups per project folder, one list request | 5 | 1 |
| Render 177 real project rows (median) | 0.40 s | 0.16 s |

The test's 176 projects took 0.53-0.68 s at best with the CPU 45-79% busy, and 1.03 s in one run beside a code
review. The limit was 0.5 s then.

## Failure modes

- **The lookup count is above 1.** A computed field resolves the folder without `canonical_posix_path`, the
  project is serialized outside `resolve_paths_once()`, or the response is encoded twice (the full walk in
  `ApiJSONResponse.encode_text`).
- **Only the time fails.** Check how busy the machine is, then profile the render.
