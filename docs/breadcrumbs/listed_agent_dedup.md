---
title: Listed agents deduplicated against project agents
tags: [breadcrumb.test.listed_agent_dedup.rules]
description: Merging useProjectAgents and useListedAgents must deduplicate by agent.id so a shipped listed agent owned by the viewed project renders once without duplicate React keys.
---
# Listed agents deduplicated against project agents

> Ground truth. Proven by RCA on 2026-12-31. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.listed_agent_dedup.rules
sites:
  - rel_path: "ui/tests/unit/project-agents-strip.test.tsx"
    line: 69
    note: "FAILING? read this tag's rules before editing"
```

## Expected behavior

Any UI surface that displays a project's own agents alongside Flowpad-shipped `listed` agents (`useProjectAgents(project)` + `useListedAgents()`) renders each agent at most once, keeping the project-agent order first and appending only shipped listed agents whose `agent.id` is not already present.

## Internals

- `useProjectAgents(project)` (`ui/src/hooks/use-project-agents.ts`) queries `Agent` entities whose `asset_ref` lies under `<context_root>/agentic-assets/agent/` for each root in `project.context_roots`.
- `useListedAgents()` (`ui/src/hooks/use-project-agents.ts`) queries `Agent` entities with `listed: true` and keeps those with `agent.shipped === true`.
- System projects own shipped assets directly — for example `@flowpad_assistant` has `context_roots` containing `flow_sdk/system_projects/flowpad_assistant`, which owns `agentic-assets/agent/icon-builder/agent.json` (`id: 6e2cc016-43b2-48e7-a788-e3003ee0ef51`, `listed: true`, `shipped: true`). When viewing `@flowpad_assistant`, BOTH hooks return `icon-builder`.
- `withListedAgents(own, listed)` (`ui/src/hooks/use-project-agents.ts`) is the single merge helper that deduplicates by `agent.id`. All three merge sites use it:
  - `ProjectAgentsStrip` (`ui/src/components/agents/ProjectAgentsStrip.tsx`)
  - `AppButton` (`ui/src/components/top-nav-bar/AppButton.tsx`)
  - `useHomeTiles` (`ui/src/components/home-tiles/HomeTiles.tsx`)

## Invariants

- Never concatenate `[...projectAgents, ...listedAgents]` directly; always merge through `withListedAgents(own, listed)` so `agent.id` (and `agent.typeId.toString()`) stays unique across rendered tiles and menu items.
- In launch surfaces capped by `MAX_HOME_AGENTS`, slice `own` first and pass the sliced list into `withListedAgents` so a shipped listed agent appears once whether or not it fell inside the first `MAX_HOME_AGENTS` entries.

## Failure modes

- **Duplicate React key warning / duplicate tile on `/dock/project/@flowpad_assistant`**: `Encountered two children with the same key, 6e2cc016-43b2-48e7-a788-e3003ee0ef51` inside `TileSection ← ProjectAgentsStrip` (or duplicate menu items in `AppButton` / duplicate `HomeTile`s in `HomeTiles`). Caused by an un-deduplicated spread of `useProjectAgents` and `useListedAgents`.
