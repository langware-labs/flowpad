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

- On a desktop, `useHubHomeTiles` reads both lists with `Agent.listOnHub` / `Deployment.listOnHub`: `Hub-Reflect: only`, so the answer is the hub's or a failure, never this computer's rows.
- Those rows stay out of the SDK's cache (`buildDetached`). The cache is keyed by id and holds this computer's rows: a hub row in it hides that a deployment is not held here, and overwrites newer local details.
- Signed out or private, they are not asked at all.
- A row created or updated on this machine never changes them, and never asks the hub again; each visit to the page does.
- A read that failed says so on the page, with Retry.
- On the hub itself the page keeps its live lists (`ALL_AGENTS`, `ALL_DEPLOYMENTS`).
