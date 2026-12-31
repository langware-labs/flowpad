---
id: 895a3586-f739-4dcb-b71c-90665c5f1a43
title: Typeahead reaches the PTY in the order it was typed
tags:
- breadcrumb.test.pty_typeahead_order.rules
description: Keys typed into a terminal before its first attach completes are held and
  sent in order. The hold ends when the connection is attached (isReady), not when the
  PTY is live (isLive), which happens earlier inside the same attach.
---
# Typeahead reaches the PTY in the order it was typed

> Ground truth. Proven by RCA in QA cycle `qa-20261229-182222`. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.pty_typeahead_order.rules
sites:
  - rel_path: "ui/tests/unit/pty_typeahead.test.ts"
    line: 53
    note: "FAILING? Read breadcrumb.test.pty_typeahead_order.rules before editing PtyConnection.sendInput, attach or _reattach"
```

## Expected behavior

Typing `echo persistence test` into a terminal that is still opening runs exactly that command.

## Internals

All in `ts_sdk/src/services/shell/ptyConnection.ts`:

- `_reattach()` sets `started = true`, so `isLive` is true, then awaits the import of `ptyOrphanBuffer`. Chromium can deliver a keydown during that await.
- `attach()` then sets `_attached = true`, so `isReady` is true, and calls `_flushTypeahead()`.
- `_flushTypeahead()` sends the held keys through `sendInput()`. It enters that path before any later key, and every key takes the same awaits, so later keys stay behind.

## Invariants

1. **Before the first attach, `sendInput()` holds keys until `isReady`.** `isLive` is true too early.
2. **`_attached` is set before `_flushTypeahead()` runs.** Otherwise the flush would hold its own keys again.
3. **After the first attach (`_everReady`), nothing is held.** A live pane sends, including during a re-attach; a dropped pane refuses, so stale keys are never replayed.

## Failure modes

- Gating the hold on `isLive` sends a key typed during the import ahead of the held ones: `eecho persistenc test`, then `bash: eecho: command not found`.
