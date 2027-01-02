---
id: 6a41681d-a426-4fd2-b20f-23d7a405c495
name: statement-injection-by-tags
description: How a coding agent gets the right project rule at the moment it matters.
  After each step, and when the agent is about to finish, the worker's hook asks a
  local sidecar. It turns what the agent did into tags, finds the statements written
  under them, and hands them over before the agent's next move. Built and proven as
  a side POC on 2026-12-30 and 31, not part of Flowpad.
format: flowchart
session: 20adef1c-5294-47d9-96a1-e15cf02979f7
---
The decision the sidecar makes on every step of every session, for Claude Code, Codex, Copilot and OpenCode alike. The trace monitor covers the way from a step to its tags; the sidecar covers the way from a tag to its statement.
