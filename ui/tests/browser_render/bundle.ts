/** The production frame of a nano-app for a real browser: a page's script built from source, as the app builds it. */
import { fileURLToPath } from 'node:url';
import { build, type Rollup } from 'vite';
import { nanoGuestPlugin } from '../../nano-guest-plugin';

export const file = (path: string) => fileURLToPath(new URL(path, import.meta.url));
/** Where the source would be, had it been a file: its imports are found from there. */
const ENTRY = file('../../src/browser-render-host.js');
const STUB = '\0stub:';
/** `stubs`: what stands in for a module that would bring the whole app in, by the name it is imported by. */
export const bundle = async (source: string, stubs: Record<string, string> = {}): Promise<string> => {
  const modules: Record<string, string> = { [ENTRY]: source };
  const alias: Record<string, string> = {};
  for (const [id, code] of Object.entries(stubs)) modules[(alias[id] = STUB + id)] = code;
  const built = (await build({
    configFile: false,
    publicDir: false,
    logLevel: 'error',
    define: { 'process.env.NODE_ENV': '"production"' },
    plugins: [
      nanoGuestPlugin(),
      { name: 'host', enforce: 'pre', resolveId: (id) => (id in modules ? id : null), load: (id) => modules[id] ?? null },
    ],
    resolve: { alias: { ...alias, '@src': file('../../src'), '@sdk': file('../../../ts_sdk/src') } },
    build: { write: false, minify: false, lib: { entry: ENTRY, formats: ['es'], fileName: 'host' } },
  })) as Rollup.RollupOutput[];
  return built[0].output[0].code;
};
