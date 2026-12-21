---
id: f61003c7-18e0-4810-98cb-8a23448935f6
title: Warm return shell stability
tags:
- breadcrumb.test.warm_return_shell_stability.rules
description: Returning from Home to a warm micro-app keeps the shell mounted, reveals
  the parked iframe without a 200ms fade, and never resets PrimaryContentProvider
  for latched chrome or lazy-asset consumers
---
# Warm return shell stability

> Ground truth. Proven by RCA on 2026-12-21 (`S2 dev-ok`). Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.warm_return_shell_stability.rules
sites:
  - rel_path: "ui/tests/unit/warm-return-shell-stability.test.tsx"
    line: 10
    note: "FAILING? Read breadcrumb.test.warm_return_shell_stability.rules before editing PrimaryContentProvider, PersistentIframe, router.tsx, or TopBar chrome subscriptions"
```

## Expected behavior

Returning from Home (`/`) to an already-warm micro-app (`/dock/app/<micro_app>`) via `history.back()` (`S2 dev-ok`) shows the parked iframe in under 200ms (`WARM_FRAME_MS`) and makes zero backend calls about the app (`micro_app`, `service_endpoint`, `project/load`).

## Internals

- `ui/src/router.tsx`: `/` (`loadHomePage`) and `/dock/*` (`loadAgentApp`) sit under one shared `<AgentLayout>` / `<FlowPage>` route ancestor so Home ↔ Dock navigation never unmounts or remounts the shell, tab strip, or `AppSlot`.
- `ui/src/components/persistent-iframe.tsx` & `ui/src/components/app-pool/AppSlot.tsx`: `SHOWN_CLASS` reveals a warm iframe immediately without `transition-[opacity,visibility] duration-200`, and `AppSlot` calls `repositionActiveFrames()` synchronously in `useLayoutEffect`.
- `ts_sdk/src/react/primary-content.tsx`, `ui/src/App.tsx`, `ts_sdk/src/react/hooks/useLazyAsset.ts`: `PrimaryContentProvider` keeps a single stable `ContentReadiness` store across navigations, and `useAfterPrimaryContent()` subscribes to its latched `everReady` snapshot so `useLazyAsset` and chrome consumers never drop readiness or trigger a refetch/re-render storm on route changes.
- `ui/src/components/quick-create/QuickCreateNewSection.tsx` & `QuickCreateModal.tsx`: Home mounts only the trigger tiles and lazy-loads `QuickCreateModalHost` on click so leaving Home does not synchronously unmount 15 create-dialog subtrees.
- `ui/src/navigation/useDockNavigation.ts`, `ui/src/components/top-nav-bar/*`: navigation-only chrome uses `useNavigationActions()` (no `useLocation()` subscription), `TopBarActions` keeps `BookmarksStarButton` and `TopBarMoreMenu` mounted across `targetTypeId` transitions, and `useEntityBreadcrumbs` resolves cached entities synchronously in Phase 0.

## Invariants

1. **Never unmount `<AgentLayout>` / `<FlowPage>` across Home ↔ Dock navigations.** `/` and `/dock/*` must stay under the same layout route ancestor.
2. **Never fade in a shown `PersistentIframe` with a 200ms transition.** `SHOWN_CLASS` shows the warm frame immediately.
3. **Never recreate `ContentReadiness` per route or re-render `useAfterPrimaryContent()` consumers after initial paint.** `useLazyAsset` and chrome hooks latch once primary content has painted.
4. **Never raise `WARM_FRAME_MS` or add waits/sleeps.** Keep the warm-return path fast end-to-end.

## Failure modes

- Separate `<AgentLayout>` / `<FlowPage>` branches for `/` and `/dock/*`, per-route `new ContentReadiness()` in `PrimaryContentProvider`, eager mounting of 15 quick-create modals on Home, remounting `TopBarMoreMenu` on `targetTypeId` changes, and a 200ms CSS opacity/visibility transition on `PersistentIframe` combine to push warm return from ~130ms to 787–1676ms (`S2 dev-ok` failure).
