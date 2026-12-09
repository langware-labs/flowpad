---
release: 0.2.286
from: v0.2.285
to: HEAD
source_hash: c2b22f7b6f46a4e5
---

# Flowpad 0.2.286

*Released Dec 2, 2026*

## New
- **Command line** — `flow conversation send --thread <message>` posts into that message's thread; `--reply-to` now only quotes the message.

## Improved
- **Conversations** — syncing many conversations at once is much faster, and the Stream Inbox unread count catches up once per batch of new messages, never more than a few seconds behind.
- **Flowpad Assistant** — the root-cause analysis skill keeps working on its own when no one is there to answer, instead of stopping to ask.
- **Language** — switching to a right-to-left language flips the page direction right away, before its translations finish loading.

## Fixed
- Pausing a deployed agent stops it; it is no longer started twice on the same computer.
- Stopping an agent session just as it starts no longer leaves a Claude process running behind it.
- "Run on this computer" deploys the agent you picked, even after closing the cloud deploy dialog.
- A newly created or renamed project is picked up right away, so a run the hub starts here works in the project it names.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
