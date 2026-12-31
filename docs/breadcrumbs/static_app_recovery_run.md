---
id: 89c7f25e-8f13-4398-84b5-a1433a4b1955
title: 'Static web app: recovery runs in the background'
tags:
- breadcrumb.test.static_app_recovery_run.rules
description: A static web app that fails to come up is recovered in the app's one background run, so an
  open that does not wait answers at once.
---

# Static web app: recovery runs in the background

> Proven by the RCA of QA cycle qa-20261229-182222. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.static_app_recovery_run.rules
sites:
  - rel_path: tests/unit/test_webapp_lifecycle/test_coordinator.py
    line: 196
    note: FAILING? read this tag's rules before editing - bring_up never awaits the recovery ladder; it runs in the app's one task
proven: 2026-12-29 · FLOWPAD-2468
statements:
  - text: '`bring_up` places a static app inline and answers at once when that holds; no run is started.'
  - text: '`bring_up` never awaits `_ladder`; only `_run`, the task in `_TASKS[key]`, does.'
  - text: The failure the inline step found is passed to `_run`, so the `up` step is not run a second time to find it.
  - text: '`wait=False` answers the record as the failed step left it; `wait=True` answers it once the run settled.'
```

## Expected behavior

`coordinator.bring_up` (`flow_sdk/core/webapp/coordinator.py`) takes a short path for an app with no processes:
Flowpad serves its files itself, so the `up` step only places them. When that step fails, recovery is the same as
for any other app: one task per app, which a second caller joins.

While the task runs, `app_load_state` (`flow_sdk/core/setup/load.py`) answers RUNNING, whatever the record says.

## Failure modes

- **An open hangs, or `test_show_where.py` hits the 30 s limit.** The open awaits the ladder. A failure with code
  `unknown` has no deterministic action, so the ladder reaches the `webapp-fixer` agent, which takes longer than 30 s.
  On a machine where Claude is signed out the fixer fails at once and hides this.
- **Two fixer agents for one app.** The ladder runs outside `_TASKS[key]`.
