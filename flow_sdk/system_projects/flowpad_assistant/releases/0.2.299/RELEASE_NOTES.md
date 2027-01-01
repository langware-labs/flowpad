---
release: 0.2.299
from: v0.2.298
to: HEAD
source_hash: 168a4376f39cc4d7
---

# Flowpad 0.2.299

*Released Dec 16, 2026*

## New
- **My tasks** — the help button's lists now open as a full page, with who opened each task, its owner, status and age. Change the owner or status right in the list.
- **Task recap** — press Recap on a task, or on several at once, for one line on where it stands and up to three suggested updates. One click can send a message, hand the task over and set its status. You can edit an update first, and Undo puts the owner and status back.
- **Inbox** — block a sender you don't trust, from the inbox row or the contact card. Conversations where only blocked contacts wrote are no longer listed or counted as unread.
- **Needs you menu** — a Recent button lists your last 5 sessions, newest first, from every project.
- **Help from a shared machine** — a machine signed in with its own login can open a ticket at its configured help desk, from the help dialog or with `flow conversation ask-for-help`. It sends only the machine's ID, provider and size, never its screen, session or logs.

## Improved
- **Models** — on a worker's own sign-in, the default is now the model that worker chooses itself. Pick a size or a model to override it, or run `flow llm size na` to go back to the default. The model picker and session info show the model in use when it is known.
- **Help button** — its tabs are now "Needs you" and "Open tasks" (waiting on someone else), and a request is only ever in one of them.
- **Terminal and Chat** — on a session's own tab, the switch is now one bigger button in the left rail. In Vibe it stays where it was.
- **Vibe** — the chat pane can be dragged up to 75% wide.
- **Vibe** — a Vibe tab shows its agent's or app's own icon, or the Vibe icon when there is none.
- **Vibe** — entering or leaving Vibe cross-fades between the two screens.

## Fixed
- **Connection** — "Flowpad isn't running" no longer blinks while Flowpad is running. It shows only when the connection is really down.
- **Projects** — a session that runs in a temp folder no longer adds that folder to your projects.
- **Tasks** — a person's task now follows its conversation: it waits for the other side after the owner writes, and comes back to the owner when someone else answers.
- **Tasks** — a task you gave yourself is listed as your own, even when it is also on the hub.
- **Tabs** — closing the tab on screen with `flow tab close` or from another window takes you to the next tab.
- **Tabs** — closing a session of a Vibe-only agent takes you to the next open tab instead of always going Home.
- **Tabs** — a tab from another project is marked with a green line, so it no longer looks selected.
- **Vibe** — quick prompts and the session's side panels are back beside the terminal.
- **Models** — switching to another worker no longer carries over the previous worker's model, and resuming a session keeps the model you changed to inside it.
- **Hub sync** — an item deleted inside a shared item on the hub is now removed on your machine too.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
