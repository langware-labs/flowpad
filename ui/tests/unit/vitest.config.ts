import { defineConfig, mergeConfig } from 'vitest/config';
import viteConfig from '../../vite.config';
import { adjusted } from '../adjustableTimeout';

const resolvedViteConfig =
  typeof viteConfig === 'function' ? viteConfig({ mode: 'test', command: 'serve' } as any) : viteConfig;

export default mergeConfig(
  resolvedViteConfig,
  defineConfig({
    // The tier's backend is NOWHERE, and that is the contract (`testSetup.ts`:
    // "fully mocked — no live POSTs"). Inheriting the app's define pointed every
    // unit test at `localhost:${LOCAL_SERVER_PORT || 9007}`, so on a machine
    // running a dev instance the SDK really reached it: `TabManager`'s initial
    // refresh fetched that instance's `list_all` and REPLACED the tabs a test
    // had just installed, dropping `TabbedTerminal` onto its no-tabs branch and
    // into a component tree the test never mocked. The tier then passed or
    // failed depending on whose backend was up and what was in it.
    //
    // Address-family literal, not a port nobody is using: `.invalid` is reserved
    // by RFC 6761 and never resolves, so a request fails immediately and locally
    // instead of waiting on a connect. A unit test that WANTS a backend belongs
    // in the api tier, which resolves one properly.
    define: {
      __API_URL__: JSON.stringify('http://unit-tier-has-no-backend.invalid'),
    },
    resolve: {
      alias: {},
    },
    test: {
      hookTimeout: adjusted(15000),
      testTimeout: adjusted(15000),
      environment: 'jsdom',
      // Stylesheets load as empty by default; the entry pages' are real, so a test can see a page without its own.
      css: { include: [/\/pages\/entry\/[^/]+\.css$/] },
      setupFiles: [
        './tests/_lingui-mock.ts',
        './tests/_restore-globals.ts',
        './tests/_settle-imports.ts',
        './tests/unit/testSetup.ts',
      ],
      // One thread runs every file, and what a file's modules retain is never freed: the heap climbs
      // file by file (3.5 GB by the end, ERR_WORKER_OUT_OF_MEMORY on CI). `test:vitest:unit` runs the
      // tier as two --shard halves, each in a fresh process — same tests, half the peak.
      pool: 'threads',
      poolOptions: {
        threads: {
          singleThread: true,
        },
      },
    },
  }),
);
