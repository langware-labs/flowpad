---
id: af6f455b-15f9-4563-8c66-feec7fc8fce4
title: 'Worker scan: the process table is read once'
tags:
- breadcrumb.test.worker_scan_one_table_read.rules
description: On Windows each Process.ppid() reads the whole process table and holds the GIL, so the worker
  scan takes every parent from one table read.
---

# Worker scan: the process table is read once

> Measured on 2026-12-23 and 2026-12-27 (FLOWPAD-2448). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.worker_scan_one_table_read.rules
sites:
  - rel_path: tests/unit/test_worker_scan_speed.py
    line: 27
    note: FAILING? read this tag's rules before editing - one read of the process table per scan; never raise the limit
proven: 2026-12-23 · FLOWPAD-2448
statements:
  - text: '`note_descendants` reads the process table once, through `parent_pids()`.'
  - text: Only processes under a live worker are opened, never every process on the machine.
  - text: '`note_descendants` never calls `Process.ppid()`: each call is one more table read, so 15 new tools cost 30 reads and 1.2 s.'
  - text: A process that started after the table was read is skipped. It is a stranger that took a freed pid, or a new tool that the next tick finds.
  - text: The test starts 15 tools, so that a cost paid per new tool shows.
  - text: On Windows `parent_pids()` reads one Toolhelp snapshot; elsewhere it asks each process and leaves out those it cannot read.
```

## Expected behavior

Every 5 s the recovery watchdog calls `note_descendants()` (`flow_sdk/builtin/agentic_process/worker_identity.py`).
It walks down from each live worker over the map `parent_pids()` returns (`flow_sdk/utils/process_tree.py`).
The start check that keeps the walk out of a circle is described in `reused_parent_pid.md`.

## What was measured

| First worker scan on Windows, about 520 processes | Time | Extra table reads |
|---|---|---|
| Every process asked for its parent | 13-19 s | one per process |
| Each new tool asked for its parent, 15 new tools | 1.2 s | 30 |
| One table read, 1 or 15 new tools | 0.03-0.06 s | 0 |

## Failure modes

- **The scan is slow on Windows.** Something asks a process for its parent (`Process.ppid()` or
  `process_iter(["ppid"])`) instead of using `parent_pids()`.
- **A tool is not found.** The walk dropped it; check the two start checks in `note_descendants`.
