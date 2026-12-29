/**
 * The "Run on this computer" switch always runs an agent: the preset one (kept after the NewDeploymentDialog that
 * `?deploy_main_agent=<id>` opened is closed), else the project's recommendation, its only agent, or the one picked.
 * It is on only when an agent is placed here.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Project } from '@sdk';

const openDockMock = vi.fn();
let currentOptions: Record<string, string> = {};
let rows: Record<string, unknown[]> = {};

vi.mock('@sdk/react/hooks', () => ({
  useWatch: () => undefined,
}));

vi.mock('@sdk/utils/hub-runtime', () => ({
  isHubOnly: () => false,
}));

vi.mock('@src/hooks/entity-hooks', () => ({
  useEntitiesQuery: (request: { type: string }) => ({
    data: rows[request.type] ?? [],
    isLoading: false,
    refetch: vi.fn().mockResolvedValue(undefined),
  }),
}));

vi.mock('@src/store/activity-store', () => ({
  useActivitySpec: () => null,
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({
    navigation: {
      openDock: openDockMock,
      openDockOnThisPage: vi.fn(),
    },
    currentDock: {
      options: currentOptions,
      withOption: (k: string, v: string | null) => {
        const next = { ...currentOptions };
        if (v === null) delete next[k];
        else next[k] = v;
        return { options: next };
      },
    },
  }),
}));

vi.mock('@src/components/assets/editor/agent-profile/NewDeploymentDialog', () => ({
  NewDeploymentDialog: ({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) =>
    open ? (
      <div data-testid="new-deployment-dialog">
        <button type="button" data-testid="mock-close-dialog" onClick={() => onOpenChange(false)}>
          Close
        </button>
      </div>
    ) : null,
}));

import { ProjectDeploymentsPage } from '@src/components/project-deployments/ProjectDeploymentsPage';

function makeProject(id: string, recommended: string | null = null) {
  return {
    id,
    typeId: { toString: () => `project-${id}` },
    deploy: vi.fn().mockResolvedValue({}),
    deployDefaults: vi.fn().mockResolvedValue({ main_agent_id: recommended }),
  } as unknown as Project & { deploy: ReturnType<typeof vi.fn> };
}

const agent = (id: string, enabled = true) => ({ id, displayName: `Agent ${id}`, enabled });
/** The project's row on this computer that a web app makes: no agent on it. */
const rowWithoutAgent = { id: 'd1', isLocal: true, projectTypeId: { id: 'proj-1' }, mainAgentId: null };

async function press(testId = 'project-local-toggle-switch') {
  fireEvent.click(screen.getByTestId(testId));
  // Which agent runs may be read first: let the press finish.
  await act(() => new Promise((done) => setTimeout(done, 0)));
}

afterEach(() => {
  cleanup();
  openDockMock.mockReset();
  currentOptions = {};
  rows = {};
});

describe('ProjectDeploymentsPage local switch', () => {
  it('retains presetMainAgent for LocalSwitch after closing NewDeploymentDialog', async () => {
    const project = makeProject('proj-1');
    currentOptions = { deploy_main_agent: '42' };

    const { rerender } = render(<ProjectDeploymentsPage project={project} />);
    expect(screen.getByTestId('new-deployment-dialog')).toBeInTheDocument();

    // Closing the modal removes deploy_main_agent from the URL options.
    fireEvent.click(screen.getByTestId('mock-close-dialog'));
    expect(openDockMock).toHaveBeenCalledTimes(1);
    currentOptions = {};
    rerender(<ProjectDeploymentsPage project={project} />);
    expect(screen.queryByTestId('new-deployment-dialog')).not.toBeInTheDocument();

    // Toggling "Run on this computer" still deploys the preset agent as mainAgentId.
    await press();
    expect(project.deploy).toHaveBeenCalledWith({
      provider: 'local',
      mainAgentId: 'agent-42',
    });
  });

  it('does not leak presetMainAgent to a different project, which runs its only agent', async () => {
    rows = { agent: [agent('7')] };
    const proj1 = makeProject('proj-1');
    const proj2 = makeProject('proj-2');
    currentOptions = { deploy_main_agent: '42' };

    const { rerender } = render(<ProjectDeploymentsPage project={proj1} />);
    currentOptions = {};
    rerender(<ProjectDeploymentsPage project={proj2} />);

    await press();
    expect(proj2.deploy).toHaveBeenCalledWith({ provider: 'local', mainAgentId: 'agent-7' });
  });

  it('is off on a row without an agent, and turning it on puts one there', async () => {
    rows = { agent: [agent('7')], deployment: [rowWithoutAgent] };
    const project = makeProject('proj-1');
    render(<ProjectDeploymentsPage project={project} />);

    expect(screen.getByTestId('project-local-toggle-switch')).not.toBeChecked();
    await press();
    expect(project.deploy).toHaveBeenCalledWith({ provider: 'local', mainAgentId: 'agent-7' });
  });

  it('asks which of several agents to run, disabled ones left out', async () => {
    rows = { agent: [agent('7'), agent('8'), agent('9', false)] };
    const project = makeProject('proj-1');
    render(<ProjectDeploymentsPage project={project} />);

    await press();
    expect(project.deploy).not.toHaveBeenCalled();
    expect(screen.queryByTestId('project-local-agent-9')).not.toBeInTheDocument();
    await press('project-local-agent-8');
    expect(project.deploy).toHaveBeenCalledWith({ provider: 'local', mainAgentId: 'agent-8' });
  });

  it('runs the recommended one of several without asking', async () => {
    rows = { agent: [agent('7'), agent('8')] };
    const project = makeProject('proj-1', 'agent-8');
    render(<ProjectDeploymentsPage project={project} />);

    await press();
    expect(project.deploy).toHaveBeenCalledWith({ provider: 'local', mainAgentId: 'agent-8' });
  });

  it('cannot be turned on in a project without agents, and says why', () => {
    rows = { deployment: [rowWithoutAgent] };
    render(<ProjectDeploymentsPage project={makeProject('proj-1')} />);

    const control = screen.getByTestId('project-local-toggle-switch');
    expect(control).not.toBeChecked();
    expect(control).toBeDisabled();
    expect(screen.getByText('This project has no agents.')).toBeInTheDocument();
  });
});
