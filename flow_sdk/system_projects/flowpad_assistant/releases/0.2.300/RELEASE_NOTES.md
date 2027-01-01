---
release: 0.2.300
from: v0.2.299
to: HEAD
source_hash: 980cd5a5695160e2
---

# Flowpad 0.2.300

*Released Dec 17, 2026*

## New
- **Agent updates** — updating a deployed agent no longer interrupts it. The new version waits until the agent has been quiet for 10 minutes or its machine goes to sleep; check "Update now" to wait only for the answer being given. Messages that arrive during the update are answered after it.
- **Agent updates** — the machine checks that the agent works before and after an update. If the new version does not work, the previous one is brought back. You get a message saying how it went.
- **Deployment page** — shows the version that runs and the update it is waiting for, with a link to the upgrade history.
- **Publish and update** — when this computer has a newer version than the machine, Update publishes it first. It also tells you when changes are not committed or pushed, or when there is nothing new.
- **Sessions** — ask an agent to open a session and it opens in its own tab, with the prompt already running. Also available as `flow process open`.
- **Tabs** — a tab whose session is on the Needs you list has a blue dot.

## Improved
- **Ask for help** — Diagnose & fix now looks for the root cause before your request is sent, reads the files you attached, and sends the log lines that prove it. It changes nothing on your computer.
- **Tickets** — a ticket shows the last command of its live session and the answer, to everyone on the ticket.
- **Deploying** — asking the chat to deploy an agent opens the agent's page, where you choose the machine and fill in secrets. The chat never asks for a secret.
- **Deploying** — the same agent can be deployed to more than one environment.
- **Deploying** — the checklist shows only what still has to be done.
- **Agent builder** — checks the agent's output against the real data, and its keys' permissions, before it says the agent is done.
- **Speed** — screens load their code when you open them, with a spinner while they load, so the app, Vibe, charts and the agent page open faster.

## Fixed
- **Live sessions** — a live session runs only for the person it was sent to, on the computer where they approved it. Sessions approved before this version are ended when Flowpad starts and need a new approval.
- **Tickets** — opening a link to a ticket no longer picks it up, and a teammate who only looks at a ticket no longer makes it unread or sends a notification.
- **Tickets** — a ticket's messages show right away, even when the hub is slow, and its team side names the person who acted.
- **Tickets** — a session started from a ticket works in that ticket instead of opening a second conversation with the customer. Once a support person has picked up the ticket, the assistant leaves its live session open until they say to end it.
- **Deploying** — deploying an agent again updates its own deployment instead of creating another one. When it has several, you are asked which one.
- **Deployed agents** — ongoing conversations follow the agent's new instructions after an update.
- **Deployed agents** — a schedule reports into the conversation where you asked for it.
- **Desktop** — waking the computer is no longer taken for a freeze. If the window is slow to come back, you are asked whether to wait or restart it.
- **Desktop** — on Windows, reopening Flowpad while an update is waiting installs the update first.
- **Tabs** — a session opened from another session gets its own tab and no longer takes over the first one.
- **Home** — reloading Home keeps you on Home.
- **Terminal** — the same command clicked twice is no longer run twice while the agent is busy, and can be run again a second after it finished.
- **Terminal** — a terminal opened right after start no longer fails with "WebSocket not connected", and Escape closes an image opened from a terminal.
- **Projects** — a project whose name is already taken still refreshes.
- **Files** — after pasting a file, F2 renames that file and not its folder.
- **Preferences** — a setting changed while the app is still loading is kept.
- **Models** — your Flowpad login is sent only to the hub that issued it.
- **Help requests** — emails, your home folder name and full page addresses are removed from the log lines that are sent.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
