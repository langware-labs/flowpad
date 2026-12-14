---
id: ff04793f-c2a5-407e-a6e0-a67f97646eeb
title: A conversations pass reads a few conversations and saves its position
tags:
- breadcrumb.test.conversation_read_pass.rules
description: HubConversationSource reads at most CONVERSATIONS_PER_PAGE moved conversations per pass, newest first, and saves its position; a pass over all of them outgrew the read limit, saved nothing, and a deployed agent never answered.
---
# A conversations pass reads a few conversations and saves its position

> Ground truth. Fixed in 62d6847cb (FLOWPAD-2410). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.conversation_read_pass.rules
sites:
  - rel_path: "flow_sdk/system_projects/flowpad_assistant/agentic-assets/data_driver/conversations/tests/test_conversations_source.py"
    line: 202
    note: "FAILING? a pass over every conversation outgrows the read limit - read this tag's rules before touching CONVERSATIONS_PER_PAGE or pages_per_pass"
proven: '2026-12-13 · FLOWPAD-2410'
statements:
  - text: One pass (HubConversationSource.fetch) reads at most CONVERSATIONS_PER_PAGE conversations whose token moved, newest first, then stops with more set and the cursor's resume on the first one it did not read.
    about: ["flow_sdk/sources/hub_conversations.py"]
  - text: A pass is one page (HubConversationSource.pages_per_pass = 1), so its position is saved before the next pass reads the rest.
    about: ["flow_sdk/sources/hub_conversations.py"]
  - text: The next pass starts at the cursor's resume and goes round to the newest, so every moved conversation is read within a bounded number of passes.
    about: ["flow_sdk/sources/hub_conversations.py"]
  - text: An unmoved conversation costs no fetch and is not counted.
```

## Rules

- Each conversation read is one request to the hub. A pass that read every moved conversation outgrew the read
  limit, was cut off, and saved no position — so the next pass started over and no message was ever answered.
- The test's bound case: `CONVERSATIONS_PER_PAGE + 2` moved conversations → the first pass reads the newest
  `CONVERSATIONS_PER_PAGE`, the second reads the remaining two, and together they yield every message.
- The next pass starts where the last one stopped (`_PoolCursor.resume`) and goes round to the newest: a busy
  newest conversation cannot keep an older one waiting, which waits at most until the passes come round to it.
