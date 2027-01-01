---
release: 0.2.266
from: v0.2.265
to: v0.2.266
source_hash: 0330e24ef63ae7a5
---

# Flowpad 0.2.266 — bug fixes

- **Network errors** — one unanswered background status poll raised "Cloud Request Failed" and the warning stayed up for 15 hours, because it cleared only when that same call succeeded. Fixed: a rule table decides which failures show, the status poll is silent up to one miss per 5 minutes, and any hub answer ends a "no response" error. (`2999716c5`)
- **IT messages** — a report sent to N machines raised N "new message" notifications and left N unread messages. Fixed: a machine's reply arrives read and raises no notification. (`08a047601`)
- **Prompt requests** — a host that ran a prompt with Run (review before sending) saw nothing under the prompt until the draft went out. Fixed: the answer shows there, marked as not sent yet. (`6e96c81dd`)
- **Git** — Push and Pull failed with "Cannot rebase onto multiple branches" when another fetch (the background fetch, another session, an IDE) ran at the same moment. Fixed: they fetch into the tracking ref and rebase onto it. (`20ca5aad1`)
- **Data sources** — pausing then resuming a working source (e.g. Gmail) parked it in "Setup required" with a warning nothing cleared; after the 0.2.265 guard a paused source could not resume at all. Fixed: resume returns the source to where it stood, checking setup once. Since: 0.2.265 for the cannot-resume half. (`2109fba37`)
- **Phone layout** — on iPhone the keyboard covered dialog sheets and pushed the conversation header off screen, a phone on its side got the desktop layout, the inbox toolbar clipped, and Home clipped both ends. Fixed: the shell follows the visible area, landscape phones get the phone layout, and those screens wrap or scroll. Since: 0.2.265. (`42968dcaf`)
