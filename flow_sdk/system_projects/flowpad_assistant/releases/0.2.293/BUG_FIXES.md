---
release: 0.2.293
from: v0.2.292
to: HEAD
source_hash: e57441d437e1a76c
---

# Flowpad 0.2.293 — bug fixes

- **Sign-in card** — when the Claude CLI hit a 401 mid-turn and recovered by renewing its token, the session was still marked signed out and showed a sign-in card after the turn had answered; nothing ever cleared it (data: session status latched as signed out). Fixed: a turn that ends with a normal result marks nothing, and an answered turn clears a stale sign-in failure. (`4cd9680a9`)
- **Message chips** — a long entity chip in a message ran past the message bubble's frame. Fixed: it truncates. (`34d03d6ca`)
- **Preferences** — choosing Preferences from the user menu while on the Cloud page showed hub home instead. Fixed: the Preferences screen opens. (`b2568aeca`)
- **Session status** — Claude 2.1.337 writes an `api-request-route` line after a turn; it was unrecognised, so a finished turn read as unknown and never ended. Fixed: the line is recognised and the turn ends. (`53462222a`)
- **Published agents** — reading an agent published into its project's repo from the cloud wrote the hub's row back onto the local `agent.json`; the hub's copy could be older, so the author's file was rewritten with old values (data: local agent definition reverted). Fixed: a cloud read never overwrites a repo-published definition. (`53462222a`)
- **Published agents** — watching a published agent's file was forwarded to the hub instead of this computer, so live updates of that file did not work. Fixed: watching stays on this computer. (`53462222a`)
- **New conversation** — when the first invitation of a new conversation was refused, this computer kept a local copy of a conversation holding nothing (data: orphan local conversation row), and the hub's refusal was not always surfaced. Fixed: the empty local copy is removed and the refusal is reported as an error. (`53462222a`)
- **New conversation dialog** — the Create button unlocked while the conversation's task was still being saved, so a second click could create it again (data: duplicate conversations/tasks). Fixed: the dialog stays locked for the whole create. (`53462222a`)
- **`flow conversation send`** — sending into a Flowpad conversation that existed only on this computer "succeeded" but nobody ever received it (data: message stored only locally). Fixed: the send is refused with how to start a conversation with the right people; `flow conversation new` likewise fails if nothing was sent. (`53462222a`)
- **Help-desk tickets** — a ticket another staffer had picked up still offered other staff "Pick up". Fixed: it shows as theirs and is taken over from its status button or by replying. (`53462222a`)
- **Help-desk tickets** — in an embedded ticket, a reply folded the customer's request into a thread row. Fixed: the ticket reads top to bottom. (`53462222a`)
- **Closed conversations** — the rule that hides a closed ticket's last event for its owner also hid it in closed conversations that were not help-desk tickets. Fixed: it applies to help-desk tickets only. (`53462222a`)
- **Live sessions** — an unapproved session invitation expired at the session length cap instead of its own validity. Fixed: the invitation carries its validity hours (from the guest's preference) and expires on them. (`53462222a`)
- **Agent replies** — when a deployed agent's worker could not start, the person on the channel was never told the agent was unavailable (failed sessions were skipped), and an outage could be announced more than once across sessions. Fixed: the person is told once per conversation per outage, with the reason. (`53462222a`)
- **Tools on path** — on a fresh machine, a tool installed into `~/.local/bin` after Flowpad started (when that folder did not exist yet) was found by its install check but not by anything Flowpad launched. Fixed: `~/.local/bin` is always on Flowpad's path. (`53462222a`)
- **Deployments** — a deployment page that read "not deployed yet" stayed that way after the deployment got its machine. Fixed: it reads again by itself. (`53462222a`)
- **Workspace layout** — opening one of an agent's deployments (or an agent the session pinned) from inside the workspace dropped the chat beside it. Fixed: the chat stays beside. (`53462222a`)
- **Deployed agents** — a cloud machine signed in before its deployment arrived never set up the agent's conversation sources, so the agent could not hear its channels. Fixed: they are set up when the agent's login is present. (`53462222a`)
