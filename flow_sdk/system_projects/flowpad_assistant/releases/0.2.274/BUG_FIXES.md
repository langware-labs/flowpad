---
release: 0.2.274
from: v0.2.273
to: v0.2.274
source_hash: 2ed8161075e25ff7
---

# Flowpad 0.2.274 — bug fixes

- **Page security** — any page that reached the local server with the instance cookie could call the whole API, so a link that opened an HTML file, or a `?action=launch` URL, ran and acted without a question. Fixed: a page needs a key the server minted, and a keyless page asks "Allow this page to run?" first. (`3635487e8`)
- **Stream Inbox** — a row read "1h ago" for a message sent two days earlier, because a read receipt re-saved the message and the conversation's time followed its updated_date; a rename or session attach also moved a conversation's time. Fixed: a conversation's time is its newest message's send time, and a boot repair re-derives every conversation once. (`46025124a`)
- **Conversations** — with Prompt on, the reply box became the prompt and the message went out empty. Fixed: the message and the prompt are two boxes sent together. (`bd426a33c`)
- **Upgrade** — a page loaded before an upgrade failed to fetch its old code chunks and told the user the backend was down ("Service Unavailable") while it was answering. Fixed: the error screen says Flowpad was updated and offers Reload. (`986b39640`)
- **Mockify** — the journey bar's pushState failed under a cross-origin `<base>`; a help request kept saying "Diagnosis: on its way" after the diagnosis arrived. Fixed: pushState uses an absolute URL, and the line is dropped once a diagnosis is in the conversation. (`2f1717a6e`)
- **Mockify** — the journey bar's Back and Next moved on every screen as the changes switch appeared. Fixed: they sit side by side at a fixed place. (`6a3462fc3`)
- **Tabs** — opening a conversation with no project kept the window in the current project, so the tab strip hid the tab of the conversation on screen. Fixed: the window follows the conversation's own project, else its tab's project, else none. (`8166a8ef9`)
- **Warnings** — Install on a worker update opened the worker's tab and closed the popover. Fixed: the worker runs headless and the card shows its status. (`828d52a5e`)
