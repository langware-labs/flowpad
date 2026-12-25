/** Two changes a moment apart: the second one's read never settles for the answer the first one's is waiting for. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { CLOUD_DRIVER_CHANGED_TAG, CloudDriver, SECRETS_CHANGED_TAG } from '@sdk';
import apiClient from '@sdk/client';
import { EventBus } from '@sdk/tags/EventBus';
import { useCloudAccess, useSecretManager } from '@src/components/credentials/use-secret-manager';

const gcp = new CloudDriver({ id: '0b5c6a0e-7f0f-4c0e-9a55-0e7f6a1d2c3b', name: 'gcp', title: 'Google Cloud' });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it.each([
  ['a vault', SECRETS_CHANGED_TAG, () => useSecretManager('p-1').data.global, (now: string) => ({ global: now })],
  ['a cloud account', CLOUD_DRIVER_CHANGED_TAG, () => useCloudAccess(gcp).access, (now: string) => now],
])('%s', async (_, tag, useShown, answer) => {
  const reads: ((now: string) => void)[] = [];
  vi.spyOn(apiClient, 'get').mockImplementation(() => new Promise((done) => reads.push((now) => done(answer(now)))));
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const { result } = renderHook(useShown, { wrapper });
  const isRead = (times: number) => waitFor(() => expect(reads).toHaveLength(times));
  const changed = () => act(() => void EventBus.emit(tag, 'test:1'));

  await isRead(1);
  act(() => reads[0]('open'));
  await waitFor(() => expect(result.current).toBe('open'));

  changed();
  await isRead(2);
  changed();
  await isRead(3);
  act(() => reads[2]('waiting'));
  await waitFor(() => expect(result.current).toBe('waiting'));
  act(() => reads[1]('locked'));
  await new Promise((done) => setTimeout(done));
  expect(result.current).toBe('waiting');
});
