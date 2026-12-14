---
release: 0.2.294
from: v0.2.293
to: HEAD
source_hash: d785281f74786bc0
---

# Flowpad 0.2.294 — bug fixes

- **Pending questions** — a question from an earlier session stayed pending in the next one. Fixed. (`0e17aeb63`)
- **Session id** — when Claude moved a session to a new id, its process lost track of it. Fixed. (`8f5d789e9`)
- **Shown pages** — a page's tab dropped the session's key, so its form did not reach the session. Fixed. (`795c9907f`)
- **Help request card** — the diagnosis vanished when the message body landed. Fixed. (`7e31128ee`)
- **Help desk** — a team member's opening turn used up the agent's one answer to the customer. Fixed. (`d6438797d`)
- **Sender lookup** — a sender stored in two rows raised an error. Fixed: found. (`d22c430c8`)
