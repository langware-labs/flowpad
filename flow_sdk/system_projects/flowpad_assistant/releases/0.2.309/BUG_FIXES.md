---
release: 0.2.309
from: v0.2.308
to: HEAD
source_hash: f32c2e96e1d5b484
---

# Flowpad 0.2.309 — bug fixes

- **Chats need you / a working chat listed as done** — when Claude compacted its context in the middle of a long turn, the summary was taken for the end of the turn: the chat was marked done and listed as needing the user while it was still at work. Fixed: what came before the compaction decides, and an interrupted or failed chat keeps its status and error text. (`44f5a4b7f`)
- **Needs you / lines moved under the pointer** — the answers of an item opened in a strip under it, so going down the list moved the next line onto a button that sends a prompt. Fixed: they take the end of the item's own line, once the pointer rests on it. Since: 0.2.308. (`52d84ebfe`, `b7edb84e4`)
- **Forks / opened in the wrong place** — a fork landed after the tab last active in any window or project, not after the session it came from. Fixed. (`52d84ebfe`, `a908848ca`)
- **Search / words with an apostrophe or a comma** — they were read as search syntax and the search failed. Fixed: every word is text. (`605234ba4`)
- **Search / a failed search said "0 results"** — Fixed: it ends with an error that says the search did not run. (`605234ba4`)
- **Search / commands refused without a time window or limit** — Fixed: both are optional. (`605234ba4`)
- **Messages / values only this machine may write** — a message or a bundle from somebody else could still bring some of these fields. Fixed: none is taken from outside. (`36e3a6bc8`)
- **Stream Inbox / an empty row** — mail that another process removed while it was being placed could still leave a blank row. Fixed: the mail is asked for again once its message is written. (`36e3a6bc8`)
- **Page access / an app's own files asked again** — the files of an app made in a folder that already had a yes were asked about again. Fixed: the folder's yes opens them. (`36e3a6bc8`)
- **Related panel / a choice was lost** — with two drafts on screen, hiding a group in one dropped the choice made in the other. Fixed: one choice for all. (`7e6f9f266`)
