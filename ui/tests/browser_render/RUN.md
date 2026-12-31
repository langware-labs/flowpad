# ui/tests/browser_render - how to run

**What**: what only a real browser can show: layout (xterm RTL/bidi, terminal link clicks), and what a locked nano-app can reach (`nano-app-locked`). Tier: real Chromium, SELF-CONTAINED: no app, no backend, no dev server; specs mount the production module on a blank page.

## Prerequisites
`cd ui && npm ci && npx playwright install chromium`. Nothing else, no credentials.

## Commands (from `ui/`)
```bash
npx playwright test --config=tests/browser_render/playwright.config.ts
npx playwright test --config=tests/browser_render/playwright.config.ts tests/browser_render/xterm-rtl.spec.ts
npx playwright test --config=tests/browser_render/playwright.config.ts -g "test name"
```

## Env vars
None.

## Pitfalls
- Chromium must be installed; a missing browser fails every spec at launch.
- Fonts/glyph metrics can differ by OS; a geometry failure on an odd host may be environmental.

## Common (all Playwright folders)

- Run from `ui/`. Browser: `npx playwright install chromium` (a cached Chromium is enough). `npx playwright install --with-deps chromium` additionally needs apt/network and passwordless sudo, so it fails in plain sandboxes: skip `--with-deps` if system libs are already present.
- `workers: 1`, `fullyParallel: false`, `retries: 0` everywhere: tests are serial and a failure is real, not retried away.
- Never raise committed timeouts. ADJUSTABLE_TIMEOUT / `ui/tests/adjustableTimeout.ts` (`adjusted()`), if present on your branch, ADDS seconds on slow hosts; a pass under a scaled budget is not a default-budget pass.
- Failure traces: `npx playwright show-trace test-results-runs/<run id>/<dir>/trace.zip` (the run prints the path). Each run has its own folder (`ui/tests/playwrightOutputDir.ts`), kept for a day; `PW_OUTPUT_DIR` names another one, which the run empties when it starts. A new config sets `outputDir: runOutputDir()`.

## Time
Seconds to 2 min. Per-test 20 s, expect 5 s.
