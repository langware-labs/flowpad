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
  - text: A scan still queued when its last caller is cancelled never runs; a running one finishes.
  - text: The test never sleeps and never raises a wait to pass.
```

## Expected behavior

The asset navigator asks for `project/<id>/get-assets` several times at once, each with
a different type list. Each is a different scan. They run one after another on
`_scan_worker`, so at most one thread is doing scan work beside the event loop.

## What was proven

The problem, in a live Windows desktop backend (0.2.300), project `development` with two context folders:

* Chat start (the launcher's five requests) took 0.3-1.1s with no scan running and 5-79s
  while the page's scans overlapped; it went back under 1.1s when they ended.
* The same three `get-assets` requests took 22s one after another and 201s together.

The fix, on an isolated instance (0.2.301, a copy of that project and its context folders),
loading the agent page and starting a chat while its scans ran. One round before, two after:

| | Before | After |
|---|---|---|
| Chat start, backend idle | 1.75s | 0.6-0.8s |
| Chat start 10s after page load | 34.5s | 8.9s, 9.7s |
| Chat start 25s / 45s / 70s after page load | 31.0s / 19.5s / 10.4s | 0.8-1.2s |
| Agent page rendered | 17.1s | 3.9s, 3.6s |
| The page's scans finished | 239s | 71s, 77s |

## What is still slow

* A chat start in the first ~10s after the page opens still takes about 9s.
* The scans themselves still take over a minute for this project.
* One long scan (a big context folder) holds up every scan behind it, small ones included
  (the picker, the project menu). That is the price of one worker.

Queueing does not address either. Look at the per-entry cost of `AssetFolder.scan` (about ten
`stat` calls and a `resolve` per file) and at the navigator asking for three scans where one
would do, before touching the queue. A standalone harness without a server did not reproduce
the slowdown, so measure in a running backend.

## Internals

* **`scan_catalog`** (`flow_sdk/assets/catalog.py`) keys a scan by `ScanKey(folders, sources, types)`,
  shares an in-flight scan with the same key, and submits a new one to `_scan_worker`.
  It counts the callers awaiting each scan (`_scan_waiters`) and cancels the queued job when
  the last one goes away.
* **`_scan_worker`** is a one-thread pool of its own, so a queued scan holds no worker of the
  loop's default pool.
