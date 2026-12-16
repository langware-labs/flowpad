/**
 * No import may outlive its test file: a setup file for the singleThread tiers.
 *
 * Every file shares one module loader, and vitest clears the module cache between files, so an import
 * still running loads the next file's modules a second time. When the two loads meet in an import
 * cycle, each waits for the other forever. No test has started yet, so no timeout applies and the job
 * hangs until CI cancels it.
 *
 * `preloadDockModules` starts several imports at once and never awaits them, which can lock up even
 * within one file. It only warms the browser's cache, so these tiers turn it off; a test of the
 * preload itself calls `vi.unmock`. Imports started by `React.lazy` are waited for.
 */
import { afterAll, vi } from 'vitest';

vi.mock('@src/routes/loaders/preload-dock-modules', () => ({ preloadDockModules: () => {} }));

afterAll(() => vi.dynamicImportSettled());
