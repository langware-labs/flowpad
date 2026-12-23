---
id: fcc8d658-e6f0-440e-9bbf-6540db1cb37b
title: Hub home lists come from the hub
tags:
- breadcrumb.test.hub_home_queries.rules
description: A desktop showing the hub home reads its agent and deployment lists from the hub, only while signed in
---
# Hub home lists come from the hub

```breadcrumb
tag: breadcrumb.test.hub_home_queries.rules
sites:
  - rel_path: "ui/tests/unit/hub-home-tiles-reflect.test.tsx"
    line: 1
    note: "FAILING? read this tag's rules before editing"
```

## Rules

- `HUB_AGENTS` / `HUB_DEPLOYMENTS` carry `hubReflect`, so a desktop forwards them to the hub and keeps `expand.roles`.
- Signed out or private, they are not asked at all.
- A row created on this machine is never spliced into them: the hub is asked again.
