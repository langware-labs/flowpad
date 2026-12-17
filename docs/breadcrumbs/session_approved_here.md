---
id: f5b99b4b-b2bb-4061-a0a9-b7e4c67c57f4
title: "A live session runs only on the machine it was approved on"
tags:
- breadcrumb.test.session_approved_here.rules
description: "A live session's approval is synced to everyone in the conversation, so a turn runs only where approved_here is set: the machine whose person clicked Approve."
---
# A live session runs only on the machine it was approved on

> Ground truth. Fixed in acde42846 (FLOWPAD-2427). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.session_approved_here.rules
sites:
  - rel_path: "tests/api/test_session_turn_kinds.py"
    line: 378
    note: "FAILING? a turn ran on a machine nobody approved it on - read this tag's rules before touching approved_here"
proven: '2026-12-16 · FLOWPAD-2427'
statements:
  - text: "A turn runs only when session.approved_here is set and the session is hosted by the signed-in person."
    about: ["flow_sdk/app/actions/execute_prompt.py"]
  - text: "approved_here is set by the approve on this machine only, and is never part of a synced snapshot."
    about: ["flow_sdk/builtin/remote_worker_session.py"]
```

## Rules

- The approved status travels to every participant. Reading it as permission made each teammate's machine on a ticket
  run the guest's commands and answer, and the hub recorded that answer as a pickup.
- The same person's second computer holds the same row and is refused too: the approval is for one machine.
- A refused turn leaves no answer and no failure line in the conversation. The machine that was approved answers it.
