---
id: b207882b-7a6f-443e-a8c1-694a22a73411
title: A terminal opened from a chat drops the chat's output flags
tags:
- breadcrumb.test.terminal_chat_flags.rules
description: A Claude terminal never inherits the chat's `--output-format stream-json`
  and `--verbose` from the stored `cli_config` — with them it printed every tool's
  full output.
---

# A terminal opened from a chat drops the chat's output flags

> Ground truth. Proven by RCA on 2026-12-23 (FLOWPAD-2441). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.terminal_chat_flags.rules
sites:
  - rel_path: tests/unit/test_agentic_process_restart_snapshot.py
    line: 187
    note: FAILING? a terminal is getting the chat's output flags - read this tag's rules before touching ClaudeDriver.cli_options or TRANSPORT_DERIVED_WORKER_FIELDS
proven: 2026-12-23 · FLOWPAD-2441
statements:
  - text: A Claude terminal (`pty_mode`) never launches with the chat's `--output-format stream-json` or the `--verbose` that comes with it.
    about:
      - flow_sdk/builtin/agentic_process/cli_drivers/claude/driver.py:307
  - text: A headless Claude turn always launches with both, whatever `cli_config` says.
    about:
      - flow_sdk/builtin/agentic_process/cli_drivers/claude/stream_worker.py:548
  - text: A `verbose` set without `stream-json` is the caller's own, and a terminal keeps it.
    about:
      - flow_sdk/builtin/agentic_process/cli_drivers/claude/driver.py:307
  - text: '`output_format` and `verbose` never light "Restart required".'
    about:
      - flow_sdk/builtin/agentic_process/agentic_process.py:6877
```

## Expected behavior

A Claude session shows the same short output in a terminal whether it started there or started as a chat
and was switched or forked into one. Switching does not light "Restart required".

## Internals

* A chat is created with `outputFormat: 'stream-json'` (`ui/src/navigation/open-new-chat.ts:104`), and it is
  stored in the process's `cli_config`. `ClaudeAgentOptions` turns `verbose` on whenever the format is
  `stream-json` (`flow_sdk/builtin/agentic_process/cli_drivers/claude/cli.py:157`), so both are stored.
* `switch_mode` and `forked` (`flow_sdk/builtin/agentic_process/agentic_process.py:2594`, `:2891`) carry that
  `cli_config` over unchanged. The stored value is not the bug: the launch flags are built from it again on
  every launch, by the driver's `cli_options`.
* `ClaudeDriver.cli_options` (`flow_sdk/builtin/agentic_process/cli_drivers/claude/driver.py:307`) is where a
  terminal drops the pair. Codex, Copilot and OpenCode do the same in their own `cli_options`, with
  `json_stream = False`; Claude was the one driver without it.
* A chat turn does not read the stored pair: `ClaudeCLIStreamWorker._options_from_context`
  (`flow_sdk/builtin/agentic_process/cli_drivers/claude/stream_worker.py:548`) always sets it.

## Invariants

The flags follow the transport (`pty_mode`), not where the session began. That is why both fields are in
`TRANSPORT_DERIVED_WORKER_FIELDS`: a chat has them and a terminal does not, so comparing them would report
every switch as a changed setting. The cost is that changing `verbose` by hand on a running process no longer
lights "Restart required" either.

`verbose` alone, without `stream-json`, did not come from a chat, so the terminal keeps it.

## Failure modes

* **Far more text in one terminal than in another.** Look at the launch command (`ps -o command= -p <pid>`):
  `--verbose --output-format stream-json` on a terminal is this bug. The user's own Claude settings can say
  verbose is off, because the flag overrides them.
* **"Restart required" right after a switch between chat and terminal.** A field that differs between the two
  is missing from `TRANSPORT_DERIVED_WORKER_FIELDS`.

## What was proven

A live terminal forked from a chat ran with both flags. The bound test fails with the old
`ClaudeDriver.cli_options` and passes with the new one, and that same session's stored `cli_config` now builds
a terminal command without them. A real terminal launch with the fix was not observed.
