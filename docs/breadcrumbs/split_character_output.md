---
id: 880a9d3c-f052-4a3e-9dca-b47347b07864
title: A character split between two reads arrives whole
tags:
- breadcrumb.test.split_character_output.rules
description: flow connect decodes command output incrementally, so a Hebrew letter
  or emoji cut by a read boundary is not replaced by broken marks.
---
# A character split between two reads arrives whole

> Ground truth. Fixed in FLOWPAD-2433 (6f65e608f), 2026-12-20. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.split_character_output.rules
sites:
  - rel_path: "tests/unit/test_user_machine_worker.py"
    line: 405
    note: "FAILING? read this tag's rules before decoding a chunk of output by itself"
proven: '2026-12-20 · FLOWPAD-2433'
statements:
  - text: "Each stream has one incremental decoder that keeps the bytes of an unfinished character for the next read."
    about: ["flow_sdk/compute/user_machine/worker.py:461"]
```

## Expected behavior

Output reaches the hub exactly as the command wrote it, wherever the reads were cut.

## Internals

- **One decoder per stream.** Standard output and errors are read side by side; a shared decoder would mix their bytes.
- **The end.** The last, empty read flushes the decoder, so a really broken ending is still reported.

## Failure modes

- Long non-English output shows `�` now and then: a chunk was decoded by itself.
