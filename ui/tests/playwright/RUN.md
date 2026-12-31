# ui/tests/playwright - how to run

**What**: five loose specs, `markdown-comments.spec.ts`, `trace-gutter.spec.ts`, `spreadsheet-xlsx.spec.ts`, `docx-editor.spec.ts` and `pptx-editor.spec.ts`. Tier: live app at HARD-CODED URLs, `http://localhost:4098` (markdown-comments) and `http://localhost:4097` (trace-gutter), with a real backend. Some assertions are intentionally permissive (`count >= 0`); full historical/live trace tests are manual/CI-only per the spec comment.

## Prerequisites
- Frontend dev servers on 4097 (`cd ui && npm run dev`; 4097 is the default `VITE_PORT`) and 4098 for markdown-comments, plus a backend with a terminal tab available.
- `cd ui && npm ci && npx playwright install chromium`.

## Commands (from `ui/`)
There is NO `playwright.config.ts` in this folder or in `ui/`, so Playwright defaults apply (chromium, 30 s test timeout, headless):
```bash
npx playwright test tests/playwright/
npx playwright test tests/playwright/trace-gutter.spec.ts
npx playwright test tests/playwright/trace-gutter.spec.ts -g "renders trace-gutter"
```

## Env vars
`trace-gutter.spec.ts` resolves the frontend origin from `APP_URL`, `VITE_PORT`, `FLOW_INSTANCE` (`launcher.json` / `.env.<name>.local`), or `.env.local` (falling back to `http://localhost:4097`). `markdown-comments.spec.ts` hard-codes `http://localhost:4098`.

`spreadsheet-xlsx`, `docx-editor` and `pptx-editor` read `FLOWPAD_UI_URL` (default `http://localhost:4097`):

```bash
FLOWPAD_UI_URL=http://localhost:<frontend port> npx playwright test tests/playwright/spreadsheet-xlsx.spec.ts
```

It copies the fixtures of `tests/fixtures/xlsx/` into a temp folder and opens them by path, so the backend must run on this machine. It reads cell fills as canvas pixels at offsets fixed for its own 1512x862 viewport: if Univer's ribbon or header heights change with an upgrade, those offsets (top of the spec) are what to re-measure.

`docx-editor` and `pptx-editor` write their own file into a temp folder, and expect the interface in English. Run them against a built UI: on a dev server each editor loads as hundreds of separate modules, and on a busy machine that alone can pass the 5 s expect limit.

## Pitfalls
- `markdown-comments.spec.ts` hard-codes port 4098; `trace-gutter.spec.ts` defaults to 4097 when no `APP_URL`/`VITE_PORT`/`FLOW_INSTANCE` is set.
- With no config the project list is Playwright's default; if Playwright reports "no browsers", install chromium as above.
- Do not treat the permissive assertions as proof of a feature.

## Common (all Playwright folders)

- Run from `ui/`. Browser: `npx playwright install chromium` (a cached Chromium is enough). `npx playwright install --with-deps chromium` additionally needs apt/network and passwordless sudo, so it fails in plain sandboxes: skip `--with-deps` if system libs are already present.
- No config here, so Playwright's defaults apply: the two spec files can run in parallel (workers default to half the CPU cores) and `retries` is 0, so a failure is not retried away.
- Never raise committed timeouts. ADJUSTABLE_TIMEOUT / `ui/tests/adjustableTimeout.ts` (`adjusted()`), if present on your branch, ADDS seconds on slow hosts; a pass under a scaled budget is not a default-budget pass.
- Failure traces: `npx playwright show-trace test-results/<dir>/trace.zip`. With no config every run shares `ui/test-results` and empties it when it starts: give a run beside another one its own folder with `--output <dir>`.

## Time
Under 1 minute.
