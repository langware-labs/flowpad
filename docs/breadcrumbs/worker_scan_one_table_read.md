---
id: af6f455b-15f9-4563-8c66-feec7fc8fce4
title: 'Worker scan: the process table is read once'
tags:
- breadcrumb.test.worker_scan_one_table_read.rules
description: The worker scan asked every process for its parent. On Windows each answer reads the
  whole process table, so the first scan took 13-19 s and held the GIL.
---

# Worker scan: the process table is read once

> Measured on 2026-12-23 and 2026-12-24 (FLOWPAD-2448). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.worker_scan_one_table_read.rules
sites:
  - rel_path: tests/unit/test_worker_scan_speed.py
    line: 25
    note: FAILING? read this tag's rules before editing - one read of the process table per scan; never raise the limit
proven: 2026-12-23 · FLOWPAD-2448
statements:
  - text: '`note_descendants` reads the process table once, through `parent_pids()`.'
  - text: Only processes under a live worker are opened, never every process on the machine.
  - text: '`Process.ppid()` is asked only of a process not noted before.'
  - text: On Windows `parent_pids()` reads one Toolhelp snapshot; elsewhere it asks each process and leaves out those it cannot read.
```

## Expected behavior

Every 5 s the recovery watchdog calls `note_descendants()` (`flow_sdk/builtin/agentic_process/worker_identity.py`).
It walks down from each live worker over the map `parent_pids()` returns (`flow_sdk/utils/process_tree.py`).
The start check that keeps the walk out of a circle is described in `reused_parent_pid.md`.

## What was measured

| Windows | Before | After |
|---|---|---|
| First worker scan, 506 processes | 13-19 s | 0.02 s |

## Failure modes

- **The scan is slow again on Windows.** Something asks every process for its parent (`Process.ppid()` or
  `process_iter(["ppid"])`) instead of using `parent_pids()`.
- **The tool is not found.** The walk dropped it; check the start check and the parent check in `note_descendants`.
