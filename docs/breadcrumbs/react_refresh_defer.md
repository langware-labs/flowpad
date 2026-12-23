---
id: b01413c0-cf4b-4b0c-a4bb-018017990a44
title: Defer React Refresh __hmr_import until vite:beforeUpdate
tags:
- breadcrumb.test.react_refresh_defer.rules
description: Vite dev server must defer per-module React Refresh __hmr_import self-imports
  until vite:beforeUpdate so page boot does not flood Blink with ~200k ModuleMap notifications.
---
# Defer React Refresh __hmr_import until vite:beforeUpdate

> Ground truth. Proven by RCA on 2026-12-23. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.react_refresh_defer.rules
sites:
  - rel_path: "ui/tests/unit/vite-defer-react-refresh.test.ts"
    line: 118
    note: "FAILING? read this tag's rules before touching React Refresh or vite.config.ts plugins"
```

## Expected behavior

Loading `/dock/vibe/agentic_process-<id>` (and any page served by the Vite dev server) must not trigger ~500 concurrent dynamic self-imports (`RefreshRuntime.__hmr_import(import.meta.url)`) during initial module evaluation. React Fast Refresh HMR must still hot-update `.tsx` modules on edit without a full page reload.

## Internals

- `@vitejs/plugin-react-swc` (`addRefreshWrapper`) appends top-level `RefreshRuntime.__hmr_import(import.meta.url).then(...)` to every `.tsx` module in dev, where `/@react-refresh` (`refresh-runtime.js:667`) defines `export const __hmr_import = (module) => import(/* @vite-ignore */ module)`.
- Evaluating ~500 `.tsx` modules during page boot fires ~500 concurrent `import(import.meta.url)` calls while the ES module graph is still loading, flooding Blink's main thread with ~200,000 `ModuleMap::DispatchFinishedNotificationAsync` tasks (~1.4–1.8s CPU) and pushing `openVibe` (`ui/tests/manual_regression/vibe/_helpers.ts:112`) and reloads past their 5,000ms expect budget.
- React Refresh's `register()` bookkeeping does not affect reconciliation until the first `performReactRefresh()` call, and Vite's HMR client (`vite/dist/client/client.mjs:915`) awaits all `vite:beforeUpdate` listeners before running `hmrClient.queueUpdate(update)`.
- `deferReactRefreshHmrImport()` in `ui/vite-defer-react-refresh.ts` (wired into `ui/vite.config.ts`) transforms `/@react-refresh` (`apply: 'serve'`) so `__hmr_import` queues pending self-imports keyed by pathname on initial boot and flushes only the updated module paths inside `import.meta.hot.on('vite:beforeUpdate', ...)`, awaiting one microtask so `registerExportsForReactRefresh` and `import.meta.hot.accept` finish before `queueUpdate`. Already-hydrated paths (or `?t=` HMR URLs) import immediately so repeat edits hot-update cleanly.

## Invariants

- Initial module evaluation in the Vite dev server must trigger zero eager `RefreshRuntime.__hmr_import` dynamic imports.
- `vite:beforeUpdate` for a module path must flush its deferred `__hmr_import` and resolve its exports before `queueUpdate` runs, without flushing unrelated modules.
- Removing or disabling `deferReactRefreshHmrImport()` in `ui/vite.config.ts` brings back the ~200k `DispatchFinishedNotificationAsync` flood (+~2s on `openVibe`).

## Failure modes

- `openVibe` or `page.reload()` in `ui/tests/manual_regression/vibe/vibe_workspace_matrix.md.ts` (`VW-19/VW-20`, `VW-25/VW-26`) exceeds its 5,000ms visibility budget under Vite dev server because Blink's main thread is saturated by ~200k `DispatchFinishedNotificationAsync` tasks.
- If `@vitejs/plugin-react-swc` changes the `__hmr_import` export line in `refresh-runtime.js`, `patchReactRefreshRuntime` in `ui/vite-defer-react-refresh.ts` will stop matching and `ui/tests/unit/vite-defer-react-refresh.test.ts` will fail immediately.
