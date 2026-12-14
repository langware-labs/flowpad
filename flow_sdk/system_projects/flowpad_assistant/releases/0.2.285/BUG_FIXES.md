---
release: 0.2.285
from: v0.2.284
to: v0.2.285
source_hash: 5eb85305262e99ed
---

# Flowpad 0.2.285 — bug fixes

- **Markdown editor** — editing inside a list crashed the editor. Fixed: list editing works. (`89ed529a3`)
- **Help desk** — re-running setup for a desk agent that existed here but was not running crashed the setup; a message placed by another owner was moved; a teammate on a Flowpad-conversation channel wrote as the channel; the editor's direction buttons did not redraw the paragraph. Fixed: the agent is started again, the message stays put, the teammate writes as themselves, the paragraph redraws. (`79e20c890`)
- **Help desk** — steers queued on the hub could be missed and a ticket could be answered more than once. Fixed: every agent pulls its steer queue from the hub and a ticket is answered once. (`26e96311b`)
- **Help desk** — a turn's closing text was sent even when the agent had already written to the conversation, so the customer got a duplicate reply message. Fixed: one reply per turn. (`6181c59f4`)
