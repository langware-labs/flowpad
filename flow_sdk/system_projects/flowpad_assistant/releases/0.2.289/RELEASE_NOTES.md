---
release: 0.2.289
from: v0.2.288
to: HEAD
source_hash: 8fe4292e7eaa9961
---

# Flowpad 0.2.289

*Released Dec 4, 2026*

## New
- **Tasks from conversations** — a new conversation can be made a task's conversation with the Create task checkbox, and an agent can open a task for a person.
- **Stream Inbox** — mark several selected conversations read or unread at once.

## Improved
- **Help requests** — one task, one conversation; its status moves only when a person acts, and opening a row starts a worker on that conversation.
- **Needs you** — each row has one clear Dismiss button.
- **Desktop tabs** — the Desktop strip keeps at most 7 tabs, closing the least recently used.
- **Terminals** — scrollback follows the "Terminal scrollback lines" setting, 10,000 lines by default.
- **Session menu** — "Chain session" is now "Forward session".
- **Speed** — faster first message after a restart, lighter tab and help-list updates, and less work per turn and per heartbeat.
- **Block editor** — dragging blocks shows a drop line and scrolls near the edges.

## Fixed
- **Windows** — Claude sessions start again.
- **Navigation** — Back from another project's conversation returns to the terminal.
- **Stream Inbox** — row actions no longer cover the sender name in right-to-left languages.
- **Previews** — a received HTML preview no longer opens blank the second time.
- **Browser** — opening a managed browser brings its window forward on macOS; the integrated browser setup page works inside a Flowpad tab.
- **Sleep** — waking the machine is no longer reported as a frozen app.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
