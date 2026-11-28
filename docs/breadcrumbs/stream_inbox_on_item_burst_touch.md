---
id: 7a3e8c41-9d25-4e11-8f02-4c9b1a5d3e72
title: Stream inbox _on_item coalesces unread touch across concurrent ingest bursts
tags:
- breadcrumb.test.stream_inbox_on_item_burst_touch.rules
description: _on_item tracks in-flight burst count so unread recompute runs once per burst instead of once per item
---
# Stream inbox _on_item coalesces unread touch across concurrent ingest bursts

> Ground truth. Proven by RCA on 2026-11-28. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.stream_inbox_on_item_burst_touch.rules
sites:
  - rel_path: "tests/unit/test_stream_inbox_touch_coalesces.py"
    line: 64
    note: "FAILING? read this tag's rules before editing — concurrent _on_item events must invoke _touch() once when the in-flight burst drains"
```

## Expected behavior
When `ingest_items` emits a page of `ingest.*.item.created` / `.updated` events, `_on_item` projects every item and calls `_touch()` once when the in-flight burst drains (`in_flight == 0` and at least one item projected), matching `reconcile_source`'s trailing `_touch()`. A single isolated item calls `_touch()` immediately with zero delay.

## Internals
- `flow_sdk/stream_inbox/projection.py`: `_item_bursts` (per running event loop) tracks `in_flight` and `dirty` around `_on_item` so `_touch()` runs once at burst drain.
- `flow_sdk/app/actions/materialize_flow_message.py`: defaults `parent_type_id` on new `FlowMessage` payloads before initial save, avoiding a redundant second `FlowMessage.save()` and FTS rebuild per message.
- `flow_sdk/stream_inbox/message_tags.py`: `_classify` settles `pending -> succeeded/skipped` in a single writer transaction when `not enabled` or `ontology()` is empty instead of two transactions (`pending -> running -> succeeded/skipped`).

## Invariants
1. A burst of N concurrent `_on_item` calls invokes `_touch()` once when `in_flight` returns to 0.
2. A single `_on_item` call invokes `_touch()` immediately in its `finally` block (no sleep/debounce delay).
3. If an item raises inside `_on_item`, `in_flight` is always decremented in `finally` and any earlier successful items in the burst still trigger `_touch()`.

## Failure modes
- **Per-item `_touch()` during serialized burst projection**: Because `project_source_item` holds `_thread_lock` (~250-300ms/item), a fast `recompute_unread` (~100ms) finishes before the next item completes, clearing `stream_inbox._touch_states["running"]` between every item. A 120-item ingest burst then runs 120 separate whole-table `recompute_unread` scans (~45s total), pushing `two_channels_one_stream_inbox.md.ts` over its 60s timeout.
