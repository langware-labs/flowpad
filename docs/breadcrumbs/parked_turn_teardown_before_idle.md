---
id: 57e0cde9-dca0-4e11-a317-e7f318c255af
title: A parked turn is torn down before it reads idle
tags:
- breadcrumb.test.parked_turn_teardown_before_idle.rules
description: A headless turn whose process stays alive runs its driver's teardown before the turn is marked
  idle, so a caller that waited for the turn reads what the teardown saved.
---

# A parked turn is torn down before it reads idle

> Proven in QA cycle qa-20261229-182222 (FLOWPAD-2468). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.parked_turn_teardown_before_idle.rules
sites:
  - rel_path: tests/unit/test_headless_turn_runner.py
    line: 387
    note: FAILING? read this tag's rules before editing - a parked turn is torn down before it reads idle, and once more at the exit
proven: 2026-12-29 · FLOWPAD-2468
statements:
  - text: '`WorkerTurns.end` awaits `on_turn_end` before it sets `open` to False and calls `end_headless_turn`.'
    about: ["flow_sdk/builtin/agentic_process/worker_turns.py"]
  - text: '`_run_turn` tears down in its `finally` too, for what the CLI wrote after a parked turn ended, so a teardown must be safe to run again.'
    about: ["flow_sdk/builtin/agentic_process/cli_drivers/headless_turn.py"]
  - text: A teardown that raises is logged, and the turn still ends.
  - text: A message delivered during the teardown starts the next turn. `end` then leaves that turn open.
```

## Expected behavior

After `process.wait()`, the stored row has what the turn's teardown saves. For Claude that is
`resolved_model_slug`, the model that answered, when nothing named it before the launch.

A Claude process can outlive its turn: it stays *parked* for background work, or for the session title it makes
after a first answer. The turn ends at the CLI's `idle`, not at the process exit.

## Failure modes

- **`resolved_model_slug` is None right after `wait()`.** The turn read idle before its teardown ran. The end-to-end
  test is `tests/long_tests/test_worker_defaults_live.py::test_claude_answer_model`.
- **The slug is None after `wait()` and set once the process exits.** The answer was not in Claude's transcript when
  the CLI reported `idle`. The teardown at the exit filled it.
