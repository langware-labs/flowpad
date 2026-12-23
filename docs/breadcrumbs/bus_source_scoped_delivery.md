---
title: Bus-fed source delivery scopes polls to involved sources
tags:
  - breadcrumb.test.bus_source_scoped_delivery.rules
description: bus_sources.deliver asks the driver's select_sources which active DataSource rows a coalesced event batch affects, instead of polling every active source globally.
---

# Bus-fed source delivery scopes polls to involved sources

> Ground truth. Proven on 2026-12-23 (QA cycle qa-20261221-230235, RCA 4bcd273c-8ab5-46ed-8dde-a3d8da601c3d).

```breadcrumb
tag: breadcrumb.test.bus_source_scoped_delivery.rules
sites:
  - rel_path: "tests/unit/test_bus_sources_coalesce.py"
    line: 31
    note: "FAILING? bus_sources.deliver must scope polls via the driver's select_sources and keep every event in a coalesced burst — read this tag's rules before touching bus_sources or TaskManagerSource"
```

## Rules

- `flow_sdk/ingest/bus_sources.py` remains 100% provider-agnostic: it must not reference any provider name (such as `task_manager`) or task/comment schema directly. Scoping is requested generically through `getattr(driver.cls, "select_sources", None)`.
- Coalescing in `_handler_for` / `_drain` must retain **every** `(tag, data)` event that lands before or during a delivery pass (`_PENDING[provider]`), not only a boolean `_AGAIN` flag with the first event's payload — otherwise a burst touching two different principals drops the second principal when `select_sources` scopes the pass.
- `TaskManagerSource.select_sources(rows, events)` resolves the task(s) affected by the batch (`task.*`, `entity.*` on `task` or `comment`) and returns only active `DataSource` rows whose principal `involves()` at least one affected task (or whose email matches a former assignee handover). Deleted or unresolvable task/comment events fall back to returning all `rows` so removals are never missed.
- Non-task comments (`parent_type_id` not starting with `"task-"`) return no affected tasks and trigger zero polls.
