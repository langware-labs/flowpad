/** The production frame of a nano-app for a real browser: a page's script built from source, as the app builds it. */
import { fileURLToPath } from 'node:url';
import { build, type Rollup } from 'vite';
import { nanoGuestPlugin } from '../../nano-guest-plugin';

export const file = (path: string) => fileURLToPath(new URL(path, import.meta.url));
/** Where the source would be, had it been a file: its imports are found from there. */
const ENTRY = file('../../src/browser-render-host.js');
export const bundle = async (source: string): Promise<string> => {
  const built = (await build({
    configFile: false,
    publicDir: false,
    logLevel: 'error',
    define: { 'process.env.NODE_ENV': '"production"' },
    plugins: [
      nanoGuestPlugin(),
      { name: 'host', enforce: 'pre', resolveId: (id) => (id === ENTRY ? id : null), load: (id) => (id === ENTRY ? source : null) },
    ],
    resolve: { alias: { '@src': file('../../src'), '@sdk': file('../../../ts_sdk/src') } },
    build: { write: false, minify: false, lib: { entry: ENTRY, formats: ['es'], fileName: 'host' } },
  })) as Rollup.RollupOutput[];
  return built[0].output[0].code;
};
