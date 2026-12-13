---
id: 9f41b2c8-7a21-4d8e-b310-6e8a4c2d1f90
title: Wiki-tip barrel must not re-export WikiModalRoot
tags:
- breadcrumb.test.wiki_tip_barrel_no_cycle.rules
description: Re-exporting WikiModalRoot from wiki-tip/index.ts creates a 466-module circular import SCC that stalls Vite dev boot by ~14s
---
# Wiki-tip barrel must not re-export WikiModalRoot

> Ground truth. Proven by RCA on 2026-11-28. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.wiki_tip_barrel_no_cycle.rules
sites:
  - rel_path: "ui/tests/unit/wiki-tip-barrel-no-cycle.test.ts"
    line: 32
    note: "FAILING? read this tag's rules before editing — wiki-tip/index.ts must not pull WikiModalRoot or AssetEditorRouter into its runtime import graph"
```

## Expected behavior
`ui/src/components/wiki-tip/index.ts` exports lightweight wiki-tip primitives (`useHighlight`, `useLingeringHighlight`, `openWikiModal`, `WikiLabel`, `WikiButton`, `WikiTip`, `HighlightBeacon`) without pulling in `WikiModalRoot` or `AssetEditorRouter`. `App.tsx` imports `WikiModalRoot` directly from `@src/components/wiki-tip/WikiModalRoot`.

## Internals
- `ui/src/components/wiki-tip/index.ts`: omits `WikiModalRoot` re-export; no caller in `ui/src` imports `WikiModalRoot` from the barrel.
- `ui/src/App.tsx`: mounts `WikiModalRoot` via direct import `@src/components/wiki-tip/WikiModalRoot`.

## Invariants
1. `ui/src/components/wiki-tip/index.ts` must never transitively import `WikiModalRoot.tsx` or `AssetEditorRouter.tsx` at runtime.
2. Keeping `WikiModalRoot` out of the barrel breaks the 466-module circular SCC through `EntityIcon -> NotificationOutlet -> notify -> NavigationActions -> useDockNavigation -> view-mode-context`, cutting Chromium `ModuleMap::DispatchFinishedNotificationAsync` count from ~1.23M to ~546k and initial Vite dev page load from ~28s to ~14s.

## Failure modes
- **Re-exporting `WikiModalRoot` from `wiki-tip/index.ts`**: Re-forms the 466-module circular import SCC, causing ~14s of extra Blink `ModuleMap` notification overhead under Vite dev and triggering 15s `expect(...).toBeVisible()` timeouts across Playwright manual regression suites.
