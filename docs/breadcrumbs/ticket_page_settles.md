---
id: 43b6a269-6dc3-4ea1-8afb-b24823a0ff68
title: An open ticket comes to rest
tags:
- breadcrumb.test.ticket_page_settles.rules
description: ConversationView's groupedItems must depend on whether it is embedded, not on the embed object; the ticket page hands a new embed per feed report, so depending on it re-rendered hundreds of times a second and starved every tab switch.
---
# An open ticket comes to rest

> Ground truth. Fixed in 636dd68ed (FLOWPAD-2410). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.ticket_page_settles.rules
sites:
  - rel_path: "ui/tests/react/ticket-page-settles.test.tsx"
    line: 23
    note: "FAILING? the ticket page re-renders in a loop - read this tag's rules before touching groupedItems' deps in ConversationView"
proven: '2026-12-10 · FLOWPAD-2410'
statements:
  - text: groupedItems depends on the boolean embedded, never on the embed object.
    about: ["ui/src/components/conversation/ConversationView.tsx:831"]
  - text: A side's feed report to the page must not cause a change that makes the side report again.
```

## Rules

- `TicketPage` hands each side a new `embed` on every feed it is told. With `embed` in the memo deps the side
  rebuilt its items, reported a new feed, got a new `embed` — a loop. Every low-priority navigation (a tab switch)
  waited behind it and never drew.
- The test mounts with `createRoot`, not `act`: `act` drains every queued update, so a page that never settles
  would hang the test instead of failing it.
