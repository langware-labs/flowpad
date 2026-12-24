/** An agent's channels: what brings messages to it, nothing it could not read, and no email the hub cannot give. */
import '@testing-library/jest-dom/vitest';
import { cleanup, render, renderHook, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as hubRuntime from '@sdk/utils/hub-runtime';
import { Agent, DataDriver, TypeId } from '@sdk';

const owned = vi.hoisted(() => ({ specs: [] as unknown[], sources: [] as unknown[] }));
vi.mock('@src/components/data-sources/use-owned-sources', () => ({
  useOwnedSources: () => ({ ...owned, specFor: () => undefined, loading: false }),
}));

import { AgentChannelsTab } from '@src/components/assets/editor/agent-profile/AgentChannelsTab';
import { useAttachedChannels } from '@src/components/stream-inbox-view/AttachedChannelsBar';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const show = (channels: () => Promise<unknown>) => {
  vi.spyOn(hubRuntime, 'isHubOnly').mockReturnValue(true);
  const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'crm' });
  vi.spyOn(agent, 'channels').mockImplementation(channels as never);
  render(<AgentChannelsTab agent={agent} />);
};

it('a connection its machine may use is not a channel', async () => {
  show(() =>
    Promise.resolve({
      deployments: [],
      webhooks: [{ id: 'w', provider: 'slack', status: 'active' }],
      connections: [{ provider: 'github', deployment_typeid: 'd' }],
    }),
  );
  expect((await screen.findAllByTestId('agent-channel')).map((c) => c.dataset.channel)).toEqual(['slack']);
});

it('a failed read is said, never shown as no channels', async () => {
  show(() => Promise.reject(new Error('offline')));
  expect(await screen.findByTestId('agent-channels-unread')).toBeInTheDocument();
  expect(screen.queryByTestId('agent-channels-empty')).toBeNull();
});

it('email is asked about on the hub also once another channel is connected', async () => {
  const driver = (name: string, more = {}) =>
    new DataDriver({ name, title: name, sends: true, featured: true, ...more } as never);
  owned.specs = [driver('agent_mailbox', { provisioned: true }), driver('slack')];
  owned.sources = [{ provider: 'slack' }];
  const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'crm' });
  vi.spyOn(agent, 'mailboxState').mockResolvedValue({ offered: false } as never);
  vi.spyOn(Agent, 'getById').mockResolvedValue(agent as never);
  const owner = new TypeId(Agent.type, agent.id);
  const { result } = renderHook(() => useAttachedChannels(owner));
  await waitFor(() => expect(result.current.builtInOffered).toBe(false));
});
