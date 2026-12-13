---
release: 0.2.289
from: v0.2.288
to: v0.2.289
source_hash: 8fe4292e7eaa9961
---

# Flowpad 0.2.289 — bug fixes

- **Windows** — every session failed to start with "module 'os' has no attribute 'getsid'". Fixed: Claude starts again. Since: 0.2.287. (`1ff0b69b7`)
- **Workers** — a trigger launched a second worker beside a detached one and both answered. Fixed: a detached worker is ended before any relaunch, and a trigger aimed at one shows as "Missed trigger". (`150c94d89`)
- **Projects** — every dependencies read re-wrote an unchanged folder link and saved the project. Fixed: the context stamp is left out of the comparison. (`90b551324`)
- **Conversations** — unsharing a task's conversation from its context left it linked. Fixed: it unlinks. (`37d5b3a2c`)
- **Navigation** — Back from a conversation of another project landed on project home instead of the terminal. Fixed: it returns to the terminal. (`c667c751e`)
- **Terminals** — every terminal kept 50,000 scrollback lines regardless of the setting, growing memory to gigabytes. Fixed: the setting is used, 10,000 by default. (`4b4636be8`)
- **Backend** — the event loop stalled on: every page recomputing the tab list per change, worker history parsing the whole history file, all heartbeat polls at once holding up saves, a headless run's transcript parse, help requests building every message, the stored login decrypted on every hub call, the browser_context reconcile blocking terminal traffic, and the turn-end sweep building every asset row. Fixed: each runs once, incrementally, off the loop or in one query. (`067b1fc8c`, `ffa72e41e`, `5b07b93ff`, `7ab665d9f`, `4379a9b46`, `138149d97`, `2a62a7400`, `aac1125a2`)
- **Diagnostics** — a machine sleep was logged as a frozen loop. Fixed: it is logged as a wake. (`a84ac7fa6`)
- **forkit** — a fork carried what the root said after listing the issues and its first message could be lost; task notifications counted as prompts. Fixed: every fork starts at the list answer, its first message arrives, and prompts follow the analyzer's rule. (`ebf5507aa`, `c5c13aaae`)
- **Stream Inbox** — in RTL the row actions covered the sender name. Fixed: they sit at the row's end. (`2820cc242`)
- **Browsers** — Open did not bring a managed browser's window to the front on macOS; the integrated browser's setup page was refused (403) inside a Flowpad tab. Fixed: the window is activated by pid, and the page passes the gate. (`f0722902f`, `0857257c3`)
- **Received artifacts** — the HTML preview opened blank the second time. Fixed: it shows the page. (`3015be259`)
