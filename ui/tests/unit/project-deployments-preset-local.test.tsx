/**
 * Regression test: closing the NewDeploymentDialog opened via `?deploy_main_agent=<id>`
 * clears the URL option (so the dialog stays closed) while keeping the preset main agent
 * for the same project's "Run on this computer" switch.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Project } from '@sdk';

const openDockMock = vi.fn();
let currentOptions: Record<string, string> = {};

vi.mock('@sdk/react/hooks', () => ({
  useWatch: () => undefined,
}));

vi.mock('@sdk/utils/hub-runtime', () => ({
  isHubOnly: () => false,
}));

vi.mock('@src/hooks/entity-hooks', () => ({
  useEntitiesQuery: () => ({ data: [], isLoading: false, refetch: vi.fn().mockResolvedValue(undefined) }),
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

function makeProject(id: string) {
  return {
    id,
    typeId: { toString: () => `project-${id}` },
    deploy: vi.fn().mockResolvedValue({}),
  } as unknown as Project & { deploy: ReturnType<typeof vi.fn> };
}

afterEach(() => {
  cleanup();
  openDockMock.mockReset();
  currentOptions = {};
});

describe('ProjectDeploymentsPage local switch preset main agent', () => {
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
    await act(async () => {
      fireEvent.click(screen.getByTestId('project-local-toggle-switch'));
    });
    expect(project.deploy).toHaveBeenCalledWith({
      provider: 'local',
      mainAgentId: 'agent-42',
    });
  });

  it('does not leak presetMainAgent to a different project', async () => {
    const proj1 = makeProject('proj-1');
    const proj2 = makeProject('proj-2');
    currentOptions = { deploy_main_agent: '42' };

    const { rerender } = render(<ProjectDeploymentsPage project={proj1} />);
    currentOptions = {};
    rerender(<ProjectDeploymentsPage project={proj2} />);

    await act(async () => {
      fireEvent.click(screen.getByTestId('project-local-toggle-switch'));
    });
    expect(proj2.deploy).toHaveBeenCalledWith({ provider: 'local' });
  });
});
