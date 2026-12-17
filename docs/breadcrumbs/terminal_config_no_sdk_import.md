---
id: 5c8d25bd-741e-4206-bafc-c07b79b7b0dd
---
# `terminalConfig.ts` must remain free of `@sdk` runtime imports

## Rule
`ui/src/components/terminal/interactive-terminal/terminalConfig.ts` must only import zero-dependency leaf modules (such as `@src/lib/rtl`) and type-only imports. Never import runtime modules that transitively pull in `@sdk` (`ts_sdk`).

## Why
Playwright's self-contained browser-render specs (`ui/tests/browser_render/xterm-rtl.spec.ts`) import `terminalConfig.ts` directly in Node under Playwright's Babel TypeScript transformer. Pulling in `@sdk` fails there for two reasons:
1. Playwright's Babel TypeScript loader rejects TypeScript `declare` class fields (originally hit on `claude-session.ts:86`).
2. `@sdk` executes browser-only top-level code (such as `window['client'] = apiClient` in `ts_sdk/src/client.ts` and `Object.defineProperty(window, 'all', ...)` in `ts_sdk/src/utils/globals.ts`), which throws `ReferenceError: window is not defined` in Playwright's Node worker.

Preference-backed helpers such as `terminalScrollback()` live in `ui/src/components/terminal/interactive-terminal/terminalScrollback.ts` so `terminalConfig.ts` stays Node-importable.

## Guarded by
- `ui/tests/browser_render/xterm-rtl.spec.ts`
- `ui/tests/unit/terminal-links.test.ts`
- `ui/tests/unit/terminal-scrollback.test.ts`
