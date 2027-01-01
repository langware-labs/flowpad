---
release: 0.2.301
from: v0.2.300
to: HEAD
source_hash: 144c7a3bc51d468f
---

# Flowpad 0.2.301

*Released Dec 20, 2026*

## New
- **Agent page** — simpler: Build, Deployments and Settings, with one Deploy button. Build has a chat to try the agent on this computer, with its instructions folded above it.
- **Agent updates** — press Update on the agent's page, or on its row in Deployments, to send your changes to the same machine with the same settings.
- **Deploying** — in a git project, Launch and Update commit and push your changes for you, and say so first. `.env` files are never committed, and if the push fails nothing is deployed.
- **Sharing an agent** — one Share window to add people, let anyone with the link view or run the agent, and copy the link.
- **Agent phone number** — an agent's sessions can read its phone number as `AGENT_PHONE`.

## Improved
- **Deploying** — starts on an hourly, small machine, links a new project to Flowpad cloud by itself, and lets you try a failed deploy again.
- **Deploying** — asking the chat to deploy an agent opens the deploy card beside the chat. Nothing starts until you press Launch.
- **Deployments** — each deployment is a row that opens its own page, with its own Settings.
- **Chat and Terminal** — one two-button switch at the bottom of the session, or in the message box in Vibe. New chats open in the one you picked last.
- **Session bar** — the same bar in Chat, Terminal and Vibe: New on the left, Restart beside the name, and Debug in the session menu.
- **Help requests** — a request says whether its diagnosis was not requested, is on its way, is ready or could not run.
- **Tickets** — the "not shown to" line above the team's notes is gone.
- **Assistant** — decides what belongs on a screen before it adds or changes one.
- **Web search** — uses a newer OpenAI model, because OpenAI shuts the old one down in January 2027.

## Fixed
- **Deployments** — changing a cloud deployment's worker, model, permissions, effort or MCP servers now reaches its machine and is kept after an update.
- **Deployments** — a deployment's credentials open on the hub page instead of crashing it.
- **Deployments** — a cloud deployment's runs are read from its machine, and a run that cannot be read says so instead of loading forever.
- **Deployments** — a paused deployment on this computer is no longer shown as needing attention.
- **Deploying** — a project can be deployed without an agent, and the project's only agent is picked for you.
- **Deploying** — a folder that holds only an `.env` file no longer blocks a deploy.
- **Credentials** — after you set a new value you are asked which machines get it, also when the agent was deployed while the page was open.
- **Sharing an agent** — public access cannot be changed before the current access is known, so existing access is not lost.
- **Git** — files with non-English names are committed instead of being reported as missing.
- **Terminal** — a session whose terminal fails to start can be switched to Chat.
- **Help requests** — a request no longer promises a diagnosis that will not come, and the ticket card shows the whole request.
- **Sessions** — a missing sign-in or model is reported as such, not as "not installed", and Codex and Copilot errors are shown.
- **Tasks** — a task being assigned no longer shows the previous assignee as if it was already shared.
- **Secure sharing** — shared secret values update on screen as they arrive.
- **Your own machine** — output in Hebrew and other languages no longer shows broken characters.
- **Languages** — an English table reads left to right when the app is in Hebrew or Arabic.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
