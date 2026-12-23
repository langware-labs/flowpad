---
title: "Home and dock routes share one FlowPage mount"
tags: [breadcrumb.test.home_dock_shell.rules]
description: "Home (/) and dock (/dock/:viewType/*) routes share one AgentLayout and FlowPage parent route so navigating between them never unmounts TopNavBar or RuntimeChip."
---
# Home and dock routes share one FlowPage mount

> Ground truth. Proven by RCA on 2026-12-23. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.home_dock_shell.rules
sites:
  - rel_path: "ui/tests/unit/home-dock-shell-mount.test.ts"
    line: 40
    note: "FAILING? read this tag's rules before splitting / and /dock/* across different layout routes"
```

## Expected behavior

Navigating between any dock view (`/dock/:viewType`, `/dock/:viewType/*`) and Home (`/`, `/?homePage=open`) — including after closing all tabs of a project via `landAfterClose` — keeps `AgentLayout`, `FlowPage`, `TopNavBar`, and `RuntimeChip` mounted. Any open popover in `TopNavBar` (such as `[data-testid="top-nav-project-popover"]`) stays open and interactive across the transition.

## Internals

- `ui/src/router.tsx` defines the route tree passed to `createBrowserRouter`.
- `ui/src/pages/flow-page/flow-page.tsx` renders `<TopNavBar />` (which contains `<RuntimeChip />` in `ui/src/components/top-nav-bar/RuntimeChip.tsx`, owning the Radix project-list popover state in `useProjectListMenu`).
- `ui/src/tabs/project-entry.ts` (`landAfterClose`) closes the current project's tabs and navigates from `/dock/shell/<id>` to `/?homePage=open`.
- `ui/src/routes/loaders/home-loader.ts` (`loadHomePage`) runs asynchronously and `FlowPage` lazy-loads `<VibeNewChat />` on `/`, creating a React transition window where the user can open `top-nav-project-popover` before the route commits.
- Static `/dock` redirect leaves (`/dock` index, `/dock/skills`, `/dock/markdown/:id`) stay outside `<FlowPage />` under the same `<AgentLayout />` parent so `/dock/markdown/<invalid>` still renders `<NotFound />` directly.

## Invariants

- The index route (`/`) and the dock view routes (`/dock/:viewType`, `/dock/:viewType/*`) MUST sit under the exact same `<AgentLayout />` and `<FlowPage />` ancestor route nodes in `ui/src/router.tsx`.
- `shouldRevalidateDock` MUST remain attached to the `/dock` route matched by `/dock/:viewType` and `/dock/:viewType/*` so `loadAgentApp` re-runs on every dock URL change.

## Failure modes

- Placing `<Route index element={<FlowPage />} />` directly under `RootLayout` while `/dock/*` mounts `<AgentLayout />` → `<FlowPage />` puts `<FlowPage />` at different route depths. When React commits a `/dock/*` → `/` transition, it unmounts `AgentLayout → FlowPage → TopNavBar → RuntimeChip` and remounts a fresh `RuntimeChip` with `open = false`, detaching `[data-testid="top-nav-project-popover"]` mid-click (`element was detached from the DOM, retrying` in `ui/tests/manual_regression/terminal/interactive_tabs_project_filtering_matrix.md.ts` test 14).
