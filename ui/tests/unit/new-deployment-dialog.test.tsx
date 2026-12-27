import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
/**
 * New deployment — a cloud machine in two steps: billing + size (hourly and Small already picked), Next,
 * then the setup (checklist, environment, values, tokens) and Launch. This computer is not offered.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agent, credentialsService, Deployment, Project } from '@sdk';
import { notify } from '@src/notifications';

// What the checklist reports for Launch; each test may set it.
const checklist = vi.hoisted(() => ({ ready: null as boolean | null, pending: null as object | null }));
vi.mock('@src/components/assets/editor/agent-profile/AgentDeployChecklist', async (original) => {
  const { useEffect } = await import('react');
  return {
    ...(await original<object>()),
    AgentDeployChecklist: (props: {
      onReadinessChange?: (ready: boolean | null) => void;
      onPendingChange?: (pending: object | null) => void;
    }) => {
      const { onReadinessChange, onPendingChange } = props;
      useEffect(() => onReadinessChange?.(checklist.ready), [onReadinessChange]);
      useEffect(() => onPendingChange?.(checklist.pending), [onPendingChange]);
      return <div data-testid="mock-checklist" />;
    },
  };
});
// The deploy's own report; `endDeploy` ends it.
type OnEnded = (completed: boolean, message: string | null) => void;
const reports = vi.hoisted(() => ({ onEnded: null as OnEnded | null }));
vi.mock('@src/components/assets/editor/agent-profile/DeployProgress', () => ({
  DeployProgress: ({ onEnded }: { onEnded: OnEnded }) => {
    reports.onEnded = onEnded;
    return <div data-testid="mock-progress" />;
  },
}));
const endDeploy = (completed: boolean, message: string | null = null) =>
  act(() => reports.onEnded?.(completed, message));
vi.mock('@src/notifications', () => ({
  notify: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));
// What the hub publishes (`deployment/providers`); each test may narrow it.
const published = vi.hoisted(() => ({ providers: ['e2b', 'gcp_vm'] as string[], isLoading: false }));
// The project's agents for the main-agent pick-list.
const projectAgents = vi.hoisted(() => ({ rows: [] as unknown[], extra: [] as unknown[], deployed: [] as unknown[] }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: projectAgents.rows }) }));
// The endpoint each person of a private deployment is funded from.
const llm = vi.hoisted(() => ({
  endpoints: [{ id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee', enabled: true, isAllowedAction: () => true }],
  isLoading: false,
}));
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', async (original) => ({
  ...(await original<object>()),
  useLlmEndpoints: () => llm,
}));
vi.mock('@src/hooks/use-deploy-providers', () => ({ useDeployProviders: () => published }));

import { NewDeploymentDialog } from '@src/components/assets/editor/agent-profile/NewDeploymentDialog';

function renderInQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  published.providers = ['e2b', 'gcp_vm'];
  published.isLoading = false;
  checklist.ready = null;
  checklist.pending = null;
  projectAgents.extra = [];
  projectAgents.deployed = [];
});

/** Step 1: billing and size, then Next into step 2. */
function pick(billing: 'hourly' | 'monthly', size: 'sm' | 'md' | 'lg') {
  fireEvent.click(screen.getByTestId(`new-deployment-billing-${billing}`));
  fireEvent.click(screen.getByTestId(`new-deployment-size-${size}`));
  fireEvent.click(screen.getByTestId('new-deployment-next'));
}

/** Who uses it → the Settings link, or the Environment link (which opens Setup on Values). */
const openSettings = () => fireEvent.click(screen.getByTestId('new-deployment-open-settings'));
const openEnvironment = () => fireEvent.click(screen.getByTestId('new-deployment-open-environment'));

/** Environment table → Set value → Direct: the row's value typed and saved. */
async function setDirect(variable: string, value: string) {
  fireEvent.click(await screen.findByTestId(`new-deployment-set-${variable}`));
  fireEvent.click(screen.getByTestId('set-value-mode-direct'));
  fireEvent.change(screen.getByTestId('set-value-direct'), { target: { value } });
  fireEvent.click(screen.getByTestId('set-value-save'));
}

