/**
 * The Flow SDK page's one browser sample (docs/sdk-site, "The same records in the browser") runs as
 * written against the real SDK exports: only the bootstrap and the backend subscription are stubbed.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import * as sdk from '@sdk';
import { expect, it, vi } from 'vitest';

it('runs the page’s browser sample as written', async () => {
  const guide = readFileSync(resolve(__dirname, '../../../docs/sdk-site/flow-sdk.md'), 'utf-8');
  const fences = [...guide.matchAll(/```js\n([\s\S]*?)\n```/g)].map((m) => m[1]);
  expect(fences).toHaveLength(1);
  const [head, ...body] = fences[0].split('\n');
  expect(head).toBe("import * as sdk from '/sdk/flowpad-sdk.js';");

  const watchQuery = vi.spyOn(sdk.dataManager, 'watchQuery').mockResolvedValue((() => {}) as never);
  const initSdk = vi.fn();
  const render = vi.fn();
  const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
  await new AsyncFunction('sdk', 'render', body.join('\n'))({ ...sdk, initSdk }, render);

  expect(initSdk).toHaveBeenCalledOnce();
  const request = watchQuery.mock.calls[0][0] as sdk.QueryRequest<never>;
  expect(request).toBeInstanceOf(sdk.QueryRequest);
  expect(request.type).toBe('task');
  request.callback?.([] as never);
  expect(render).toHaveBeenCalledWith([]);
  expect(typeof sdk.initSdk).toBe('function');
});
