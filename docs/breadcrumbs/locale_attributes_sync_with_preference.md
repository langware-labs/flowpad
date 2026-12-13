---
id: b16205fd-93b9-48c2-9848-8802346fd771
---
# `locale-context`: update `<html lang/dir>` synchronously with locale preference changes

## Rule
1. `activateLocale(code)` and `onPrefLocaleChanged()` in `ui/src/contexts/locale-context.tsx` must call `applyLocaleAttributes(code)` immediately when the active locale changes — before awaiting the async dynamic import of the `.po` message catalog (matching `resolveAndApply`).
2. `loadAndActivate(code)` must deduplicate concurrent dynamic imports of the same locale catalog via an in-flight promise map so `instancePreferences.set()` (which triggers `onPrefLocaleChanged`) and `activateLocale()` do not spawn duplicate parallel catalog imports.

## Why
First-time compilation/import of `src/locales/he/messages.po` (~1.4 MB) can exceed 1 second. Deferring `applyLocaleAttributes(code)` until after `await loadAndActivate(code)` left `document.documentElement.dir` stuck at `'ltr'` (and `lang="en-US"`) even after `getLocale()` had already transitioned to `'he'`, causing both flash of wrong layout direction and timeouts in `vibe-switch-project-locale.test.ts` and `project-context-locale-follows.test.ts`.

## Guarded by
- `ui/tests/react/project-context-locale-follows.test.ts`
- `ui/tests/react/vibe-switch-project-locale.test.ts`
- `ui/tests/react/project-locale-memory.test.ts`
- `ui/tests/react/boot-order-locale-catchup.test.ts`
- `ui/tests/unit/locale-direction-after-bootstrap.test.tsx`
