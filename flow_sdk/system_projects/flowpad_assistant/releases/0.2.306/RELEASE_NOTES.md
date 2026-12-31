---
release: 0.2.306
from: v0.2.305
to: HEAD
source_hash: 3253e1a412c1e00b
---

# Flowpad 0.2.306

*Released Dec 28, 2026*

## New
- **Terms of Use** — the desktop app asks you to accept the Terms of Use, the License Agreement and the Privacy Policy before it starts, and asks again only when a newer version of one is published. Declining closes the app.

## Improved
- **Speed on Windows** — the project list loads faster when you have many projects, and Flowpad no longer stalls while it checks what your running agents have started.
- **System profile** — opening it again while it is still loading no longer slows down the rest of Flowpad.
- **Live sessions** — an approval should reach the other person sooner, because an open conversation no longer reloads all its messages each time one arrives.
- **QA results** — a test round can now keep how long its agents worked.

## Fixed
- **Session names** — a new Claude chat gets the title Claude gives it, instead of keeping your first message as its name.
- **Conversations** — a message you wrote in the browser or on another computer shows up at once in a conversation you have open.
- **Closing tabs** — a refresh right after "Close all" no longer brings a closed tab back.
- **Vibe** — opening a session for the first time shows what its agent last showed, a click on a project link opens the project, and "Open in Vibe" from the floating assistant opens the file inside Vibe.
- **Factory reset** — your calendar, the Tasks channel and the built-in tags are there right after a reset, without a restart.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
