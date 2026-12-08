---
release: 0.2.290
from: v0.2.289
to: HEAD
source_hash: f9acabd657b8b876
---

# Flowpad 0.2.290

*Released Dec 7, 2026*

## New
- **Needs you recaps** — every session waiting on you shows a short recap of where it stands, with suggested next steps you can send in one click.
- **Sender trust** — messages from senders you have not trusted are held until you trust them; one hover control trusts a sender from anywhere.
- **Channels by name** — `flow channels` finds a channel by its name and sends on it.
- **docit** — the docs-consistency skill now ships with Flowpad.

## Improved
- **Terminals** — typing no longer waits behind other work on the server.
- **Workspace** — a session's pane shows its chat or its terminal; vibe is just a layout of the same session.
- **Session status** — follows the session's transcript more reliably.
- **OpenCode** — runs on a hub budget, and its cost counts reasoning and cached tokens.

## Fixed
- **Data sources** — a brief hiccup no longer leaves a source paused for good.
- **Needs you** — opening a session you already reviewed no longer puts it back on the list.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
