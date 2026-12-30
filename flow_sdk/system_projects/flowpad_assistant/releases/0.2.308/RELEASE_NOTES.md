---
release: 0.2.308
from: v0.2.307
to: HEAD
source_hash: 69cf97869552fd68
---

# Flowpad 0.2.308

*Released Dec 30, 2026*

## New
- **Needs you** — chats, messages, calendar events and tasks that wait for you are shown in one kind of list, one line each. A press opens the item; pointing at it shows its answers, Reply, Later and Dismiss. The number on each icon is the length of its list.
- **Sessions go on after a restart** — a session that a Flowpad restart cut off, and whose tab is still open, continues by itself.
- **App access** — a page Flowpad did not open asks to use it, and you Approve or Reject right in the notice. One table shows who asked and who has access, with Remove access. A yes stays until you remove it, also after a restart.
- **Calendar reminders** — a meeting pops up 15 minutes and 1 minute before it starts, with Join, Snooze and Dismiss. A meeting that is on now is marked, with the time left.
- **Calendar and automations** — the calendar also shows automations that are off, and a new automation can start from a time you pick. An automation can run a skill.
- **Repeating meetings** — Yes, No or Maybe can be for this event or for all events.
- **Stream Inbox** — a new message gets its project and is grouped with the earlier conversation it repeats. Drag rows into and out of groups, or press Ungroup.
- **Tag map** — `/langit map <subject>` reads a subject's documents and proposes tags for them on a screen where you edit, move and approve each one.
- **Slack agents** — connect an agent in one of three ways: the Flow bot, your own bot, or as yourself. You sign in first, so channels and people are picked by name.
- **Ask for help** — it is in the footer too, and works on Flowpad's web pages.
- **Project icon and colour** — a project has its own icon and colour, shown wherever the project is named.
- **Tabs** — the menu's History lists the last 30 tabs you used, closed ones too. Tabs inside a session can be reordered and renamed, and a tab's card names its parent or its child tabs.
- **Image viewer** — zoom, move and fit an image, and copy or download it.
- **Remote control** — each allowed device has a code that opens this machine on a phone.
- **For agents and scripts** — `flow tab icon`, `flow tab color` and `flow process delete`.

## Improved
- **Memory** — a Claude session nobody used for two hours gives its memory back and starts again where it was when you open it or write to it. Terminals, pages and browsers hold much less.
- **Speed** — long terminal sessions, the history list and a project's packages answer faster.
- **Message automations** — they run in the project the message is about, with its skills, and say when they could not do the job. A run can be opened and started again from the message.
- **WhatsApp and Telegram** — reading them through Flowpad no longer marks your messages as read.
- **Connections** — sign-ins and credentials are in one table, and a new Environment tab shows every variable of a project's env files.
- **Menu** — Automations, Tags and Connections moved from the left rail to the profile menu.
- **Messages** — several attachments fold into one chip, a message only you see is marked NOTE, and a conversation's header shows its project and changes it.
- **Shown documents** — the display says when a document was updated and last viewed.
- **Runs** — a run can be resumed from the Runs page.
- **Agents on your own machine** — they are no longer shared from the app. You can still close access given before.
- **Custom message channels** — a channel you wrote yourself has to say whether it keeps messages unread; until it does it is not loaded, and the error says what to add.

## Fixed
- **Links to files** — a file name printed by Claude opens also when the file is in a subfolder, and when its name has a dash.
- **Claude's background sessions** — a conversation moved with the left arrow is followed, and a restart brings back everything said in it.
- **Several windows** — a change to a message or a conversation reaches every open window.
- **Open tasks** — the help button and the My tasks page show the same number.
- **Stream Inbox** — mail deleted while it arrives leaves no empty row, and a person who writes while a conversation is being checked is not dropped from it.
- **Google and Slack accounts** — with several accounts connected, each source and command uses the one you chose.
- **Pages in Flowpad** — a page no longer stays white after it gets access.
- **Automations and callbacks** — their limits hold also when many start at once, and a paused source sends nothing.
- **Mac** — Home and End move the cursor in a text box instead of scrolling the page.
- **Hebrew and Arabic** — dragging the edge of a side panel follows the pointer.
- **Safety** — many checks are stricter: signing in, what a page or a received message may do, and what a project may run before you say yes. An app that came with a project runs its commands only after you allow it.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
