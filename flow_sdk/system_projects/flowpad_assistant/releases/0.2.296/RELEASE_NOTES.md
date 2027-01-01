---
release: 0.2.296
from: v0.2.295
to: HEAD
source_hash: af074ff6e2f460a7
---

# Flowpad 0.2.296

*Released Dec 14, 2026*

## New
- **Billing & keys** — an organization can now run on an existing LLM endpoint you're allowed to use, with no API key to enter: pick "LLM endpoint" in the provider list.

## Fixed
- **Agents** — opening an agent that hasn't been published yet no longer fails with an "Unknown action" error.
- **Automations** — the automations overview loads on Windows again when a rule has an end date.
- **Vibe chat** — the first message of a new chat started with "+ New" while the previous reply was still streaming now shows up in the conversation.
- **Languages** — the "active asset" note added to your message is now in Hebrew or Arabic when the app is.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
