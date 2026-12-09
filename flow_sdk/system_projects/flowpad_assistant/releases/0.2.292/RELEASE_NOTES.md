---
release: 0.2.292
from: v0.2.291
to: HEAD
source_hash: 3df316ab3b33222f
---

# Flowpad 0.2.292

*Released Dec 9, 2026*

## New
- **Image editor** — edit a picture in the media viewer: select an area, describe the change, and step through its version history.
- **Image generation** — ask for a picture from a description; it opens in Flowpad.
- **Timeline charts** — chart a session, run or incident over time, in lanes with annotations.
- **Cards** — typed card blocks in plain docs, index tables and the tree, edited in place.
- **Conversation header** — a Tasks button lists the conversation's tasks.
- **Tab notes** — send a tab's note to its session as a prompt; the notes badge sits beside the session name.
- **Callbacks** — wait on a person's reply, with one follow-up after 24 hours.

## Improved
- **Notifications** — only a message a person wrote notifies you; live-session lines, IT replies, Remote control and your own messages no longer do.
- **Needs you** — a "Timed out" session is judged by its recap: one still working gets more time, a stuck one offers Restart session.
- **Stream Inbox** — a channel shows only once it holds a live conversation; unread counters are blue.
- **Channels** — each browser-read channel reads through its own browser and account.
- **Ticket page** — one left side for everyone; the team side shows who did what.
- **Licensing** — Flowpad is licensed under Apache-2.0, with third-party licence texts shipped.

## Fixed
- One Create click makes one task, and closing a received task keeps the badge live.
- A hung `!` command no longer keeps a finished session off the Needs you list.
- A /goal session no longer reads "Timed out".
- Codex sessions render in terminal replay.
- Relative links resolve in a doc opened by its id.
