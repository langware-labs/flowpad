---
id: 41bd5513-5f2f-455c-a995-4f276dd9cdcb
title: A cloud deployment's own settings are saved on the hub
tags:
- breadcrumb.test.cloud_override_on_hub.rules
description: Change and Reset on a hub-held deployment go through the hub; the local
  row only follows its answer.
---
# A cloud deployment's own settings are saved on the hub

> Ground truth. Fixed in FLOWPAD-2433 (8013472d7), 2026-12-20. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.cloud_override_on_hub.rules
sites:
  - rel_path: "tests/unit/test_agent_places_cloud.py"
    line: 532
    note: "FAILING? read this tag's rules before writing an override to the local row"
proven: '2026-12-20 · FLOWPAD-2433'
statements:
  - text: "An override of a hub-held deployment is sent to the hub, and the local row adopts the answer."
    about: ["flow_sdk/builtin/deployment.py:991"]
  - text: "Only a deployment this computer holds is changed locally."
    about: ["flow_sdk/builtin/deployment.py:1235"]
```

## Expected behavior

Changing the worker, model, permissions, effort or MCP servers of a cloud deployment reaches its machine and survives the next update. Reset does too.

## Internals

- **The hub is the writer.** It keeps the row and hands the change to the machine. The hub needs its own `set_main_agent_override` action, so it ships before the app.

## Failure modes

- The setting shows here but the machine never uses it, and the next update wipes it: only the local row was written.
