import '@testing-library/jest-dom/vitest';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { Agent, AgentChat, type AgentChatEvent, Deployment } from '@sdk';
import { DeployedAgentChatPanel } from '@src/components/assets/editor/agent-profile/DeployedAgentChatPanel';
import { TooltipProvider } from '@src/components/ui/tooltip';

const mocks = vi.hoisted(() => ({
  openDock: vi.fn(),
  enterVibe: vi.fn(),
  prepareAgentSession: vi.fn(),
}));

vi.mock('@src/components/agents/use-agent-launcher', () => ({ prepareAgentSession: mocks.prepareAgentSession }));

vi.mock('@src/components/agents/AgentAvatar', () => ({
  AgentAvatar: () => <div data-testid="deployed-agent-chat-avatar" />,
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({
    navigation: { openDock: mocks.openDock, enterVibe: mocks.enterVibe },
  }),
}));

const agent = new Agent({
  id: '00000000-0000-4000-8000-000000000001',
  name: 'Production helper',
  enabled: true,
});
const deployment = new Deployment({
  id: '00000000-0000-4000-8000-000000000002',
  name: 'GCP production box',
  parent_type_id: agent.typeId.toString(),
  target: { provider: 'gcp_vm', scope: agent.typeId.toString() },
  status: { sync_state: 'current', provider_state: 'running' },
});

function renderPanel(props: Partial<Parameters<typeof DeployedAgentChatPanel>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <TooltipProvider>{children}</TooltipProvider>
    </QueryClientProvider>
  );
  const panel = (more: typeof props) => (
    <DeployedAgentChatPanel agent={agent} deployment={deployment} {...props} {...more} />
  );
  const { rerender } = render(panel({}), { wrapper });
  return (more: typeof props) => rerender(panel(more));
}

/** A chat whose one turn streams *events*; `send` records what it was asked with. */
function fakeChat(events: AgentChatEvent[]) {
  const send = vi.fn(async function* () {
    for (const event of events) yield await Promise.resolve(event);
  });
  const history = vi.fn().mockResolvedValue([]);
  return { chat: { send, history } as unknown as AgentChat, send, history };
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  localStorage.clear();
});

