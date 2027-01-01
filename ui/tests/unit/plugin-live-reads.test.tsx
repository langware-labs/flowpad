/** A plugin's page follows a release to its end, also when the news comes while the page is still loading. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { AgentPlugin, type PluginRelease, type PluginView } from '@sdk';

import { usePluginReleases, usePluginView } from '@src/components/project-plugins/use-plugin';

type Listener = (typeId: { type: string }, op: unknown, data: unknown) => void;
const ops = vi.hoisted(() => ({ listener: null as unknown }));
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useEntityOps: (_types: unknown, listener: unknown) => {
    ops.listener = listener;
  },
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('reads the releases again when the release ends during the first read of them', async () => {
  const release = (running: boolean) => [{ version: '1.0.0', running }] as unknown as PluginRelease[];
  let answerFirst: (rows: PluginRelease[]) => void = () => {};
  const releases = vi
    .spyOn(AgentPlugin, 'releases')
    .mockImplementationOnce(() => new Promise((resolve) => (answerFirst = resolve)))
    .mockResolvedValue(release(false));
  vi.spyOn(AgentPlugin, 'view').mockResolvedValue({ id: 'p1' } as unknown as PluginView);
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(
    () => {
      usePluginView('project-1', 'p1');
      return usePluginReleases('p1').data;
    },
    { wrapper },
  );
  await waitFor(() => expect(releases).toHaveBeenCalledTimes(1));

  await act(async () => {
    (ops.listener as Listener)({ type: AgentPlugin.type }, 'update', {});
    answerFirst(release(true)); // read before the release ended, and answered after
    await Promise.resolve();
  });

  await waitFor(() => expect(result.current?.[0]?.running).toBe(false));
});