const PROJECT_ID = '66666666-6666-4666-8666-666666666666';
const AGENT_ID = '33333333-3333-4333-8333-333333333333';
const OTHER_AGENT_ID = '44444444-4444-4444-8444-444444444444';
const other = () => new Agent({ id: OTHER_AGENT_ID, name: 'other', enabled: true });

function renderDialog(
  presetMainAgentId: string | null = null,
  recommended: string | null = null,
  fromAgent = false,
  model?: string,
) {
  const project = new Project({ id: PROJECT_ID, name: 'proj' } as never);
  projectAgents.rows = [new Agent({ id: AGENT_ID, name: 'brief', enabled: true, model }), ...projectAgents.extra];
  const deploy = vi.spyOn(project, 'deploy').mockResolvedValue({ deployment: { id: 'dep-1' } } as never);
  vi.spyOn(Deployment, 'forMainAgent').mockResolvedValue(projectAgents.deployed as never);
  vi.spyOn(project, 'deployDefaults').mockResolvedValue({
    environment: 'production',
    environments: ['production'],
    main_agent_id: recommended,
    source_ref: 'abc123',
  });
  const requirements = vi.spyOn(project, 'requirements').mockResolvedValue([]);
  const readiness = vi.spyOn(project, 'readiness').mockResolvedValue(null);
  const onLaunched = vi.fn();
  const onOpenChange = vi.fn();
  renderInQuery(
    <NewDeploymentDialog
      project={project}
      presetMainAgentId={presetMainAgentId}
      fromAgent={fromAgent}
      open
      onOpenChange={onOpenChange}
      onLaunched={onLaunched}
    />,
  );
  return { project, deploy, requirements, readiness, onLaunched, onOpenChange };
}

