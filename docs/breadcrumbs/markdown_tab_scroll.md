---
id: e4d3c93d-2cf4-4293-9785-427646ded24d
title: A markdown tab keeps its scroll position across a tab switch
tags:
- breadcrumb.test.markdown_tab_scroll.rules
description: The editor unmounts when another tab is shown. Each document's scroll offset is remembered by its path and restored once the content is tall enough to reach it.
---
# A markdown tab keeps its scroll position across a tab switch

> Ground truth. Proven by the fix 6de5a118c (FLOWPAD-2374): before it, coming back rebuilt the editor at the top. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.markdown_tab_scroll.rules
sites:
  - rel_path: "ui/tests/unit/milkdown-remembers-scroll.test.tsx"
    line: 14
    note: "FAILING? read this tag's rules before touching useRememberedScroll in MilkdownEditor.tsx"
proven: '2026-11-30' · FLOWPAD-2374
statements:
  - text: A document reopened in a tab comes back at the offset it was left at.
  - text: Offsets are kept per document; two documents never share one.
```

## Expected behavior

A person scrolls down a markdown document, opens another tab, and comes back: the document is where they left it.

## Internals

`useRememberedScroll(el, key)` in `ui/src/components/milkdown-editor/MilkdownEditor.tsx`:

* `scrollOffsets` (module-level, by document key) is written on every scroll.
* On mount it restores the saved offset. The content may not be tall enough yet (Milkdown renders async), so a
  `ResizeObserver` on the first child retries until `scrollHeight - clientHeight` reaches the target.
* A user scroll before the restore lands cancels it; the restore's own scroll event does not.

## Invariants

* The key is the document's path, never a shared constant.

## Failure modes

* **Before the fix:** the editor unmounts on a tab switch and rebuilds at the top.
* Restoring before the content is tall clamps to a smaller offset; that is why restore waits for the size.
