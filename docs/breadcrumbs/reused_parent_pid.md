---
id: 0f009605-cccd-40a9-be3c-15dd94370757
title: 'Worker scan: a reused parent pid never closes a circle'
tags:
- breadcrumb.test.reused_parent_pid.rules
description: note_descendants files every process under a parent that started at or
  before it, never under a raw ppid. On Windows a dead parent's pid is given to a
  new process, and a raw ppid then closes a circle that the walk never leaves, so
  the backend grows to 8-19 GB.
---

# Worker scan: a reused parent pid never closes a circle

> Ground truth. Proven by RCA on 2026-12-15 (FLOWPAD-2428): with the raw `ppid` the walk is stuck and the backend grows, and with the start-time rule it ends. Both were shown live and in the long test.
> Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.reused_parent_pid.rules
sites:
  - rel_path: tests/long_tests/test_worker_scan_reused_parent_pid.py
    line: 71
    note: FAILING? read this tag's rules before editing - never key the worker walk on a raw ppid, and keep the circle real (no mocked psutil)
proven: 2026-12-15 · FLOWPAD-2428
statements:
  - text: The worker walk files each process under the parent `_get_parent_process_id` returns, never under its raw `ppid`.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:91
  - text: A parent that started after its child is a stranger holding a reused pid, so the child is filed under 0 instead.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:77
  - text: A process whose own start time or its parent's is missing from the scan is filed under 0, which no walk starts from.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:80
  - text: Parent pids and start times come from one `process_iter` scan per tick, never from a `Process.parent()` call per process.
    about:
      - flow_sdk/builtin/agentic_process/worker_identity.py:87
  - text: The regression test builds the circle from real Windows processes; a mocked psutil would only test the mock.
    about:
      - tests/long_tests/test_worker_scan_reused_parent_pid.py
```

## Expected behavior

Every 5 s the recovery watchdog (`flow_sdk/server/pty_recovery.py:422`) calls `note_descendants()`
(`flow_sdk/builtin/agentic_process/worker_identity.py:83`). It scans the process table once, files every
process under its parent, and walks down from each live worker. Whatever it finds goes into that worker's
`NotedWorker.seen`. `kill_session` later ends those processes. One tick takes about 25-35 ms on about 540
processes, and memory stays flat.

## Internals

- **Windows never updates a child's recorded parent pid.** When the program that launched the backend exits,
  its pid stays recorded as the backend's parent. Windows later gives that pid to a new process. Linux and
  macOS move an orphan to init/launchd instead, so the circle cannot form there, and CI (Linux) never sees it.
- **The circle.** If the new holder of the dead pid is one of a worker's own tools, the recorded parents read
  `backend -> worker -> tool -> backend`.
- **The walk** (`worker_identity.py:95-103`) has no visited set. It pushes every child on every pass, so on a
  circle it never ends. Each time round it pushes the backend's other children too (workers, MCP servers), so
  the stack grows by gigabytes.
- **The rule** (`_get_parent_process_id`, `worker_identity.py:77`) keeps a parent only if
  `start_of[ppid] <= start_of[pid]`. This is psutil's own `Process.parent()` test, run on start times taken
  from the same scan. Along kept edges the start times never go down, so a circle would need every process in
  it to start at the same instant.

## Invariants

- **Raw `ppid` is never a key of `children`.** Only `_get_parent_process_id` decides the key, because a raw
  `ppid` is the very value Windows reuses.
- **Start times come from the same scan as the parent pids.** Calling `p.parent()` for each process opens two
  processes per process. That took about 3,400 ms per tick here, against 24-33 ms for one scan.
- **The test needs real processes.** A mocked psutil hands back whatever ppid the test wrote, so it cannot show
  that Windows reuses pids. That is why the test is a Windows-only long test (`DEEP_TESTING`).

## Failure modes

- **The key goes back to `p.info["ppid"]`.** The backend grows from about 0.2 GB to 2.6 GB in 3 minutes, and to
  8-19 GB in real use, while it burns about 24% CPU. The long test fails with "the walk went round a circle of
  parents".
- **`Process.parent()` is called for each process.** Each tick takes about 3.4 s, and the watchdog falls behind.
- **The test skips with "Windows did not give the dead launcher's pid out again in time".** Windows did not reuse
  the pid inside the test's window. That does not prove the code right or wrong. Rerun it; do not raise the
  window without approval.