describe('New deployment', () => {
  it('step 1 offers hourly and monthly, three plain sizes, with hourly and Small already picked', () => {
    renderDialog();
    expect(screen.queryByTestId('new-deployment-type-local')).toBeNull();
    expect(screen.getByTestId('new-deployment-billing-hourly')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('new-deployment-size-md')).toHaveTextContent('Medium');
    // What a size means is written under it (with RAM named), not hidden in a tooltip.
    expect(screen.getByTestId('new-deployment-size-md')).toHaveTextContent('2 CPU · 4 GB RAM');
    expect(screen.getByTestId('new-deployment-size-sm')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('new-deployment-price')).toHaveTextContent('/ hour');
    expect(screen.getByTestId('new-deployment-next')).toBeEnabled();
    fireEvent.click(screen.getByTestId('new-deployment-size-md'));
    expect(screen.getByTestId('new-deployment-price')).toHaveTextContent('$0.28 / hour');
    fireEvent.click(screen.getByTestId('new-deployment-billing-monthly'));
    // Switching billing keeps the size, at its price there.
    expect(screen.getByTestId('new-deployment-size-md')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('new-deployment-price')).toHaveTextContent('/ month');
    fireEvent.click(screen.getByTestId('new-deployment-size-lg'));
    expect(screen.getByTestId('new-deployment-price')).toHaveTextContent('$336 / month');
    expect(screen.getByTestId('new-deployment-size-lg')).toHaveTextContent('8 CPU · 32 GB RAM');
  });

  it('offers only the billings whose provider the hub publishes', () => {
    published.providers = ['e2b'];
    renderDialog();
    expect(screen.getByTestId('new-deployment-billing-hourly')).toBeInTheDocument();
    expect(screen.queryByTestId('new-deployment-billing-monthly')).toBeNull();
  });

  it('with no published provider (signed out) it says why; while loading it says so', () => {
    published.providers = [];
    renderDialog();
    expect(screen.getByTestId('new-deployment-no-cloud')).toBeInTheDocument();
    cleanup();
    published.isLoading = true;
    renderDialog();
    expect(screen.getByTestId('new-deployment-providers-loading')).toBeInTheDocument();
    expect(screen.queryByTestId('new-deployment-no-cloud')).toBeNull();
  });

  it('step 2 shows the checklist and environment, and Launch sends the provider and size', async () => {
    const { deploy } = renderDialog();
    expect(screen.queryByTestId('mock-checklist')).toBeNull();
    pick('hourly', 'md');
    openSettings();
    expect(screen.getByTestId('new-deployment-steps')).toHaveTextContent('Medium · $0.28 / hour');
    expect(screen.getByTestId('mock-checklist')).toBeInTheDocument();
    expect(screen.getByTestId('new-deployment-environment')).toHaveTextContent('production');
    await waitFor(() =>
      expect(screen.getByTestId('new-deployment-source-ref')).toHaveAttribute('placeholder', 'abc123'),
    );
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    // The size travels with the deploy; nothing is written into agent.json (it would dirty the checkout).
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(
        expect.objectContaining({
          environment: 'production',
          provider: 'e2b',
          machineSize: 'md',
          sourceKind: 'commit',
          sourceRef: 'abc123', // the project's HEAD, when no source is typed
          mainAgentId: `agent-${AGENT_ID}`, // the project's only agent
        }),
      ),
    );
  });

  it('a hub reply without the environment list leaves the dialog on its own defaults', async () => {
    const { project, requirements } = renderDialog();
    vi.spyOn(project, 'deployDefaults').mockResolvedValue({} as never);
    pick('hourly', 'md');
    openSettings();
    await waitFor(() => expect(requirements).toHaveBeenCalled());
    expect(screen.getByTestId('new-deployment-environment')).toHaveTextContent('production');
  });

  it('a monthly machine deploys on its own provider; answered with no steps to follow (the hub), it is published', async () => {
    const { deploy, onLaunched, onOpenChange } = renderDialog();
    deploy.mockResolvedValue({ deployment_id: 'dep-3' } as never);
    pick('monthly', 'lg');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(onLaunched.mock.calls[0][0]).toBe('dep-3'));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ provider: 'gcp_vm', machineSize: 'lg' }));
    // Status is said in the dialog, never as a notification.
    expect(notify.info).not.toHaveBeenCalled();
  });

  it("auto-pause is chosen beside the machine, from an agent's page too; a monthly machine has none", async () => {
    Element.prototype.hasPointerCapture = vi.fn(() => false);
    Element.prototype.releasePointerCapture = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    const { default: userEvent } = await import('@testing-library/user-event');
    const { deploy } = renderDialog(AGENT_ID, null, true);
    expect(screen.getByTestId('new-deployment-idle')).toHaveTextContent('After 15 min idle');
    await userEvent.click(screen.getByTestId('new-deployment-idle'));
    await userEvent.click(screen.getByRole('option', { name: 'After 5 min idle' }));
    pick('hourly', 'sm');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ idlePauseSeconds: 300 })));
    cleanup();
    const monthly = renderDialog(AGENT_ID);
    fireEvent.click(screen.getByTestId('new-deployment-billing-monthly'));
    expect(screen.queryByTestId('new-deployment-idle')).toBeNull();
    pick('monthly', 'sm');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(monthly.deploy.mock.calls[0][0]?.idlePauseSeconds).toBeUndefined());
  });

  it('a checklist not ready blocks Launch on "Who uses it" too, and lists right there what to finish', async () => {
    checklist.ready = false;
    renderDialog(AGENT_ID);
    pick('hourly', 'sm');
    await waitFor(() => expect(screen.getByTestId('new-deployment-launch')).toBeDisabled());
    expect(screen.getByTestId('new-deployment-blocked')).toBeInTheDocument();
    expect(screen.getByTestId('new-deployment-checklist')).not.toHaveClass('hidden');
  });

  it('changes not committed do not stop Launch: it says it commits and pushes them, and asks the deploy to', async () => {
    checklist.ready = true;
    checklist.pending = { uncommitted: 2, unpushed: 0, hasRemote: true };
    const { project, deploy } = renderDialog(AGENT_ID);
    project.remote = true;
    pick('hourly', 'sm');
    expect(await screen.findByTestId('new-deployment-also')).toHaveTextContent(
      'Publishing also commits and pushes your 2 changes.',
    );
    fireEvent.click(screen.getByTestId('new-deployment-also'));
    expect(screen.getByTestId('new-deployment-tab-code-button')).toHaveAttribute('aria-selected', 'true');
    // The tab lists the files under its own heading: not said twice.
    expect(screen.queryByTestId('new-deployment-also')).toBeNull();
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    // The HEAD read before the commit is not the one that deploys.
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ commitChanges: true, sourceRef: null })),
    );
  });

  it('a project not linked to the cloud does not stop Launch: it says the deploy links it', async () => {
    checklist.ready = true;
    const { project, deploy } = renderDialog(AGENT_ID);
    project.remote = false;
    pick('hourly', 'sm');
    expect(await screen.findByTestId('new-deployment-also')).toHaveTextContent(
      'Publishing also links this project to Flowpad cloud.',
    );
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
  });

  it('changes to commit and a project to link are said in one sentence; the Code tab, which lists them, says the link', async () => {
    checklist.ready = true;
    checklist.pending = { uncommitted: 1, unpushed: 0, hasRemote: true };
    const { project } = renderDialog(AGENT_ID);
    project.remote = false;
    pick('hourly', 'sm');
    const also = await screen.findByTestId('new-deployment-also');
    expect(also.textContent).toBe(
      'Publishing also commits and pushes your 1 change, and links this project to Flowpad cloud.',
    );
    fireEvent.click(also);
    expect(screen.getByTestId('new-deployment-also').textContent).toBe(
      'Publishing also links this project to Flowpad cloud.',
    );
  });

  it('a deploy that failed is tried again on the same placement, with the same choices', async () => {
    const { deploy, onLaunched } = renderDialog(AGENT_ID);
    const activity = { path: 'deploy', subject_entity: 'project-66666666-6666-4666-8666-666666666666' };
    deploy.mockResolvedValue({ activity, deployment_id: 'dep-9' } as never);
    pick('monthly', 'md');
    await waitFor(() =>
      expect(screen.getByTestId('new-deployment-source-ref')).toHaveAttribute('placeholder', 'abc123'),
    );
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await screen.findByTestId('new-deployment-progress');
    expect(screen.queryByTestId('new-deployment-retry')).toBeNull();
    endDeploy(false);
    fireEvent.click(await screen.findByTestId('new-deployment-retry'));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(2));
    expect(deploy.mock.calls[1][0]).toEqual({ ...deploy.mock.calls[0][0], deploymentId: 'dep-9' });
    await waitFor(() => expect(screen.queryByTestId('new-deployment-retry')).toBeNull());
    // Done: the dialog closes by itself, and the page shows the new deployment.
    endDeploy(true);
    await waitFor(() => expect(onLaunched.mock.calls[0]?.[0]).toBe('dep-9'));
  });

  it('a deploy that ended with something to say (a channel that stayed behind) keeps it on screen until Done', async () => {
    const { deploy, onLaunched } = renderDialog(AGENT_ID);
    const activity = { path: 'deploy', subject_entity: 'project-66666666-6666-4666-8666-666666666666' };
    deploy.mockResolvedValue({ activity, deployment_id: 'dep-9' } as never);
    pick('monthly', 'md');
    fireEvent.click(await screen.findByTestId('new-deployment-launch'));
    await screen.findByTestId('new-deployment-progress');
    endDeploy(true, 'Not answered by this deployment: Slack (another computer).');
    expect(screen.getByTestId('new-deployment-note')).toHaveTextContent('Slack (another computer)');
    expect(screen.queryByTestId('new-deployment-retry')).toBeNull();
    expect(onLaunched).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Done'));
    expect(onLaunched.mock.calls[0]?.[0]).toBe('dep-9');
  });

  it('Back returns to step 1 with the pick kept', () => {
    renderDialog();
    pick('hourly', 'sm');
    fireEvent.click(screen.getByTestId('new-deployment-back'));
    expect(screen.getByTestId('new-deployment-size-sm')).toHaveAttribute('aria-checked', 'true');
  });

  it('a value typed before Launch travels with the deploy, so one Launch is enough', async () => {
    const { deploy, requirements } = renderDialog();
    requirements.mockResolvedValue([
      {
        kind: 'credential',
        name: 'support_team',
        vars: ['SUPPORT_TEAM_EMAILS'],
        scopes: [],
        on: '',
        why: '',
        derived: true,
        used_by: [],
      },
    ]);
    pick('hourly', 'sm');
    openEnvironment();
    await setDirect('SUPPORT_TEAM_EMAILS', 'a@b.c');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(
        expect.objectContaining({ values: { support_team: { SUPPORT_TEAM_EMAILS: 'a@b.c' } } }),
      ),
    );
  });

  it('a value the project already holds is shown as saved, not asked for, and can be changed for this deployment', async () => {
    const { project, deploy, requirements } = renderDialog(AGENT_ID);
    const needs = [
      { kind: 'credential', name: 'slack', vars: ['SLACK_TOKEN'], optional: false },
      { kind: 'variable', name: 'REGION', vars: [], optional: false },
      { kind: 'variable', name: 'GCP_KEY', vars: [], optional: false },
    ];
    (projectAgents.rows[0] as Agent).project_id = project.id;
    vi.spyOn(Agent.prototype, 'currentRequirements').mockResolvedValue(needs as never);
    vi.spyOn(Project.prototype, 'secretNames').mockResolvedValue(['SLACK_TOKEN', 'REGION']);
    vi.spyOn(credentialsService, 'status').mockResolvedValue({
      credentials: [{ name: 'slack', scope: 'project', vars: [{ env_var: 'SLACK_TOKEN' }] }],
    } as never);
    requirements.mockResolvedValue(needs as never);
    pick('hourly', 'sm');
    openEnvironment();
    await waitFor(() =>
      expect(screen.getByTestId('new-deployment-value-SLACK_TOKEN')).toHaveTextContent('Saved in the project'),
    );
    expect(screen.getByTestId('new-deployment-value-REGION')).toHaveTextContent('Saved in the project');
    expect(screen.getByTestId('new-deployment-value-GCP_KEY')).toHaveTextContent('not set');
    expect(screen.getByTestId('new-deployment-values-missing')).toHaveTextContent('1 required value missing');
    await setDirect('SLACK_TOKEN', 'only-here');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ values: { slack: { SLACK_TOKEN: 'only-here' } } })),
    );
  });

  it('a credential that signs in is one connection to make here, not its keys; one Publish anyway goes without it', async () => {
    const { deploy, requirements, readiness } = renderDialog(AGENT_ID);
    const need = (kind: string, name: string, vars: string[] = []) => ({ kind, name, vars, on: '', optional: false });
    const e2b = need('credential', 'e2b');
    const slack = need('credential', 'slack_channel', ['SLACK_BOT_TOKEN', 'SLACK_WEBHOOK_URL']);
    const write = need('permission', 'permission.slack.chat.write');
    const signsIn = { connection: 'slack', group: '', scopes: ['chat:write'], vars: [] };
    const answer = (status: string) =>
      ({
        items: [
          { requirement: e2b, status: 'missing', connection: '', vars: ['E2B_API_KEY'] },
          { requirement: slack, status, ...signsIn },
          { requirement: write, status, ...signsIn },
        ],
      }) as never;
    requirements.mockResolvedValue([e2b, slack, write] as never);
    readiness.mockResolvedValue(answer('missing'));
    pick('hourly', 'sm');
    openEnvironment();
    // The credential names no variable: this computer's answer does.
    expect(await screen.findByTestId('new-deployment-value-E2B_API_KEY')).toHaveTextContent('not set');
    expect(screen.queryByTestId('new-deployment-value-SLACK_BOT_TOKEN')).toBeNull();
    expect(screen.getByTestId('new-deployment-connection-slack')).toHaveTextContent('not connected');
    expect(screen.getByTestId('new-deployment-connect-slack')).toBeEnabled();
    expect(screen.getByTestId('new-deployment-launch')).toHaveTextContent('Publish anyway');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ acceptMissing: true })));
    cleanup();

    // Connected here, its use on that machine is still to be authorized: the refusal must be able to say so.
    const connected = renderDialog(AGENT_ID);
    connected.requirements.mockResolvedValue([slack, write] as never);
    connected.readiness.mockResolvedValue(answer('declared'));
    pick('hourly', 'sm');
    openEnvironment();
    expect(await screen.findByTestId('new-deployment-connection-slack')).toHaveTextContent('Connected');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(connected.deploy).toHaveBeenCalled());
    expect(connected.deploy.mock.calls[0][0]?.acceptMissing).toBeUndefined();
  });

  it('one agent is the main agent without asking; with several the choice is on Who uses it', async () => {
    const only = renderDialog();
    pick('hourly', 'sm');
    expect(screen.queryByTestId('new-deployment-main-agent')).toBeNull();
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(only.deploy).toHaveBeenCalledWith(expect.objectContaining({ mainAgentId: `agent-${AGENT_ID}` })),
    );
    cleanup();
    projectAgents.extra = [other()];
    renderDialog();
    pick('hourly', 'sm');
    expect(screen.getByTestId('new-deployment-main-agent')).toHaveTextContent('No agent');
    cleanup();
    renderDialog(null, `agent-${AGENT_ID}`);
    pick('hourly', 'sm');
    await waitFor(() => expect(screen.getByTestId('new-deployment-main-agent')).toHaveTextContent('brief'));
  });

  it("from an agent's page that agent is picked, and another can be: its publish says which one it was", async () => {
    Element.prototype.hasPointerCapture = vi.fn(() => false);
    Element.prototype.releasePointerCapture = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    const { default: userEvent } = await import('@testing-library/user-event');
    projectAgents.extra = [other()];
    const { deploy, onLaunched } = renderDialog(AGENT_ID, null, true);
    pick('hourly', 'sm');
    expect(await screen.findByTestId('new-deployment-main-agent')).toHaveTextContent('brief');
    await userEvent.click(screen.getByTestId('new-deployment-main-agent'));
    expect(screen.queryByRole('option', { name: 'No agent' })).toBeNull();
    await userEvent.click(screen.getByRole('option', { name: 'other' }));
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ mainAgentId: `agent-${OTHER_AGENT_ID}` })),
    );
    await waitFor(() => expect(onLaunched).toHaveBeenCalledWith('dep-1', expect.objectContaining({ name: 'other' })));
  });

  it('a tag source names its ref; Launch waits for one', async () => {
    const { deploy } = renderDialog();
    pick('hourly', 'sm');
    openSettings();
    Element.prototype.hasPointerCapture = vi.fn(() => false);
    Element.prototype.releasePointerCapture = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    const { default: userEvent } = await import('@testing-library/user-event');
    await userEvent.click(screen.getByTestId('new-deployment-source-kind'));
    await userEvent.click(screen.getByRole('option', { name: 'Tag' }));
    expect(screen.getByTestId('new-deployment-launch')).toBeDisabled();
    fireEvent.change(screen.getByTestId('new-deployment-source-ref'), { target: { value: 'v1.2' } });
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ sourceKind: 'tag', sourceRef: 'v1.2' })),
    );
  });

  it('a bare variable gets a field of its own and travels with Launch; the mode starts Shared', async () => {
    const { deploy, requirements } = renderDialog(AGENT_ID);
    requirements.mockResolvedValue([{ kind: 'variable', name: 'GCP_KEY', vars: [] }] as never);
    pick('hourly', 'sm');
    openEnvironment();
    await setDirect('GCP_KEY', 'v');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(
        expect.objectContaining({ agentMode: 'shared', values: { GCP_KEY: { GCP_KEY: 'v' } } }),
      ),
    );
  });

  it('a value the hub makes at Launch is asked for no value, and "own key" brings it back', async () => {
    vi.spyOn(Deployment, 'hubMakesCloudKey').mockResolvedValue(true);
    const { deploy, requirements } = renderDialog(AGENT_ID);
    requirements.mockResolvedValue([{ kind: 'variable', name: 'CLOUD_KEY', vars: [], hub_made: true }] as never);
    pick('hourly', 'sm');
    openEnvironment();
    expect(await screen.findByText(/Created when you publish/)).toBeTruthy();
    expect(screen.queryByTestId('new-deployment-set-CLOUD_KEY')).toBeNull();
    // "Own key": the row asks for a value again, and nothing is made at Launch.
    fireEvent.click(screen.getByTestId('new-deployment-own-key-CLOUD_KEY'));
    expect(screen.getByTestId('new-deployment-set-CLOUD_KEY')).toBeInTheDocument();
    expect(screen.queryByText(/Created when you publish/)).toBeNull();
    // And back to the key made at Launch.
    fireEvent.click(screen.getByTestId('new-deployment-hub-key-CLOUD_KEY'));
    expect(screen.getByText(/Created when you publish/)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(deploy).toHaveBeenCalledWith(expect.objectContaining({ monitorKey: true })));
  });

  it("someone outside the hub's own team is made no key: they paste or upload their own", async () => {
    vi.spyOn(Deployment, 'hubMakesCloudKey').mockResolvedValue(false);
    const { deploy, requirements } = renderDialog(AGENT_ID);
    requirements.mockResolvedValue([{ kind: 'variable', name: 'CLOUD_KEY', vars: [], hub_made: true }] as never);
    pick('hourly', 'sm');
    openEnvironment();
    fireEvent.click(await screen.findByTestId('new-deployment-set-CLOUD_KEY'));
    expect(screen.queryByText(/Created when you publish/)).toBeNull();
    fireEvent.click(screen.getByTestId('set-value-mode-direct'));
    const key = new File(['{"type": "service_account"}'], 'key.json', { type: 'application/json' });
    fireEvent.change(screen.getByTestId('set-value-upload'), { target: { files: [key] } });
    await waitFor(() => expect(screen.getByTestId('set-value-direct')).toHaveValue('{"type": "service_account"}'));
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(deploy).toHaveBeenCalledWith(expect.not.objectContaining({ monitorKey: true })));
  });

  it('a required value still unset does not stop Launch on "Who uses it", as on Settings', async () => {
    const { deploy, requirements } = renderDialog(AGENT_ID);
    requirements.mockResolvedValue([{ kind: 'variable', name: 'GCP_KEY', vars: [], optional: false }] as never);
    pick('hourly', 'sm');
    expect(await screen.findByTestId('new-deployment-environment-required')).toHaveTextContent('1');
    expect(screen.getByTestId('new-deployment-launch')).toHaveTextContent('Publish anyway');
    // "Publish anyway" says what it goes without.
    expect(screen.getByTestId('new-deployment-values-missing')).toHaveTextContent('1 required value missing');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(1));
  });

  it('a failed Launch says why beside Launch, never as a notification', async () => {
    const { deploy } = renderDialog();
    deploy.mockRejectedValue(new Error('the hub is down'));
    pick('hourly', 'sm');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    expect(await screen.findByTestId('new-deployment-launch-error')).toHaveTextContent('the hub is down');
    expect(notify.error).not.toHaveBeenCalled();
  });

  it('Private gives each person their own machine and budget; Shared keeps one machine and sends none', async () => {
    const { deploy } = renderDialog(AGENT_ID);
    pick('hourly', 'sm');
    fireEvent.click(screen.getByTestId('new-deployment-audience-private'));
    await waitFor(() => expect(screen.getByTestId('new-deployment-launch')).toBeEnabled());
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(
        expect.objectContaining({
          agentMode: 'private',
          tokenAllocation: expect.objectContaining({ cost_usd_per_day: 2, model: 'md' }),
        }),
      ),
    );
    cleanup();
    const shared = renderDialog(AGENT_ID);
    pick('hourly', 'sm');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(shared.deploy).toHaveBeenCalledWith(
        expect.objectContaining({ agentMode: 'shared', tokenAllocation: undefined }),
      ),
    );
  });

  it.each([
    ['haiku', 'sm'],
    ['claude-opus-5-5', 'md'],
  ])(
    "each person's budget is a size, never the agent's %s: the hub refuses a name it does not list",
    async (model, size) => {
      const { deploy } = renderDialog(AGENT_ID, null, false, model);
      pick('hourly', 'sm');
      fireEvent.click(screen.getByTestId('new-deployment-audience-private'));
      await waitFor(() => expect(screen.getByTestId('new-deployment-launch')).toBeEnabled());
      fireEvent.click(screen.getByTestId('new-deployment-launch'));
      await waitFor(() =>
        expect(deploy).toHaveBeenCalledWith(
          expect.objectContaining({ tokenAllocation: expect.objectContaining({ model: size }) }),
        ),
      );
    },
  );

  it('publishing again shows what the deployment has, and sends only what was changed here', async () => {
    projectAgents.deployed = [
      new Deployment({
        id: '77777777-7777-4777-8777-777777777777',
        name: 'brief-1',
        parent_type_id: `project-${PROJECT_ID}`,
        agent_mode: 'private',
        target: { provider: 'e2b', scope: 'machine' },
        environment: 'production',
        channels: ['slack'],
        idle_pause_seconds: 3600,
      } as never),
    ];
    const { deploy } = renderDialog(AGENT_ID);
    pick('hourly', 'sm');
    fireEvent.click(screen.getByTestId('new-deployment-audience-private'));
    openSettings();
    await waitFor(() => expect(screen.getByTestId('new-deployment-channel-email')).not.toBeChecked());
    expect(screen.getByTestId('new-deployment-channel-slack')).toBeChecked();
    expect(screen.getByTestId('new-deployment-allocation-kept')).toBeInTheDocument();
    const launch = () => fireEvent.click(screen.getByTestId('new-deployment-launch'));
    launch();
    await waitFor(() =>
      expect(deploy.mock.calls[0][0]).toMatchObject({
        agentMode: 'private',
        channels: undefined,
        idlePauseSeconds: undefined,
        tokenAllocation: undefined,
      }),
    );
    fireEvent.click(screen.getByTestId('new-deployment-channel-chat_api'));
    launch();
    await waitFor(() => expect(deploy.mock.calls[1]?.[0]?.channels).toEqual(['slack', 'chat_api']));
  });

  it("from the agent's page it starts on the machine too, with no Settings link; Environment has only values", async () => {
    renderDialog(AGENT_ID, null, true);
    pick('hourly', 'sm');
    expect(await screen.findByTestId('new-deployment-audience-shared')).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByTestId('new-deployment-open-settings')).toBeNull();
    openEnvironment();
    expect(screen.queryByTestId('new-deployment-tab-code-button')).toBeNull();
  });

  it('a value named by its vault key travels as a reference, never typed, and only Test reads the vault', async () => {
    const { deploy, requirements } = renderDialog(AGENT_ID);
    requirements.mockResolvedValue([{ kind: 'variable', name: 'NOTION_KEY', vars: [] }] as never);
    vi.spyOn(credentialsService, 'vaultList').mockResolvedValue({
      rows: [
        { name: 'personal', scope: 'project', manager_title: '1Password', is_default: true, vault: { config: {} } },
      ],
    } as never);
    const has = vi
      .spyOn(credentialsService, 'vaultHas')
      .mockResolvedValue({ vault: 'personal', key: 'NOTION_KEY', found: false, reason: 'not_found', detail: '' });
    pick('hourly', 'sm');
    openEnvironment();
    fireEvent.click(await screen.findByTestId('new-deployment-set-NOTION_KEY'));
    await waitFor(() => expect(screen.getByTestId('set-value-vault')).toHaveValue('personal'));
    expect(has).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('set-value-test'));
    expect(await screen.findByTestId('set-value-answer')).toHaveTextContent('Not found in personal');
    // Test only checks: Save is not gated on it.
    fireEvent.click(screen.getByTestId('set-value-save'));
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() =>
      expect(deploy).toHaveBeenCalledWith(
        expect.objectContaining({
          references: { NOTION_KEY: { NOTION_KEY: { vault: 'personal', key: 'NOTION_KEY' } } },
        }),
      ),
    );
    expect(deploy).toHaveBeenCalledWith(expect.not.objectContaining({ values: expect.anything() }));
  });
});
