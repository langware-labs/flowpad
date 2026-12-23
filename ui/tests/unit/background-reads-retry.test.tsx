/**
 * A background read that failed at startup is asked again after the next navigation, once that page has painted.
 * Chrome that already started stays started: the navigation re-renders nobody that has nothing to retry.
 */
import { Agent, dataManager, QueryRequest } from '@sdk';
import apiClient from '@sdk/client';
import { lazyAssets, LazyAsset } from '@sdk/lazy';
import { PrimaryContentNavigation, PrimaryContentProvider, useAfterPrimaryContent } from '@sdk/react/primary-content';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { useLazyAsset } from '@sdk/react/hooks/useLazyAsset';
import { act, render, waitFor } from '@testing-library/react';
import { memo } from 'react';
import { createMemoryRouter, Outlet, RouterProvider, useLocation } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { useAsyncSdkInit } from '@src/hooks/use-async-sdk-init';

const init = vi.hoisted(() => vi.fn(() => Promise.resolve()));
vi.mock('@sdk', async (importOriginal) => ({ ...(await importOriginal<typeof import('@sdk')>()), asyncSdkInit: init }));

afterEach(() => {
  lazyAssets.client.clear();
  vi.restoreAllMocks();
  init.mockClear();
});

const frames = () =>
  act(async () => {
    for (let i = 0; i < 4; i++) await new Promise((resolve) => requestAnimationFrame(resolve));
  });

function app(Chrome: React.ComponentType) {
  function Navigated() {
    return <PrimaryContentNavigation navigationKey={useLocation().key} />;
  }
  const shell = (
    <PrimaryContentProvider>
      <Navigated />
      <Chrome />
      <Outlet />
    </PrimaryContentProvider>
  );
  const router = createMemoryRouter([
    { element: shell, children: [{ path: '/', element: null }, { path: '/next', element: null }] },
  ]);
  return { router, view: render(<RouterProvider router={router} />) };
}

it('asks again for a background read that failed at startup', async () => {
  const get = vi.spyOn(apiClient, 'get').mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ types: [] });
  let status = '';
  const Chrome = memo(function Chrome() {
    status = useLazyAsset(LazyAsset.AssetCatalog, undefined, { priority: 'background' }).status;
    return null;
  });
  const { router } = app(Chrome);
  await waitFor(() => expect(status).toBe('error'));
  expect(get).toHaveBeenCalledTimes(1);

  await act(() => router.navigate('/next'));
  await waitFor(() => expect(status).toBe('success'));
  expect(get).toHaveBeenCalledTimes(2);

  // Loaded: another navigation asks nothing.
  await act(() => router.navigate('/'));
  await frames();
  expect(get).toHaveBeenCalledTimes(2);
});

it('asks again for a list that failed at startup, and then follows its changes', async () => {
  const agents = new QueryRequest({ type: Agent.type, scope: [], name: 'test:retry' });
  const row = { type: Agent.type, id: '11111111-1111-4111-8111-111111111111', name: 'one' };
  const get = vi.spyOn(apiClient, 'get').mockRejectedValueOnce(new Error('offline')).mockResolvedValue([row]);
  let list: ReturnType<typeof useEntitiesQuery<Agent>> | undefined;
  const Chrome = memo(function Chrome() {
    list = useEntitiesQuery<Agent>(agents, { enabled: useAfterPrimaryContent() });
    return null;
  });
  const { router } = app(Chrome);
  await waitFor(() => expect(list?.isError).toBe(true));

  await act(() => router.navigate('/next'));
  await waitFor(() => expect(list?.data).toHaveLength(1));
  const asked = get.mock.calls.length;
  await act(async () => {
    (dataManager as unknown as { onDataOp(t: string, op: string, data: object): void }).onDataOp(
      'agent-22222222-2222-4222-8222-222222222222',
      'create',
      { ...row, id: '22222222-2222-4222-8222-222222222222' },
    );
  });
  await waitFor(() => expect(list?.data).toHaveLength(2));
  expect(get).toHaveBeenCalledTimes(asked);
});

it('runs the SDK start-up again after a navigation (it is a no-op once it has succeeded)', async () => {
  const Chrome = memo(function Chrome() {
    useAsyncSdkInit();
    return null;
  });
  const { router } = app(Chrome);
  await waitFor(() => expect(init).toHaveBeenCalledTimes(1));
  await act(() => router.navigate('/next'));
  await waitFor(() => expect(init).toHaveBeenCalledTimes(2));
});

it('re-renders nothing that is already started', async () => {
  let renders = 0;
  const seen: boolean[] = [];
  const Chrome = memo(function Chrome() {
    renders += 1;
    seen.push(useAfterPrimaryContent());
    return null;
  });
  const { router } = app(Chrome);
  await waitFor(() => expect(seen.at(-1)).toBe(true));
  const before = renders;
  await act(() => router.navigate('/next'));
  await frames();
  expect(renders).toBe(before);
});
