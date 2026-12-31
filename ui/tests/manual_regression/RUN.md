# ui/tests/manual_regression - how to run

**What**: ~187 runbook specs `<name>.md.ts`, each paired with a `<name>.md` runbook, grouped by area (chat, terminal, agentic-process, assets, skills, wiki, vibe...). Tier: live backend + live dev frontend (+ real LLM / real Claude CLI for chat/terminal areas). Two `*.spec.ts` also exist (`graph-workflows/demo-workflows.spec.ts`, `tags/tag-vocabulary.spec.ts`). Some are structural guards (`migration.md.ts`), some may contain no runnable tests (manual harness); see `run_test_instructions.md`.

## Prerequisites
- Backend running and frontend dev server running (`npm run dev` in `ui/`); base URL is `http://localhost:${VITE_PORT:-4097}`.
- `cd ui && npm ci && npx playwright install chromium`.
- Chat/terminal areas: a signed-in, onboarded `claude` CLI and an LLM credential.

## Commands (from `ui/`)
Each area folder has its own `playwright.config.ts` (the root one re-exports `general/playwright.config`; 36 area configs):
```bash
npx playwright test --config=tests/manual_regression/chat/playwright.config.ts
npx playwright test --config=tests/manual_regression/chat/playwright.config.ts tests/manual_regression/chat/chat_input_controls.md.ts
npx playwright test --config=tests/manual_regression/chat/playwright.config.ts -g "test name" --headed
npx playwright test --config=tests/manual_regression/general/playwright.config.ts   # general area
npx playwright test --config=tests/manual_regression/playwright.config.ts tests/manual_regression/migration.md.ts tests/manual_regression/run_test_instructions.md.ts   # root-level runbooks
```

## Env vars
`VITE_PORT` (frontend port), `API_URL` or backend port per area (see each spec).

## Pitfalls
- Always pass `--config` for the area; most configs use `testMatch: '*.md.ts'`, so without it nothing matches or the wrong area runs.
- Areas share backend state: tests are serial; a leftover entity from a failed run can break the next; use a disposable instance.
- Config sets `slowMo: 50` and 60 s per test (15 s expect); real LLM replies may need more: that is a finding.
- "0 tests found" for a file means it is a manual runbook, not a failure of your command.
- The two `*.spec.ts` files (`graph-workflows/demo-workflows.spec.ts`, `tags/tag-vocabulary.spec.ts`) run under their own area's `--config`: those two configs use `testMatch: '*.spec.ts'`.
- The root config re-exports the general one, but its `testDir: '.'` resolves to `manual_regression/` and matches recursively: with no file paths it loads every area's runbooks. Always name the files.

## Common (all Playwright folders)

- Run from `ui/`. Browser: `npx playwright install chromium` (a cached Chromium is enough). `npx playwright install --with-deps chromium` additionally needs apt/network and passwordless sudo, so it fails in plain sandboxes: skip `--with-deps` if system libs are already present.
- `workers: 1`, `fullyParallel: false`, `retries: 0` everywhere: tests are serial and a failure is real, not retried away.
- Never raise committed timeouts. ADJUSTABLE_TIMEOUT / `ui/tests/adjustableTimeout.ts` (`adjusted()`), if present on your branch, ADDS seconds on slow hosts; a pass under a scaled budget is not a default-budget pass.
- Failure traces: `npx playwright show-trace test-results-runs/<run id>/<dir>/trace.zip` (the run prints the path). Each run has its own folder (`ui/tests/playwrightOutputDir.ts`), kept for a day; `PW_OUTPUT_DIR` names another one, which the run empties when it starts. A new config sets `outputDir: runOutputDir()`.

## Time
Per file 0.5-3 min; a full area 10-40 min.
