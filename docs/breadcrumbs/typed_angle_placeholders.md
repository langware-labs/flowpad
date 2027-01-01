---
id: 2a6bb174-5898-49dd-9135-97fc93c45831
title: A user's own chat message keeps <angle placeholders>
tags:
- breadcrumb.test.typed_angle_placeholders.rules
description: Text a person typed is rendered with rawHtml off, so <ENV VAR NAME> shows as typed; with rehype-raw on, the sanitizer dropped it as an unknown tag.
---
# A user's own chat message keeps `<angle placeholders>`

> Ground truth. Fixed in 071b2d641 (FLOWPAD-2410). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.typed_angle_placeholders.rules
sites:
  - rel_path: "ui/tests/unit/user-message-keeps-angle-placeholders.test.tsx"
    line: 16
    note: "FAILING? a user's <placeholder> vanished - read this tag's rules before touching MarkdownView's rawHtml"
proven: '2026-12-10 · FLOWPAD-2410'
statements:
  - text: A user message renders through MarkdownView with rawHtml off; an assistant message keeps it on.
    about: ["ui/src/components/entity-execution-panel/execution-message/execution-message.tsx:141"]
  - text: With rawHtml off, rehype-raw is not run and every html node becomes its own source text.
    about: ["ui/src/components/markdown-view.tsx:347", "ui/src/lib/remark-html-as-text.ts"]
```

## Rules

- `rehypeRaw` reads `<ENV VAR NAME>` as a tag and `rehypeSanitize` drops it, so the words vanished from the
  user's own bubble. Dropping only `rehypeRaw` is not enough: the sanitizer still drops the parsed `html` node —
  `remarkHtmlAsText` turns it back into text (a block-level one into its own paragraph).
