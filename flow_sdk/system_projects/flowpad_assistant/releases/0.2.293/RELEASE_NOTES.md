---
release: 0.2.293
from: v0.2.292
to: HEAD
source_hash: e57441d437e1a76c
---

# Flowpad 0.2.293

*Released Dec 9, 2026*

## New
- **Deploy to your own machine** — deploy an agent onto a computer you connected, or move a running agent there with its schedules, values and conversations once you confirm.
- **Agent schedules** — a deployed agent can schedule its own runs on Flowpad cloud and send each result to the person you name.
- **Agent tools** — an agent can declare the tools it needs; a cloud machine installs them, and your own computer offers them as a setup step.
- **Built agent card** — the turn that creates an agent shows a card for it in the chat.
- **Shared apps** — open an app someone sent you full-size, and reply from inside it.

## Improved
- **Agent replies** — when an agent can't answer, it says why (usage limit, signed out, model unavailable) without exposing the raw error.
- **Deploying** — a deploy started from the agent page keeps reporting after its dialog closes, and a failed one can be retried on the same machine.
- **Stream Inbox** — a row whose last message came from an agent shows the agent icon.
- **Live sessions** — an invitation waits as long as your invitation setting says.

## Fixed
- A "Sign in" card no longer stays after the turn was answered.
- A long item chip in a message stays inside the message.
- Preferences opens from the Cloud page.
- A published agent's file is no longer overwritten with older values from the cloud.
- A new conversation whose first invitation is refused no longer leaves an empty copy behind.
- Sending into a conversation that exists only on this computer is refused instead of reaching nobody.
- Help-desk tickets: one picked up by another staffer shows as theirs, and replies no longer fold the request away.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
