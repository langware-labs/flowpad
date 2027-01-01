---
id: 5f84e20c-9d3b-4509-b713-ef9f76134a64
title: The first Try it message starts the deployment and is answered
tags:
- breadcrumb.test.first_try_it_message.rules
description: A read of the chat that began before the chat existed is cancelled, so
  its late "none" cannot replace the chat that just started.
---
# The first Try it message starts the deployment and is answered

> Ground truth. Fixed in FLOWPAD-2433 (eba31acdd), 2026-12-20. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.first_try_it_message.rules
sites:
  - rel_path: "ui/tests/react/deployed-agent-chat-panel.test.tsx"
    line: 131
    note: "FAILING? read this tag's rules before removing the cancelQueries call"
proven: '2026-12-20 · FLOWPAD-2433'
statements:
  - text: "The pending chat read is cancelled before the new chat is written to the cache."
    about: ["ui/src/components/assets/editor/agent-profile/DeployedAgentChatPanel.tsx:155"]
```

## Expected behavior

The first message starts the deployment, its answer shows, and the next message goes on in the same conversation.

## Internals

- **The race.** The deployment is on screen before its chat exists, so the panel asks for the chat and reads "none". That answer can arrive after the chat was found.

## Failure modes

- The message disappears and the panel says there is no chat: the late "none" overwrote the live chat.
