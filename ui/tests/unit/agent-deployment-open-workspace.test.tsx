/**
 * The deployment page's ways onto its machine, in its ⋯ menu. "Open a session on this machine": a session of the
 * agent there, for a shared cloud deployment (the others have it in their chat). "Open workspace": a link that opens
 * the machine's workspace in a new tab through the hub's `/compute_node/<id>` page — offered only when the deployment
 * sits on a machine and the hub's address is known.
 */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const NODE_ID = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
const AGENT_ID = '11111111-2222-4333-8444-555555555555';
const DEPLOYMENT_ID = '99999999-8888-4777-8666-555555555555';
const HUB = 'https://staging.flowpad.ai';

// The page's data comes from hooks that need a store and a router; the menu reads only the deployment.
const state = vi.hoisted(() => ({ deployment: null as unknown, agent: null as unknown }));
const enterVibe = vi.hoisted(() => vi.fn());
const startDeploymentSession = vi.hoisted(() => vi.fn());
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useEntity: (typeId: { type?: string } | null) => ({
    data: typeId?.type === 'agent' ? state.agent : state.deployment,
  }),
}));
vi.mock('@src/components/agents/use-agent-launcher', async (original) => ({
  ...(await original<object>()),
  startDeploymentSession,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn(), enterVibe }, currentDock: null }),
}));
vi.mock('@src/components/assets/editor/agent-profile/deployment/use-deployment-threads', () => ({
  useDeploymentThreads: () => ({ threads: [], error: null }),
}));
vi.mock('@src/components/assets/editor/agent-profile/deployment/DeploymentFunding', () => ({
  useFundingProblem: () => null,
}));
vi.mock('@src/components/assets/editor/agent-profile/deployment/DeploymentHealth', () => ({
  DeploymentHealth: () => null,
}));
vi.mock('@src/components/assets/editor/agent-profile/deployment/DeploymentProcessPanel', () => ({
  DeploymentProcessPanel: () => null,
}));
vi.mock('@src/components/assets/editor/agent-profile/deployment/DeploymentThreads', () => ({
  DeploymentThreads: () => null,
}));
vi.mock('@src/components/project-deployments/DeploymentSettings', () => ({ DeploymentSettings: () => null }));

const { Agent, AgentMode, cloudManager, dataManager, Deployment, Project } = await import('@sdk');
const { ProjectDeploymentPage } = await import('@src/components/project-deployments/ProjectDeploymentPage');

const deployment = (provider: string, externalId: string, fields: object = {}) =>
  new Deployment({
    id: DEPLOYMENT_ID,
    name: 'Hello World Agent (e2b)',
    target: { provider, scope: 'sandbox' },
    origin: { kind: 'compute.node', provider, external_id: externalId },
    ...fields,
  } as never);

const show = (row: unknown, hubUrl = HUB) => {
  state.deployment = row;
  vi.spyOn(cloudManager, 'cloudAppUrl', 'get').mockReturnValue(hubUrl);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ProjectDeploymentPage project={new Project({ id: AGENT_ID, name: 'q' } as never)} deploymentId={DEPLOYMENT_ID} />
    </QueryClientProvider>,
  );
  // The menu comes with the deployment: none while it has not loaded.
  const menu = screen.queryByTestId('project-deployment-menu');
  if (menu) fireEvent.keyDown(menu, { key: 'Enter' });
};

afterEach(() => {
  cleanup();
  state.agent = null;
  vi.restoreAllMocks();
});

