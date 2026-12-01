---
id: 5c8d25bd-741e-4206-bafc-c07b79b7b0dd
---
# `terminalConfig.ts` must remain free of `@sdk` runtime imports

## Rule
`ui/src/components/terminal/interactive-terminal/terminalConfig.ts` must only import zero-dependency leaf modules (such as `@src/lib/rtl`) and type-only imports. Never import runtime modules that transitively pull in `@sdk` (`ts_sdk`).

## Why
Playwright's self-contained browser-render specs (`ui/tests/browser_render/xterm-rtl.spec.ts`) import `terminalConfig.ts` directly under Playwright's Babel TypeScript transformer, which cannot parse TypeScript `declare` class fields in `ts_sdk` (`claude-session.ts:86`). Importing `HAS_RTL`/`RTL` from `@src/lib/link-matches` pulled in `@src/lib/link-kind` -> `@sdk` -> `claude-session.ts`, breaking all 6 browser-render RTL tests with a `SyntaxError`.

## Guarded by
- `ui/tests/browser_render/xterm-rtl.spec.ts`
- `ui/tests/unit/terminal-links.test.ts`
