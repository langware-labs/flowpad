/**
 * An agent's Deployments: every deployment it is the main agent of — this computer first — each a link to its
 * page in the PROJECT's Deployments. "Deploy" opens that page with the agent preset; clicks only navigate.
 */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agent, Deployment } from '@sdk';

const nav = vi.hoisted(() => ({ openDock: vi.fn(), rows: [] as unknown[] }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: nav, currentDock: null }),
}));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntitiesQuery: () => ({ data: nav.rows, refetch: () => Promise.resolve(undefined) }),
}));
vi.mock('@src/components/agent-resources/AgentWebhooksSection', () => ({
  providerIcon: () => () => null,
  useAgentChannels: () => null,
}));

import { AgentPlacesColumn } from '@src/components/assets/editor/agent-profile/AgentPlacesColumn';

const AGENT_ID = '33333333-3333-4333-8333-333333333333';
const PROJECT_ID = '44444444-4444-4444-8444-444444444444';
const LOCAL_ID = '11111111-1111-4111-8111-111111111111';
const CLOUD_ID = '22222222-2222-4222-8222-222222222222';

const deployment = (id: string, local: boolean, state = 'running') =>
  new Deployment({
    id,
    name: local ? 'brief (local)' : 'brief-1',
    parent_type_id: `project-${PROJECT_ID}`,
    main_agent_id: `agent-${AGENT_ID}`,
    target: { provider: local ? 'local' : 'e2b', scope: 'machine' },
    status: { sync_state: 'current', provider_state: state },
  } as never);

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
);

function renderColumn(rows: Deployment[]) {
  nav.rows = rows;
  const agent = new Agent({ id: AGENT_ID, name: 'brief', project_id: PROJECT_ID } as never);
  render(<AgentPlacesColumn agent={agent} />, { wrapper });
}

afterEach(() => {
  cleanup();
  nav.openDock.mockReset();
});

const rowOf = (id: string) => screen.getByTestId(`project-deployment-row-${id}`);

describe('Deployments of an agent', () => {
  it('lists where it is main, this computer first, with each state', () => {
    renderColumn([deployment(CLOUD_ID, false, 'paused'), deployment(LOCAL_ID, true)]);
    const rows = screen.getAllByTestId(/^project-deployment-row-/);
    expect(rows).toEqual([rowOf(LOCAL_ID), rowOf(CLOUD_ID)]);
    expect(rows[0]).toHaveTextContent('This computer●Running');
    expect(rows[1]).toHaveTextContent('brief-1●Paused');
    expect(screen.getByTestId('project-local-toggle-switch')).toHaveAttribute('data-state', 'checked');
    expect(screen.getByTestId(`project-deployment-resume-${CLOUD_ID}`)).toBeInTheDocument();
  });

  it('a planned cloud deployment (refused, no machine) never reads "Running"', () => {
    renderColumn([deployment(CLOUD_ID, false, 'planned')]);
    expect(rowOf(CLOUD_ID)).not.toHaveTextContent('Running');
    expect(rowOf(CLOUD_ID)).toHaveTextContent('Starting');
  });

  it('a row opens the deployment on its project — and only navigates', () => {
    renderColumn([deployment(CLOUD_ID, false)]);
    fireEvent.click(rowOf(CLOUD_ID));
    expect(nav.openDock).toHaveBeenCalledTimes(1);
    expect(nav.openDock.mock.calls[0][0]).toMatchObject({
      viewType: 'project',
      pointer: `${PROJECT_ID}/project-deployments`,
      options: { deployment: CLOUD_ID },
    });
  });

  it('a machine that runs an older version has its own Update', async () => {
    const behind = deployment(CLOUD_ID, false);
    behind.source_revision = 'a'.repeat(40);
    vi.spyOn(behind, 'localVersion').mockResolvedValue({ commit: 'b', newer: 1, uncommitted: 0, unpushed: 0 });
    const update = vi.spyOn(behind, 'update').mockResolvedValue({ pending_upgrade: { send_id: 's' } } as never);
    renderColumn([behind]);
    const button = await screen.findByTestId(`project-deployment-update-${CLOUD_ID}`);
    fireEvent.click(button);
    expect(update).toHaveBeenCalledWith({ publish: true, now: true });
    // Taken on: it stays "Updating…" until the row says so itself.
    await waitFor(() => expect(button).toHaveTextContent('Updating…'));
    expect(button).toBeDisabled();
    expect(nav.openDock).not.toHaveBeenCalled();
    expect(rowOf(CLOUD_ID)).not.toHaveTextContent('commits and pushes');
  });

  it('says before the press that Update commits and pushes', async () => {
    const behind = deployment(CLOUD_ID, false);
    behind.source_revision = 'a'.repeat(40);
    vi.spyOn(behind, 'localVersion').mockResolvedValue({ commit: 'b', newer: 0, uncommitted: 2, unpushed: 0 });
    const update = vi.spyOn(behind, 'update').mockResolvedValue({ pending_upgrade: { send_id: 's' } } as never);
    renderColumn([behind]);
    const button = await screen.findByTestId(`project-deployment-update-${CLOUD_ID}`);
    expect(rowOf(CLOUD_ID)).toHaveTextContent('Update also commits and pushes your changes');
    fireEvent.click(button);
    expect(update).toHaveBeenCalledWith({ publish: true, commitChanges: true, now: true });
  });

  it('with no deployment still offers this computer, switched off and with no page to open', () => {
    renderColumn([]);
    expect(screen.getByTestId('project-local-toggle-switch')).toHaveAttribute('data-state', 'unchecked');
    expect(screen.getByTestId('project-deployment-row-local')).toBeDisabled();
  });

  it('an agent in no project says it runs nowhere yet', () => {
    nav.rows = [];
    render(<AgentPlacesColumn agent={new Agent({ id: AGENT_ID, name: 'brief' })} />);
    expect(screen.getByTestId('agent-places-empty')).toBeInTheDocument();
  });
});
