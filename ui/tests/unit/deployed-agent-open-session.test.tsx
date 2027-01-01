import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { Agent, Deployment } from '@sdk';
import { DeployedAgentChatPanel } from '@src/components/assets/editor/agent-profile/DeployedAgentChatPanel';

const enterVibe = vi.fn();
const startDeploymentSession = vi.fn().mockResolvedValue('p-1');
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { enterVibe } }) }));
vi.mock('@src/components/agents/use-agent-launcher', () => ({
  startDeploymentSession: (...args: unknown[]) => startDeploymentSession(...args) as unknown,
}));
vi.mock('@src/components/agents/AgentAvatar', () => ({ AgentAvatar: () => null }));
vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({}),
  useQuery: () => ({ data: null, isLoading: false }),
}));

afterEach(cleanup);

it("a deployed agent's Open session enters Vibe through the one call, once the session is started", async () => {
  const agent = { id: 'a1', name: 'Helper' };
  render(
    <DeployedAgentChatPanel agent={agent as unknown as Agent} deployment={{ id: 'd1' } as unknown as Deployment} />,
  );
  fireEvent.click(screen.getByTestId('deployed-agent-open-session'));
  await waitFor(() => expect(enterVibe).toHaveBeenCalledWith({ processId: 'p-1' }));
  expect(startDeploymentSession).toHaveBeenCalledWith(agent, 'd1');
});

it('a session that does not open says why', async () => {
  startDeploymentSession.mockRejectedValueOnce(new Error('the machine is paused'));
  render(
    <DeployedAgentChatPanel
      agent={{ id: 'a1', name: 'Helper' } as unknown as Agent}
      deployment={{ id: 'd1' } as unknown as Deployment}
    />,
  );
  fireEvent.click(screen.getByTestId('deployed-agent-open-session'));
  expect(await screen.findByText('the machine is paused')).toBeTruthy();
});
