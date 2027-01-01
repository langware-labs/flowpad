---
release: 0.2.291
from: v0.2.290
to: HEAD
source_hash: 2c7ebcd9f34c65ed
---

# Flowpad 0.2.291

*Released Dec 8, 2026*

## New
- **Remote control from your phone** — approve a device at the machine, then unlock the machine from it with a passkey for 1–24 hours and talk to the Flowpad Assistant there in a Remote control conversation.
- **Project stakeholders** — attach rooms (a Slack channel, a WhatsApp group) and trusted people to a project, all from one address book.
- **Help requests** — one click closes a help desk ticket you opened.
- **Machine keep-alive key** — `flow auth set-node-key` lets a public machine stay alive with its own key, without signing anyone in.

## Improved
- **Browsers** — a session uses the one browser selected on this computer and never quietly falls back to another; the browser menu shows each row's state as an icon, renames on hover, and a connected browser's button is Show.
- **Message automations** — a message shows one ⚡ only when an automation failed (yellow) or is still waiting to run (with a count).
- **Session recap** — the summary is one short line: the decision in front of you.
- **Agent people list** — one row per person; each person sees only their own threads.

## Fixed
- **Restore from backup** — restoring a backup emptied most of the database it had just put back. It now keeps every restored row.
- **Shared tasks** — tasks shared between two machines could stay open, uncounted, or assigned to the wrong person; every open one now waits on exactly one person.
- **Live sessions from a help desk ticket** — the session could open a new conversation or run on the wrong machine; it now runs on the requester's machine, in the ticket.
- **Browser setup** — Save on the browser setup page could be refused when opened in a browser window.
- **Stream Inbox** — a held notice with no sender kept a Trust chip that could never be cleared.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
