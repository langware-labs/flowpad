---
id: 607d57a7-9ca4-4893-961f-b0ad9202ce83
title: Channel doubles startup cleanup
tags:
- breadcrumb.test.channel_doubles_cleanup.rules
description: Close started Doubles inside try/finally on startup failure to avoid
  local_http_server shutdown deadlock
---
# Channel doubles startup cleanup

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.channel_doubles_cleanup.rules
sites:
  - rel_path: "tests/long_tests/test_channel_doubles_startup_cleanup.py"
    line: 21
    note: "FAILING? read this tag's rules before editing"
```

## Expected behavior

When `tests/e2e/channel_doubles.py` fails during `Doubles.start()` (for example, `credentials/save` returns HTTP 400 `VaultNotEnabled` because `SOD_ENC_KEY` is unset on headless Linux), the process must close every channel `Double` it already entered, exit promptly with a non-zero exit code, and print the failure traceback on stderr. Callers such as `ui/tests/manual_regression/stakeholders/project_stakeholders.md.ts` must surface child stderr when the process exits before publishing its control URL.

## Internals

- `tests/e2e/channel_doubles.py:main` constructs `Doubles` and calls `doubles.start()`, `serve(doubles)`, and `doubles.stop()`.
- `Doubles.start()` (`tests/e2e/channel_doubles.py:84-92`) enters each channel's `Double` (`module.Double().__enter__()`, which enters `local_http_server` in `flow_sdk/sources/testing/http.py:23-89`, starting a daemon `ThreadingHTTPServer.serve_forever` thread) BEFORE calling `self.run(self.plant_all())` (`POST /api/v1/graph/compute_node/@local/credentials/save` with `value_store: "vault"`).
- `Doubles.stop()` (`tests/e2e/channel_doubles.py:94-102`) unplants any credentials recorded in `self.planted`, closes every entered double in `self.doubles.values()` (calling `server.shutdown()` while the daemon thread is still running), and closes `self.http`.
- `ui/tests/manual_regression/stakeholders/project_stakeholders.md.ts:47-61` spawns `tests/e2e/channel_doubles.py` with piped `stdout`/`stderr` and waits for the `{"control": ...}` JSON line.

## Invariants

- `doubles.start()` MUST run inside the same `try: ... finally: doubles.stop()` block as `serve(doubles)` in `tests/e2e/channel_doubles.py:main`.
- `Doubles.stop()` MUST close every entered double defensively so one failing teardown does not leave subsequent `local_http_server` generators open into interpreter shutdown.
- Headless Playwright suites that spawn `channel_doubles.py` and open `/dock/conversation/<id>` (like `project_stakeholders.md.ts`) require an isolated instance with `SOD_ENC_KEY` (vault enabled for `credentials/save`) and cloud sign-in (`ConversationRoute.tsx:333` gates `ParticipantsLine` on `useCloudAuthed()`).

## Failure modes

- Calling `doubles.start()` outside `try: ... finally: doubles.stop()` skips `doubles.stop()` when `plant_all()` raises. During `Py_FinalizeEx()`, Python freezes daemon threads and then garbage-collects the unclosed `local_http_server` generator, whose `finally:` calls `ThreadingHTTPServer.shutdown()` and deadlocks forever until Playwright's 60s `beforeAll` timeout sends SIGTERM (`exit 143`).
- Piping `stderr` without forwarding it in `project_stakeholders.md.ts` hides the underlying HTTP 400 `VaultNotEnabled` error when `channel_doubles.py` exits.
