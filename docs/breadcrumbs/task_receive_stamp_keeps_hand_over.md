---
id: cf4fd255-000c-4dc9-8985-b1225ab2e4ae
title: 'Task receipt: the stamp keeps a hand-over'
tags:
- breadcrumb.test.task_receive_stamp_keeps_hand_over.rules
description: Marking a task received writes only its receipt fields, so a hand-over saved at the same time
  keeps its assignee.
---

# Task receipt: the stamp keeps a hand-over

> Proven in QA cycle qa-20261229-182222 (FLOWPAD-2468). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.task_receive_stamp_keeps_hand_over.rules
sites:
  - rel_path: tests/unit/test_task_changes.py
    line: 162
    note: FAILING? read this tag's rules before editing - the receipt is written with save_fields, never with a whole save of the task
proven: 2026-12-29 · FLOWPAD-2468
statements:
  - text: '`_receive_thread` writes `received_by`, `received_at` and `fetched_at` with `save_fields`, never with `Task.save`.'
    about: ["flow_sdk/app/actions/task_receive.py"]
  - text: A task is visible, and can be handed over, before its receipt is written. The history pull from the hub runs in between.
  - text: '`save_fields` runs inside `remote_reflection()`, so the row keeps the updater it came with.'
  - text: '`save_fields` returns the row as stored, or None when the task was deleted. It never creates the row again.'
```

## Expected behavior

An assigned task arrives in three steps (`flow_sdk/app/actions/task_receive.py`): the task is saved, its comments
are pulled from the hub, then the receipt is written. The person can hand the task over at any point after the first.

## Failure modes

- **The assignee goes back to the receiver after a successful hand-over.** A whole save wrote a copy that was read
  before the hand-over. The per-record guard only makes saves take turns; it does not refresh a copy read outside it.
- **The end-to-end test fails and this one passes.** `ui/tests/hub/task_turns_two_client.test.ts` also covers the hub
  and both machines; look for another writer of the task.
