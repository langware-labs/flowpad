---
id: 0f009605-cccd-40a9-be3c-15dd94370757
title: 'Worker scan: a reused parent pid never closes a circle'
tags:
- breadcrumb.test.reused_parent_pid.rules
description: note_descendants follows a recorded parent only to a child that started at
  or after it. On Windows a dead parent's pid is given to a new process, and an unchecked
  ppid then closes a circle that the walk never leaves, so the backend grows to 8-19 GB.
---

# Worker scan: a reused parent pid never closes a circle

> Ground truth. Proven by RCA on 2026-12-15 (FLOWPAD-2428): with the raw `ppid` the walk is stuck and the backend grows, and with the start-time rule it ends. Both were shown live and in the long test.
> Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.reused_parent_pid.rules
sites:
  - rel_path: tests/long_tests/test_worker_scan_reused_parent_pid.py
    line: 71
    note: FAILING? read this tag's rules before editing - never follow a raw ppid without the start check; keep the circle real (no mocked psutil)
proven: 2026-12-15 · FLOWPAD-2428
statements:
  - text: The table holds parent pids as recorded, so the walk follows a child only after comparing start times.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:151
  - text: A child that started before its parent is skipped, since that parent is a stranger holding a reused pid.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:151
  - text: A child that started after the table was read is skipped, so a stranger that took a just-freed pid is not noted.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:153
  - text: A process whose start time cannot be read is skipped, and so is everything under it.
  - text: Parent pids come from one `parent_pids()` read per tick, and only processes under a live worker are looked at.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:138
  - text: The regression test builds the circle from real Windows processes; a mocked psutil would only test the mock.
    about:
      - tests/long_tests/test_worker_scan_reused_parent_pid.py
```

## Expected behavior

Every 5 s the recovery watchdog (`flow_sdk/server/pty_recovery.py:422`) calls `note_descendants()`
(`flow_sdk/builtin/agentic_process/worker_identity.py:128`). It reads the process table once and walks down from
each live worker. Whatever it finds goes into that worker's `NotedWorker.seen`. `kill_session` later ends those
processes. The first scan takes 0.03-0.06 s with about 520 processes, and memory stays flat.

## Internals

- **Windows never updates a child's recorded parent pid.** When the program that launched the backend exits,
  its pid stays recorded as the backend's parent. Windows later gives that pid to a new process. Linux and
  macOS move an orphan to init/launchd instead, so the circle cannot form there, and CI (Linux) never sees it.
- **The circle.** If the new holder of the dead pid is one of a worker's own tools, the recorded parents read
  `backend -> worker -> tool -> backend`.
- **The walk** (`worker_identity.py:145-159`) has no visited set. Without the start check it pushes every child on
  every pass, so on a circle it never ends. Each time round it pushes the backend's other children too (workers,
  MCP servers), so the stack grows by gigabytes.
- **The rule** (`worker_identity.py:151`) follows a child only if it did not start before its parent. This is
  psutil's own `Process.parent()` test. Along followed edges the start times never go down, so a circle would
  need every process in it to start at the same instant.

## Invariants

- **A raw `ppid` is never followed unchecked.** `children` is keyed by the recorded parent pid, the very value
  Windows reuses, so every step of the walk compares start times first.
- **The process table is read once per tick** (`parent_pids`, `flow_sdk/utils/process_tree.py`). On Windows each
  `Process.ppid()` reads the whole table, so asking every process took 13-19 s on a first scan (FLOWPAD-2448).
- **The test needs real processes.** A mocked psutil hands back whatever ppid the test wrote, so it cannot show
  that Windows reuses pids. That is why the test is a Windows-only long test (`DEEP_TESTING`).

## Failure modes

- **The start check is dropped.** The backend grows from about 0.2 GB to 2.6 GB in 3 minutes, and to
  8-19 GB in real use, while it burns about 24% CPU. The long test fails with "the walk went round a circle of
  parents".
- **Every process is asked for its parent.** The first scan takes 13-19 s on Windows and holds the GIL.
- **The test skips with "Windows did not give the dead launcher's pid out again in time".** Windows did not reuse
  the pid inside the test's window. That does not prove the code right or wrong. Rerun it; do not raise the
  window without approval.
