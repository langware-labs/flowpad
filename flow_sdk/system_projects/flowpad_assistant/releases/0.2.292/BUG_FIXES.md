---
release: 0.2.292
from: v0.2.291
to: HEAD
source_hash: 3df316ab3b33222f
---

# Flowpad 0.2.292 — bug fixes

- **Create task** — one click could make two tasks, and closing a received task froze the badge. Fixed. (`a1b306a51`)
- **Needs you** — a hung `!` command kept a finished session off the list. Fixed. (`84d92e56c`)
- **Session status** — Claude's own meta notice was read as a prompt, so a /goal session showed "Timed out". Fixed. (`3cf078cc4`)
- **Notifications** — live-session turns, IT replies and Remote control answers raised new-message notifications. Fixed: only a person's message notifies. (`eb6554cc0`)
- **Terminal replay** — Codex sessions did not render. Fixed. (`1bb0afa04`)
