/**
 * A session chip launched as an agent shows that agent's full card on hover —
 * in every view mode — with where it lives and its git origin, both openable.
 * A session with no agent keeps the bare name.
 */
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { Agent } from '@sdk';
import { ProcessTabCard } from '@src/tabs/provider-meta';

const openDock = vi.hoisted(() => vi.fn());
const openExternal = vi.hoisted(() => vi.fn());
const launchingAgent = vi.hoisted(() => ({ current: null as unknown }));
const entity = vi.hoisted(() => ({ current: { id: 'p1', deployment_id: 'd1', workdir: '/work/qa-target' } as Record<string, unknown> }));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock } }),
}));
vi.mock('@src/lib/open-external', () => ({ openExternal }));
vi.mock('@src/components/agents/AgentAvatar', () => ({ AgentAvatar: () => <span data-testid="avatar" /> }));
// The session's browser line asks the backend; it has its own test (session-tab-line).
vi.mock('@src/components/tabs/SessionTabLine', () => ({ SessionTabLine: () => null }));
vi.mock('@src/contexts/view-mode-context', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/contexts/view-mode-context')>()),
  useIsAdvanced: () => false,
}));
vi.mock('@src/hooks/use-launching-agent', () => ({ useLaunchingAgent: () => launchingAgent.current }));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntity: () => ({ data: entity.current }),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ProcessTabCard', () => {
  it('shows the agent card with an openable location and git origin', () => {
    launchingAgent.current = new Agent({
      name: 'qa-manager',
      description: 'Runs QA cycles.',
      asset_ref: 'agentic-assets/agent/qa-manager',
      git_origin: { kind: 'git', provider: 'github', owner: 'acme', name: 'qa', branch: 'main', rel_path: 'agents/qa' },
    } as never);
    render(<ProcessTabCard processId="3f2b8c1e-6a4d-4e2b-9c1a-5d7e8f901234" fallbackName="QA manager" />);

    expect(screen.getByTestId('agent-intro-card-description')).toHaveTextContent('Runs QA cycles.');
    expect(screen.getByTestId('tab-workdir')).toHaveTextContent('/work/qa-target');

    fireEvent.click(screen.getByTestId('agent-intro-card-location'));
    expect(openDock).toHaveBeenCalledTimes(1);

    expect(screen.getByTestId('agent-intro-card-git')).toHaveTextContent('acme/qa · main');
    fireEvent.click(screen.getByTestId('agent-intro-card-git'));
    expect(openExternal).toHaveBeenCalledWith(expect.stringContaining('github.com/acme/qa'));
  });

  it('a session with no agent shows where it is working, without the agent card', () => {
    launchingAgent.current = null;
    render(<ProcessTabCard processId="3f2b8c1e-6a4d-4e2b-9c1a-5d7e8f901234" fallbackName="my session" />);
    expect(screen.getByTestId('tab-session-card')).toBeInTheDocument();
    expect(screen.getByTestId('tab-workdir')).toHaveTextContent('/work/qa-target');
    expect(screen.queryByTestId('tab-agent-card')).not.toBeInTheDocument();
  });

  it('a session on "Needs you" gets Dismiss and Remind me in its card', () => {
    launchingAgent.current = null;
    const dismiss = vi.fn(() => Promise.resolve());
    const base = entity.current;
    entity.current = { ...base, needs_you: true, visible: true, dismiss };
    const { unmount } = render(<ProcessTabCard processId="3f2b8c1e-6a4d-4e2b-9c1a-5d7e8f901234" fallbackName="my session" />);
    fireEvent.click(screen.getByTestId('needs-you-remind'));
    expect(screen.getByTestId('remind-form')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('needs-you-dismiss'));
    expect(dismiss).toHaveBeenCalledTimes(1);
    unmount();

    entity.current = base;
    render(<ProcessTabCard processId="3f2b8c1e-6a4d-4e2b-9c1a-5d7e8f901234" fallbackName="my session" />);
    expect(screen.queryByTestId('tab-needs-you-actions')).toBeNull();
  });
});
