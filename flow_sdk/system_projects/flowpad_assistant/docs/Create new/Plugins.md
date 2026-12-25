---
id: c121f202-a4b8-48e4-a5f5-fd5734cb5d02
title: Plugins
---

# Plugins

A **plugin** is what people install in their coding agent to get your skills,
MCP servers, subagents, commands and hooks in one go. You build it in a project,
and Flowpad writes it for each agent: Claude Code, Codex, Copilot, OpenCode and
the others that read the shared format.

Creating one asks for two things: a **name**, and **what goes in**. Everything
the project has that a plugin can hold is already ticked. Your agents, docs and
tests stay in the project and are never released.

## Before you release

The plugin's page shows which agent gets each part, and what an agent leaves
out and why. **Try it** opens a chat that has the plugin as it is right now, so
you can use it before anyone else does. **Checks** lists what stops a release,
such as a key written in a file, and **Fix** takes care of the common ones.

## Releasing

**Release** proposes the next version and the notes from what changed, then
sends the plugin to the places you chose: GitHub, Flowpad, and the public Claude
and Codex directories. The two directories look at a plugin before they show
it, so you tell Flowpad there when it is live.

If a version turns out to be wrong, **Withdraw** gives people the version before
it again as their next update.

## Good to know

- **The parts stay where they are.** The plugin is one file, `plugin.json`, that
  names them. You keep editing your skills as before.
- **A release goes through GitHub.** The project needs a GitHub repository,
  since the agents install from it.
- **A project can make several plugins.** Each one has its own version and its
  own releases.
