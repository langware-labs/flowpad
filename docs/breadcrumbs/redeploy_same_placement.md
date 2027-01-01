---
id: e84224ca-1c95-4cf4-bac1-0ad322df7822
title: "A redeploy continues the agent's own placement"
tags:
- breadcrumb.test.redeploy_same_placement.rules
description: "A deploy that names no deployment continues the placement with the same main agent, provider and environment; more than one running is refused, never guessed."
---
# A redeploy continues the agent's own placement

> Ground truth. Fixed in cecbb8442 (FLOWPAD-2427). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.redeploy_same_placement.rules
sites:
  - rel_path: "tests/unit/test_agent_places_cloud.py"
    line: 193
    note: "FAILING? a redeploy must continue its agent's own placement - read this tag's rules before touching _continuable"
proven: '2026-12-16 · FLOWPAD-2427'
statements:
  - text: "A deploy that names no deployment reads every placement of the project and continues the one with its own main agent, provider and environment."
    about: ["flow_sdk/builtin/agent_cloud_deploy.py"]
  - text: "More than one running placement that matches is refused with SeveralPlacements before anything is published."
    about: ["flow_sdk/builtin/agent_cloud_deploy.py"]
```

## Rules

- The lookup took the first placement in the environment and gave up when it was not the agent's. Each redeploy then
  made a new deployment and machine, and the conversations stayed on the old one.
- `_continuable` is the one place that decides what matches; `_unplaced` picks from it and `_refuse_several` counts it.
- `--deployment` names one, and then nothing is looked up.
