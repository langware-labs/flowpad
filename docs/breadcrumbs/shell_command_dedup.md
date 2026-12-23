---
id: 9a49fc04-0ce7-4665-80f9-335e77a6afd4
title: A shell command clicked twice runs once; clicked again later it runs again
tags:
- breadcrumb.test.shell_command_dedup.rules
description: run_shell_command drops a repeat that arrives within 1 s, while the first
  is being typed, or while the same command waits in the queue; any later click is
  a real re-run.
---
# A shell command clicked twice runs once; clicked again later it runs again

> Ground truth. Fixed in FLOWPAD-2424 (PR #935), 2026-12-16. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.shell_command_dedup.rules
sites:
  - rel_path: "tests/unit/test_run_shell_command_dedup.py"
    line: 27
    note: "FAILING? read this tag's rules before changing the repeat window, the lock or the queue check"
proven: '2026-12-16 · FLOWPAD-2424'
statements:
  - text: The same command arriving within one second of the first, or while the first is being typed, answers "duplicate".
    about: ["flow_sdk/builtin/agentic_process/agentic_process.py:893", "flow_sdk/builtin/agentic_process/agentic_process.py:4322"]
  - text: A click is timed when it arrives, before it waits for the session's lock.
    about: ["flow_sdk/builtin/agentic_process/agentic_process.py:4342"]
  - text: While the agent is busy, the same command still waiting in the queue answers "duplicate" and is not queued again.
    about: ["flow_sdk/builtin/agentic_process/agentic_process.py:4359"]
  - text: A command whose typing failed is not remembered, so clicking it again runs it.
    about: ["flow_sdk/builtin/agentic_process/agentic_process.py:4349"]
```

## Expected behavior

A double click on a run link runs the command once. A click seconds after the command ran is a real re-run. While the
agent is answering, the command waits in the prompt queue, and clicking it again adds nothing until it is delivered.

## Internals

- **The lock.** Typing takes three steps and each waits for the terminal to go quiet, so one command at a time is
  typed per session. Two typed at once interleave into one broken line.
- **The window.** `_last_shell_command` keeps the last command and its deadline: one second after the click, or the
  end of typing, whichever is later.
- **The queue.** A busy session returns right after queueing, so the window is over long before the command runs. The
  queue itself says whether the first click still waits.

## Failure modes

- A re-run is dropped without a word: the window is too long, and the client ignores `{"status": "duplicate"}`.
- A double click during slow typing runs twice: the click was timed after the lock, not on arrival.
- The command runs twice when the agent finishes: it was queued while already waiting.
