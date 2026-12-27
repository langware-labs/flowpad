---
release: 0.2.303
from: v0.2.302
to: HEAD
source_hash: a8971d9f8e66c419
---

# Flowpad 0.2.303

*Released Dec 27, 2026*

## New
- **Calendar** — see your days and weeks by the hour, from Google Calendar and Flowpad's own events; create and move events, invite people, and answer invitations with Yes, No or Maybe. Automation runs show there too.
- **Word, Excel and PowerPoint** — open, edit and save these files in Flowpad, with comments in Word and PowerPoint.
- **Plugins** — turn a project into a plugin, test it and release it; others install it from its page.
- **Statements and tags** — documents with statements have their own look, statements can list allowed exceptions, and typing # in a document adds a tag. Browse everything by tag, on a map or by block.
- **Publish and share an agent** — publish it on one shared machine or a private one for each person, then share it by name, email, public link or access code.
- **Automations from a message** — "Automate messages like this" starts one from the inbox, with a helper beside the form. A new Archive step takes a conversation out of the inbox.
- **New conversation on any channel** — start one by email, Slack, WhatsApp and more, choosing the person first. WhatsApp Web sends text and files.
- **Email** — To and Cc in email conversations; add and remove people as you reply.
- **Secret manager in the footer** — see whether your vault is open, and lock or unlock it. Google Secret Manager works with one sign-in.
- **A browser for each session** — give a session a tab, switch it or take it back, and create, rename or delete Flowpad's own browsers.
- **Connections** — connect several accounts of one service, and Gmail, Drive and Calendar separately.
- **Page permissions** — a page built in Flowpad asks before it uses your data.
- **MCP servers** — take their keys from the project's credentials; `flow mcp list` and `flow mcp check` show their state.
- **Needs you** — "Remind me" brings a session back later.
- **Icons and colours** — choose them for tabs and quick prompts.
- **Contacts** — every name opens its card, agent, team or group, and a group can be made from a channel conversation.
- **Markdown sync** — sync one package at a time, preview first, and delete a source.
- **Phone layouts** — can be turned on for small screens.

## Improved
- **Voice calls** — run on OpenAI GPT-Live.
- **Needs you** — a Dismiss button, and a list that uses the whole window; looking at a session clears it only when its goal is complete.
- **Closing a tab** — asks only when work is running: Cancel, Terminate or Hide.
- **Help desk** — a ticket toolbar and status, a switch for the assistant, and how many days a customer has been waiting for you.
- **Session header** — one button each for messages, tasks, related sessions and callbacks, and a card to run, pause or delete its automation.
- **My tasks** — recaps are kept and show their age, and a column shows each task's session.
- **Sharing** — the people list offers teams and agents. Sharing something into a conversation no longer adds people to its project.
- **Packages** — local packages say when they are behind and update on a click.
- **Speed** — documents, plans, tabs, chats and the inbox open faster, with fewer freezes on computers with many projects.

## Fixed
- **Sessions** — a restart no longer deletes old sessions that saved files.
- **My tasks** — choosing a status no longer erases the task's description.
- **Archive** — "Delete all archived" no longer deletes chats that came back to the inbox, and archived chats stay archived.
- **Documents** — opening one no longer rewrites it, and the last edit is saved when you leave.
- **Slack, Teams and email** — messages are no longer missed when many arrive at once.
- **Replies** — an email reply keeps everybody on it, and a Slack reply through Claude goes to the channel.
- **WhatsApp Web** — photos are saved, and the channel no longer stops with "account changed".
- **Help desk** — the assistant steps back when a person takes the ticket.
- **Phone lines** — an agent calls only the people you allow.
- **Codex** — reopened and forked sessions no longer crash.
- **Vibe** — tabs and layout are kept across restarts, and a session opens where you left it.
- **Connections** — Slack, GitHub and Google ask for every permission they need, and a refused sign-in offers Reconnect.
- **Secrets** — declaring a credential again no longer loses where its values are kept.
- **Windows** — Flowpad opens again when an update does not install.
- **"database is locked"** — errors from opening tabs and ending sessions are gone.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)

## Upgrade notes
- **Message channels you wrote yourself** — from this version a channel must state what it can do. On the first start after the upgrade Flowpad writes this into the channels in your projects, from what their code already does, so they go on working as before. You may see this change in those projects' files.
- **Documents with statements** — are marked once at the first start, so they show as Statements. No file is changed.
- **Older credential files** — are refused until you press Rewrite on the Credentials page, or run `flow credentials rewrite <name>`.
- **Google** — signs in only through Flowpad; a `GOOGLE_CLIENT_ID` of your own is ignored. Some Google connections will ask you to reconnect.
