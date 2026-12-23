---
id: 718f132d-b2a1-4bd9-b344-d6afcde1a67c
title: A process stays cached across POST /open
tags:
- breadcrumb.test.process_open_cache_pin.rules
description: A late closed broadcast must not evict the process while its launch is in flight
---
# A process stays cached across POST /open

```breadcrumb
tag: breadcrumb.test.process_open_cache_pin.rules
sites:
  - rel_path: "ui/tests/unit/entity-cache-eviction.test.ts"
    line: 1
    note: "FAILING? read this tag's rules before editing"
```

## Rules

- `AgenticProcess.start` holds a subscription on its own row until the `/open` payload is adopted.
- Without it, a `closed` broadcast from the earlier `/exit` evicts the row and the launch update is lost.
