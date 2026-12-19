---
id: d4df7d1f-247f-45c3-9f71-c73cf0035fe4
title: An own-machine deploy picks a connected machine and continues its planned row
tags:
- breadcrumb.test.own_machine_continue.rules
description: A retried own-machine deploy continues the placement it planned while it is on no machine yet (_continuable accepts compute_node_id None), and an already-enrolled machine is picked in the dialog with no code.
---
# An own-machine deploy picks a connected machine and continues its planned row

> Ground truth. Fixed in 174d5ee1a (FLOWPAD-2410). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.own_machine_continue.rules
sites:
  - rel_path: "tests/unit/test_agent_places_cloud.py"
    line: 261
    note: "FAILING? a retried own-machine deploy must continue its planned row - read this tag's rules before touching _continuable"
  - rel_path: "ui/tests/unit/own-machine-deploy.test.tsx"
    line: 33
    note: "FAILING? an enrolled machine must be pickable with no code - read this tag's rules before touching OwnMachineDeploy's machine list"
proven: '2026-12-13 · FLOWPAD-2410'
statements:
  - text: A deploy naming a node (_continuable) continues the row on that node, or a planned row on no node yet; never a row on another node.
    about: ["flow_sdk/builtin/agent_cloud_deploy.py"]
  - text: The own-machine dialog (OwnMachineDeploy's YourMachines) lists the person's enrolled machines and deploys on one with no code.
    about: ["ui/src/components/assets/editor/agent-profile/OwnMachineDeploy.tsx"]
```

## Rules

- A refused or taken-back own-machine deploy leaves its planned row with `compute_node_id = None`. `find_existing`
  matched only `== node_id`, so the retry planned a second row beside it.
  The rule now lives in `_continuable` (`agent_cloud_deploy.py`).
- `flow connect` on a machine that is already signed in shows no code, so the code path alone could never reach it;
  the dialog's machine list (`YourMachines`) is the way in.
- Not bound to a test: the same commit made a reconnect stamp `os` as enrollment does
  (`hub_node._node_config` uses `get_os_info().os_name`).
