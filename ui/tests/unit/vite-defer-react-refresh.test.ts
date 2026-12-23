import { execFileSync } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';
import { describe, expect, it } from 'vitest';

const UI_ROOT = path.resolve(__dirname, '../..');

/**
 * Loads the REAL `ui/vite.config.ts` via Vite's `createServer` in a clean native
 * Node process (avoiding jsdom's Uint8Array realm mismatch with esbuild), asks
 * Vite for `/@react-refresh`, and executes that exact transformed module against
 * real fixture `.mjs` files on disk.
 */
function probeServedReactRefresh(): {
  eagerlyResolvedOnBoot: { modA: boolean; modB: boolean };
  afterUpdateA: { modA: string | null; modB: boolean };
  afterRepeatHmrA: string | null;
  afterUpdateB: string | null;
} {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'vite-refresh-probe-'));
  try {
    const script = `
import fs from 'fs';
import path from 'path';
import { pathToFileURL } from 'url';
import { createServer } from 'vite';

const uiRoot = process.argv[1];
const tmpDir = process.argv[2];

const server = await createServer({
  configFile: path.join(uiRoot, 'vite.config.ts'),
  server: { middlewareMode: true, hmr: { server: false }, watch: null, warmup: { clientFiles: [] } },
  optimizeDeps: { noDiscovery: true },
  logLevel: 'silent',
});

const transformed = await server.transformRequest('/@react-refresh');
await server.close();
if (!transformed?.code) {
  throw new Error('Vite dev server did not transform /@react-refresh');
}

const bridgePath = path.join(tmpDir, 'vite-client-bridge.mjs');
fs.writeFileSync(
  bridgePath,
  \`
export const listeners = new Map();
export function injectQuery(url) { return url; }
export function createHotContext() {
  return {
    on(event, cb) {
      let set = listeners.get(event);
      if (!set) { set = new Set(); listeners.set(event, set); }
      set.add(cb);
    },
  };
}
\`,
);

const runtimePath = path.join(tmpDir, 'react-refresh.mjs');
fs.writeFileSync(
  runtimePath,
  transformed.code.replaceAll('"/@vite/client"', JSON.stringify(pathToFileURL(bridgePath).href)),
);

const modAPath = path.join(tmpDir, 'ModA.mjs');
const modBPath = path.join(tmpDir, 'ModB.mjs');
fs.writeFileSync(modAPath, 'export const name = "ModA";\\n');
fs.writeFileSync(modBPath, 'export const name = "ModB";\\n');

globalThis.window = globalThis;
const bridge = await import(pathToFileURL(bridgePath).href);
const runtime = await import(pathToFileURL(runtimePath).href);

const urlA = pathToFileURL(modAPath).href;
const urlB = pathToFileURL(modBPath).href;

let resolvedA = null;
let resolvedB = null;

const promiseA = runtime.__hmr_import(urlA).then((m) => { resolvedA = m; return m; });
const promiseB = runtime.__hmr_import(urlB).then((m) => { resolvedB = m; return m; });

await new Promise((r) => setTimeout(r, 30));
const eagerlyResolvedOnBoot = { modA: resolvedA !== null, modB: resolvedB !== null };

async function emitBeforeUpdate(updates) {
  const cbs = [...(bridge.listeners.get('vite:beforeUpdate') ?? [])];
  await Promise.allSettled(cbs.map((cb) => cb({ type: 'update', updates })));
}

await emitBeforeUpdate([{ path: new URL(urlA).pathname, acceptedPath: new URL(urlA).pathname }]);
const afterUpdateA = { modA: resolvedA?.name ?? null, modB: resolvedB !== null };

const repeatA = await runtime.__hmr_import(urlA + '?t=2');
const afterRepeatHmrA = repeatA?.name ?? null;

await emitBeforeUpdate([{ path: new URL(urlB).pathname, acceptedPath: new URL(urlB).pathname }]);
await promiseA;
await promiseB;
const afterUpdateB = resolvedB?.name ?? null;

process.stdout.write(JSON.stringify({ eagerlyResolvedOnBoot, afterUpdateA, afterRepeatHmrA, afterUpdateB }));
`;
    const stdout = execFileSync(process.execPath, ['--input-type=module', '-e', script, UI_ROOT, tmpDir], {
      cwd: UI_ROOT,
      encoding: 'utf8',
    });
    return JSON.parse(stdout);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.react_refresh_defer.rules: FAILING? read this tag's rules before
//       touching React Refresh or vite.config.ts plugins
// flowpad:endcapsule tag
describe('vite dev server /@react-refresh __hmr_import deferral', () => {
  it('defers per-module __hmr_import self-imports on boot until vite:beforeUpdate and resolves them for HMR', () => {
    const result = probeServedReactRefresh();

    // Before the fix, @vitejs/plugin-react-swc's /@react-refresh exports an eager
    // `__hmr_import = (m) => import(m)`, firing ~500 concurrent dynamic self-imports
    // on page boot and flooding Blink with ~200k DispatchFinishedNotificationAsync tasks.
    expect(result.eagerlyResolvedOnBoot).toEqual({ modA: false, modB: false });

    // On vite:beforeUpdate for ModA, ModA flushes its deferred self-import so
    // registerExportsForReactRefresh + import.meta.hot.accept complete before queueUpdate,
    // while untouched ModB stays deferred.
    expect(result.afterUpdateA).toEqual({ modA: 'ModA', modB: false });

    // Subsequent HMR updates (?t=...) of an already-hydrated module resolve immediately.
    expect(result.afterRepeatHmrA).toBe('ModA');

    // Flushing ModB resolves ModB cleanly.
    expect(result.afterUpdateB).toBe('ModB');
  });
});
