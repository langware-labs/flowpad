---
id: 6d760ced-6858-465f-b678-a348428c4036
title: A deployment's Settings on the hub page never ask for readiness
tags:
- breadcrumb.test.deployment_settings_on_hub_page.rules
description: The hub has no project readiness; there the required credentials come
  from the agent, and actions that need a computer are left out.
---
# A deployment's Settings on the hub page never ask for readiness

> Ground truth. Fixed in FLOWPAD-2433 (eba31acdd), 2026-12-20. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.deployment_settings_on_hub_page.rules
sites:
  - rel_path: "ui/tests/unit/deployment-secrets-gate.test.tsx"
    line: 209
    note: "FAILING? read this tag's rules before calling project.readiness from a shared view"
proven: '2026-12-20 · FLOWPAD-2433'
statements:
  - text: "On the hub page readiness is not requested."
    about: ["ui/src/components/assets/editor/agent-profile/AgentPlaceSecrets.tsx:56"]
  - text: "On the hub page the required credentials are read from the main agent's requirements."
    about: ["ui/src/components/assets/editor/agent-profile/AgentPlaceSecrets.tsx:83"]
  - text: "Use mine is not offered on the hub page."
    about: ["ui/src/components/assets/editor/agent-profile/AgentPlaceSecrets.tsx:140"]
```

## Expected behavior

Settings open on the hub and the desktop from the same view. The hub page shows the same credentials, without the actions that read this computer.

## Internals

- **A wrong answer, not an error.** The hub answers the readiness path with the project itself, so the request succeeds and the crash comes later, when its items are read.

## Failure modes

- Settings crash only on the hub page: a local-only call was added to the shared view without a `dataContext.caps` check.
