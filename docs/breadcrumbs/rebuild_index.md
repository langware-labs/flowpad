---
id: 3fa0571c-f460-4c94-8cad-20ba0512f8cd
title: Rebuild-index UI test is fixed in its environment, not the folder walker
tags:
- breadcrumb.test.rebuild_index.rules
description: REJECTED - skipping agentic-assets/ in the folder walker; it drops skills
  and spreadsheets. The rebuild_index_ui test runs on its own empty instance.
---
# Rebuild-index UI test is fixed in its environment, not the folder walker

> Ground truth. Proven on 2026-12-23. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.rebuild_index.rules
sites:
  - rel_path: flow_sdk/fs_store/indexer/functions/project_folder_walker.py
    line: 32
    note: 'REJECTED by the user: do not skip agentic-assets/ here, it drops skills and spreadsheets from the index. Read this tag.'
  - rel_path: ui/tests/manual_regression/search/rebuild_index_ui.md.ts
    line: 71
    note: FAILING on time? fix the test's environment, not the folder walker. Read this tag.
proven: '2026-12-23'
statements:
  - text: The folder walker does not skip agentic-assets/.
    about:
      - flow_sdk/fs_store/indexer/functions/project_folder_walker.py
  - text: A test that rebuilds the index runs on its own instance with an empty home.
    about:
      - ui/tests/manual_regression/search/_own_instance.ts
```

## Expected behavior

The folder walker walks `agentic-assets/` like any other project folder. `rebuild_index_ui.md.ts` starts its own
backend and frontend with an empty home, so how long its rebuild takes does not depend on the machine's data.

## Rejected fix

Q's RCA for `rebuild_index_ui` test 3 proposed skipping `agentic-assets/` in the folder walker. The user
**rejected** it. The test was slow because it ran against the machine's whole store (64,305 asset folders on the
QA host), so the fix belongs in the test's environment.

The skip drops skills and spreadsheets under `agentic-assets/` from the index. Found by review and reproduced on
2026-12-23 with `FSIndexer.scan` on a scratch project: with the skip, `agentic-assets/loose-skill/SKILL.md`,
`agentic-assets/inside.csv` and `agentic-assets/agent/a1/in-asset.csv` were not found; without it they were.

## Internals

- `flow_sdk/fs_store/indexer/functions/project_folder_walker.py` (`project_folder_walker_fn`, `_stage1_folders`)
  emits the `FOLDER` refs that the skill and spreadsheet walkers read. `repo_assets_fn` finds typed assets under
  `agentic-assets/`, not loose skills or spreadsheets there.
- `ui/tests/manual_regression/search/_own_instance.ts` (`startOwnInstance`) builds the test's instance.

## Invariants

- The folder walker does not skip `agentic-assets/`, on the Python walk or the stage-1 path.
- A test that rebuilds the index runs on its own instance with an empty home.

## Failure modes

- Skipping `agentic-assets/` in the walker: the scan gets faster and assets silently disappear from the index.
- Running the rebuild test against a used store: it times out as the store grows.
