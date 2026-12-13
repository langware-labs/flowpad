---
release: 0.2.282
from: v0.2.281
to: v0.2.282
source_hash: 00ae7fd396568d1c
---

# Flowpad 0.2.282 — bug fixes

- **Conversation page** — on a machine signed in as an agent Identity (no cloud user) the page drew "Login required" over a conversation the agent can read, or sat on "Loading conversation…". Fixed: the page is gated on any cloud sign-in, a person or an agent; a signed-out person still gets the sign-in prompt. (`07f0b1215`)
