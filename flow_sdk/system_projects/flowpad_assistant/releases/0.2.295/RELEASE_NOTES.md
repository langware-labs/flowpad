---
release: 0.2.295
from: v0.2.294
to: HEAD
source_hash: 2aaec963e5b8b9d7
---

# Flowpad 0.2.295

*Released Dec 14, 2026*

## New
- **Sharing agents** — the Share dialog lists who an agent is shared with, and the owner can remove each person; a public agent's Launch link is the one link to share.
- **Stream Inbox** — related conversations group under an expandable parent; each channel row has a settings button.
- **Ask for help** — the button also counts your own tasks and the desk tickets you staff.
- **Task participants** — manage a conversation's task participants and assignment from its header.
- **Markdown documents v2** — a new documents experience.
- **Browsers** — link a cloud's login to a browser on this computer, and run the browser setup check for a chosen worker.
- **Vibe mode per tab** — a session tab can be on, off, or auto.

## Improved
- **Speed** — worker history, the system profile page, resource scans and the path picker no longer stall the app; a slow request no longer holds up the next one.
- **Temp folders** — a project in a temp folder no longer slows the server, and a dead one is removed at startup.
- **Codex sessions** — read as waiting, failed or finished from what the transcript says.
- **Image editor** — an Exit edit mode button returns to the image view.

## Fixed
- `flow task status` finds a task opened with a message.
- A project name with spaces no longer reads as taken on a fresh computer.
- A received task keeps its description when saved.
- A link under the cursor in a message no longer detaches while it re-renders.
- Instances stay on their own hub across a reset or relaunch.
