---
release: 0.2.290
from: v0.2.289
to: v0.2.290
source_hash: f9acabd657b8b876
---

# Flowpad 0.2.290 — bug fixes

- **Terminals** — typing froze for 1–3 s at times behind other server work. Fixed: keystrokes read no database row and the docs walk runs off the loop. (`50a551bd4`)
- **Data sources** — one transient failure parked a source on "access denied" for good. Fixed: passing failures retry on the next pass. (`eb1b57ddc`)
- **Needs you** — opening a reviewed session put it back in Needs you. Fixed: only a timestamped row newer than the worker start counts as a new turn. (`df57ad46c`)
- **Session status** — when macOS stopped delivering file events, a session's status froze (a plan stayed "Plan to approve" for 12 minutes). Fixed: status follows transcript scans. (`02be89b1d`)
- **Workers** — a background recap spent a stored OpenRouter key; when refused, the key was latched as rejected and every later Claude launch was refused. Fixed: recap runs only on Claude's own sign-in. (`db00efb92`)
- **Costs** — OpenCode reasoning and cached-read tokens cost nothing, and Gemini 4 Neon/Carbon sessions were priced at GLM rates. Fixed: they are billed at their own rates. (`a5d6ff493`, `90cd1777b`)
- **OpenCode** — a step in flight read as initializing, the headless prompt was quoted on the command line, and a cold terminal launch dropped its prompt. Fixed: all three. (`7c77de447`)
