---
id: 92c27264-8d1f-43ae-92b3-1e271508e0e4
title: A table's columns follow its own language
tags:
- breadcrumb.test.table_column_direction.rules
description: The table element carries its own direction; without one its columns
  follow the app language and an English table is mirrored in a Hebrew app.
---
# A table's columns follow its own language

> Ground truth. Fixed in FLOWPAD-2433 (be359ea0f), 2026-12-20. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.table_column_direction.rules
sites:
  - rel_path: "ui/tests/unit/markdown-block-direction.test.tsx"
    line: 94
    note: "FAILING? read this tag's rules before removing dir from the table element"
proven: '2026-12-20 · FLOWPAD-2433'
statements:
  - text: "The table element's dir is resolved from the table's own text."
    about: ["ui/src/components/markdown-view.tsx:196"]
```

## Expected behavior

An English table reads left to right in a Hebrew app, and a Hebrew table reads right to left.

## Internals

- **Cells are not enough.** The dir of a cell aligns its text. Only the dir of the table sets the order of the columns.

## Failure modes

- The first column of an English table is on the right while each cell looks correct: the table has no dir.
