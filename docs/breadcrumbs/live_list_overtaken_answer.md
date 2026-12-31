---
id: 7e9c29e1-58a8-439a-950e-747954e9113a
title: A live list whose answer was overtaken asks again
tags:
- breadcrumb.test.live_list_overtaken_answer.rules
description: A row that joins a paged, scoped or edge-filtered live list while the list's answer is on its way makes
  the list ask the server again; a change that leaves the list as it is asks nothing.
---

# A live list whose answer was overtaken asks again

> Proven in QA cycle qa-20261229-182222 (FLOWPAD-2468). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.live_list_overtaken_answer.rules
sites:
  - rel_path: ui/tests/unit/query-update-membership.test.ts
    line: 219
    note: FAILING? read this tag's rules before editing - a change that overtakes the answer of a paged or scoped list must make the list ask again
proven: 2026-12-29 · FLOWPAD-2468
statements:
  - text: A change that arrives while a list's answer is on its way is kept in `WatchedQuery.missed`; `applyMissed` goes over it once the answer is in.
    about: ["ts_sdk/src/FlowSync/store.ts"]
  - text: 'A paged, scoped or `asksServer` list asks the server again when a missed row matches and is not in the answer. An
      `asksServer` list also asks when the row is in it.'
  - text: A missed change that does not match and is not in the answer asks nothing.
  - text: The list asks in a task of its own, after everyone who waited for the first answer took it, and only when someone watches it.
  - text: One request at a time. Another follows only when a relevant change arrived during the last one.
  - text: A failed request leaves the list with the rows it had.
```

## Expected behavior

`POST data_source/<id>/sync` answers before the projection has written the conversation. An agent's Stream Inbox is a
paged list (`limit` 100), so its first `GET /graph/conversation` can be answered before the conversation exists while
its `data_op_msg` is already here. The conversation still appears, without a reload.

## Failure modes

- **The list stays empty and a reload fills it.** The change was dropped: look at `applyMissed`.
- **Requests for one list never stop.** Changes that match but that the server leaves out (a row of another scope) keep
  arriving. Each request answers all that came before it, so look for what writes those rows.
