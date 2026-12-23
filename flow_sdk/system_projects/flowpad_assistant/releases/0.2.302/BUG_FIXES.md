---
release: 0.2.302
from: v0.2.301
to: HEAD
source_hash: e3334e8832a11b43
---

# Flowpad 0.2.302 — bug fixes

- **Assets / slow chat start** — the asset navigator ran several asset scans at once, and together they starved the app: on a Windows desktop a chat took about 40 seconds or more to start instead of under a second. Fixed: scans run one at a time, and a waiting scan nobody needs any more is dropped. A chat started in the first seconds after a page opens can still be slow, and the scans of a big project still take a while. (`b54f33e50`)
- **Indexing / wiki links freeze** — while resolving wiki links, an index run built every asset the project owns just to read its name, which froze a very big project's app for about a minute. Fixed: only the names are read, and only a linked asset is built. (`4e2353138`)
- **Tasks / repeated freeze** — listing open tasks, also in the check for stalled tasks that runs every minute, built every finished task before dropping it, which froze the app for seconds each time. Fixed: finished tasks are left out before they are read. (`4e2353138`)
- **Deployed agents / waiting for a reply** — while waiting for a deployed agent's reply, every session the deployment ever had was built once a second to check for a failed turn. Fixed: only the session holding that turn is read. (`4e2353138`)
- **Inbox / stalls while syncing** — each new item and each sync built every message of a conversation or batch to count and place them, which stalled the app. Fixed: they are counted and checked without building the messages. (`4e2353138`)
- **Sessions / long transcripts** — opening a long session's transcript froze the whole app for several seconds. Fixed: it is read and prepared in the background. (`4e2353138`)
- **Large responses / freeze** — a very large answer, such as a git status with tens of thousands of changed files, held the app for seconds while it was prepared. Fixed: it is prepared far faster. (`4e2353138`)
- **Indexing / freeze on project selection** — selecting a project indexes it, and that run looked up every scanned file and stored row on disk again, other projects' rows included, freezing the app for many seconds. Fixed: those repeat lookups are gone. (`4e2353138`)
