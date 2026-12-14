---
id: 67021767-86d7-4cb6-9e17-212d163d5950
title: 'Agent channels: the desktop answers an unpublished agent'
tags:
- breadcrumb.test.agent_channels.rules
description: agent/<id>/channels is the hub's for a published agent and the desktop's
  own declared action for one only this desktop holds (every list empty) — an undeclared
  action on a local row is a 400, never the agent row.
---

# Agent channels: the desktop answers an unpublished agent

> Ground truth. Proven by RCA on 2026-12-14 (FLOWPAD-2415), toggled both directions on the real agent editor page.
> Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.agent_channels.rules
sites:
  - rel_path: tests/unit/agent/test_agent_channels_action.py
    line: 63
    note: 'FAILING? a 400 ''Unknown action: channels'' means Agent lost its channels action - read this tag''s rules, never route it to the hub'
proven: 2026-12-14 · FLOWPAD-2415
statements:
  - text: An agent this desktop holds and the hub does not is answered by the desktop's own `channels` action, never by the hub.
    about:
      - flow_sdk/builtin/agent.py:1100
      - flow_sdk/server/routes/_hub_reflect.py:302
  - text: An unpublished agent's `channels` is a 200 with `deployments`, `people`, `webhooks` and `connections` all empty.
    about:
      - flow_sdk/builtin/agent.py:1100
  - text: A published agent is proxied to the hub whenever the desktop is signed in; the desktop answers it only when the hub can't be asked, with a 409.
    about:
      - flow_sdk/server/routes/_hub_reflect.py:300
      - flow_sdk/builtin/asset_publishing.py:187
  - text: An undeclared action on a row the desktop answers is a 400 `Unknown action`, never the bare entity.
    about:
      - flow_sdk/server/routes/graph.py:162
  - text: The test runs on a signed-in desktop; signed out, every request stays local and routing is not tested.
    about:
      - tests/unit/agent/test_agent_channels_action.py
```

## Expected behavior

The agent editor asks every agent it opens what it is wired to: `Agent.channels()`
(`ts_sdk/src/entities/agent.ts:799`) sends `GET agent/<id>/channels` with `Hub-Reflect`.

- A **published** agent is answered by the hub: its deployments, people, webhooks and connections.
- An agent **only this desktop holds** (never published) is wired to nothing on the hub, so the desktop answers
  200 with all four lists empty.

Neither case is ever a 400.

## Internals

- **Who answers.** `_hub_reflect.decide` (`flow_sdk/server/routes/_hub_reflect.py:253`) proxies a request with an id
  to the hub unless the row is here and not `remote` (`:300`–`:302`). Publishing sets `entity.remote = True`
  (`flow_sdk/builtin/asset_publishing.py:187`), so a published agent reaches the hub and an unpublished one stays
  on the desktop.
- **What the desktop does with it.** `graph.handle_request` (`flow_sdk/server/routes/graph.py:162`) refuses a path
  segment that is not a declared action with `400 Unknown action: <segment>`. Before 0.2.294 that segment fell back
  to the GET's implicit action and returned the agent row with a 200 — which `Agent.channels()` relied on.
- **The answer.** `Agent.channels_action` (`flow_sdk/builtin/agent.py:1100`, `@action.get(action_name="channels")`)
  returns the four empty lists for a non-`remote` agent, and a 409 for a `remote` one: that only happens when the
  hub can't be asked (signed out), and "no channels" would be false.
- **The UI hides the failure.** `useAgentChannels` (`ui/src/components/agent-resources/AgentWebhooksSection.tsx:15`)
  catches any error into empty lists, so a 400 here is visible only in the network log.

## Invariants

1. Every action the UI calls on a row the desktop may answer must be declared on the desktop entity: the graph route
   no longer turns an unknown action into the bare entity.
2. Declaring `channels` on the desktop does not shadow the hub: `decide` proxies a `remote` agent before
   `handle_request` runs.
3. The test must run on a **signed-in** desktop (`hub_login.is_logged_in` → true). Signed out, every request stays
   local and a test of the published-agent path proves nothing about routing.

## Failure modes

- **400 `Unknown action: channels` on an unpublished agent** — `Agent.channels_action` was removed or renamed. Do not
  "fix" it by routing the request to the hub: the hub does not hold that agent.
- **A published agent shows no channels while signed in** — `decide` stopped proxying `remote` rows, or the publish
  path stopped setting `remote`.
- **Empty channels for a published agent while signed out** — the desktop action answered a `remote` agent with
  empty lists instead of the 409.
