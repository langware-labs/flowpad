---
release: 0.2.288
from: v0.2.287
to: HEAD
source_hash: f980e5f5f3ca97a4
---

# Flowpad 0.2.288

*Released Dec 3, 2026*

## New
- **Help desk email** — customers can email your help desk: an email opens a ticket, and the answer goes back to them by email. The team agent's report is emailed to the team.
- **Help desk address** — the help desk page shows the desk's email address with a copy button, to the customer who added it and to the team in the settings. The address is a team member's account email.
- **Help desk setup** — set up a desk agent inside the Make an agent wizard.
- **Held replies** — when a person is handling a ticket, the agent's reply is not sent. It goes to the team as a draft with a copy button.

## Improved
- **Help desk** — tagging a team agent on this machine wakes it right away, and new conversation messages reach the desk at once. A draft never calls the agent.

## Fixed
- The team agent no longer says it asked the customer when it only passed your note on.
- If the desk's email can't be set, the desk's agent keeps running.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