describe('ProjectDeploymentPage — open workspace', () => {
  it("links to the hub's page for the deployment's machine, in a new tab", () => {
    show(deployment('e2b', `compute_node-${NODE_ID}`));

    const link = screen.getByTestId('deployment-open-workspace');
    expect(link).toHaveAttribute('href', `${HUB}/compute_node/${NODE_ID}`);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAccessibleName('Open workspace');
  });

  it('does not double the slash when the hub url ends with one', () => {
    show(deployment('e2b', `compute_node-${NODE_ID}`), `${HUB}/`);

    expect(screen.getByTestId('deployment-open-workspace')).toHaveAttribute('href', `${HUB}/compute_node/${NODE_ID}`);
  });

  it.each([
    ['until the hub url is known', () => show(deployment('e2b', `compute_node-${NODE_ID}`), '')],
    ['before a machine is allocated — the placement has no node yet', () => show(deployment('e2b', ''))],
    [
      "for an inventoried resource — its external id is the provider's own name, not a machine",
      () => show(deployment('gcp', `compute_node-${NODE_ID}`)),
    ],
    [
      'for a local deployment — this computer has no hub workspace to open',
      () => show(deployment('local', `compute_node-${NODE_ID}`)),
    ],
    ['while the deployment has not loaded', () => show(null)],
  ])('is absent %s', (_label, arrange) => {
    arrange();

    expect(screen.queryByRole('menu') !== null).toBe(state.deployment !== null);
    expect(screen.queryByTestId('deployment-open-workspace')).not.toBeInTheDocument();
  });

  it('is absent, and the page still renders, when the machine id is not a compute_node typeid', () => {
    show(deployment('e2b', 'sbx_not-a-typeid'));

    expect(screen.getByTestId('project-deployment-page')).toBeInTheDocument();
    expect(screen.queryByTestId('deployment-open-workspace')).not.toBeInTheDocument();
  });
});

describe('ProjectDeploymentPage — who uses it', () => {
  const main = { main_agent_id: `agent-${AGENT_ID}` };

  it.each([
    ['Shared', () => deployment('e2b', `compute_node-${NODE_ID}`, main)],
    ['Private', () => deployment('e2b', '', { ...main, agent_mode: AgentMode.Private })],
    [null, () => deployment('e2b', `compute_node-${NODE_ID}`)],
    [null, () => deployment('local', `compute_node-${NODE_ID}`, main)],
  ])('says %s', (mode, placed) => {
    show(placed());

    expect(screen.queryByTestId('deployment-mode')?.textContent ?? null).toBe(mode);
  });
});

describe("ProjectDeploymentPage — People, on the owner's own machine", () => {
  const closed = () => Promise.resolve({ settings: null, codes: [] });
  const dana = { user_id: 'u2', email: 'dana@example.com', roles: ['runner'] };
  it.each([
    ['nobody is in', [], closed, 0],
    ['someone came along with a move', [dana], closed, 1],
    ['whether its link is open could not be read', [], () => Promise.reject(new Error('offline')), 1],
  ])('when %s', async (_label, roster, link, tabs) => {
    const asked = vi
      .spyOn(dataManager, 'callAction')
      .mockImplementation((info) => (info.fullActionUrl.endsWith('/members') ? Promise.resolve(roster) : link()));
    state.agent = new Agent({ id: AGENT_ID, name: 'tutor' } as never);
    show(deployment('user_machine', `compute_node-${NODE_ID}`, { main_agent_id: `agent-${AGENT_ID}` }));

    await waitFor(() => expect(asked).toHaveBeenCalled());
    // Nobody is in only once the roster was read too: until then the tab is not there either way.
    if (!tabs)
      await waitFor(() => expect(asked.mock.calls.some(([i]) => i.fullActionUrl.endsWith('/members'))).toBe(true));
    await waitFor(() => expect(screen.queryAllByTestId('project-deployment-tab-people')).toHaveLength(tabs));
  });
});

describe('ProjectDeploymentPage — open a session on the machine', () => {
  const row = (provider: string, fields: object = {}) =>
    deployment(provider, `compute_node-${NODE_ID}`, { main_agent_id: `agent-${AGENT_ID}`, ...fields });

  it('starts a session of the agent there and opens it', async () => {
    startDeploymentSession.mockResolvedValue('process-1');
    state.agent = new Agent({ id: AGENT_ID, name: 'tutor' } as never);
    show(row('e2b'));

    fireEvent.click(screen.getByTestId('deployment-open-session'));

    await waitFor(() => expect(enterVibe).toHaveBeenCalledWith({ processId: 'process-1' }));
    expect(startDeploymentSession).toHaveBeenCalledWith(state.agent, DEPLOYMENT_ID);
  });

  it.each([
    ['private', () => row('e2b', { agent_mode: AgentMode.Private })],
    ['on this computer', () => row('local')],
    ['paused', () => row('e2b', { status: { provider_state: 'paused' } })],
  ])('is absent for a deployment that is %s', (_label, placed) => {
    state.agent = new Agent({ id: AGENT_ID, name: 'tutor' } as never);
    show(placed());

    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(screen.queryByTestId('deployment-open-session')).not.toBeInTheDocument();
  });
});
