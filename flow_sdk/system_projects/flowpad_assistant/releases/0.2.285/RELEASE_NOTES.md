---
release: 0.2.285
from: v0.2.284
to: HEAD
source_hash: 5eb85305262e99ed
---

# Flowpad 0.2.285

*Released Dec 1, 2026*

## New
- **Help desk agents** — the support agent runs on this computer by default and speaks as its own agent, and desk agent setup has an auto mode switch.
- **Flowpad Assistant** — ships the root-cause analysis skill, and a desk's team agent uses it.

## Improved
- **Help desk agents** — the support agent can only pass a request to the team, end its own ticket and read its files; each turn sends one reply and a ticket is answered once; the team agent can be tagged; desk agents no longer pick up your own instruction files.
- **Markdown editor** — the direction buttons redraw the paragraph right away, and Auto follows its words.
- **Sharing** — the guest role is no longer offered when sharing.

## Fixed
- Editing inside a list no longer crashes the markdown editor.
- Setting up a desk agent that exists but isn't running starts it again instead of failing.
- A teammate writing in a shared conversation writes as themselves.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
