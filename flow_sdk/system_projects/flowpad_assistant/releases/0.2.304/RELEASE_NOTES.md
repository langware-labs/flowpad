---
release: 0.2.304
from: v0.2.303
to: HEAD
source_hash: c025cc5928854394
---

# Flowpad 0.2.304

*Released Dec 27, 2026*

## New
- **Outlook Calendar** — read an Outlook calendar in Flowpad and answer its invitations with Yes, No or Maybe.
- **Pending events** — a button on the Calendar lists today's events that wait for your answer.
- **Ask for an asset** — when a conversation needs something you do not have, one line says so: ask for it, whoever has it gives it with one click, and it is installed for you. Remove takes back only what was added.
- **Conversation apps** — a conversation can need an app; once it is installed, the conversation is shown through it. A channel can bring its own app.
- **Icons** — give any document, channel or app an icon of its own. Icon Builder, a new agent, draws one for you, saves it and puts it on, and every icon picker shows all icon packs.
- **Tags** — a small menu wherever a tag is shown lets you change it, make a new one, or rename it everywhere it is used. A message with no tags can be tagged with one click.
- **One person, everywhere** — a contact's name follows them to every channel, and their card shows all their accounts and your recent conversations with them.
- **Flowpad on a phone** — the phone layout is now on in every phone browser. It shows where you are working and what the agent is doing, and lists your machines in the cloud.
- **Ending a conversation** — an agent can end a conversation, and on a call it hangs up when the caller says goodbye. You have a "Hang up" button too.
- **Full screen** — the display fills the window from a button in its own row.
- **Project search** — type at the top of the project list to find and open any project on your computer.
- **Prompts search** — a quick search at the top of the Prompts panel.

## Improved
- **Tasks** — one "Related" table lists everything a task is linked to, with a filter.
- **Needs you** — Dismiss is also in the session's top bar.
- **Data sources** — a source is read as soon as it is connected, and its setup window closes by itself.
- **A session's browser** — Refresh reads the tab again, and opens it again if it was closed.
- **Statements** — what an agent writes is marked as proposed; only you mark a statement as stated.
- **Your own accounts** — the accounts you connect are shown as you, not as "untrusted".
- **Speed** — datasets, recent sessions, new chats and switching projects are faster on a busy computer.

## Fixed
- **Files with a mistake** — changing a field of an asset whose file has a typo no longer replaces the whole file.
- **Removing a received asset** — files that were already there are kept.
- **Sharing a data source** — it no longer sends your account and addresses along.
- **Shared skills** — a skill published in a shared project no longer arrives as an empty file.
- **Contacts** — one person is no longer kept as several contacts; existing duplicates are joined once, at the first start.
- **Tags** — creating a tag that already exists no longer erases its description and colour.
- **Help desk** — the desk's agent answers customers again after a sign-in was refused for a moment.
- **Codex** — a prompt sent to an idle session is sent, not left in its input box.
- **Channels read in a browser** — they go on reading while the screen is off, and recover after a crash or low memory.
- **Slack through Claude** — replies under older messages are read on busy days too.
- **Tasks** — a task in "Needs you" and My tasks opens the task, not the conversation it came from.
- **Needs you** — a session whose teammates are idle is done, and finished OpenCode chats no longer come back after a restart.
- **Tabs** — a session shown in another project's tabs stays there when clicked.
- **Full screen** — Esc leaves it also after you clicked inside a page or app.
- **Starting Flowpad** — it no longer freezes for several seconds, and "database is locked" errors from schedules are gone.
- **Stopping one Flowpad** — `flow stop` no longer ends another Flowpad on the same computer.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
