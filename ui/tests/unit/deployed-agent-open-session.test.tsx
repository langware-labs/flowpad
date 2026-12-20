import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { Agent, Deployment } from '@sdk';
import { DeployedAgentChatPanel } from '@src/components/assets/editor/agent-profile/DeployedAgentChatPanel';

const enterVibe = vi.fn();
const prepareAgentSession = vi.fn().mockResolvedValue(undefined);
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { enterVibe } }) }));
vi.mock('@src/components/agents/use-agent-launcher', () => ({
  prepareAgentSession: (id: string) => prepareAgentSession(id),
}));
vi.mock('@src/components/agents/AgentAvatar', () => ({ AgentAvatar: () => null }));
vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({}),
  useQuery: () => ({ data: null, isLoading: false }),
}));

afterEach(cleanup);

it("a deployed agent's Open session enters Vibe through the one call, after the session is prepared", async () => {
  const agent = { id: 'a1', name: 'Helper', useDeployment: vi.fn().mockResolvedValue({ process_id: 'p-1' }) };
  render(
    <DeployedAgentChatPanel agent={agent as unknown as Agent} deployment={{ id: 'd1' } as unknown as Deployment} />,
  );
  fireEvent.click(screen.getByTestId('deployed-agent-open-session'));
  await waitFor(() => expect(enterVibe).toHaveBeenCalledWith({ processId: 'p-1' }));
  expect(agent.useDeployment).toHaveBeenCalledWith('d1', true);
  expect(prepareAgentSession).toHaveBeenCalledWith('p-1');
});
