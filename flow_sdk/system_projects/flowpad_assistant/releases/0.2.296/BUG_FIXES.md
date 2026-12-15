---
release: 0.2.296
from: v0.2.295
to: HEAD
source_hash: af074ff6e2f460a7
---

# Flowpad 0.2.296 — bug fixes

- **Agents** — opening an agent in the agent editor that existed only on this desktop (never published to the hub) failed to load its channels: the desktop refused the request with 400 "Unknown action: channels". Fixed: the desktop now answers it — an unpublished agent shows empty channel lists; a published agent that reaches the desktop instead of the hub gets a clear conflict error. No data was changed. (`3a0686b77`)
- **Automations** — on Windows, the automations overview failed to load (server error 500) as soon as any rule had an end time (a reply wait or a repeat with an end date), because the date format used a Linux-only code. Fixed: end dates are formatted the same way on every OS and the overview loads. No data was changed. (`9cad26862`)
- **Vibe chat** — pressing "+ New" while the previous chat's reply was still streaming made the new chat's first message look like it was sent mid-turn: it was queued but never shown in the conversation as the user's message. Fixed: the "sending" state belongs to each chat, so the first prompt of the new chat appears normally. (`bd4d521dc`)
- **Languages** — the "active asset" grounding note that Flowpad prepends to a user's message stayed in English inside Hebrew and Arabic chats, so the stored user message mixed languages. Fixed: the note is localized. (`831032b63`)
