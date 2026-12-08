---
release: 0.2.284
from: v0.2.283
to: v0.2.284
source_hash: 1f8de586d9cabc6e
---

# Flowpad 0.2.284 — bug fixes

- **Datasets** — opening a page over CRM-backed datasets froze the whole app for 8-45s: every read pulled and mirrored every row on the event loop behind a blocking lock. Fixed: reads share a recent pull, row work runs on its own thread, and each row is read once. (`95ea15df4`)
- **Stream Inbox tags** — extending a tag's full name (calendar -> calendar.boardy) ran as a rename: the parent's meaning, colour and every message's tag moved to the child. Fixed: the editor saves it as a new, empty sub tag, and a rename under the tag itself is refused. (`67ce1ed5f`)
- **Help desk** — after a ticket was closed, flow conversation reply and steer could still send into it (only the turn-text path checked). Fixed: a closed ticket counts as handled in the one may_speak read, so every send path keeps quiet. (`23209f5ba`)
- **Terminal** — a worker in a hidden project (a flow diagnose worker in Flowpad Assistant) showed the empty New landing instead of its terminal. Fixed: the landing shows only when the URL names no tab. (`51a530a6f`)
- **Conversations** — a launch from a message reused the conversation's worker and stamped the message on it, so one session's chip landed on many messages. Fixed: each message's launch starts its own session; sent messages show no chip; old stamps of the conversation's session no longer show. (`6a91d4b08`)
- **Channels** — a source whose driver declares no allowed_senders field (a Telegram bot) had no "Open to all" checkbox, so it could not be opened. Fixed: the edit dialog offers it on every driver that sends. (`b97389289`)
- **Markdown editor** — coming back to a markdown tab rebuilt the editor at the top. Fixed: each document's scroll position is restored. (`6de5a118c`)
- **Markdown editor** — a Hebrew paragraph opening with an English term rendered left-to-right. Fixed: each paragraph's direction follows its words' majority. (`0b749f692`)
- **Received attachments** — in a received attachment's review both Install in project and Install global spun at once. Fixed: only the clicked button spins. (`f53ca289d`)
- **Charts** — on a Hebrew (RTL) page a sequence chart's participant names ran over their icons and were cut, and punctuation moved to the wrong side. Fixed: the chart keeps left-to-right layout. (`91b821bc8`)
- **Browsers** — a session set to use a browser showed it as connected, and with the extension in several profiles a row said live without proof. Fixed: live comes only from proof. (`981451115`)
- **mockify** — a journey-bar label cut through an emoji left a lone surrogate, and the backend refused the save (400). Fixed: labels are cut by code point. (`1ddd70022`)
- **Help-desk agent** — a mirrored cloud placement left its project so the Deployments page did not list it, a desk source refused before sign-in was never retried, and a turn started by a team member's message could send its text to the customer. Fixed: the placement stays under its project, the source is retried, and team-member turns send nothing by themselves. (`aa0fffcc1`)
- **Conversations** — removing a conversation's last session left it filed under the project, so the next launch did not ask for a project. Fixed: removing the last session clears the conversation's project. (`67f1e448e`)
