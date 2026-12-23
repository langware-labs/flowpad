---
id: 53c7570c-1206-4055-b2ff-127325785d17
title: Tab strip external-close fallback during in-flight navigation
tags:
- breadcrumb.test.tab_strip_pending_nav.rules
description: UnifiedTabStrip external-close fallback must not call navigateAfterClose
  while a navigation away from the disappearing tab is already in flight
---
# Tab strip external-close fallback during in-flight navigation

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.tab_strip_pending_nav.rules
sites:
  - rel_path: "ui/tests/unit/tab-strip-external-close-pending-nav.test.tsx"
    line: 140
    note: "FAILING? read this tag's rules before editing"
```

## Expected behavior

When the active tab disappears from `TabManager` because a caller intentionally navigated away and closed the old tab (for example `NavigationActions.enterVibeWithDoc` moving a standalone document into a Vibe workspace via `openDocInChat` + `tabManager.close(own.id)`), the in-flight navigation to the new destination must commit untouched.

When the active tab disappears from `TabManager` with **no** navigation away in flight (an external close such as `flow tab close` or another window), `UnifiedTabStrip` still calls `navigateAfterClose([])` (`landAfterClose`) to land on the next surviving tab.

## Internals

- `ui/src/navigation/NavigationActions.ts`: `commitBrowserNavigation` synchronously stamps `pendingDockNavigation` before invoking React Router's `navigate(routerUrl)`. `NavigationActions.pendingDock` exposes that in-flight destination (after `clearCommittedPendingNavigation()`), returning `null` when idle.
- `ui/src/navigation/NavigationActions.ts`: `enterVibeWithDoc` calls `openDocInChat(asset, processId, projectId)` (which creates the Vibe host tab and calls `openDock(hostedAssetDock)`) and immediately calls `tabManager.close(own.id)` while `loadAgentApp` is still running.
- `ui/src/pages/flow-page/content-panel/unified-tab-strip.tsx`: a store emission from `tabManager.close(own.id)` can render `UnifiedTabStrip` while `useNavigation()` (`pendingActiveKey`) is still `idle`/`null` and `urlActiveKey` still names the old tab: the router's `loading` state is delivered a frame late (`skipSubFrameLoading`, `ui/src/navigation/skip-sub-frame-loading.ts`), and not at all for a loader that settles first. (When this was proven the router also committed inside `React.startTransition`; `ui/src/main.tsx` turns that off with `unstable_useTransitions={false}`.)
- The external-close `useEffect` (`shownBefore` in `unified-tab-strip.tsx`) checks both `pendingActiveKey` (React Router's pending target) and `navigation.pendingDock` (NavigationActions' synchronous pending target) before calling `navigateAfterClose([])`.

## Invariants

1. `UnifiedTabStrip`'s external-close `useEffect` never calls `navigateAfterClose([])` when an in-flight navigation (`pendingActiveKey` or `navigation.pendingDock`) is already heading to a destination whose `tabHash` differs from `prev`.
2. Genuine external closes while idle (`pendingActiveKey === null` and `navigation.pendingDock === null`) continue to call `navigateAfterClose([])` and land on the surviving tab.
3. Checking `navigation.pendingDock` (instead of `navigation.here`) returns `null` when no navigation is in flight, avoiding false suppression when `window.location` diverges from router state (e.g. `MemoryRouter`) or when `navigation` is a partial test double.

## Failure modes

- Checking only `urlActiveKey` (or only `useNavigation().location` / `pendingActiveKey`): `tabManager.close(own.id)` completes while `loadAgentApp` is in flight and the router has not yet delivered `navigation.location`, so `shownBefore` sees `prev === urlActiveKey` disappear from `allTabs` and calls `navigateAfterClose([])`. `landAfterClose` picks the Vibe host tab (`/dock/vibe/agentic_process-<id>`) and supersedes the hosted-document navigation (`/dock/project/<P>/process/agentic_process-<id>/display/editor/markdown/typeid/markdown-<doc>?viewMode=vibe`), failing `VW-17/VW-18`.
