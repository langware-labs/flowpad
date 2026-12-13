---
release: 0.2.283
from: v0.2.282
to: HEAD
source_hash: 4480dbe43ab2d682
---

# Flowpad 0.2.283

*Released Nov 29, 2026*

## New
- **Live session approvals** — the host ticks which kinds of turn may run. A command runs with no LLM, a control turn runs a script in the host's Flowpad tab, and the views show every kind of turn. Ending a session stops the command it is running, and a long output answers with its end, with the whole output as a file.
- **WhatsApp Web channel** — a read-only channel read through a browser. LinkedIn also gets its own tile in "Add a channel".
- **Calendar invites** — an `.ics` file opens as its events instead of raw text.
- **Browser menu** — every browser row has Open, a browser can be hidden and brought back with Active | All, and `flow browser select / default` change the session's browser.
- **Cloud API endpoints** — they show in the LLM endpoints screen.
- **mockify guide mode** — a click-through journey someone follows, with a guide bar.
- **Conversations** — a message can be detached from its session, and Forward titles the new conversation "FW: …".

## Improved
- **Live session reliability** — turns sent while the host was offline run when it comes back, missed turns arrive in send order, and the host's approval is no longer undone by clock drift, snapshots or a turn arriving mid-approval.
- **Stream Inbox** — From, Subject and Message search the whole Stream Inbox from one row, and the selection bar no longer makes the list jump. Classification reviews happen in their message, and no conversation is left without a tag.
- **Data sources** — a person's message channel is saved for Me; saving to the project is an explicit choice.
- **Project home** — the menu sits at the header's right with Delete project, a pencil shows the name can be renamed, and an All | Project toggle sits beside Agents.
- **Git** — "Push commits" and "Push all changes" say which push it is, Discard all asks first, and a file with a space in its name can be removed.
- **Secret manager** — adding a vault starts with a tile per manager.
- **Footer** — finished jobs leave the activity bar, an MD chip flags harness markdown out of sync, and idle indexing shows a database icon.
- **HTML preview** — a refresh button beside the globe reloads the page.

## Fixed
- A reinstall no longer re-indexes every shipped asset.
- A shared project removed from this computer stays removed.
- A session stopped mid-turn settles on Inactive, and one with background work reads "Working in background".
- A message newer than the hub listing is no longer erased as hub-deleted.
- A window's older socket closing no longer cuts off its newer one.
- A spent hub budget opens the Upgrade screen.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
