---
id: 061c01ad-2c3f-49c4-b14d-de3956b092a5
name: recapit
description: >-
  A fast recap of a session: one short line with the decision it waits on, and up to three
  suggested next steps, each a label of three words at most with a one-line
  description. Written by a small fast model from the end of the session's
  transcript, so it works for any worker and takes seconds. Use for "recapit",
  "recap this session", "where are we", "what's the status", "what should I do
  next", or to recap another session by its process id. NOT for a deep review
  of what went wrong in a session (transcript-analyzer, session_analysis).
tags: ''
version: 1
---

# recapit — where a session stands, and what next

One command does the work. Do not read the transcript yourself and do not write
the recap yourself: the command reads the end of the transcript and a small fast
model writes the recap.

```bash
flow process recap                    # this session
flow process recap --process <id>     # another session, by its agentic process id
flow process recap --json             # the value, kind session.recap
```

It prints the summary line, then the suggestions:

```
Tests pass — review the PR or run the long tier?
1. Open the PR — read the diff before merging
2. Run long tests — the fast tier passed, the long tier did not run
```

Give the user that output unchanged, and stop. Add nothing to it and act on no
suggestion until the user picks one.

`--json` answers `{"summary": "...", "suggestions": [{"label": "...", "description": "..."}]}`
— at most three suggestions, possibly none.

When the command fails it says why (no transcript yet, or this machine has no
LLM source that can answer). Tell the user that line; do not fall back to
writing a recap of your own.
