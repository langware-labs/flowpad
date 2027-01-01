---
id: 5dbd0873-95fc-4ba4-9985-4866786eb605
title: "A taken name does not stop a project's refresh"
tags:
- breadcrumb.test.project_refresh_taken_name.rules
description: "When a project's record claims a name another project holds, the project keeps its name and takes the rest of the refresh."
---
# A taken name does not stop a project's refresh

> Ground truth. Fixed in 9fd5e75e6 (FLOWPAD-2427). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.project_refresh_taken_name.rules
sites:
  - rel_path: "tests/unit/test_fs_store/test_record_refresh_failure_once.py"
    line: 82
    note: "FAILING? a taken name must not cost a project its refresh - read this tag's rules before touching Project.from_record"
proven: '2026-12-16 · FLOWPAD-2427'
statements:
  - text: "A refresh whose name is taken keeps the project's current name and saves everything else."
    about: ["flow_sdk/builtin/project.py"]
  - text: "When two rows share one folder, a record updates the row with its own id, not the first row found."
    about: ["flow_sdk/builtin/project.py"]
```

## Rules

- A refresh copies the whole record onto the row, name included. The duplicate-name refusal rejected that save, so every
  other change was lost with only a log line to show for it.
- The second rule is bound to `test_two_rows_on_one_folder_each_refresh_their_own_row`, in the same file.
