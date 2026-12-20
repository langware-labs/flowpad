---
id: 1a59092c-4592-4f71-847d-8da9889cbde3
title: Asset catalog scans run one at a time
tags:
- breadcrumb.test.asset_scan_one_at_a_time.rules
description: Catalog scans of different folder sets or types queue on one worker —
  several at once starved the backend's event loop and a chat start took 40s.
---

# Asset catalog scans run one at a time

> Ground truth. Proven by RCA on 2026-12-20 (FLOWPAD-2434). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.asset_scan_one_at_a_time.rules
sites:
  - rel_path: tests/unit/test_agentic_process_get_assets.py
    line: 295
    note: FAILING? two catalog scans ran at once - read this tag's rules before touching scan_catalog or _scan_worker
proven: '2026-12-20'
statements:
  - text: '`scan_catalog` never runs two scans at the same time, whatever their folders or types.'
  - text: Callers asking for the same scan (same `ScanKey`) share one in-flight scan.
  - text: Nothing is cached past a scan's completion.
  - text: The test never sleeps and never raises a wait to pass.
```

## Expected behavior

The asset navigator asks for `project/<id>/get-assets` several times at once, each with
a different type list. Each is a different scan. They run one after another on
`_scan_worker`, so at most one thread is doing scan work beside the event loop.

## What was proven

Measured on a Windows desktop backend (0.2.300), project `development` with two context folders:

* Chat start (the launcher's five requests) took 0.3-1.1s with no scan running and 5-79s
  while the page's scans overlapped; it went back under 1.1s when they ended.
* The same three `get-assets` requests took 22s one after another and 201s together.

## What was not proven

That queueing the scans removes the whole delay in the real app. In a standalone run the
slowdown did not reproduce, and a CPU-busy event loop slows even a single scan thread many
times over (each file-status call waits for the interpreter lock). If a chat start is still
slow during a scan, look at the per-entry cost of `AssetFolder.scan` (about ten `stat`
calls and a `resolve` per file) before touching the queue.

## Internals

* **`scan_catalog`** (`flow_sdk/assets/catalog.py`) keys a scan by `ScanKey(folders, sources, types)`,
  shares an in-flight scan with the same key, and submits a new one to `_scan_worker`.
* **`_scan_worker`** is a one-thread pool of its own, so a queued scan holds no worker of the
  loop's default pool.
