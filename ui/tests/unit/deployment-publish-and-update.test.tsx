/** Update on a deployment: it offers this computer's newer version, and says so when there is nothing to update. */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Deployment, LocalVersion, Project } from '@sdk';

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
}));
vi.mock('@src/components/assets/editor/agent-profile/AgentPlaceConfig', () => ({ AgentPlaceConfig: () => null }));
vi.mock('@src/components/assets/editor/agent-profile/AgentPlaceSecrets', () => ({ AgentPlaceSecrets: () => null }));
vi.mock('@src/components/assets/editor/agent-profile/deployment/DeploymentFunding', () => ({
  DeploymentFundingCard: () => null,
}));
vi.mock('@src/components/assets/editor/agent-profile/deployment/DeploymentHealth', () => ({
  DeploymentHealth: () => null,
}));

import { DeploymentSettings } from '@src/components/project-deployments/DeploymentSettings';

function renderSettings(local: Partial<LocalVersion>, pending: object | null = null) {
  const update = vi.fn().mockResolvedValue({ pending_upgrade: null });
  const deployment = {
    id: 'd1',
    name: 'Cloud',
    isLocal: false,
    source_kind: 'commit',
    source_version: 3,
    source_revision: 'a'.repeat(40),
    pending_upgrade: pending,
    localVersion: vi
      .fn()
      .mockResolvedValue({ commit: 'b'.repeat(40), newer: 0, uncommitted: 0, unpushed: 0, ...local }),
    update,
  } as unknown as Deployment;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DeploymentSettings project={{ id: 'p1' } as Project} deployment={deployment} mainAgent={null} />
    </QueryClientProvider>,
  );
  return update;
}

const button = () => screen.getByTestId('project-deployment-update');
const note = () => screen.findByTestId('deployment-version-note');

afterEach(cleanup);

describe('updating a deployment from this computer', () => {
  it('publishes the newer version here and updates, in one click', async () => {
    const update = renderSettings({ newer: 1 });
    expect(await note()).toHaveTextContent('newer version (bbbbbbbb)');
    expect(screen.getByTestId('deployment-source')).toHaveTextContent('Version 3');
    expect(button()).toHaveTextContent('Publish and update');
    fireEvent.click(button());
    expect(update).toHaveBeenCalledWith({ publish: true });
  });

  it('says there is nothing to update', async () => {
    const update = renderSettings({});
    expect(screen.queryByTestId('deployment-version-note')).toBeNull();
    fireEvent.click(button());
    expect(update).toHaveBeenCalledWith({});
    expect(await note()).toHaveTextContent('Nothing to update');
  });

  it('runs it now when Update now is checked: the version it publishes, or the upgrade that waits', async () => {
    const update = renderSettings({ newer: 1 });
    await note();
    fireEvent.click(screen.getByTestId('project-deployment-update-now'));
    fireEvent.click(button());
    expect(update).toHaveBeenCalledWith({ publish: true, now: true, sendId: undefined });

    cleanup();
    const waiting = renderSettings({ newer: 1 }, { commit: 'b'.repeat(40), send_id: 'u1' });
    fireEvent.click(screen.getByTestId('project-deployment-update-now'));
    fireEvent.click(button());
    expect(waiting).toHaveBeenCalledWith({ now: true, sendId: 'u1' });
  });

  it('commits and pushes what is not published yet, as Update everywhere else does, and says so', async () => {
    const update = renderSettings({ uncommitted: 2 });
    expect(await note()).toHaveTextContent('Update commits and pushes 2 changed files');
    expect(button()).toHaveTextContent('Publish and update');
    fireEvent.click(button());
    expect(update).toHaveBeenCalledWith({ publish: true, commitChanges: true });
  });
});
