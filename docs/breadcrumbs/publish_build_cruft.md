---
id: 93a60b6b-77aa-4761-b570-753dec22ebe1
title: An asset publish ignores build cruft
tags:
- breadcrumb.test.publish_build_cruft.rules
description: The asset publish into the hub mirror must drop the same cruft (__pycache__, *.pyc) the project publish drops, or a folder that ran its own script reads as a second edit and the deploy fails with a false asset_conflict.
---
# An asset publish ignores build cruft

> Ground truth. Fixed in d3f48bc7b (FLOWPAD-2410). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.publish_build_cruft.rules
sites:
  - rel_path: "tests/unit/assets/test_hub_repo_sync.py"
    line: 126
    note: "FAILING? build cruft made a publish see a second edit - read this tag's rules before touching _replace's ignore patterns"
proven: '2026-12-09 · FLOWPAD-2410'
statements:
  - text: The asset publish (hub_repo_sync._replace) copies a folder into the hub mirror with the same ignore patterns (transfer.ASSET_PACK_PATTERNS) the project publish uses.
    about: ["flow_sdk/assets/hub_repo_sync.py", "flow_sdk/assets/transfer.py"]
  - text: A folder that differs from the hub's copy only by build cruft is not an edit.
```

## Rules

- `hub_repo_sync._replace` ignores `.git`, the keep file and every `transfer.ASSET_PACK_PATTERNS` entry. One list:
  adding a pattern to the project publish adds it here.
- **Failure mode:** an agent folder that ran its own script holds `__pycache__/*.pyc`; the project publish put the
  same files on the hub without them, so the mirror copy differed, both sides looked edited, and the deploy
  stopped with `asset_conflict`.
