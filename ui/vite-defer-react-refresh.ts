import type { Plugin } from 'vite';

const EAGER_HMR_IMPORT = 'export const __hmr_import = (module) => import(/* @vite-ignore */ module)';

const DEFERRED_HMR_IMPORT = `const __hmrImportPending = new Map();
const __hmrImportHydrated = new Set();

const __hmrNormalizePath = (raw) => {
  try {
    return new URL(raw, globalThis.location?.href ?? 'http://localhost').pathname;
  } catch {
    return String(raw).split('?')[0].split('#')[0];
  }
};

const __hmrFlushPaths = async (paths) => {
  const entries = [];
  for (const raw of paths) {
    if (!raw) continue;
    const key = __hmrNormalizePath(raw);
    __hmrImportHydrated.add(key);
    const list = __hmrImportPending.get(key);
    if (list) {
      __hmrImportPending.delete(key);
      entries.push(...list);
    }
  }
  if (!entries.length) return;
  await Promise.allSettled(
    entries.map((entry) =>
      import(/* @vite-ignore */ entry.module).then(
        (mod) => {
          entry.resolve(mod);
        },
        (err) => {
          entry.reject(err);
        },
      ),
    ),
  );
  // Yield one microtask so each module's .then((currentExports) => { registerExportsForReactRefresh; hot.accept })
  // completes before Vite's HMR client runs queueUpdate().
  await Promise.resolve();
};

if (import.meta.hot) {
  import.meta.hot.on('vite:beforeUpdate', (payload) => {
    const updates = payload?.updates;
    if (!Array.isArray(updates) || updates.length === 0) return;
    const paths = [];
    for (const u of updates) {
      if (u?.path) paths.push(u.path);
      if (u?.acceptedPath && u.acceptedPath !== u.path) paths.push(u.acceptedPath);
    }
    return __hmrFlushPaths(paths);
  });
}

export const __hmr_import = (module) => {
  const key = __hmrNormalizePath(module);
  if (__hmrImportHydrated.has(key) || String(module).includes('?t=') || String(module).includes('&t=')) {
    return import(/* @vite-ignore */ module);
  }
  return new Promise((resolve, reject) => {
    let list = __hmrImportPending.get(key);
    if (!list) {
      list = [];
      __hmrImportPending.set(key, list);
    }
    list.push({ module, resolve, reject });
  });
};`;

export function patchReactRefreshRuntime(code: string): string | null {
  if (!code.includes(EAGER_HMR_IMPORT)) return null;
  return code.replace(EAGER_HMR_IMPORT, DEFERRED_HMR_IMPORT);
}

/**
 * Defer @vitejs/plugin-react-swc's per-module RefreshRuntime.__hmr_import(import.meta.url)
 * self-imports until Vite emits `vite:beforeUpdate` for that module.
 *
 * Without this, evaluating ~500 .tsx modules on page boot fires ~500 concurrent
 * dynamic self-imports, flooding Blink's main thread with ~200,000
 * ModuleMap::DispatchFinishedNotificationAsync tasks (~1.5s CPU) while React
 * Refresh does not read registered families until the first performReactRefresh().
 */
export function deferReactRefreshHmrImport(): Plugin {
  return {
    name: 'defer-react-refresh-hmr-import',
    apply: 'serve',
    transform(code: string, id: string) {
      if (id !== '/@react-refresh') return null;
      const patched = patchReactRefreshRuntime(code);
      return patched ? { code: patched, map: null } : null;
    },
  };
}
