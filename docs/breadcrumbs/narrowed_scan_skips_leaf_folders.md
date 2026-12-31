---
id: 664ef68d-1ba2-40a3-8d35-fa1a580933c9
title: A narrowed scan skips the leaf folders of other families
tags:
- breadcrumb.test.narrowed_scan_skips_leaf_folders.rules
description: A repo scan narrowed by types looks up no name in a leaf asset folder of a family it leaves out, so 64,000
  such folders do not cost a disk read each.
---

# A narrowed scan skips the leaf folders of other families

> Ground truth. Proven by RCA on 2026-12-29 (FLOWPAD-2468). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.narrowed_scan_skips_leaf_folders.rules
sites:
  - rel_path: tests/unit/test_fs_store/test_scan_agentic_assets_perf.py
    line: 143
    note: FAILING? read this tag's rules before editing - a scan narrowed by types looks up no name in a leaf folder of
      another family
proven: 2026-12-29 · FLOWPAD-2468
statements:
  - text: '`scan_repo_tree(types=...)` still walks the families it leaves out, because an asset of a requested type can be
      nested in one of their folders.'
  - text: A leaf folder (POSIX link count 2) of a family left out is dropped on its inode alone, with no candidate and no
      issue.
  - text: Any name looked up in a folder reads that folder's block from the disk, also when the name is not there.
  - text: A link, a Windows folder, and a folder whose filesystem does not count subfolders are never taken for a leaf.
  - text: An asset behind a symlinked `agentic-assets/` in a leaf folder is found only by a scan that includes the
      leaf folder's own family.
```

## Expected behavior

`GET fs-records/scan?limit_types=3` finds the same assets as a full scan does for those types, in seconds.

The one exception is the symlink above. A symlink adds nothing to the link count, so finding it means a lookup in every
leaf folder, which is the whole cost. A scan with no `types` finds the asset, and a narrowed scan does not delete its
row: a row is an orphan only when its source is gone.

## What was measured

Q's checkout, 64,305 leaf folders in three families left out, three types asked for:

| Leaf folders of the families left out | Time | Disk read |
|---|---|---|
| Document and `agentic-assets` looked up in each | 65-164 s | 305-337 MiB |
| Dropped on the link count | 2.4 s | 18 MiB |

## Failure modes

- **A narrowed scan takes a minute or more.** Something looks up a name in each leaf folder before
  `_scan_listed_folder` (`flow_sdk/assets/scanning.py`) drops it.
- **A nested asset is missing from a narrowed scan.** Check that `_is_leaf_folder` answers False for the folder around
  it, then whether its `agentic-assets` is a symlink.
