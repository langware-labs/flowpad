---
release: 0.2.287
from: v0.2.286
to: HEAD
source_hash: 3c59e3df21d905cf
---

# Flowpad 0.2.287

*Released Dec 3, 2026*

## New
- **Needs you** — the Chats icon shows the sessions waiting on you, with a menu: each one's project, status and time, opening in one click, and Dismiss to take it off the list.
- **Help tasks** — a help request becomes a task that follows its conversation: your reply parks it, theirs brings it back. The help button counts only what waits on you, and an "Open tasks" tab lists the rest.
- **Outlook** — connect an Outlook mailbox as a data source.
- **Mail invites** — answer Yes, No or Maybe to a calendar invite right from the conversation.
- **Secret managers** — a secret manager sets itself up, and a project links to its cloud project.
- **Browsers** — set up a browser of your own by hand, open its setup page in a Flowpad tab, and reset its setup; a failing browser shows an error chip with the whole error.
- **Help desk** — your Stream Inbox lists the help-desk tickets on this machine, and the bulk inbox actions cover them.
- **Hub git** — attach a hub git repository to a message; an attached repo shows its name and copies its clone command.
- **Documents** — drag a block anywhere in a document by its grip; the image annotator has a Rectangle tool.

## Improved
- **Sessions** — a session has one clear status: it says when it waits for you, when it rests with background work running, and why a turn failed.
- **Tabs** — a document keeps one tab whether it is opened by path or by id, and showing a file again reloads its open tab.
- **Speed** — opening a session, reading finished transcripts and polling sources do much less work, and the backend no longer freezes on a list request with no filter.
- **Desktop** — the app tells a really hung window from a busy one before restarting it, and records what it saw when it does.
- **Adding a channel** — the form shows where the channel will be saved, with copy and open-folder.

## Fixed
- A session tab no longer closes under you while its worker winds down.
- Chats from the Stream Inbox reopens the last chat in the mode it was left in.
- A worker that dies, or is killed, ends its turn instead of leaving the session stuck as working.
- A finished session no longer reads "Unknown", and opening it takes it off "Needs you".
- Mail in any character set decodes, including Hebrew subjects; calendar invites with a Windows time zone read right.
- Push and Pull no longer flatten a merge you have not pushed yet.
- Signing in from the command line reaches the backend that is already running, and a sign-in is only sent to the hub that issued it.
- A project shared through its hub repository can be installed again, and an invite shows in the sender's member list.
- Help requests and the inbox's task count no longer change with the active project.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
