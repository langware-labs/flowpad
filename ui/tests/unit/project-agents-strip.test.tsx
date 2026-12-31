import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  project: null as import('@sdk').Project | null,
  agents: [] as import('@sdk').Agent[],
  listed: [] as import('@sdk').Agent[],
  launch: vi.fn(),
  openDock: vi.fn(),
}));

vi.mock('@sdk/react/hooks', () => ({
  useProject: () => ({ project: h.project }),
}));

vi.mock('@src/hooks/use-project-agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/hooks/use-project-agents')>()),
  useProjectAgents: () => ({ agents: h.agents }),
  useListedAgents: () => h.listed,
}));

vi.mock('@src/components/agents/use-agent-launcher', () => ({
  useAgentLauncher: () => ({ launch: h.launch, busyId: null }),
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock } }),
}));

import type { Agent, Project } from '@sdk';
import { ProjectAgentsStrip } from '@src/components/agents/ProjectAgentsStrip';

const AGENT_ID = '11111111-1111-4111-8111-111111111111';
const PROJECT_ID = '22222222-2222-4222-8222-222222222222';
const EDIT_POINTER = {
  viewType: 'assets',
  pointer: `editor/agent/typeid/agent-${AGENT_ID}`,
} as unknown as Agent['dockPointer'];

function renderStrip(presentation: 'launch' | 'browse' = 'launch') {
  h.project = { id: PROJECT_ID, context_roots: ['/project'] } as Project;
  h.agents = [
    {
      id: AGENT_ID,
      name: 'pirate',
      displayName: 'Pirate',
      enabled: true,
      avatar: null,
      avatarImageUrl: null,
      description: 'Answers like a pirate.',
      dockPointer: EDIT_POINTER,
    } as Agent,
  ];
  return render(<ProjectAgentsStrip projectId={PROJECT_ID} presentation={presentation} />);
}

afterEach(() => {
  cleanup();
  h.project = null;
  h.agents = [];
  h.listed = [];
  h.launch.mockReset();
  h.openDock.mockReset();
});

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.listed_agent_dedup.rules: FAILING? read this tag's rules before
//       editing
// flowpad:endcapsule tag
describe('ProjectAgentsStrip agent actions', () => {
  it('keeps the main tile as Use and gives Edit its own one-click URL navigation', async () => {
    const user = userEvent.setup();
    renderStrip();
    const agent = h.agents[0];

    await user.click(screen.getByTestId('project-agent-tile'));
    expect(h.launch).toHaveBeenCalledWith(agent, PROJECT_ID, { fresh: false });
    expect(h.openDock).not.toHaveBeenCalled();

    await user.click(screen.getByTestId('project-agent-edit'));
    expect(h.openDock).toHaveBeenCalledWith(agent.dockPointer);
    expect(h.launch).toHaveBeenCalledTimes(1);
  });

  it('shows an agent that comes with Flowpad after the project\'s own: its tile starts a chat, and it has no Edit', async () => {
    h.listed = [{ id: 'icon-builder', displayName: 'Icon Builder', shipped: true, enabled: true } as Agent];
    renderStrip('browse');

    const tiles = screen.getAllByTestId('project-agent-tile');
    expect(tiles).toHaveLength(2);
    expect(tiles[1]).toHaveTextContent('Icon Builder');
    await userEvent.setup().click(tiles[1]);
    expect(h.launch).toHaveBeenCalledWith(h.listed[0], PROJECT_ID, { fresh: false });
    expect(h.openDock).not.toHaveBeenCalled();
    expect(screen.queryByTestId('project-agent-edit')).toBeNull();
  });

  it('renders a shipped listed agent once with no duplicate React key when it already belongs to the viewed project', () => {
    const iconBuilder = {
      id: '6e2cc016-43b2-48e7-a788-e3003ee0ef51',
      name: 'icon-builder',
      displayName: 'Icon Builder',
      shipped: true,
      enabled: true,
    } as Agent;
    h.project = { id: PROJECT_ID, context_roots: ['/system_projects/flowpad_assistant'] } as Project;
    h.agents = [iconBuilder];
    h.listed = [iconBuilder];

    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      render(<ProjectAgentsStrip projectId={PROJECT_ID} presentation="browse" />);
      const tiles = screen.getAllByTestId('project-agent-tile');
      expect(tiles).toHaveLength(1);
      expect(tiles[0]).toHaveTextContent('Icon Builder');
      const dupKeyErrors = consoleError.mock.calls.filter((args) => args.join(' ').includes('same key'));
      expect(dupKeyErrors).toEqual([]);
    } finally {
      consoleError.mockRestore();
    }
  });

  it('labels the hover-card action Use agent and launches from it', async () => {
    const user = userEvent.setup();
    renderStrip();

    await user.hover(screen.getByTestId('project-agent-tile'));
    const use = await screen.findByTestId('agent-intro-card-use');
    expect(use).toHaveTextContent('Use agent');

    await user.click(use);
    expect(h.launch).toHaveBeenCalledWith(h.agents[0], PROJECT_ID, { fresh: false });
    expect(h.openDock).not.toHaveBeenCalled();
  });

  it('opens existing agents in browse presentation, including disabled agents beyond the launcher limit', async () => {
    const user = userEvent.setup();
    const view = renderStrip('browse');
    const agent = h.agents[0];
    h.agents = Array.from({ length: 9 }, (_, index) => ({ ...agent, id: `${index}`, enabled: false }));
    view.rerender(<ProjectAgentsStrip projectId={PROJECT_ID} presentation="browse" />);
    expect(screen.getAllByTestId('project-agent-tile')).toHaveLength(9);
    expect(screen.queryByTestId('project-agent-edit')).not.toBeInTheDocument();
    await user.click(screen.getAllByTestId('project-agent-tile')[8]);
    expect(h.openDock).toHaveBeenCalledWith(EDIT_POINTER);
    expect(h.launch).not.toHaveBeenCalled();
  });
});
