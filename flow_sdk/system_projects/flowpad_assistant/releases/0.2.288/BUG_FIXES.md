---
release: 0.2.288
from: v0.2.287
to: v0.2.288
source_hash: be0f37aa8967d01d
---

# Flowpad 0.2.288 — bug fixes

- **Help desk** — the desk's team email could be any address, which the hub refused. Fixed: it is the account email of someone on the desk's team. (`6548b82cb`, `3a67275a5`)
- **Help desk** — the "sent" marker also covered the empty team side. Fixed: it no longer does. (`3a67275a5`)
- **Help desk** — a refused desk email stopped the desk's agent. Fixed: the email is set after the agent runs, and a refusal leaves the agent running. (`a428ca8ad`)
- **Help desk** — the team agent said it had asked the customer when it had only passed a steer on. Fixed: it says it passed the steer on. (`089e24589`)
