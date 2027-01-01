---
release: 0.2.298
from: v0.2.297
to: HEAD
source_hash: 9f040590f87813b9
---

# Flowpad 0.2.298

*Released Dec 15, 2026*

## New
- **Subagents** — when an agent launches subagents, each one gets its own row under the chat, in Vibe and Standard: its name, whether it is running, done or stopped, when it started and its latest words. Click a row to see only that subagent's output, and remove a finished one with the X. The list lasts for the whole session and works with Claude, Codex, Copilot, OpenCode and DeepAgents.

## Fixed
- **Chat** — a Claude subagent's steps no longer show in the main chat as if the main agent took them. The main chat shows a single "Launched subagent" row instead.
- **Launch card** — after you press Trust, Finish setup or Allow, the open terminal switches to the restarted session instead of showing Claude's old prompt until you reload the page.
- **Launch card** — Claude's "Make auto mode your default permission mode?" question no longer leaves a session stuck before it starts. The card asks you, with a Keep full access button.
- **Launch card** — Allow now keeps Claude Code's bypass-permissions warning from coming back.
- **Launch card** — when Flowpad runs Claude with its own Claude folder, your answers now reach the settings Claude actually reads, so the same prompt no longer comes back.
- **Launch card** — answering a prompt keeps a symlinked Claude settings file (for example from a dotfiles repo) as a symlink.
- **Worktrees** — resuming or forking a Claude session with Open in Worktree checks trust on the folder the session really opens in.
- **Windows** — the backend no longer climbs to many gigabytes of memory while it keeps track of a session's processes.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
