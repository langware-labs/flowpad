---
id: 1be78b9e-054b-4c25-a199-3daaf2aa372b
title: 'Project list: each folder is resolved once at most'
tags:
- breadcrumb.test.project_list_one_lookup.rules
description: GET /graph/project is rendered on the event loop, so the computed fields of a row take the
  project folder's canonical path from stored_mount_keys, which asks the disk once.
---

# Project list: each folder is resolved once at most

> Measured on 2026-12-23 and 2026-12-27 (FLOWPAD-2448). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.project_list_one_lookup.rules
sites:
  - rel_path: tests/api/test_project_list_speed.py
    line: 23
    note: FAILING? read this tag's rules before editing - a listed project's folder is resolved once at most; never raise the limit
proven: 2026-12-23 · FLOWPAD-2448
statements:
  - text: The disk is asked about a project folder once, the first time it is listed, and not at all after that.
  - text: The answer is kept per stored path for the life of the process, so a symlink that is re-pointed meanwhile is not noticed.
  - text: A folder that `stored_mount_keys` leaves out, such as the agent mount root, is resolved with `canonical_posix_path`.
  - text: The lookup count is the exact guard. The time limit also depends on how busy the machine is.
  - text: The limit is 1 s, approved by the user on 2026-12-24. Do not raise it again without approval.
```

## Expected behavior

A project's `hidden`, `folder_name_mismatch` and `context_roots` (`flow_sdk/builtin/project.py`) all need its folder's
canonical path. They take it from `stored_mount_keys` (`flow_sdk/fs_store/path_utils.py`), and `hidden` hands it on to
`is_hidden_project` (`flow_sdk/config.py`).

## What was measured

| Windows, 176 projects | Disk lookups per folder | CPU time to serialize them |
|---|---|---|
| Each computed field resolves the folder | 5 | not measured |
| One lookup per project and response | 1 | 0.36-0.41 s |
| `stored_mount_keys`, folders listed before | 0 | 0.20-0.30 s |

The whole request depends on how busy the machine is: the same code took from 0.55 s to 1.9 s on 2026-12-27.

## Failure modes

- **The lookup count is above 1.** A computed field resolves the folder itself instead of asking
  `stored_mount_keys`, or a check in `is_hidden_project` was not given the canonical path.
- **Only the time fails.** Check how busy the machine is, then profile the render.
