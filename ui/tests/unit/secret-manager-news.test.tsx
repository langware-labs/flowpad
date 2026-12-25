/** A change that comes while an earlier read is still under way is read again, and the older answer never lands last. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { CLOUD_DRIVER_CHANGED_TAG, CloudDriver, SECRETS_CHANGED_TAG } from '@sdk';
import apiClient from '@sdk/client';
import { EventBus } from '@sdk/tags/EventBus';
import { useCloudAccess, useSecretManager } from '@src/components/credentials/use-secret-manager';

const gcp = new CloudDriver({ id: '0b5c6a0e-7f0f-4c0e-9a55-0e7f6a1d2c3b', name: 'gcp', title: 'Google Cloud' });
const useVault = () => useSecretManager('p-1').data.global;
const asVault = (now: string) => ({ global: now });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it.each([
  ['a vault', SECRETS_CHANGED_TAG, useVault, asVault, ['open']],
  ['a vault, during the first read', SECRETS_CHANGED_TAG, useVault, asVault, []],
  ['a cloud account', CLOUD_DRIVER_CHANGED_TAG, () => useCloudAccess(gcp).access, (now: string) => now, ['open']],
])('%s', async (_, tag, useShown, answer, first) => {
  const reads: ((now: string) => void)[] = [];
  vi.spyOn(apiClient, 'get').mockImplementation(() => new Promise((done) => reads.push((now) => done(answer(now)))));
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const { result } = renderHook(useShown, { wrapper });
  const isRead = (times: number) => waitFor(() => expect(reads).toHaveLength(times));
  const changed = () =>
    act(() => EventBus.deliver({ id: '1', timestamp: '', tag, target: 'test:1', data: {}, ctx: { origin: 'local_server' } }));

  await isRead(1);
  for (const now of first) {
    act(() => reads[0](now));
    await waitFor(() => expect(result.current).toBe(now));
    changed();
    await isRead(2);
  }
  const older = reads.length - 1;
  changed();
  await isRead(older + 2);
  act(() => reads[older + 1]('waiting'));
  await waitFor(() => expect(result.current).toBe('waiting'));
  act(() => reads[older]('locked'));
  await new Promise((done) => setTimeout(done));
  expect(result.current).toBe('waiting');
});
