---
id: 7a3e8c41-9d25-4e11-8f02-4c9b1a5d3e72
title: Stream inbox _on_item coalesces unread touch across concurrent ingest bursts
tags:
- breadcrumb.test.stream_inbox_on_item_burst_touch.rules
description: _on_item tracks the in-flight burst so the unread recompute runs once per burst (or at its 3 s TTL) instead of once per item
---
# Stream inbox _on_item coalesces unread touch across concurrent ingest bursts

> Ground truth. Proven by RCA on 2026-11-28 (FLOWPAD-2395); the 3 s TTL was added 2026-12-01. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.stream_inbox_on_item_burst_touch.rules
sites:
  - rel_path: tests/unit/test_stream_inbox_touch_coalesces.py
    line: 64
    note: FAILING? read this tag's rules before editing — concurrent _on_item events must invoke _touch() once when the in-flight burst drains
  - rel_path: tests/unit/test_stream_inbox_touch_coalesces.py
    line: 97
    note: FAILING? read this tag's rules before editing — a burst longer than _ITEM_BURST_TTL_S must invoke _touch() at the TTL and again when it drains
proven: 2026-11-28 · FLOWPAD-2395 (TTL added 2026-12-01)
statements:
  - text: A burst of concurrent _on_item calls that drains within the TTL invokes _touch() once, when in_flight returns to 0.
  - text: A single _on_item call invokes _touch() immediately in its finally block, with no sleep or debounce.
  - text: An item that raises still decrements in_flight in finally, and the burst's earlier projected items still trigger _touch().
  - text: A burst that lasts longer than _ITEM_BURST_TTL_S (3 s) invokes _touch() at the TTL and again when it drains; the badge is never more than the TTL behind.
  - text: A count that never returns to 0 still gets its _touch() when the TTL fires.
    about:
      - flow_sdk/stream_inbox/projection.py
```

## Expected behavior
When `ingest_items` emits a page of `ingest.*.item.created` / `.updated` events, `_on_item` projects every item and calls `_touch()` once when the in-flight burst drains (`in_flight == 0` and at least one item projected), matching `reconcile_source`'s trailing `_touch()`. A single isolated item calls `_touch()` immediately with zero delay. A burst never holds the recount back longer than `_ITEM_BURST_TTL_S` (3 s): its first projected item arms a timer, and the recount runs at the drain or at the TTL, whichever comes first; the next projected item starts a new window. So a burst that lasts longer than the TTL touches at the TTL and again when it drains.

## Internals
- `flow_sdk/stream_inbox/projection.py`: `_item_bursts` (per running event loop) holds an `_ItemBurst` (`in_flight`, `dirty`, and the `ttl` timer) around `_on_item`; `_flush_item_burst` cancels the timer and runs `_touch()` when the burst drains or when the timer fires.
- `flow_sdk/app/actions/materialize_flow_message.py`: defaults `parent_type_id` on new `FlowMessage` payloads before initial save, avoiding a redundant second `FlowMessage.save()` and FTS rebuild per message.
- `flow_sdk/stream_inbox/message_tags.py`: `_classify` reads `classifier_on()` and `ontology()` inside error handling (a failed read ends the message `failed`). With nothing to classify it skips the claim, and `finish` settles `pending -> succeeded/skipped/failed` in one writer transaction instead of two (`pending -> running -> ...`), guarded on the state the run left and without reading rules.

## Invariants
1. A burst of N concurrent `_on_item` calls that drains within the TTL invokes `_touch()` once, when `in_flight` returns to 0.
2. A single `_on_item` call invokes `_touch()` immediately in its `finally` block (no sleep/debounce delay).
3. If an item raises inside `_on_item`, `in_flight` is always decremented in `finally` and any earlier successful items in the burst still trigger `_touch()`.
4. A burst that lasts longer than `_ITEM_BURST_TTL_S` invokes `_touch()` at the TTL and again when it drains; the badge is never more than the TTL behind.
5. A count that never returns to 0 still gets its `_touch()` when the TTL fires.

## Failure modes
- **Per-item `_touch()` during serialized burst projection**: Because `project_source_item` holds `_thread_lock` (~250-300ms/item), a fast `recompute_unread` (~100ms) finishes before the next item completes, clearing `stream_inbox._touch_states["running"]` between every item. A 120-item ingest burst then runs 120 separate whole-table `recompute_unread` scans (~45s total), pushing `two_channels_one_stream_inbox.md.ts` over its 60s timeout.
