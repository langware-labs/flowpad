import { existsSync, readdirSync, rmSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// Beside Playwright's default `ui/test-results`, not in it: a run with no `outputDir` empties that folder at its start.
const DEFAULT_ROOT = fileURLToPath(new URL('../test-results-runs', import.meta.url));
const KEEP_RUNS_MS = 86_400_000; // a day

function removeOldRuns(root: string): void {
  if (!existsSync(root)) return;
  for (const name of readdirSync(root)) {
    const run = path.join(root, name);
    try {
      if (Date.now() - statSync(run).mtimeMs > KEEP_RUNS_MS) rmSync(run, { recursive: true, force: true });
    } catch {
      // Another run removed it first, or a trace viewer holds it open: a later run removes it.
    }
  }
}

/** Every Playwright config's `outputDir`: a folder per run, since a starting run deletes its own. PW_OUTPUT_DIR names another. */
export function runOutputDir(root: string = DEFAULT_ROOT): string {
  const chosen = process.env.PW_OUTPUT_DIR ?? '';
  if (chosen !== '') return path.resolve(chosen);
  // Every worker loads the config again: it inherits the run id of the first load, so it gets the same folder.
  process.env.PW_RUN_ID ??= `${new Date().toISOString().replace(/[:.]/g, '-')}-${process.pid}`;
  removeOldRuns(root);
  return path.join(root, process.env.PW_RUN_ID);
}
