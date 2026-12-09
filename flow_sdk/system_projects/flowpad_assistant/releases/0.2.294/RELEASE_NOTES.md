---
release: 0.2.294
from: v0.2.293
to: HEAD
source_hash: d785281f74786bc0
---

# Flowpad 0.2.294

*Released Dec 10, 2026*

## New
- **askit** — a session can ask you a list of questions on one page; an answered question leaves Pending at once.
- **Image editor** — delete versions, download a picture, and open its generation folder.
- **Nano-apps** — a received nano-app opens on arrival, without a Download click.

## Improved
- **Ask for help** — the person gets the task and the conversation as soon as you send, before the diagnosis.
- **Tasks** — a task has one conversation; a task made from a message keeps its own Tasks thread, and only a help request lives in its conversation.
- **Help desk** — a stranger's ticket message is read at once, and a team member's opening turn no longer uses up the agent's answer to the customer.
- **Notifications** — only a message a person wrote notifies you.
- **Remote control** — its settings belong to the instance, not the whole computer.
- **Text inputs** follow the direction of the text you type.

## Fixed
- A question asked in an earlier session is no longer pending in the next one.
- A session Claude moved to a new id is followed by its process.
- A shown page's form still reaches its session.
- A help request's card shows its diagnosis again when the message arrives.
- Needs you lists a session started from a message once it finishes.
