---
id: 93085cb1-6b15-4b3a-a3b9-c96da87e872f
title: Deployment process_table scope isolation
tags:
- breadcrumb.test.process_table_scope.rules
description: process_table() snapshots must be scoped to their owning pass and never
  leak into detached tasks
---
# Deployment process_table scope isolation

> Ground truth. Proven by RCA on 2026-11-28. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.process_table_scope.rules
sites:
  - rel_path: "tests/unit/test_deployment_process_file.py"
    line: 141
    note: "FAILING? read this tag's rules before editing — process_table() must not leak across tasks"
```

## Expected behavior
`deployment_process.process_table()` reads the OS process list once per pass so `AgentServer.reconcile()` does not block the event loop checking every deployment, while nested `process_table()` calls inside the same pass share that single read. Any subsequent pass — especially a follow-up `reconcile()` scheduled via `create_detached_task` from inside an active pass — must read a fresh snapshot so newly started deployment processes are observed as alive and never started twice in the same PTY.

## Internals
- `flow_sdk/builtin/deployment_process.py`: `_table` (`ContextVar`), `_scan()`, `_starting()`, `process_table()`, `start()`, `stop()`.
- `flow_sdk/builtin/agent_serve.py`: `AgentServer.reconcile()` wraps each pass in `async with self._reconciling, deployment_process.process_table():`. Inside `_keep_running()`, `deployment_process.start(deployment)` launches the loop in a shell PTY and `await current.save()` records `SHELL_LABEL`, emitting `entity.*` which triggers `_on_entity()` -> `_touch()` -> `create_detached_task(self._drain())`.
- `flow_sdk/request_context/detached.py`: `create_detached_task()` copies the caller's `contextvars.Context` (clearing only request/DB-session vars).

## Invariants
1. A `process_table()` snapshot is valid ONLY while its owning pass is active and ONLY for its owning asyncio task (or synchronous/worker-thread calls made directly from that pass).
2. Exiting `process_table()` invalidates the snapshot object (`active = False`) in addition to resetting the `ContextVar`, so any child task that inherited the `ContextVar` cannot reuse an expired snapshot.
3. A detached task spawned while a pass is open must not inherit the outer pass's snapshot.
4. `AgentServer.reconcile()` must type a deployment's command into its terminal at most once per start; `Deployment.pause()` must leave `deployment_process.alive(deployment)` `False`.

## Failure modes
- **Stale `_table` leak across `create_detached_task`**: `current.save()` inside `reconcile()` #1 spawns `_drain()` with a copy of `reconcile()` #1's `Context`, which still binds `_table` to the pre-start snapshot. When `reconcile()` #2 runs in `_drain()`, `process_table()` sees `_table.get() is not None` and skips `_scan()`, causing `alive(deployment)` to return `False` and `start(deployment)` to type a second `python <snippet> <id>` line into the live PTY's input buffer. When `Deployment.pause()` later kills the first Python process, bash immediately reads and executes the queued second command, making `pause()` fail to stop the deployment.
