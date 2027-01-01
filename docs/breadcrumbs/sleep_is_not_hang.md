---
id: bb2d2b03-fb4c-41ed-8c6e-882cfa8bf43d
title: "A computer that slept is not a hang"
tags:
- breadcrumb.test.sleep_is_not_hang.rules
description: "A pause that also stopped the watchdog itself is the computer's sleep, not a hang; a freeze after the wake is still caught."
---
# A computer that slept is not a hang

> Ground truth. Fixed in 638e677a5 (FLOWPAD-2427). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.sleep_is_not_hang.rules
sites:
  - rel_path: "tests/unit/test_toplog_loop_stall.py"
    line: 108
    note: "FAILING? sleep was reported as a hang, or a hang as sleep - read this tag's rules before touching a watchdog"
proven: '2026-12-16 · FLOWPAD-2427'
statements:
  - text: "A watchdog whose own timer was stopped restarts its count from the wake instead of reporting a hang."
    about: ["flow_sdk/server/loop_stall_watchdog.py"]
  - text: "A window slow to come back after sleep is asked about, never closed by itself."
    about: ["electron/main.js"]
```

## Rules

- Windows cannot tell slept time, and its monotonic clock runs through sleep. The watcher thread's own late wake-up is the
  sign. A call that holds the GIL looks the same, so the log line names both.
- The window's watchdog (`electron/renderer-watchdog.js`) follows the same rule. Its tests are
  `electron/renderer-watchdog.test.js` and `electron/main-recovery-flow.test.js`, which carry no capsule.
- `silentMs` restarts at the wake, so the sleep shows only in the time since the last heartbeat (`onRendererHung`).
- Not verified on a real Windows machine.