describe('DeployedAgentChatPanel', () => {
  it('streams a turn through the placement chat endpoint and remembers its conversation', async () => {
    const { chat, send } = fakeChat([
      { type: 'conversation', conversationId: 'conv-1' },
      { type: 'tool', name: 'Read' },
      { type: 'text', text: 'hello ' },
      { type: 'text', text: 'there' },
      { type: 'done' },
    ]);
    const forDeployment = vi.spyOn(AgentChat, 'forDeployment').mockResolvedValue(chat);

    renderPanel();

    expect(screen.getByTestId('deployed-agent-chat-title')).toHaveTextContent('Production helper');
    await waitFor(() => expect(screen.getByTestId('entity-execution-input')).toBeEnabled());
    expect(forDeployment).toHaveBeenCalledWith(deployment);

    await userEvent.type(screen.getByTestId('entity-execution-input'), 'hi');
    await userEvent.click(screen.getByTestId('entity-execution-send'));

    await waitFor(() => expect(screen.getByTestId('deployed-agent-chat-assistant')).toHaveTextContent('hello there'));
    expect(screen.getByTestId('deployed-agent-chat-assistant')).toHaveTextContent('Read');
    expect(screen.getByTestId('deployed-agent-chat-user')).toHaveTextContent('hi');
    expect(send).toHaveBeenCalledWith('hi', expect.objectContaining({ conversationId: null }));
    expect(localStorage.getItem(`flowpad.agent-chat.${deployment.id}`)).toBe('conv-1');
  });

  it('says so when the placement has no chat endpoint', async () => {
    vi.spyOn(AgentChat, 'forDeployment').mockResolvedValue(null);

    renderPanel();

    expect(await screen.findByTestId('deployed-agent-chat-unavailable')).toBeInTheDocument();
    expect(screen.getByTestId('entity-execution-input')).toBeDisabled();
  });

  it('trying an agent that does not run here: the first message starts it, and then is sent', async () => {
    const { chat, send } = fakeChat([{ type: 'text', text: 'hello' }, { type: 'done' }]);
    const forDeployment = vi.spyOn(AgentChat, 'forDeployment').mockResolvedValue(chat);
    const start = vi.fn().mockResolvedValue(deployment);

    renderPanel({ deployment: null, trying: { start, openFull: vi.fn(), openingFull: false, notYet: null } });
    expect(start).not.toHaveBeenCalled();
    await userEvent.type(screen.getByTestId('entity-execution-input'), 'hi{Enter}');

    await waitFor(() => expect(screen.getByTestId('deployed-agent-chat-assistant')).toHaveTextContent('hello'));
    expect(start).toHaveBeenCalledTimes(1);
    expect(forDeployment).toHaveBeenCalledWith(deployment);
    expect(send).toHaveBeenCalledWith('hi', expect.anything());
  });

  // flowpad:capsule tag
  // version: 1
  // data:
  //   tags:
  //     breadcrumb.test.first_try_it_message.rules: FAILING? read this tag's rules before
  //       removing the cancelQueries call
  // flowpad:endcapsule tag
  it('trying an agent whose deployment is on screen before its chat exists: the answer shows, and the chat goes on', async () => {
    const { chat } = fakeChat([{ type: 'text', text: 'hello' }, { type: 'done' }]);
    const forDeployment = vi.spyOn(AgentChat, 'forDeployment').mockResolvedValue(null);
    let started: (d: Deployment) => void = () => {};
    const start = () => new Promise<Deployment>((resolve) => (started = resolve));
    const rerender = renderPanel({
      deployment: null,
      trying: { start, openFull: vi.fn(), openingFull: false, notYet: null },
    });
    await userEvent.type(screen.getByTestId('entity-execution-input'), 'hi{Enter}');

    rerender({ deployment });
    await waitFor(() => expect(forDeployment).toHaveBeenCalledTimes(1));
    forDeployment.mockResolvedValue(chat);
    started(deployment);

    await waitFor(() => expect(screen.getByTestId('deployed-agent-chat-assistant')).toHaveTextContent('hello'));
    expect(screen.queryByTestId('deployed-agent-chat-unavailable')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('entity-execution-input')).toBeEnabled());
  });

  it('keeps what is typed while the agent is answering', async () => {
    const send = vi.fn(async function* (): AsyncGenerator<AgentChatEvent> {
      yield { type: 'text', text: 'one moment' };
      await new Promise(() => {});
    });
    vi.spyOn(AgentChat, 'forDeployment').mockResolvedValue({ send, history: vi.fn() } as unknown as AgentChat);
    renderPanel();
    const input = screen.getByTestId('entity-execution-input');
    await waitFor(() => expect(input).toBeEnabled());

    await userEvent.type(input, 'first{Enter}');
    await screen.findByText('one moment');
    await userEvent.type(input, 'second{Enter}');

    expect(input).toHaveValue('second');
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('opens the agent, and a session on its placement, through navigation', async () => {
    const { chat } = fakeChat([]);
    vi.spyOn(AgentChat, 'forDeployment').mockResolvedValue(chat);
    const useDeployment = vi.spyOn(agent, 'useDeployment').mockResolvedValue({
      process_id: '00000000-0000-4000-8000-000000000003',
      process_typeid: 'agentic_process-00000000-0000-4000-8000-000000000003',
      deployment_id: deployment.id,
    });

    renderPanel();

    await userEvent.click(screen.getByTestId('deployed-agent-chat-agent-link'));
    expect(mocks.openDock).toHaveBeenCalledWith(agent.dockPointer);

    await userEvent.click(screen.getByTestId('deployed-agent-open-session'));
    expect(useDeployment).toHaveBeenCalledWith(deployment.id, true);
    await waitFor(() =>
      expect(mocks.enterVibe).toHaveBeenCalledWith({ processId: '00000000-0000-4000-8000-000000000003' }),
    );
  });

  // FLOWPAD-2180: "Open a session" starts with the agent's auto prompt, the same
  // stack the Use button opens with.
  it('opens a placement session with the auto prompt, prepared, in Vibe', async () => {
    const { chat } = fakeChat([]);
    vi.spyOn(AgentChat, 'forDeployment').mockResolvedValue(chat);
    const useDeployment = vi.spyOn(agent, 'useDeployment').mockResolvedValue({
      process_id: '00000000-0000-4000-8000-000000000003',
      process_typeid: 'agentic_process-00000000-0000-4000-8000-000000000003',
      deployment_id: deployment.id,
    });
    mocks.prepareAgentSession.mockResolvedValue(null);

    renderPanel();
    await userEvent.click(screen.getByTestId('deployed-agent-open-session'));

    expect(useDeployment).toHaveBeenCalledWith(deployment.id, true);
    await waitFor(() =>
      expect(mocks.enterVibe).toHaveBeenCalledWith({ processId: '00000000-0000-4000-8000-000000000003' }),
    );
    expect(mocks.prepareAgentSession).toHaveBeenCalledWith('00000000-0000-4000-8000-000000000003');
    expect(mocks.prepareAgentSession.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.enterVibe.mock.invocationCallOrder[0],
    );
  });
});
