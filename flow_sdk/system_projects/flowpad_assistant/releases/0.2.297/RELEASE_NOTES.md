---
release: 0.2.297
from: v0.2.296
to: HEAD
source_hash: 003772cc72b5b08f
---

# Flowpad 0.2.297

*Released Dec 14, 2026*

## New
- **Conversations** — add an agent to a conversation by picking one of its deployments, from New conversation, the contacts book or the agent page. The list shows the deployments you're allowed to use, including your own.
- **Needs you** — reply to an item right in the popover: click the pencil at the end of its actions line, type, and Send.
- **Agent deployments** — the new-deployment dialog lets you choose who can use the agent, set each environment value in a table, point a value at a vault (or add a vault from the dialog), and use a cloud key made by the hub with a Renew button.
- **Deploy to your own machine** — pick a machine that's already connected, install what it's missing (including git) with "Install it there", copy the exact install command when it refuses, choose a token allocation, and deploy to or remove your machines from one list.
- **Agent page** — Summary lists each cloud deployment with its state and a New conversation button. The IDE tab shows the title, status and needed connections in three cards.
- **CLI** — `flow agent deploy` takes `--machine-size` and `--value`, and the new `flow agent deployments <agent>` lists an agent's deployments.

## Improved
- **CLI** — `flow connect` warns when it runs as root, because Claude Code won't run agents as root.
- **Agent builder** — reuses a connection you already have before asking for a token, and no longer writes where results should be sent into the agent's prompt.

## Fixed
- **Chat** — text you type in angle brackets, like `<API KEY>`, now shows as typed instead of disappearing.
- **Tickets** — an open ticket no longer slows down switching tabs.
- **Agent deployments** — redeploying from the CLI, or to a second environment, no longer creates a second deployment that blocks conversations with the agent.
- **Agent deployments** — a deploy no longer fails with a false conflict after the agent's folder has run its own script.
- **Deployed agents** — an agent with many conversations keeps answering instead of going quiet.
- **Agents** — the agent screen no longer erases its project's name.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
