import { fileURLToPath } from 'node:url';
import { build, type Plugin, type Rollup } from 'vite';

const ID = 'virtual:nano-guest';
const ENTRY = fileURLToPath(new URL('../ts_sdk/src/apps/guest.ts', import.meta.url));

/**
 * `import guest from 'virtual:nano-guest'`: `ts_sdk/src/apps/guest.ts` bundled into one script, as text, and the
 * `names` it exports. A locked nano-app loads nothing, so the host writes its runtime into the frame (`components/nano-app/locked-document.ts`).
 */
export function nanoGuestPlugin(): Plugin {
  return {
    name: 'flowpad-nano-guest',
    resolveId: (id) => (id === ID ? `\0${ID}` : null),
    async load(id) {
      if (id !== `\0${ID}`) return null;
      const built = (await build({
        configFile: false,
        publicDir: false,
        logLevel: 'error',
        build: {
          write: false,
          target: 'es2022',
          lib: { entry: ENTRY, formats: ['iife'], name: 'flowpadSdk', fileName: 'guest' },
        },
      })) as Rollup.RollupOutput[];
      const chunk = built[0].output[0];
      Object.keys(chunk.modules).forEach((file) => this.addWatchFile(file));
      return `export default ${JSON.stringify(chunk.code)}; export const names = ${JSON.stringify(chunk.exports)};`;
    },
  };
}
